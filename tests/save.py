"""Check tacoshell-save's profile check, snapshot and lock on an authored profile."""

from contextlib import contextmanager, redirect_stderr, redirect_stdout
from datetime import date, timedelta
import fcntl
import hashlib
import importlib.machinery
import importlib.util
import io
import itertools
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
        # An after-play copy skips the profile check, so it is never the baseline.
        early = made.snapshot("--kind", "post")
        assert early.endswith("-post"), early
        first = made.snapshot()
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


def warned(result):
    return [line for line in result.stderr.splitlines() if line.startswith("warning:")]


def test_shrunk_save_keeps_earlier():
    save = APP + "/progress.bin"
    shrinks = (
        lambda profile: (profile / save).write_bytes(b"short"),
        lambda profile: empty(profile / save),  # zero bytes beside another file
        lambda profile: (profile / save).unlink(),
    )
    for shrink in (None, *shrinks):
        with fixture() as made:
            made.plant("20260101T000000000000Z-baseline", CONTENT)
            larger = dict(CONTENT, **{save: b"authored progress, far along"})
            previous = made.plant("20260102T000000000000Z-pre", larger)
            (made.profile / save).write_bytes(larger[save])
            if shrink:
                shrink(made.profile)
            result = succeeded(made.run("snapshot"))
            marker = made.store / f"{previous}.keep"
            if shrink:
                assert warned(result) == [
                    f"warning: {save} is smaller or missing than in snapshot {previous}; "
                    "that snapshot is kept, nothing was restored"], result.stderr
                assert marker.read_bytes() == b""
                assert f"{previous} pre ok kept\n" in succeeded(made.run("list")).stdout
            else:
                assert not warned(result) and not marker.exists(), result.stderr
            # Later distinct states on later days push it out of every window.
            for day in range(1, 15):
                made.plant(f"202606{day:02d}T120000000000Z-pre",
                           dict(larger, **{save: b"x" * (40 + day)}))
            succeeded(made.run("prune"))
            assert (made.store / previous).exists() == bool(shrink)
            if shrink:
                succeeded(made.run("verify", previous))


def test_no_warning_without_a_shrink():
    save = APP + "/progress.bin"
    changes = (
        lambda profile: (profile / save).write_bytes(b"Authored progress"),  # same size
        lambda profile: (profile / save).write_bytes(b"authored progress and more"),
        lambda profile: (profile / APP / "added.dat").write_bytes(b""),
    )
    for edit in changes:
        with fixture() as made:
            first = succeeded(made.run("snapshot"))  # nothing earlier to compare with
            edit(made.profile)
            second = succeeded(made.run("snapshot"))
            assert not warned(first) and not warned(second), second.stderr
            assert not list(made.store.glob("*.keep"))
    with fixture() as made:
        made.snapshot()
        empty(made.profile / save)
        assert not warned(succeeded(made.run("snapshot", require=())))
        assert not list(made.store.glob("*.keep"))
    with fixture() as made:
        previous = made.snapshot()
        empty(made.profile / save)
        (made.store / f"{previous}.keep").symlink_to(made.root / "elsewhere")
        refused(made.run("snapshot"), "symbolic link")  # no marker, so no snapshot
        assert made.names() == [previous]
    with fixture() as made:
        # A restore's own snapshot is compared like any other.
        name = made.snapshot()
        previous = made.snapshot()
        empty(made.profile / save)
        assert warned(succeeded(made.run("restore", name)))
        assert (made.store / f"{previous}.keep").exists()


def test_after_play_copy_is_not_gated():
    save = APP + "/progress.bin"
    cases = (
        (lambda profile: shutil.rmtree(profile / APP), "is missing", True),
        (lambda profile: emptied_directory(profile / APP), "is empty", True),
        (lambda profile: empty(profile / "cwd/config.yml"), "is empty", False),
        (lambda profile: (profile / "cwd/config.yml").unlink(), "is missing", False),
        (lambda profile: (profile / "system/eka2l1/devices.yml").unlink(), "is missing", False),
        (lambda profile: shutil.rmtree(profile), "is missing", True),
    )
    for damage, words, lost in cases:
        with fixture() as made:
            previous = made.snapshot()
            damage(made.profile)
            left = content(made.profile)
            result = succeeded(made.run("snapshot", "--kind", "post"))
            name = result.stdout.strip()
            assert name.endswith("-post"), name
            assert content(made.store / name / "files") == left
            succeeded(made.run("verify"))
            lines = warned(result)
            assert any("next launch" in line and words in line for line in lines), lines
            assert (made.store / f"{previous}.keep").exists() == lost, lines
            assert any(save in line and previous in line for line in lines) == lost, lines
    with fixture() as made:
        succeeded(made.run("snapshot"))
        assert not warned(succeeded(made.run("snapshot", "--kind", "post")))
        refused(made.run("snapshot", "--kind", "post", require=("cwd",)), "--require")
        (made.profile / APP / "link").symlink_to("progress.bin")
        refused(made.run("snapshot", "--kind", "post"), "link")


