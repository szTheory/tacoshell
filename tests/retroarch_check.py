"""Check the retroarch-check verdict, readers, commands and host deadline without Docker."""

from argparse import Namespace
from contextlib import contextmanager, redirect_stderr, redirect_stdout
import hashlib
import importlib.machinery
import importlib.util
import inspect
import io
import itertools
import json
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import zlib

sys.dont_write_bytecode = True

OUTCOMES = {"pass": 0, "harness-error": 2, "hang": 10, "crash": 11, "missing-save": 12,
            "missing-input": 13, "blank-frame": 14, "stale-frame": 15, "mismatch": 16}
GOOD = b"TSF\x01" + struct.pack("<I", 1)
EMPTY = b"TSF\x01" + struct.pack("<I", 0)
MARKER = bytes.fromhex("e8ac32")
BACKGROUND = bytes.fromhex("152333")
# What each produced failure must be reported as, and the exit code it must give.
FAULTS = {"no-input": ("missing-input", 13), "blank": ("blank-frame", 14),
          "stale": ("stale-frame", 15), "no-save": ("missing-save", 12),
          "drop-save": ("missing-save", 12), "hang": ("hang", 10), "hang-close": ("hang", 10)}
CORE_FAULTS = ("blank", "stale", "no-save", "hang", "hang-close")

STANDIN = """
import json, os, sys, time
args = sys.argv[1:]
with open(os.environ["STANDIN_LOG"], "a") as log:
    log.write(json.dumps(args) + "\\n")
mode = os.environ.get("STANDIN_MODE", "pass")

def hold():
    open(os.environ["STANDIN_READY"], "w").close()
    time.sleep(60)

if args[0] == "build":
    sys.stdin.buffer.read()
    if mode == "build-fail":
        sys.exit(1)
    if mode == "build-sleep":
        hold()
elif args[0] == "rm" and mode.endswith("rm-fails"):
    sys.exit("Error response from daemon: cannot remove")
elif args[0] == "rm" and mode == "sleep":
    open(os.environ["STANDIN_CLEANUP"], "w").close()
    time.sleep(0.5)
elif args[0] == "run":
    if mode == "rm-gone":
        os.unlink(sys.argv[0])  # docker cannot even be started for the removal
    if mode.startswith("pacing"):
        print("pacing: 60.0 fps")
        if mode == "pacing-pass":
            print("outcome: pass")
        sys.exit(1 if mode == "pacing-exit1" else 0)
    if mode == "silent":
        sys.exit(0)
    if mode.startswith("self-test"):
        fault = args[args.index("--fault") + 1] if "--fault" in args else None
        if mode == "self-test-stall" and fault in ("hang", "hang-close"):
            time.sleep(60)  # the driver never notices; only the host deadline ends it
        name = {"no-input": "missing-input", "blank": "blank-frame", "stale": "stale-frame",
                "no-save": "missing-save", "drop-save": "missing-save", "hang": "hang",
                "hang-close": "hang"}.get(fault, "pass")
        if mode == "self-test-wrong" and fault == "stale":
            name = "pass"
        print("outcome: " + name)
        sys.exit(0 if name == "pass" else 1)
    if mode.startswith("say:"):
        print("outcome: " + mode[4:])
        sys.exit(1)
    print("outcome: pass", flush=True)
    if mode == "sleep":
        hold()
    if mode == "pass-exit1":
        sys.exit(1)
"""


def load(path):
    loader = importlib.machinery.SourceFileLoader("retroarch_check_tool", str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = module
    loader.exec_module(module)
    return module


def raises(error, call, *args):
    try:
        call(*args)
    except error:
        return True
    return False


def paeth(left, up, corner):
    estimate = left + up - corner
    to_left, to_up, to_corner = (abs(estimate - value) for value in (left, up, corner))
    if to_left <= to_up and to_left <= to_corner:
        return left
    return up if to_up <= to_corner else corner


def png(width, rows, filters, color=2):
    """Build a PNG independently of the reader under test."""
    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))

    raw, above = bytearray(), bytes(len(rows[0]))
    for row, kind in zip(rows, filters):
        raw.append(kind)
        for i, value in enumerate(row):
            left = row[i - 3] if i >= 3 else 0
            corner = above[i - 3] if i >= 3 else 0
            predicted = (0, left, above[i], (left + above[i]) // 2,
                         paeth(left, above[i], corner))[kind]
            raw.append((value - predicted) & 0xFF)
        above = row
    header = struct.pack(">IIBBBBB", width, len(rows), 8, color, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
            + chunk(b"IDAT", zlib.compress(bytes(raw))) + chunk(b"IEND", b""))


def frame(row, width=176, height=208):
    return width, height, b"".join((MARKER if y == row else BACKGROUND) * width
                                   for y in range(height))


BLANK = (176, 208, bytes(176 * 208 * 3))


def check_png(tool):
    rows = [bytes((x * 37 + y * 101 + x * y * 53) % 256 for x in range(9)) for y in range(3)]
    expected = (3, 3, b"".join(rows))
    for kind in range(5):
        assert tool.read_png(png(3, rows, [kind] * 3)) == expected, f"filter {kind}"
    for filters in itertools.product(range(5), repeat=3):
        assert tool.read_png(png(3, rows, filters)) == expected, filters
    whole = png(3, rows, [0] * 3)
    for end in (0, 4, 8, 20, len(whole) - 12):
        assert raises(tool.Incomplete, tool.read_png, whole[:end]), end
    assert raises(ValueError, tool.read_png, png(3, rows, [0] * 3, color=0))
    assert raises(ValueError, tool.read_png, b"GIF89a, not a picture")


