"""Check the installed launch boundary with an authored EKA2L1 stand-in."""

import hashlib
import os
from pathlib import Path
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

RUNTIME = """#!/usr/bin/env python3
import os
from pathlib import Path
import sys
import time

args = sys.argv[1:]
assert args[:4] == ["--fullscreen", "--device", "RH-29", "--mount"], args
assert args[5:] == ["--run", "Name with spaces & symbols"], args
media = Path(args[4])
assert media.name == "fixture game.zip"
assert media.read_bytes() == b"authored source bytes"
media.write_bytes(b"runtime changed its disposable copy")
cwd = Path.cwd()
for name in ("data", "config", "state", "cache"):
    assert Path(os.environ[f"XDG_{name.upper()}_HOME"]) == cwd / name
save = cwd / "data" / "counter"
count = int(save.read_text())
save.write_text(str(count + 1))
mode = os.environ.get("TACO_TEST_MODE")
if mode == "fail":
    raise SystemExit(7)
if mode == "hold":
    Path(os.environ["TACO_TEST_READY"]).write_text(str(os.getpid()))
    release = Path(os.environ["TACO_TEST_RELEASE"])
    for _ in range(150):
        if release.exists():
            break
        time.sleep(0.05)
    else:
        raise SystemExit(8)
"""


def main(launcher):
    with TemporaryDirectory(prefix="tacoshell-launch-test-") as root:
        root = Path(root)
        runtime = root / "fixture emulator"
        runtime.write_text(RUNTIME)
        runtime.chmod(0o700)
        media = root / "fixture game.zip"
        original = b"authored source bytes"
        media.write_bytes(original)
        profile = root / "profile with spaces"
        seed = root / "initial profile"
        (seed / "data").mkdir(parents=True)
        (seed / "data" / "counter").write_text("41")
        ready, release = root / "ready", root / "release"
        env = {**os.environ, "TACO_TEST_READY": str(ready),
               "TACO_TEST_RELEASE": str(release)}
        command = [
            launcher, "--runtime", runtime, "--runtime-sha256", hashlib.sha256(runtime.read_bytes()).hexdigest(),
            "--media", media, "--media-sha256", hashlib.sha256(original).hexdigest(),
            "--profile", profile, "--seed-profile", seed, "--device", "RH-29",
            "--app", "Name with spaces & symbols",
        ]

        def invoke(mode="success", extra=()):
            return subprocess.run(command + list(extra), env={**env, "TACO_TEST_MODE": mode},
                                  text=True, capture_output=True, timeout=10)

        def progress():
            name = (profile / "current").read_text().strip()
            return int((profile / name / "data" / "counter").read_text())

        refusal = invoke(extra=("--device", "NEM-4"))
        assert refusal.returncode == 1 and "supported device" in refusal.stderr, refusal
        refusal = invoke(extra=("--media-sha256", "0" * 64))
        assert refusal.returncode == 1 and "media does not match" in refusal.stderr, refusal
        refusal = invoke(extra=("--runtime-sha256", "0" * 64))
        assert refusal.returncode == 1 and "runtime does not match" in refusal.stderr, refusal
        assert not profile.exists()
        first = invoke()
        assert first.returncode == 0 and progress() == 42, first
        assert (seed / "data" / "counter").read_text() == "41"

        unowned = root / "unowned profile"
        unowned.mkdir()
        (unowned / "keep").touch()
        refusal = invoke(extra=("--profile", unowned))
        assert refusal.returncode == 1 and list(unowned.iterdir()) == [unowned / "keep"], refusal

        failure = invoke("fail")
        assert failure.returncode == 1 and "status 7" in failure.stderr and progress() == 42, failure
        invalid_runtime = root / "invalid executable"
        invalid_runtime.write_bytes(b"no executable format\n")
        invalid_runtime.chmod(0o700)
        refusal = invoke(extra=("--runtime", invalid_runtime, "--runtime-sha256",
                                hashlib.sha256(invalid_runtime.read_bytes()).hexdigest()))
        assert refusal.returncode == 1 and progress() == 42, refusal

        for interruption in (signal.SIGTERM, signal.SIGKILL):
            ready.unlink(missing_ok=True)
            release.unlink(missing_ok=True)
            running = subprocess.Popen(command, env={**env, "TACO_TEST_MODE": "hold"},
                                       text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            try:
                deadline = time.monotonic() + 5
                while not ready.exists() and time.monotonic() < deadline:
                    assert running.poll() is None
                    time.sleep(0.025)
                assert ready.exists()
                rejected = invoke()
                assert rejected.returncode == 1 and "already in use" in rejected.stderr, rejected
                running.send_signal(interruption)
                if interruption == signal.SIGTERM:
                    _, stderr = running.communicate(timeout=5)
                    assert running.returncode == 1 and "interrupted" in stderr, stderr
                else:
                    assert running.wait(timeout=5) == -signal.SIGKILL
                    orphan_lock = invoke()
                    assert orphan_lock.returncode == 1 and "already in use" in orphan_lock.stderr, orphan_lock
                assert progress() == 42
            finally:
                release.touch()
                if running.poll() is None:
                    running.kill()
                running.communicate(timeout=9)
            deadline = time.monotonic() + 5
            while True:
                recovered = invoke("fail")
                if "already in use" not in recovered.stderr or time.monotonic() >= deadline:
                    break
                time.sleep(0.025)
            assert recovered.returncode == 1 and "status 7" in recovered.stderr, recovered
            assert progress() == 42

        restarted = invoke()
        assert restarted.returncode == 0 and progress() == 43, restarted
        current = (profile / "current").read_text().strip()
        assert sorted(item.name for item in profile.iterdir()) == sorted(
            [".launch-lock", ".tacoshell-profile", "current", current]
        )
        assert media.read_bytes() == original
        print("Linux launch identity, recovery, interruption and concurrency checks passed")


if __name__ == "__main__":
    main(sys.argv[1])
