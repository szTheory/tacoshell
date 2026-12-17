"""Check tacoshell-save's profile check, snapshot and lock on an authored profile."""

from contextlib import contextmanager
import fcntl
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.dont_write_bytecode = True

APP = "system/eka2l1/drives/c/System/Apps/Invented 0001"
NAME = re.compile(r"\d{8}T\d{12}Z-(baseline|pre|post)")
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

    def run(self, command, *extra, profile=None, store=None, require=(APP,), **options):
        arguments = [sys.executable, "-I", "-B", str(TOOL), command,
                     "--profile", str(profile or self.profile)]
        if command == "snapshot":
            arguments += ["--store", str(store or self.store), "--lock", str(self.lock)]
            if "--kind" not in extra:
                arguments += ["--kind", "pre"]
        for path in require:
            arguments += ["--require", path]
        return subprocess.run(arguments + list(extra), capture_output=True, text=True,
                              timeout=30, **options)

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


def main(tool):
    global TOOL
    TOOL = Path(tool).resolve()
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
    print("save tool: all checks passed")


if __name__ == "__main__":
    main(sys.argv[1])