def check_frames(tool, scenario):
    for row in (0, 1, 207):
        assert tool.marker_row(frame(row), scenario) == row
        assert not tool.is_blank(frame(row))
    width, height, pixels = frame(1)
    for offset in (0, 176 * 3, len(pixels) - 3):
        wrong = pixels[:offset] + b"\x01\x02\x03" + pixels[offset + 3:]
        assert tool.marker_row((width, height, wrong), scenario) is None, offset
    assert tool.marker_row(frame(1, height=207), scenario) is None
    for colour in (bytes(3), MARKER, BACKGROUND):
        assert tool.is_blank((176, 208, colour * (176 * 208)))
    assert tool.marker_row(BLANK, scenario) is None


def check_classify(tool, scenario):
    def first(**changes):
        values = {"status": 0, "save": GOOD, "frames": {"before": frame(0), "after": frame(1)}}
        values.update(changes)
        return tool.Run(**values)

    def second(**changes):
        values = {"status": 0, "save": GOOD, "frames": {"restored": frame(1)}}
        values.update(changes)
        return tool.Run(**values)

    def shown(before=0, after=1):
        return {name: value if isinstance(value, tuple) else frame(value)
                for name, value in (("before", before), ("after", after))}

    one_pixel = frame(1)
    one_pixel = (176, 208, b"\x00\x00\x00" + one_pixel[2][3:])
    table = [
        ("pass", first(), second()),
        # A deadline outranks every witness, including exit 0 after SIGTERM.
        ("hang", first(timed_out=True), second()),
        ("hang", first(), second(timed_out=True)),
        ("hang", first(timed_out=True, status=-9, save=None, frames={}), None),
        ("crash", first(status=-11), second()),
        ("crash", first(), second(status=1)),
        ("crash", first(leftover=True), second()),
        ("crash", first(early_exit=True), second()),
        ("crash", first(), second(early_exit=True)),
        ("crash", first(status=-11, save=None, frames={"before": BLANK}), None),
        ("missing-save", first(save=None), None),
        ("missing-save", first(save=GOOD[:7]), second()),
        ("missing-save", first(save=GOOD + b"\x00"), second()),
        ("missing-save", first(save=b"XSF\x01" + GOOD[4:]), second()),
        ("missing-save", first(save=None, frames=shown(before=BLANK)), None),
        ("blank-frame", first(frames=shown(before=BLANK)), second()),
        ("blank-frame", first(frames=shown(after=BLANK)), second()),
        ("blank-frame", first(), second(frames={"restored": BLANK})),
        ("blank-frame", first(save=EMPTY, frames=shown(after=BLANK)), second()),
        ("missing-input", first(save=EMPTY, frames=shown(after=0)),
         second(save=EMPTY, frames={"restored": frame(0)})),
        ("stale-frame", first(frames=shown(after=0)), second()),
        ("mismatch", first(frames=shown(before=1)), second()),
        ("mismatch", first(frames=shown(after=2)), second()),
        ("mismatch", first(frames=shown(after=one_pixel)), second()),
        ("mismatch", first(frames={"before": frame(0)}), second()),
        ("mismatch", first(save=b"TSF\x01" + struct.pack("<I", 2)), second()),
        ("missing-save", first(), None),
        ("missing-save", first(), second(frames={"restored": frame(0)})),
        ("missing-save", first(), second(save=EMPTY)),
        ("missing-save", first(), second(save=None)),
        ("missing-save", first(), second(frames={})),
    ]
    for index, (expected, a, b) in enumerate(table):
        assert tool.classify(scenario, a, b) == expected, (index, expected,
                                                           tool.classify(scenario, a, b))
    assert tool.OUTCOMES == OUTCOMES

    frames = {"row0": frame(0), "row1": frame(1), "blank": BLANK, "absent": None}
    two = b"TSF\x01" + struct.pack("<I", 2)
    passed = []
    for combination in itertools.product(
            (None, "A", "B"), ((0, 0), (-11, 0), (0, 1)), (None, "A", "B"),
            (GOOD, EMPTY, two, None, GOOD[:4]), frames, frames, frames, (GOOD, EMPTY, None)):
        timed_out, status, leftover, save, before, after, restored, save_b = combination

        def present(**named):
            return {name: frames[key] for name, key in named.items() if key != "absent"}

        a = tool.Run(timed_out == "A", status[0], leftover == "A", save,
                     present(before=before, after=after))
        b = tool.Run(timed_out == "B", status[1], leftover == "B", save_b,
                     present(restored=restored))
        outcome = tool.classify(scenario, a, b)
        assert outcome in OUTCOMES, outcome
        if outcome == "pass":
            passed.append(combination)
    assert passed == [(None, (0, 0), None, GOOD, "row0", "row1", "row1", GOOD)], passed


def check_scenario(tool, path):
    scenario = tool.load_scenario(path)
    assert bytes.fromhex(scenario["save_hex"]) == GOOD
    assert bytes.fromhex(scenario["empty_save_hex"]) == EMPTY

    def changed(**values):
        return json.dumps({**scenario, **values})

    missing = {key: value for key, value in scenario.items() if key != "button_id"}
    bad = ["{", "[]", json.dumps(missing), changed(extra=1), changed(width="176"),
           changed(button_id=True), changed(rows={**scenario["rows"], "after": 208}),
           changed(rows={**scenario["rows"], "before": -1}), changed(rows={"before": 0}),
           changed(save_hex="zz53460101000000"), changed(save_hex="54534601"),
           changed(empty_save_hex="5453460100000000".replace("0", "G")),
           changed(marker_color="E8AC32"), changed(key="--help")]
    with TemporaryDirectory() as root:
        target = Path(root) / "scenario.json"
        for text in bad:
            target.write_text(text, encoding="utf-8")
            assert raises(tool.HarnessError, tool.load_scenario, target), text
        assert raises(tool.HarnessError, tool.load_scenario, Path(root) / "absent.json")
    return scenario


