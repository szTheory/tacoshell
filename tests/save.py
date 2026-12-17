"""Check tacoshell-save's profile check, snapshot and lock on an authored profile."""

from contextlib import contextmanager, redirect_stderr, redirect_stdout
import fcntl
import hashlib
import importlib.machinery
import importlib.util
import io
import os
from pathlib import Path
import re
import resource
import shutil
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.dont_write_bytecode = True

APP = "system/eka2l1/drives/c/System/Apps/Invented 0001"
NAME = re.compile(r"\d{8}T\d{12}Z-(baseline|pre|post|drift-[a-f0-9]{12}|pre-restore)")
CONTENT = {
    "system/eka2l1/devices.yml": b"authored device list\n",
    "cwd/config.yml": b"authored: config\n",
    "system/eka2l1/drives/c/System/Data/settings.ini": b"authored setting\n",
    APP + "/progress.bin": b"authored progress",
    APP + "/player made.dat": b"a save the player made",
}
EMPTY_DIRECTORY = "system/eka2l1/drives/c/System/Empty Folder"
TOOL = None


class Fixture:
    def __init__(self, root):
        self.root = root
        self.profile = root / "owner profile"
        self.store = root / "snapshot store"
        self.lock = root / "game lock"
        for name, data in CONTENT.items():
            path = self.profile / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        (self.profile / EMPTY_DIRECTORY).mkdir(parents=True)
        (self.profile / "cwd/not part of the snapshot").write_bytes(b"left out")
        self.lock.touch()

    def arguments(self, command, *extra, profile=None, store=None, require=(APP,)):
        arguments = [command]
        if command in ("check", "snapshot", "restore"):
            arguments += ["--profile", str(profile or self.profile)]
            for path in require:
                arguments += ["--require", path]
        if command != "check":
            arguments += ["--store", str(store or self.store)]
        if command in ("snapshot", "restore", "prune"):
            arguments += ["--lock", str(self.lock)]
        if command == "snapshot" and "--kind" not in extra:
            arguments += ["--kind", "pre"]
        return arguments + list(extra)

    def run(self, command, *extra, profile=None, store=None, require=(APP,), tool=None,
            **options):
        arguments = self.arguments(command, *extra, profile=profile, store=store,
                                   require=require)
        return subprocess.run([sys.executable, "-I", "-B", str(tool or TOOL)] + arguments,
                              capture_output=True, text=True, timeout=30, **options)

    def names(self, kind=None):
        found = sorted(path.name for path in self.store.iterdir() if NAME.fullmatch(path.name))
        return [name for name in found if kind is None or name.split("-", 1)[1] == kind]

    def plant(self, name, files):
        """Write a snapshot folder by hand, as the documented format describes it."""
        folder = self.store / name
        (folder / "files").mkdir(parents=True)
        lines = []
        for relative in sorted(files):
            path = folder / "files" / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(files[relative])
            lines.append(f"{hashlib.sha256(files[relative]).hexdigest()}  {relative}\n")
        (folder / "SHA256SUMS").write_bytes("".join(lines).encode())
        return name

    def snapshot(self, *extra, **options):
        result = self.run("snapshot", *extra, **options)
        assert result.returncode == 0, result.stderr
        name = result.stdout.strip()
        assert result.stdout == name + "\n" and NAME.fullmatch(name), result.stdout
        return name


@contextmanager
def fixture():
    with TemporaryDirectory(prefix="tacoshell save test ") as root:
        yield Fixture(Path(root).resolve())


def listing(root):
    """Every path under root with what it holds, so any change shows."""
    found = {}
    for directory, dirs, files in os.walk(root):
        for name in dirs + files:
            path = Path(directory) / name
            if path.is_symlink():
                held = ("link", os.readlink(path))
            elif path.is_file():
                held = ("file", path.read_bytes())
            else:
                held = ("other", None)
            found[str(path.relative_to(root))] = held
    return found


