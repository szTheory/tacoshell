"""Exercise the executable and save through independent processes."""

from pathlib import Path
import resource
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory


def block_save_write():
    signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))


def main(executable):
    with TemporaryDirectory(prefix="tacoshell-diagnostic-") as directory:
        save = Path(directory, "fixture.save")

        def invoke(action, profile="tacoshell-fixture", app="keypad-counter", **options):
            return subprocess.run(
                [executable, profile, app, save, action],
                capture_output=True, text=True, timeout=5, **options
            )

        zero = "width=176 height=208 work=1 progress=0 marker_row=0 audio_frames=800 first_sample=0\n"
        initial = invoke("observe")
        assert initial.returncode == 0 and initial.stdout == zero, initial
        assert not save.exists()

        press = invoke("press")
        assert press.returncode == 0, press
        assert press.stdout == zero.replace("progress=0 marker_row=0", "progress=1 marker_row=1").replace(
            "first_sample=0", "first_sample=4096"
        ), press
        committed = b"TSF\x01\x01\x00\x00\x00"
        assert save.read_bytes() == committed

        observed = invoke("observe")
        assert observed.returncode == 0 and observed.stdout == zero.replace(
            "progress=0 marker_row=0", "progress=1 marker_row=1"
        ), observed
        assert invoke("observe").stdout == observed.stdout

        for refusal in (invoke("press", profile="RH-29"), invoke("press", app="wrong"),
                        invoke("press", preexec_fn=block_save_write)):
            assert refusal.returncode == 1, refusal
            assert save.read_bytes() == committed
        assert list(Path(directory).iterdir()) == [save]

        for malformed in (b"", committed[:-1], committed + b"x", b"BAD!" + committed[4:]):
            save.write_bytes(malformed)
            refusal = invoke("press")
            assert refusal.returncode == 1, refusal
            assert save.read_bytes() == malformed


if __name__ == "__main__":
    main(sys.argv[1])