@contextmanager
def udp_server():
    server = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    server.bind(("127.0.0.1", 0))
    server.settimeout(0.3)
    try:
        yield server, server.getsockname()[1]
    finally:
        server.close()


def received(server):
    datagrams = []
    while True:
        try:
            datagrams.append(server.recv(2048))
        except socket.timeout:
            return datagrams


def check_control(tool):
    with udp_server() as (command, command_port), udp_server() as (remote, remote_port):
        earlier = tool.Control(command_port, remote_port)
        assert earlier.version(0.05) is None
        request, address = command.recvfrom(2048)
        assert request == b"VERSION"
        command.sendto(b"1.22.2\n", address)  # arrives after the caller gave up
        later = tool.Control(command_port, remote_port)
        assert later.version(0.2) is None, "a queued reply reached a new instance"
        # Mutation check: the reply is queued, so a reused socket would accept it.
        assert earlier.version(0.2) == "1.22.2"
        received(command)

        later.version(0.05)
        later.screenshot()
        later.quit()
        assert received(command) == [b"VERSION", b"SCREENSHOT", b"QUIT"]
        assert received(remote) == []

        later.pad(1, 8)
        later.pad(0, 8)
        assert [datagram.hex() for datagram in received(remote)] == [
            "0000000001000000000000000800000001000000",
            "0000000001000000000000000800000000000000"]
        assert received(command) == []
        earlier.close()
        later.close()


def check_docker_command(tool, root):
    names = tool.container_name(), tool.container_name()
    assert names[0] != names[1] and all(name.startswith("tacoshell-ra-") for name in names)
    command = tool.docker_run_command(root, names[0], "image", ["inner", "arg"], 501, 20)
    for option, value in (("--network", "none"), ("--cap-drop", "ALL"), ("--pull", "never"),
                          ("--security-opt", "no-new-privileges"), ("--ulimit", "core=0"),
                          ("--user", "501:20"), ("--name", names[0])):
        assert command[command.index(option) + 1] == value, option
    assert "--read-only" in command and command[-3:] == ["image", "inner", "arg"]
    assert not any(flag in command for flag in ("-v", "--volume", "--privileged"))

    allowed = ["CMakeLists.txt", "VERSION", "include", "src", "tests/fixtures", "tests/scenarios",
               "tests/retroarch_fault_core.c", "tools/retroarch-check", "tools/tacoshell-launch"]
    mounts = [command[i + 1] for i, value in enumerate(command) if value == "--mount"]
    assert mounts == [f"type=bind,source={root / path},target=/src/{path},readonly"
                      for path in allowed]
    assert not any(f"source={root}," in mount for mount in mounts)

    with TemporaryDirectory() as temporary:
        base = Path(temporary).resolve()

        def tree(name):
            copy = base / name
            for path in allowed:
                target = copy / path
                target.parent.mkdir(parents=True, exist_ok=True)
                if "." in path or path.startswith("tools/"):
                    target.touch()
                else:
                    target.mkdir()
            return copy

        def refused(copy):
            return raises(tool.HarnessError, tool.docker_run_command, copy, "n", "i", [], 1, 1)

        assert not refused(tree("good"))
        assert refused(tree("comma,checkout"))
        missing = tree("missing")
        (missing / "src").rmdir()
        assert refused(missing)
        for name, linked in (("linked", "src"), ("linked-parent", "tests")):
            copy = tree(name)
            os.rename(copy / linked, base / f"{name}-outside")
            os.symlink(base / f"{name}-outside", copy / linked)
            assert refused(copy), linked


def check_pacing(tool):
    assert tool.pacing_fps(1.0, 11.0) == 60.0
    assert tool.pacing_fps(2.5, 3.0) == 1200.0
    for short, long in ((2.0, 2.0), (3.0, 2.0)):
        assert raises(tool.HarnessError, tool.pacing_fps, short, long), (short, long)


def check_config(tool):
    with TemporaryDirectory() as temporary:
        root = Path(temporary)

        def read(*options):
            lines = tool.frontend_config(root, *options).read_text(encoding="utf-8").splitlines()
            return dict(re.fullmatch(r'(\w+) = "(.*)"', line).groups() for line in lines)

        keyboard = read("xdotool", "x")
        assert keyboard["input_driver"] == "x" and keyboard["input_player1_a"] == "x"
        assert keyboard["network_remote_enable"] == "false"
        for settings in (read(), read("remote", "x")):
            assert "input_driver" not in settings and "input_player1_a" not in settings
            assert settings["network_remote_enable"] == "true"
        # A blocked press: the check still sends it, but nothing receives it.
        blocked = read("remote", "x", "no-input")
        assert blocked == {**read(), "network_remote_enable": "false"}
        assert read("xdotool", "x", "no-input") == {**keyboard, "input_player1_a": "nul"}
        for fault in FAULTS:
            if fault != "no-input":
                assert read("remote", "x", fault) == read(), fault
        settings = read()
        expected = {
            "video_driver": "glcore", "video_gpu_screenshot": "true",
            "vrr_runloop_enable": "true", "auto_screenshot_filename": "false",
            "sort_savefiles_enable": "false", "sort_savefiles_by_content_enable": "false",
            "audio_driver": "null", "config_save_on_exit": "false"}
        assert {key: settings[key] for key in expected} == expected
        paths = {key: value for key, value in settings.items()
                 if key.endswith(("_directory", "_dir", "_path"))}
        assert len(paths) == 15, sorted(paths)
        for key, value in paths.items():
            assert Path(value).is_relative_to(root), key