def checked(made, profile=None):
    return made.run("check", "--store", str(made.store), profile=profile)


def delete_saves(profile, directory=False):
    """What the game's own menu leaves after the last save is deleted."""
    shutil.rmtree(profile / APP)
    if not directory:
        (profile / APP).mkdir()


def played_and_deleted(made, directory=False, ended=("--clean-exit",)):
    """One session in which the last save goes. Returns the copy made before it."""
    before = made.snapshot()
    delete_saves(made.profile, directory)
    succeeded(made.run("snapshot", "--kind", "post", *ended))
    return before


def test_deleted_last_save_still_starts():
    for directory, words in ((False, "is empty"), (True, "is missing")):
        with fixture() as made:
            before = made.snapshot()
            delete_saves(made.profile, directory)
            result = succeeded(made.run("snapshot", "--kind", "post", "--clean-exit"))
            assert not any("next launch" in line for line in warned(result)), result.stderr
            assert (made.store / f"{before}.keep").exists(), result.stderr
            refused(made.run("check"), words)  # without the store there is no evidence
            succeeded(checked(made))
            # Later launches: quit normally, crash, or be killed without an after-play copy.
            for ended in (("--clean-exit",), (), None):
                succeeded(made.run("snapshot"))
                if ended is not None:
                    succeeded(made.run("snapshot", "--kind", "post", *ended))
                succeeded(checked(made))
            succeeded(made.run("snapshot", "--kind", "drift", "--tag", "0123456789ab"))
            succeeded(checked(made))
            for day in range(1, 15):
                made.plant(f"200001{day:02d}T120000000000Z-pre", CONTENT)
            succeeded(made.run("prune"))
            assert (made.store / before).exists()
            # Once saves exist again the normal rule applies.
            (made.profile / APP).mkdir(exist_ok=True)
            (made.profile / APP / "progress.bin").write_bytes(b"a new campaign")
            succeeded(made.run("snapshot", "--kind", "post", "--clean-exit"))
            delete_saves(made.profile, directory)
            refused(checked(made), words)
            refused(made.run("snapshot"), words)
    with fixture() as made:
        # Restore still brings the earlier save back, and the rule is strict again.
        before = played_and_deleted(made)
        succeeded(made.run("restore", before))
        assert (made.profile / APP / "progress.bin").read_bytes() == b"authored progress"
        succeeded(checked(made))
        delete_saves(made.profile)
        refused(checked(made), "is empty")


def test_emptied_any_other_way_is_refused():
    def marker(made):
        [found] = made.store.glob("*.emptied")
        return found

    def relink(made):
        path = marker(made)
        path.unlink()
        path.symlink_to(made.lock)

    def redirectory(made):
        path = marker(made)
        path.unlink()
        path.mkdir()

    def damage_copy(made):
        snapshot = made.store / marker(made).name[:-len(".emptied")]
        flip(snapshot / "files/cwd/config.yml")

    def fresh(made):
        (made.profile / "system/eka2l1/drives/c/System/Data/settings.ini").write_bytes(b"new")

    def newer(made):
        made.plant("29990101T000000000000Z-pre", CONTENT)

    with fixture() as made:  # before launch, with history
        made.snapshot()
        delete_saves(made.profile)
        refused(checked(made), "is empty")
        refused(made.run("snapshot"), "is empty")
    with fixture() as made:  # the game crashed or returned non-zero
        played_and_deleted(made, ended=())
        refused(checked(made), "is empty")
        refused(made.run("snapshot"), "is empty")
    for block in ("link", "full"):  # the after-play copy failed
        with fixture() as made:
            made.snapshot()
            delete_saves(made.profile)
            options = {}
            if block == "link":
                (made.profile / "system/eka2l1/drives/c/link").symlink_to("System")
            else:
                options["preexec_fn"] = block_writes
            assert made.run("snapshot", "--kind", "post", "--clean-exit",
                            **options).returncode == 1
            (made.profile / "system/eka2l1/drives/c/link").unlink(missing_ok=True)
            refused(checked(made), "is empty")
    for spoil in (lambda made: marker(made).unlink(), relink, redirectory, damage_copy,
                  fresh, newer):
        with fixture() as made:
            played_and_deleted(made)
            succeeded(checked(made))
            spoil(made)
            refused(checked(made), "is empty")
    with fixture() as made:  # a lost profile
        played_and_deleted(made)
        shutil.rmtree(made.profile)
        refused(checked(made), "is missing")
    with fixture() as made:  # something else was damaged in the same session
        made.snapshot()
        delete_saves(made.profile)
        config = made.profile / "cwd/config.yml"
        held = config.read_bytes()
        empty(config)
        succeeded(made.run("snapshot", "--kind", "post", "--clean-exit"))
        config.write_bytes(held)
        refused(checked(made), "is empty")
    with fixture() as made:
        for kind in ("pre", "drift"):
            refused(made.run("snapshot", "--kind", kind, "--clean-exit",
                             *(("--tag", "0123456789ab") if kind == "drift" else ())),
                    "--clean-exit")