def refused(result, words):
    assert result.returncode == 1, (result.returncode, result.stdout, result.stderr)
    lines = result.stderr.splitlines()
    assert len(lines) == 1 and lines[0].startswith("tacoshell-save: "), result.stderr
    assert words in lines[0], (words, lines[0])
    assert result.stdout == "", result.stdout


def refused_without_change(made, words, **options):
    before = listing(made.root)
    for command in ("check", "snapshot"):
        refused(made.run(command, **options), words)
        assert listing(made.root) == before, command


def verify_by_hand(folder):
    files = folder / "files"
    manifest = (folder / "SHA256SUMS").read_bytes()
    actual = sorted(path.relative_to(files).as_posix()
                    for path in files.rglob("*") if path.is_file())
    expected = "".join(
        f"{hashlib.sha256((files / name).read_bytes()).hexdigest()}  {name}\n"
        for name in actual)
    assert manifest == expected.encode(), manifest
    checker = ["sha256sum"] if shutil.which("sha256sum") else ["shasum", "-a", "256"]
    subprocess.run(checker + ["-c", "../SHA256SUMS"], cwd=files, check=True,
                   capture_output=True, timeout=30)


def test_snapshot_round_trip():
    with fixture() as made:
        result = made.run("check")
        assert (result.returncode, result.stdout, result.stderr) == (0, "", ""), result.stderr
        name = made.snapshot()
        assert name.endswith("-baseline"), name
        folder = made.store / name
        files = folder / "files"
        copied = {path.relative_to(files).as_posix(): path.read_bytes()
                  for path in files.rglob("*") if path.is_file()}
        assert copied == CONTENT, copied
        assert (files / EMPTY_DIRECTORY).is_dir()
        assert sorted(path.name for path in folder.iterdir()) == ["SHA256SUMS", "files"]
        assert [path.name for path in made.store.iterdir()] == [name]
        assert folder.stat().st_mode & 0o077 == 0
        verify_by_hand(folder)


def test_kinds():
    with fixture() as made:
        first = made.snapshot("--kind", "post")
        assert first.endswith("-baseline"), first
        second = made.snapshot()
        assert second.endswith("-pre"), second
        third = made.snapshot("--kind", "post")
        assert third.endswith("-post"), third
        assert first < second < third


def test_damaged_baseline_is_replaced():
    with fixture() as made:
        first = made.snapshot()
        saved = made.store / first / "files" / APP / "progress.bin"
        saved.write_bytes(b"Authored progress")  # same length, one byte differs
        second = made.snapshot()
        assert second.endswith("-baseline"), second


def test_stamp_never_goes_backwards():
    with fixture() as made:
        later = made.store / "29990101T000000999999Z-pre"
        later.mkdir(parents=True)
        first = made.snapshot()
        assert first == "29990101T000001000000Z-baseline", first
        assert made.snapshot() > first


def empty(path):
    path.write_bytes(b"")


def emptied_directory(path):
    shutil.rmtree(path)
    (path / "only an empty folder").mkdir(parents=True)


def special_file(path):
    os.mkfifo(path / "pipe")


def test_damaged_profile_refused():
    cases = (
        ("system/eka2l1/drives/c", shutil.rmtree, "is missing", ()),
        ("system/eka2l1/drives/c", emptied_directory, "is empty", ()),
        ("system/eka2l1/devices.yml", Path.unlink, "is missing", (APP,)),
        ("system/eka2l1/devices.yml", empty, "is empty", (APP,)),
        ("cwd/config.yml", Path.unlink, "is missing", (APP,)),
        ("cwd/config.yml", empty, "is empty", (APP,)),
        (APP, shutil.rmtree, "is missing", (APP,)),
        (APP, emptied_directory, "is empty", (APP,)),
        (APP, special_file, "special file", (APP,)),
    )
    for name, damage, words, require in cases:
        with fixture() as made:
            damage(made.profile / name)
            refused_without_change(made, words, require=require)
    with fixture() as made:
        shutil.rmtree(made.profile)
        refused_without_change(made, "is missing")