def check_dockerfile(tool):
    text = tool.DOCKERFILE
    for pin in ("ubuntu@sha256:a8417def3fc37c2d8cf513fe69ef871d415a45a27847779fae461c5047710edd",
                "20261214T000000Z",
                "c711566739179484e8b078c484fdc021d4ecbcd3fbe1bfd86637e13acfeadb4d",
                "bd3398d29c3763d18617087020ff56b5450a48a63123403a4b674f8e79947acb"):
        assert pin in text, pin
    assert "sha256sum -c" in text
    assert -1 < text.find("mkdir -p /opt/libretro") < text.find("\nADD --checksum=")


FRONTEND = """
import os, signal, subprocess, sys, time
mode = sys.argv[-1]
def until_quit():
    while not os.path.exists("quit"):  # FakeControl.quit creates it
        time.sleep(0.02)

if mode.startswith("env="):
    until_quit()
    sys.exit(0 if os.environ.get("TACO_FAULT", "") == mode[4:] else 3)
if mode == "homes":
    until_quit()
    root = os.path.realpath(os.path.dirname(os.getcwd()))  # the cwd is inside the launch root
    homes = [os.path.realpath(os.environ.get(name, os.sep)) for name in
             ("HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME",
              "XDG_RUNTIME_DIR")]
    sys.exit(0 if all(p.startswith(root + os.sep) and os.path.isdir(p) for p in homes) else 3)
signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
if mode == "leftover":
    subprocess.Popen(["sleep", "60"])
    until_quit()
elif mode == "clean":
    until_quit()
elif mode == "unasked":
    time.sleep(0.5)
elif mode == "lingering":
    time.sleep(2)  # leaves on its own, after it stopped answering
else:
    time.sleep(60)
"""


def check_launch(tool, root):
    """Drive launch() against a stand-in frontend and a stand-in control."""
    launcher = tool.load_launcher(root / "tools" / "tacoshell-launch")
    controls = []
    state = {"reply": "1.22.2"}

    class FakeControl:
        def __init__(self):
            controls.append(self)
            self.closed = False
            self.queued = []

        def version(self, timeout):
            if self.queued:
                return self.queued.pop()
            time.sleep(0.3)  # long enough for the stand-in to install its handler
            assert time.monotonic() < state.get("guard", float("inf")), "no ready deadline"
            if state["deaf"] or state["reply"] is None:
                return None
            # A resent request is answered late: that reply stays on this socket,
            # so only a new one can tell that the frontend has since left.
            self.queued = [state["reply"]]
            return state["reply"]

        def quit(self):
            state["quit"].touch()

        def close(self):
            self.closed = True

    real, path = tool.Control, os.environ["PATH"]
    with TemporaryDirectory() as temporary:
        frontend = Path(temporary) / "retroarch"
        frontend.write_text(f"#!{sys.executable}\n{FRONTEND}")
        frontend.chmod(0o700)
        tool.Control = FakeControl
        os.environ["PATH"] = f"{temporary}{os.pathsep}{path}"

        def launch(mode, quit_deadline=5.0, play=lambda control, child, run: None, fault=None,
                   ready_deadline=10.0):
            run_root = tool.make_root()
            state.update(deaf=False, quit=run_root / "cwd" / "quit")
            try:
                deadlines = Namespace(ready_deadline=ready_deadline, quit_deadline=quit_deadline)
                return tool.launch(launcher, run_root, "core.so", mode, deadlines, play,
                                   fault=fault)
            finally:
                shutil.rmtree(run_root)

        try:
            clean = launch("clean")
            assert (clean.timed_out, clean.status, clean.leftover) == (False, 0, False), clean
            assert not clean.early_exit, clean

            # Exit 0 that nobody asked for, right after the last capture.
            def exits(control, child, run):
                child.wait(timeout=10)

            unasked = launch("unasked", play=exits)
            assert (unasked.status, unasked.early_exit) == (0, True), unasked

            # The same while the process is still there but no longer answers.
            def stops_answering(control, child, run):
                state["deaf"] = True

            lingering = launch("lingering", play=stops_answering)
            assert (lingering.status, lingering.early_exit) == (0, True), lingering
            assert launch("play-hang", play=stops_answering, ready_deadline=1.0).timed_out

            # And when a capture notices that the frontend is gone.
            def capture_exit(control, child, run):
                child.wait(timeout=10)
                raise tool.Exited

            assert launch("unasked", play=capture_exit).early_exit
            # Exit 0 after the check had to send SIGTERM is still a hang.
            stuck = launch("close-hang", quit_deadline=1.0)
            assert (stuck.timed_out, stuck.status) == (True, 0), stuck

            # A frontend of another version is refused before it is driven.
            state["reply"] = "1.21.0"
            played = []
            assert raises(tool.HarnessError, launch, "clean", 5.0,
                          lambda *args: played.append(args))
            assert not played
            # One that never answers is given up on.
            state["reply"] = None
            guard = time.monotonic() + 8
            state["guard"] = guard
            silent = launch("play-hang", ready_deadline=1.0)
            assert silent.timed_out, silent
            state.update(reply="1.22.2", guard=float("inf"))

            def capture_deadline(control, child, run):
                raise tool.Deadline

            assert launch("play-hang", play=capture_deadline).timed_out
            leftover = launch("leftover")
            assert (leftover.status, leftover.leftover) == (0, True), leftover
            assert not leftover.early_exit, leftover
            # Only a fault of the test core reaches the frontend's environment.
            for fault in (None, *FAULTS):
                expected = fault if fault in CORE_FAULTS else ""
                run = launch(f"env={expected}", fault=fault)
                assert (run.status, run.early_exit) == (0, False), (fault, run)
            # The default config, data and cache places are disposable too.
            homes = launch("homes")
            assert (homes.status, homes.early_exit) == (0, False), homes
            assert controls and all(control.closed for control in controls)
        finally:
            tool.Control = real
            os.environ["PATH"] = path