def test_killed_run_leftovers_are_removed():
    with fixture() as made:
        made.plant("29990101T000000000000Z-pre", CONTENT)
        # What a killed run leaves when the clock was behind: the same name comes up again.
        collision = made.store / ".partial-29990101T000000000001Z-baseline"
        older = made.store / ".partial-20200101T000000000000Z-pre"
        for partial in (collision, older):
            (partial / "files").mkdir(parents=True)
        shutil.rmtree(made.store / "29990101T000000000000Z-pre" / "files")  # no baseline yet
        name = made.snapshot()
        assert name == collision.name[len(".partial-"):], name
        assert not list(made.store.glob(".partial-*"))
        stale = made.profile / "cwd/config.yml.restore-new-20200101T000000000000Z"
        stale.write_bytes(b"half a copy")
        old = made.profile / "cwd/config.yml.restore-old-20200101T000000000000Z"
        old.write_bytes(b"moved aside")
        succeeded(made.run("restore", name))
        assert not stale.exists() and old.exists()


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


def independent_kept(entries):
    """The retention rule stated per snapshot, as a second source for the tool's."""
    found = set()
    for entry in entries:
        name, kind, day, held, marked = entry
        newer = [other for other in entries if other[0] > name]
        keep = marked or kind == "baseline" or kind.startswith("drift-")
        if kind == "pre-restore":
            keep = keep or sum(other[1] == kind for other in newer) < 10
        if kind in ("pre", "post"):
            automatic = [other for other in entries if other[1] in ("pre", "post")]
            after = [other for other in newer if other[1] in ("pre", "post")]
            keep = keep or len(after) < 10
            keep = keep or (all(other[2] != day for other in after)
                            and len({other[2] for other in automatic if other[2] > day}) < 7)
            keep = keep or (all(other[3] != held for other in after)
                            and len({other[3] for other in after}) < 10)
        if keep:
            found.add(name)
    return found