def test_profile_link_refused():
    cases = (
        ("cwd/config.yml", False),
        (APP + "/progress.bin", False),
        (APP, True),
        ("system/eka2l1", True),  # above every content item below it
        ("", True),  # the profile itself
    )
    for name, directory in cases:
        with fixture() as made:
            path = made.profile / name
            target = made.root / "valid content elsewhere"
            path.rename(target)
            path.symlink_to(target, target_is_directory=directory)
            refused_without_change(made, "link")


def test_bad_paths_refused():
    with fixture() as made:
        for path in ("cwd", "cwd/not part of the snapshot", "/cwd/config.yml",
                     APP + "/../progress.bin", ""):
            refused_without_change(made, "--require", require=(path,))
        for inside in (made.profile, made.profile / "cwd" / "store", made.root):
            before = listing(made.root)
            refused(made.run("snapshot", store=inside), "separate")
            assert listing(made.root) == before
        refused(made.run("snapshot", "--kind", "drift"), "--kind")


def test_unlistable_name_refused():
    for name in ("two\nlines", "back\\slash"):
        with fixture() as made:
            (made.profile / APP / name).write_bytes(b"authored")
            refused(made.run("snapshot"), "file name")
            assert not made.store.exists() or not any(made.store.iterdir())


def test_lock():
    with fixture() as made:
        with made.lock.open("r+") as holder:
            fcntl.flock(holder, fcntl.LOCK_EX)
            refused(made.run("snapshot"), "running")
            assert not made.store.exists()
            descriptor = holder.fileno()
            name = made.snapshot("--lock-fd", str(descriptor), pass_fds=(descriptor,))
            assert (made.store / name).is_dir()
            with made.lock.open("r+") as other:
                refused(made.run("snapshot", "--lock-fd", str(other.fileno()),
                                 pass_fds=(other.fileno(),)), "running")
            # The tool must not have released the lock it was lent.
            refused(made.run("snapshot"), "running")
        with (made.root / "another file").open("w") as wrong:
            refused(made.run("snapshot", "--lock-fd", str(wrong.fileno()),
                             pass_fds=(wrong.fileno(),)), "does not match")
        made.lock.unlink()
        made.lock.symlink_to(made.root / "another file")
        refused(made.run("snapshot"), "symbolic link")


def load():
    loader = importlib.machinery.SourceFileLoader("tacoshell_save_tool", str(TOOL))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def block_writes():
    signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))


def succeeded(result):
    assert result.returncode == 0, (result.returncode, result.stdout, result.stderr)
    return result


def content(profile):
    """What the snapshot contents of a profile hold."""
    found = {}
    for item in ("system/eka2l1/drives/c", "system/eka2l1/devices.yml", "cwd/config.yml"):
        path = profile / item
        for each in ([path] if path.is_file() else path.rglob("*")):
            if each.is_file():
                found[each.relative_to(profile).as_posix()] = each.read_bytes()
    return found


def change(made):
    """Move the profile on: rewrite a save, drop a file, add others."""
    (made.profile / APP / "progress.bin").write_bytes(b"authored progress, further on")
    (made.profile / APP / "player made.dat").unlink()
    (made.profile / APP / "new slot.dat").write_bytes(b"another authored save")
    (made.profile / "cwd/config.yml").write_bytes(b"authored: changed config\n")


def leftovers(profile):
    return [path for path in profile.rglob("*") if ".restore-" in path.name]


def flip(path):
    data = path.read_bytes()
    path.write_bytes(bytes([data[0] ^ 1]) + data[1:])  # same size, one byte differs


def rewrite_manifest(folder, path):
    manifest = folder / "SHA256SUMS"
    first = manifest.read_bytes().split(b"\n")[0]
    manifest.write_bytes(manifest.read_bytes() + first[:66] + path.encode() + b"\n")