class Child:
    """A frontend process that stays alive, and fails a wait that never ends."""

    def __init__(self, status=None):
        self.status = status
        self.guard = time.monotonic() + 10

    def poll(self):
        assert time.monotonic() < self.guard, "the wait has no deadline"
        return self.status


def shot(row):
    """The PNG file of a fixture frame."""
    width, height, pixels = frame(row)
    rows = [pixels[y * width * 3:(y + 1) * width * 3] for y in range(height)]
    return png(width, rows, [0] * height)


class Camera:
    """Answer each screenshot request with the next file; None writes nothing."""

    def __init__(self, shots, path, *files):
        self.path, self.files = path, list(files)
        self.shots = shots

    def screenshot(self):
        self.shots += 1
        data = self.files.pop(0) if len(self.files) > 1 else self.files[0]
        if data is not None:
            self.path.write_bytes(data)


def check_capture(tool, scenario):
    window = tool.SETTLE_WINDOW
    with TemporaryDirectory() as temporary:
        shots = Path(temporary)
        path = shots / tool.SHOT_NAME

        def capture(*files, child=None):
            camera = Camera(0, path, *files)
            return tool.screenshot(camera, child or Child(), shots, 0.3)

        assert capture(shot(1)) == frame(1) and not path.exists()
        # A missing and an unfinished file both end at the deadline.
        for data in (None, shot(1)[:40]):
            assert raises(tool.Deadline, capture, data), data
        # An earlier screenshot is never read as the new one.
        path.write_bytes(shot(2))
        assert raises(tool.Deadline, capture, None)
        path.write_bytes(shot(2))
        assert capture(shot(1)) == frame(1)
        assert raises(tool.Exited, lambda: capture(None, child=Child(status=0)))

        def settled(*files):
            camera = Camera(0, path, *files)
            return tool.settled_frame(camera, Child(), shots, scenario, 1, 0.3), camera.shots

        try:
            # A frame from before the change is retried, not judged.
            assert settled(shot(0), shot(0), shot(1)) == (frame(1), 3)
            tool.SETTLE_WINDOW = 0.2
            last, taken = settled(shot(0))
            assert last == frame(0) and taken > 1, taken
        finally:
            tool.SETTLE_WINDOW = window


def check_in_container(tool):
    """An error inside the container is never a verdict about the fixture."""
    real = tool.drive, tool.measure_pacing

    def broken(*args):
        raise RuntimeError("broken driver")

    tool.drive = tool.measure_pacing = broken
    try:
        for measure in (False, True):
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                status = tool.in_container(Namespace(measure_pacing=measure, input="remote"))
            assert (status, out.getvalue()) == (2, "outcome: harness-error\n"), out.getvalue()
            assert "broken driver" in err.getvalue()
    finally:
        tool.drive, tool.measure_pacing = real


def check_pacing_forwarded(tool):
    real = tool.measure_pacing
    asked = []
    tool.measure_pacing = lambda input_mode: asked.append(input_mode)
    try:
        for input_mode in ("remote", "xdotool"):
            assert tool.in_container(Namespace(measure_pacing=True, input=input_mode)) == 0
        assert asked == ["remote", "xdotool"], asked
    finally:
        tool.measure_pacing = real


def check_prepare(tool):
    """The frontend binary is checked before anything is built from or run on it."""
    real = tool.load_launcher, tool.build_core
    checked, built = [], []

    class Unpinned:
        def check_identity(self, *args):
            checked.append(args)
            raise ValueError("unpinned binary")

        def digest(self, path):
            return "0" * 64

    tool.load_launcher = lambda path: Unpinned()
    tool.build_core = lambda: (built.append(True), ("core", "content"))[1]
    try:
        with redirect_stdout(io.StringIO()):
            assert raises(ValueError, tool.prepare)
        assert checked == [(Path("/usr/bin/retroarch"), tool.BINARY_SHA256, "retroarch")], checked
        assert not built
    finally:
        tool.load_launcher, tool.build_core = real


def check_measure_pacing(tool, scenario, root):
    real = tool.prepare, tool.start_frontend, tool.make_root, tool.PACING_DEADLINE
    launcher = tool.load_launcher(root / "tools" / "tacoshell-launch")
    roots = []

    def make_root():
        roots.append(real[2]())
        return roots[-1]

    configs = []

    def measure(script, input_mode="remote"):
        def start(run_root, config, core, content, log, options=(), fault=None):
            configs.append(config.read_text(encoding="utf-8"))
            frames = int(options[0].removeprefix("--max-frames="))
            return subprocess.Popen([sys.executable, "-c", script, str(frames)], stdout=log,
                                    start_new_session=True)

        tool.start_frontend = start
        out = io.StringIO()
        with redirect_stdout(out):
            name = tool.measure_pacing(input_mode)
        return name, out.getvalue()

    tool.prepare = lambda: (launcher, scenario, "core", "content")
    tool.make_root = make_root
    paced = "import sys, time; time.sleep(int(sys.argv[1]) / 1000)"
    try:
        # The rate is measured in the input mode that was asked for.
        for input_mode, driver in (("remote", False), ("xdotool", True)):
            configs.clear()
            assert measure(paced, input_mode)[0] is None
            assert len(configs) == 2
            for config in configs:
                assert ('input_driver = "x"\n' in config) == driver, input_mode
                assert (f'input_player1_a = "{scenario["key"]}"\n' in config) == driver
        name, out = measure(paced)
        assert name is None and re.fullmatch(r"pacing: [0-9]+\.[0-9] fps\n", out), (name, out)
        name, out = measure(paced + "; sys.exit(3)")
        assert name == "crash" and "pacing:" not in out, (name, out)
        tool.PACING_DEADLINE = 0.3
        name, out = measure("import time; time.sleep(60)")
        assert name == "hang" and "pacing:" not in out, (name, out)
    finally:
        tool.prepare, tool.start_frontend, tool.make_root, tool.PACING_DEADLINE = real
        for run_root in roots:
            shutil.rmtree(run_root)