def generated_entries():
    contents = (
        lambda index: "same",
        str,
        lambda index: str(index % 3),
        lambda index: str(index % 11),
        lambda index: "earlier" if index < 2 else "later",
    )
    for count, per_day, content_of, restores, marked, protected in itertools.product(
            (0, 1, 10, 11, 27, 40), (1, 3, 20), contents, (0, 10, 11, 13),
            (0, 1, 5), (False, True)):
        kinds = ["baseline", "drift-0123456789ab"] if protected else []
        kinds += ["post" if index % 2 else "pre" for index in range(count)]
        # Spread the pre-restore snapshots among the others.
        for index in range(restores):
            kinds.insert(min(len(kinds), index * 3), "pre-restore")
        yield [(f"{index:04d}", kind,
                date(2026, 1, 1) + timedelta(days=index // per_day),
                content_of(index),
                bool(marked) and index % (marked * 7) == 0)
               for index, kind in enumerate(kinds)]


def test_retention_property():
    tool = load()
    cases = 0
    for entries in generated_entries():
        cases += 1
        kept = tool.retained(entries)
        assert kept == independent_kept(entries), entries
        survivors = [entry for entry in entries if entry[0] in kept]
        unmarked = [entry for entry in survivors if not entry[4]]
        assert sum(entry[1] in ("pre", "post") for entry in unmarked) <= 27
        assert sum(entry[1] == "pre-restore" for entry in unmarked) <= 10
        for name, kind, _, held, _ in entries:
            if name in kept or any(entry[3] == held for entry in survivors):
                continue
            newer = [entry for entry in survivors if entry[0] > name]
            if kind == "pre-restore":
                assert sum(entry[1] == kind for entry in newer) >= 10, (name, entries)
            else:
                assert kind in ("pre", "post"), (name, kind)
                later = {entry[3] for entry in newer if entry[1] in ("pre", "post")}
                assert len(later) >= 10, (name, entries)
    assert cases == 2160, cases


def test_repeated_launches_keep_the_earlier_state():
    tool = load()
    start = date(2026, 1, 1)
    entries = [("0000", "pre", start, "before", False)]
    entries += [(f"{index:04d}", "pre", start + timedelta(days=index), "after", False)
                for index in range(1, 31)]
    assert "0000" in tool.retained(entries)


def test_restore_bounds_pre_restore():
    with fixture() as made:
        first = made.snapshot()
        for _ in range(12):
            succeeded(made.run("restore", first))
        assert len(made.names("pre-restore")) == 10
        assert content(made.store / first / "files") == content(made.profile)
        for index, name in enumerate(made.names("pre-restore")):
            shutil.rmtree(made.store / name)
        planted = [made.plant(f"20260101T0000{index:02d}000000Z-pre-restore",
                              dict(CONTENT, **{APP + "/progress.bin": b"state %d" % index}))
                   for index in range(10)]
        damaged = made.plant("20250101T000000000000Z-pre-restore", CONTENT)
        flip(made.store / damaged / "files" / APP / "progress.bin")

        # A restore that fails at the swap removes nothing, not even the oldest.
        tool = load()
        original = os.rename

        def failing(source, target, *args, **kwargs):
            if ".restore-" in f"{source}{target}":
                raise OSError("authored interruption")
            return original(source, target, *args, **kwargs)

        os.rename = failing
        try:
            with made.lock.open("r+") as lent:
                with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                    tool.run(made.arguments("restore", "--lock-fd", str(lent.fileno()),
                                            planted[0]))
        except OSError:
            pass
        else:
            raise AssertionError("the interruption did not stop the restore")
        finally:
            os.rename = original
        assert len(made.names("pre-restore")) == 12  # eleven that verify, one damaged
        assert set(planted) < set(made.names("pre-restore"))

        succeeded(made.run("restore", planted[0]))
        assert content(made.profile)[APP + "/progress.bin"] == b"state 0"
        remaining = made.names("pre-restore")
        assert damaged in remaining and planted[0] not in remaining, remaining
        assert len(remaining) == 11, remaining  # ten that verify, one damaged


def test_prune_removes_only_what_it_may():
    with fixture() as made:
        state = dict(CONTENT)
        old = [made.plant(f"20260101T0000{index:02d}000000Z-pre", state)
               for index in range(12)]
        (made.store / old[0]).rename(made.store / f".partial-{old[0]}")
        flip(made.store / old[1] / "files" / APP / "progress.bin")
        made.plant("unknown", state)
        (made.store / old[2]).rename(made.root / "elsewhere")
        (made.store / old[2]).symlink_to(made.root / "elsewhere")
        newest = [made.plant(f"2026020{day}T000000000000Z-post", state) for day in range(1, 10)]
        newest.append(made.plant("20260210T000000000000Z-post", state))
        with made.lock.open("r+") as holder:
            fcntl.flock(holder, fcntl.LOCK_EX)
            before = listing(made.store)
            refused(made.run("prune"), "running")
            assert listing(made.store) == before
        result = succeeded(made.run("prune"))
        removed = old[3:]
        assert result.stdout == "".join(f"removed {name}\n" for name in removed), result.stdout
        assert sorted(path.name for path in made.store.iterdir()) == sorted(
            [f".partial-{old[0]}", old[1], old[2], "unknown", *newest])
        assert (made.root / "elsewhere").is_dir()
    with fixture() as made:
        assert succeeded(made.run("prune")).stdout == ""


def test_drift():
    with fixture() as made:
        tag, other = "0123456789ab", "ba9876543210"
        first = made.snapshot("--kind", "drift", "--tag", tag)
        assert first.endswith("-baseline"), first
        for wanted, kind in ((tag, f"drift-{tag}"), (tag, "pre"), (other, f"drift-{other}")):
            name = made.snapshot("--kind", "drift", "--tag", wanted)
            assert name.split("-", 1)[1] == kind, (name, kind)
        flip(made.store / made.names(f"drift-{tag}")[0] / "files" / APP / "progress.bin")
        assert made.snapshot("--kind", "drift", "--tag", tag).endswith(f"-drift-{tag}")
        for extra in (("--kind", "drift"), ("--kind", "drift", "--tag", "0123456789AB"),
                      ("--kind", "drift", "--tag", "abc"), ("--kind", "pre", "--tag", tag),
                      ("--kind", "post", "--tag", tag)):
            refused(made.run("snapshot", *extra), "--tag")


def test_mutation_digest():
    with TemporaryDirectory(prefix="tacoshell save mutant ") as directory:
        lines = TOOL.read_text().split("\n")
        marked = [index for index, line in enumerate(lines) if "mutation-site: digest" in line]
        assert len(marked) == 1, marked
        line = lines[marked[0]]
        lines[marked[0]] = line[:len(line) - len(line.lstrip())] + "if False:"
        mutant = Path(directory) / "mutant"
        mutant.write_text("\n".join(lines))
        with fixture() as made:
            name = made.snapshot()
            flip(made.store / name / "files" / APP / "progress.bin")
            assert made.run("verify", name).returncode == 1
            succeeded(made.run("verify", name, tool=mutant))


def main(tool):
    global TOOL
    TOOL = Path(tool).resolve()
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
    print("save tool: all checks passed")


if __name__ == "__main__":
    main(sys.argv[1])