DAMAGE = (
    ("one byte", lambda folder: flip(folder / "files" / APP / "progress.bin")),
    ("removed file", lambda folder: (folder / "files" / APP / "progress.bin").unlink()),
    ("added file", lambda folder: (folder / "files" / APP / "extra").write_bytes(b"x")),
    ("link", lambda folder: (folder / "files" / APP / "extra").symlink_to("progress.bin")),
    ("special file", lambda folder: os.mkfifo(folder / "files" / APP / "pipe")),
    ("extra entry", lambda folder: (folder / "note").write_bytes(b"x")),
    ("absolute path", lambda folder: rewrite_manifest(folder, "/cwd/config.yml")),
    ("parent path", lambda folder: rewrite_manifest(folder, "../files/cwd/config.yml")),
    ("no manifest", lambda folder: (folder / "SHA256SUMS").unlink()),
)


def test_verify_and_list():
    with fixture() as made:
        for store_exists in (False, True):
            result = succeeded(made.run("verify"))
            assert "no snapshots" in result.stdout, result.stdout
            assert made.store.exists() == store_exists
            succeeded(made.run("list"))
            made.store.mkdir(exist_ok=True)
        first, second = made.snapshot(), made.snapshot()
        assert succeeded(made.run("verify")).stdout == f"{first} ok\n{second} ok\n"
        assert succeeded(made.run("list")).stdout == (
            f"{first} baseline ok\n{second} pre ok\n")
        for unknown in ("29990101T000000000000Z-pre", "../" + first, ".partial-" + first):
            result = made.run("verify", unknown)
            assert result.returncode == 1, (unknown, result.stdout)
    for label, damage in DAMAGE:
        with fixture() as made:
            good, bad = made.snapshot(), made.snapshot()
            damage(made.store / bad)
            for extra in ((), (bad,)):
                result = made.run("verify", *extra)
                assert result.returncode == 1, (label, result.stdout)
                assert f"{bad} FAILED" in result.stdout, (label, result.stdout)
            succeeded(made.run("verify", good))
            assert f"{bad} pre FAILED" in succeeded(made.run("list")).stdout, label
    with fixture() as made:
        name = made.snapshot()
        (made.store / name).rename(made.root / "elsewhere")
        (made.store / name).symlink_to(made.root / "elsewhere")
        assert made.run("verify").returncode == 1


def test_restore_returns_the_snapshot():
    with fixture() as made:
        name = made.snapshot()
        earlier = content(made.profile)
        change(made)
        later = content(made.profile)
        result = succeeded(made.run("restore", name))
        assert content(made.profile) == earlier, content(made.profile)
        assert (made.profile / EMPTY_DIRECTORY).is_dir()
        assert (made.profile / "cwd/not part of the snapshot").read_bytes() == b"left out"
        assert not leftovers(made.profile)
        [kept] = made.names("pre-restore")
        assert kept in result.stdout, result.stdout
        assert content(made.store / kept / "files") == later
        succeeded(made.run("check"))


def test_restore_over_a_damaged_profile():
    cases = (
        lambda profile: shutil.rmtree(profile / APP),
        lambda profile: empty(profile / "cwd/config.yml"),
        lambda profile: shutil.rmtree(profile / "system/eka2l1/drives"),
    )
    for damage in cases:
        with fixture() as made:
            name = made.snapshot()
            earlier = content(made.profile)
            damage(made.profile)
            damaged = content(made.profile)
            succeeded(made.run("restore", name))
            assert content(made.profile) == earlier
            [kept] = made.names("pre-restore")
            assert content(made.store / kept / "files") == damaged
            assert not leftovers(made.profile)
    with fixture() as made:
        name = made.snapshot()
        earlier = content(made.profile)
        shutil.rmtree(made.profile)
        result = succeeded(made.run("restore", name))
        assert "nothing to snapshot" in result.stdout, result.stdout
        assert content(made.profile) == earlier and made.names() == [name]
        assert made.profile.stat().st_mode & 0o077 == 0
    with fixture() as made:
        # A state taken on the way into a restore never becomes the baseline.
        name = made.plant("20260101T000000000000Z-pre", CONTENT)
        shutil.rmtree(made.profile / APP)
        succeeded(made.run("restore", name))
        assert not made.names("baseline") and len(made.names("pre-restore")) == 1