def check_faults(tool):
    # The verdict cannot see which fault was requested.
    assert list(inspect.signature(tool.classify).parameters) == ["scenario", "first", "second"]
    assert sorted(tool.FAULTS) == sorted(FAULTS)
    assert len(tool.SELF_TEST_CASES) == 9
    assert [case[1:] for case in tool.SELF_TEST_CASES] == [
        ("remote", None, "pass"), ("xdotool", None, "pass"),
        *(("remote", fault, outcome) for fault, (outcome, _code) in FAULTS.items())]
    for outcome, code in FAULTS.values():
        assert tool.OUTCOMES[outcome] == code, outcome


def check_fault_core(path):
    # A whole launch can be over in fewer than 30 frames, so a hang counted in
    # frames let the run pass. The test core must hang on an event the check
    # causes. Only the self-test can show the hang itself.
    source = path.read_text(encoding="utf-8")
    assert re.search(r'faulted\("hang"\) &&\s*host_input\(', source), "hang is not tied to the press"


def check_drive(tool, scenario):
    """Check which core each fault runs and what the restart is given."""
    real = tool.prepare, tool.launch, tool.build_fault_core
    seen, roots = [], []

    def launch(launcher, root, core, content, deadlines, play, input_mode="remote", key="x",
               fault=None):
        roots.append(root)
        seen.append((core, fault, (root / "saves" / tool.SAVE_NAME).exists()))
        (root / "ra.log").write_text("")
        return tool.Run(status=0, save=GOOD)

    tool.prepare = lambda: (None, scenario, "real-core", "content")
    tool.launch = launch
    tool.build_fault_core = lambda launcher: "fault-core"
    try:
        for unclean in ({"timed_out": True}, {"status": 1}, {"leftover": True},
                        {"early_exit": True}):
            seen.clear()
            tool.launch = lambda *args, **kwargs: launch(*args, **kwargs).__class__(
                **{"status": 0, "save": GOOD, **unclean})
            with redirect_stdout(io.StringIO()):
                tool.drive(Namespace(input="remote", fault=None))
            assert len(seen) == 1, (unclean, seen)
        tool.launch = launch
        for fault in (None, *FAULTS):
            seen.clear()
            with redirect_stdout(io.StringIO()):
                tool.drive(Namespace(input="remote", fault=fault))
            core = "fault-core" if fault in CORE_FAULTS else "real-core"
            assert seen == [(core, fault, False), (core, fault, fault != "drop-save")], (fault, seen)
    finally:
        tool.prepare, tool.launch, tool.build_fault_core = real
        for run_root in roots:
            shutil.rmtree(run_root)


def check_driver_verdict(tool, scenario):
    """The exit status follows what the two launches left, and the restart is clean."""
    real = tool.prepare, tool.launch
    good_a = {"status": 0, "save": GOOD, "frames": {"before": frame(0), "after": frame(1)}}
    good_b = {"status": 0, "save": GOOD, "frames": {"restored": frame(1)}}
    two = b"TSF\x01" + struct.pack("<I", 2)  # usable, but not the expected save
    # (outcome, launches, what run A left differently, what run B left differently)
    cases = [
        ("pass", 2, {}, {}),
        ("missing-input", 2, {"save": EMPTY, "frames": {"before": frame(0), "after": frame(0)}}, {}),
        ("blank-frame", 2, {"frames": {"before": frame(0), "after": BLANK}}, {}),
        ("stale-frame", 2, {"frames": {"before": frame(0), "after": frame(0)}}, {}),
        ("missing-save", 1, {"save": None}, {}),
        ("missing-save", 2, {}, {"frames": {"restored": frame(0)}}),
        ("hang", 1, {"timed_out": True}, {}),
        ("hang", 2, {}, {"timed_out": True}),
        ("mismatch", 2, {"save": two}, {"save": two}),
    ]
    roots = []
    try:
        for expected, launches, changed_a, changed_b in cases:
            left = [{**good_a, **changed_a}, {**good_b, **changed_b}]
            started = []

            def launch(launcher, root, *args, **kwargs):
                roots.append(root)
                holds = {path.relative_to(root).as_posix(): path.read_bytes()
                         for path in root.rglob("*") if path.is_file()}
                started.append((root, holds))
                (root / "ra.log").write_text("")
                return tool.Run(**left[len(started) - 1])

            tool.prepare = lambda: (None, scenario, "core", "content")
            tool.launch = launch
            out = io.StringIO()
            with redirect_stdout(out):
                status = tool.in_container(
                    Namespace(measure_pacing=False, input="remote", fault=None))
            text = out.getvalue()
            verdict = (OUTCOMES[expected], f"outcome: {expected}")
            assert (status, text.splitlines()[-1]) == verdict, (expected, status, text)
            assert len(started) == launches, (expected, started)
            assert started[0][1] == {}, (expected, "run A did not start empty", started)
            if launches == 2:
                assert started[1][0] != started[0][0], (expected, "the restart reused run A")
                assert started[1][1] == {f"saves/{tool.SAVE_NAME}": left[0]["save"]}, (
                    expected, "the restart holds more or other than run A's save", started[1][1])
    finally:
        tool.prepare, tool.launch = real
        for root in set(roots):
            shutil.rmtree(root)


def check_removal(tool):
    """A removal that fails is reported and never raised."""
    real = tool.subprocess.run

    def stalled(command, **kwargs):
        raise subprocess.TimeoutExpired(command, kwargs["timeout"])

    tool.subprocess.run = stalled
    try:
        err = io.StringIO()
        with redirect_stderr(err):
            tool.remove_container("tacoshell-ra-stalled")
        assert "could not remove tacoshell-ra-stalled" in err.getvalue()

        # Only a removal that did not and will not happen is worth a warning.
        for message, warned in (
                ("Error: No such container: x", False),
                ("Error response from daemon: removal of container x is already in progress", False),
                ("Error response from daemon: cannot remove", True)):
            tool.subprocess.run = lambda command, **kwargs: subprocess.CompletedProcess(
                command, 1, b"", message.encode())
            err = io.StringIO()
            with redirect_stderr(err):
                tool.remove_container("tacoshell-ra-gone")
            assert ("could not remove" in err.getvalue()) == warned, message
    finally:
        tool.subprocess.run = real


def check_host(tool_path, root):
    """Drive the host side against a stand-in docker."""
    with TemporaryDirectory() as temporary:
        base = Path(temporary)
        standin = base / "docker"
        standin.write_text(f"#!{sys.executable}\n{STANDIN}")
        standin.chmod(0o700)
        log, ready, cleanup = base / "log", base / "ready", base / "cleanup"
        env = {**os.environ, "PATH": f"{base}{os.pathsep}{os.environ['PATH']}",
               "STANDIN_LOG": str(log), "STANDIN_READY": str(ready),
               "STANDIN_CLEANUP": str(cleanup)}

        def start(mode, *options, path=None):
            for stale in (log, ready, cleanup):
                if stale.exists():
                    stale.unlink()
            changed = {**env, "STANDIN_MODE": mode}
            if path is not None:
                changed["PATH"] = path
            return subprocess.Popen([sys.executable, str(tool_path), *options], env=changed,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

        def finish(child):
            try:
                out, err = child.communicate(timeout=30)
            finally:
                child.kill()
            calls = [json.loads(line) for line in log.read_text().splitlines()] \
                if log.exists() else []
            verdicts = [line for line in out.splitlines() if line.startswith("outcome: ")]
            assert len(verdicts) == 1 and out.splitlines()[-1] == verdicts[0], (out, err)
            assert OUTCOMES[verdicts[0][len("outcome: "):]] == child.returncode, (out, err)
            return child.returncode, calls

        def run_name(calls):
            (run,) = [call for call in calls if call[0] == "run"]
            return run[run.index("--name") + 1]

        # Positive control: the stand-in path can pass.
        status, calls = finish(start("pass"))
        assert status == 0 and [call[0] for call in calls] == ["build", "run", "rm"], calls
        assert calls[0][-1] == "-" and calls[2] == ["rm", "-f", run_name(calls)]

        status, calls = finish(start("sleep", "--container-deadline", "5"))
        assert status == 10, status
        name = run_name(calls)
        assert calls[2:] == [["kill", name], ["rm", "-f", name]], calls

        for mode in ("pass-exit1", "silent", "say:nonsense"):
            assert finish(start(mode))[0] == 2, mode
        # For a non-pass the printed line decides over the container exit status.
        assert finish(start("say:stale-frame"))[0] == 15

        # A removal that fails is reported, and the verdict still ends the output.
        for mode, path in (("rm-fails", None), ("rm-gone", str(base))):
            saved = standin.read_text()
            child = start(mode, path=path)
            out, err = child.communicate(timeout=30)
            standin.write_text(saved)
            standin.chmod(0o700)
            assert child.returncode == 0 and out.splitlines()[-1] == "outcome: pass", (out, err)
            assert "could not remove tacoshell-ra-" in err and "Traceback" not in err, err

        # In the self-test too: every case still gets its line and the summary.
        child = start("self-test-rm-fails", "--self-test")
        out, err = child.communicate(timeout=30)
        assert child.returncode == 0 and out.splitlines()[-1] == "self-test: ok", (out, err)
        assert err.count("could not remove") == 9 and "Traceback" not in err, err

        status, calls = finish(start("build-fail"))
        assert status == 2 and [call[0] for call in calls] == ["build"], calls

        for mode in ("sleep", "build-sleep"):
            for signum in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
                child = start(mode)
                end = time.monotonic() + 20
                while not ready.exists():
                    assert time.monotonic() < end and child.poll() is None, mode
                    time.sleep(0.02)
                child.send_signal(signum)
                if mode == "sleep":
                    # A repeated interrupt must not abort the container removal.
                    while not cleanup.exists():
                        assert time.monotonic() < end and child.poll() is None, mode
                        time.sleep(0.02)
                    child.send_signal(signum)
                status, calls = finish(child)
                assert status == 2, (mode, signum, status)
                if mode == "sleep":
                    assert calls[-1] == ["rm", "-f", run_name(calls)], calls
                else:
                    assert [call[0] for call in calls] == ["build"], calls

        child = start("pacing", "--measure-pacing", "--input", "xdotool")
        out, err = child.communicate(timeout=30)
        calls = [json.loads(line) for line in log.read_text().splitlines()]
        assert child.returncode == 0, (child.returncode, out, err)
        assert "pacing: 60.0 fps" in out.splitlines() and "outcome:" not in out, out
        (run,) = [call for call in calls if call[0] == "run"]
        assert "--measure-pacing" in run and run[run.index("--input") + 1] == "xdotool", run
        for mode in ("silent", "pass", "pacing-exit1", "pacing-pass"):
            assert finish(start(mode, "--measure-pacing"))[0] == 2, mode
        for name in ("hang", "crash"):
            assert finish(start(f"say:{name}", "--measure-pacing"))[0] == OUTCOMES[name], name

        child = start("pass", "--input", "gamepad")
        out, err = child.communicate(timeout=30)
        assert child.returncode == 2 and "--input" in err and not log.exists(), (out, err)

        def options_of(call):
            fault = call[call.index("--fault") + 1] if "--fault" in call else None
            return call[call.index("--input") + 1], fault

        for fault, (outcome, code) in FAULTS.items():
            status, calls = finish(start(f"say:{outcome}", "--fault", fault))
            assert status == code, (fault, status)
            (run,) = [call for call in calls if call[0] == "run"]
            assert options_of(run) == ("remote", fault), run

        for options in (("--fault", "bogus"), ("--fault", "hang", "--self-test"),
                        ("--fault", "hang", "--measure-pacing"),
                        ("--self-test", "--measure-pacing")):
            child = start("pass", *options)
            out, err = child.communicate(timeout=30)
            assert child.returncode == 2 and "error:" in err and not log.exists(), (options, err)

        reports = ["pass expected pass got pass", "pass-xdotool expected pass got pass",
                   "no-input expected missing-input got missing-input",
                   "blank expected blank-frame got blank-frame",
                   "stale expected stale-frame got stale-frame",
                   "no-save expected missing-save got missing-save",
                   "drop-save expected missing-save got missing-save",
                   "hang expected hang got hang", "hang-close expected hang got hang"]
        wrong = [line.replace("stale-frame got stale-frame", "stale-frame got pass")
                 for line in reports]
        for mode, code, expected, final in (
                ("self-test", 0, reports, "self-test: ok"),
                ("self-test-wrong", 1, wrong, "self-test: failed")):
            child = start(mode, "--self-test")
            out, err = child.communicate(timeout=30)
            calls = [json.loads(line) for line in log.read_text().splitlines()]
            lines = out.splitlines()
            assert child.returncode == code and lines[-1] == final, (mode, out, err)
            assert [line for line in lines if " expected " in line] == [
                f"self-test: {report}" for report in expected], out
            assert not any(line.startswith("outcome: ") for line in lines), out
            # One build, then one container per case, each removed by its own name.
            assert [call[0] for call in calls] == ["build"] + ["run", "rm"] * 9, calls
            runs, removals = calls[1::2], calls[2::2]
            names = [run[run.index("--name") + 1] for run in runs]
            assert len(set(names)) == 9
            assert removals == [["rm", "-f", name] for name in names], removals
            assert [options_of(run) for run in runs] == [
                ("remote", None), ("xdotool", None),
                *(("remote", fault) for fault in FAULTS)], runs

        # A hang case is met only by the in-container detection. The host
        # deadline ending the same case fails the self-test.
        child = start("self-test-stall", "--self-test", "--container-deadline", "5")
        out, err = child.communicate(timeout=60)
        lines = out.splitlines()
        assert child.returncode == 1 and lines[-1] == "self-test: failed", (out, err)
        assert [line for line in lines if " expected " in line] == [
            f"self-test: {line}" for line in reports[:-2]] + [
            "self-test: hang expected hang got host-deadline",
            "self-test: hang-close expected hang got host-deadline"], out

        # An interrupt ends the whole sequence, not only the current case.
        for signum in (signal.SIGINT, signal.SIGTERM):
            child = start("sleep", "--self-test")
            end = time.monotonic() + 20
            while not ready.exists():
                assert time.monotonic() < end and child.poll() is None
                time.sleep(0.02)
            child.send_signal(signum)
            status, calls = finish(child)
            assert status == 2, status
            assert [call[0] for call in calls] == ["build", "run", "rm"], calls
            assert calls[-1] == ["rm", "-f", run_name(calls)], calls

        empty = base / "empty"
        empty.mkdir()
        status, calls = finish(start("pass", path=str(empty)))
        assert status == 2 and calls == [], "a missing docker is a harness error"


def main(tool_path):
    tool_path = Path(tool_path).resolve()
    root = tool_path.parent.parent
    tool = load(tool_path)
    scenario = check_scenario(tool, root / "tests" / "scenarios" / "keypad-counter.json")
    check_classify(tool, scenario)
    check_png(tool)
    check_frames(tool, scenario)
    check_control(tool)
    check_docker_command(tool, root)
    check_config(tool)
    check_pacing(tool)
    check_dockerfile(tool)
    check_launch(tool, root)
    check_capture(tool, scenario)
    check_in_container(tool)
    check_pacing_forwarded(tool)
    check_prepare(tool)
    check_measure_pacing(tool, scenario, root)
    check_faults(tool)
    check_driver_verdict(tool, scenario)
    check_drive(tool, scenario)
    check_fault_core(root / "tests" / "retroarch_fault_core.c")
    check_removal(tool)
    check_host(tool_path, root)
    print("retroarch_check: ok")


if __name__ == "__main__":
    main(sys.argv[1])