def refused_restore(made, words, name, **options):
    before, stored = listing(made.profile), made.names()
    refused(made.run("restore", name, **options), words)
    assert listing(made.profile) == before and made.names() == stored, words


def test_restore_refused():
    with fixture() as made:
        name = made.snapshot()
        change(made)
        with made.lock.open("r+") as holder:
            fcntl.flock(holder, fcntl.LOCK_EX)
            refused_restore(made, "running", name)
        for bad in ("../" + name, "latest", ".partial-" + name):
            refused_restore(made, "not a snapshot name", bad)
        absent = "29990101T000000000000Z-pre"
        refused_restore(made, "did not verify", absent)
        for missing, words in (("cwd/config.yml", "is missing"), (APP + "/", "is missing")):
            partial = {path: data for path, data in CONTENT.items()
                       if not path.startswith(missing)}
            lacking = made.plant(f"2026010{len(made.names())}T000000000000Z-pre", partial)
            succeeded(made.run("verify", lacking))
            refused_restore(made, words, lacking)
        flip(made.store / name / "files" / APP / "progress.bin")
        refused_restore(made, "did not verify", name)
    with fixture() as made:
        name = made.snapshot()
        change(made)
        os.mkfifo(made.profile / APP / "pipe")  # the current state cannot be copied
        before = sorted(leftovers(made.profile)), made.names()
        refused(made.run("restore", name), "special file")
        assert (sorted(leftovers(made.profile)), made.names()) == before
    for linked in ("system/eka2l1", "cwd", ""):
        with fixture() as made:
            name = made.snapshot()
            target = made.root / "content elsewhere"
            (made.profile / linked).rename(target)
            (made.profile / linked).symlink_to(target, target_is_directory=True)
            before = listing(made.root)
            refused(made.run("restore", name), "link")
            assert listing(made.root) == before


def test_blocked_write_leaves_no_snapshot():
    with fixture() as made:
        name = made.snapshot()
        change(made)
        refused_restore_options = dict(preexec_fn=block_writes)
        refused_restore(made, "File too large", name, **refused_restore_options)
        refused(made.run("snapshot", preexec_fn=block_writes), "File too large")
        assert made.names() == [name]
    with fixture() as made:
        # A killed write leaves its partial folder behind, which nothing accepts.
        name = made.snapshot()
        partial = made.store / f".partial-{made.plant('29990101T000000000000Z-pre', CONTENT)}"
        (made.store / "29990101T000000000000Z-pre").rename(partial)
        assert succeeded(made.run("verify")).stdout == f"{name} ok\n"
        refused_restore(made, "not a snapshot name", partial.name)


def test_interrupted_swap_refuses_to_launch():
    tool = load()
    original = os.rename
    interrupted = 0
    for stop_at in range(1, 20):
        with fixture() as made:
            name = made.snapshot()
            earlier = content(made.profile)
            change(made)
            later, before = content(made.profile), listing(made.profile)
            seen = []

            def failing(source, target, *args, **kwargs):
                if ".restore-" in f"{source}{target}":
                    seen.append(source)
                    if len(seen) == stop_at:
                        raise OSError("authored interruption")
                return original(source, target, *args, **kwargs)

            os.rename = failing
            try:
                with made.lock.open("r+") as lent:
                    with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                        tool.run(made.arguments("restore", "--lock-fd", str(lent.fileno()),
                                                name))
            except OSError:
                pass
            else:
                assert content(made.profile) == earlier
                break
            finally:
                os.rename = original
            interrupted += 1
            [kept] = made.names("pre-restore")
            assert content(made.store / kept / "files") == later
            if listing(made.profile) != before:
                refused(made.run("check"), "is missing")
            succeeded(made.run("restore", name))
            assert content(made.profile) == earlier
    assert interrupted == 6, interrupted


def main(tool):
    global TOOL
    TOOL = Path(tool).resolve()
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
    print("save tool: all checks passed")


if __name__ == "__main__":
    main(sys.argv[1])
