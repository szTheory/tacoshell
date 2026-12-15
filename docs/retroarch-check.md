# RetroArch fixture check

`tools/retroarch-check` runs the project-authored keypad fixture twice in a
pinned RetroArch and reports whether input, picture and restored save work.

```sh
tools/retroarch-check
```

A check ends with the line `outcome: NAME`, and the exit code matches it.
`--self-test` and `--measure-pacing`, described below, end differently.

## Requirements

- Docker able to run `linux/amd64` containers.
- Python 3.9 or newer on the host.
- Network access for the first image build. The image is about 1.6 GB. Later
  runs use the cached image, and the check itself runs with no network.

Nothing else is needed. All inputs are in the public source tree.

## What a pass means

On the authored fixture, in this host:

- a button press reached the core,
- the presented picture changed as expected, and
- a second RetroArch process restored the save and showed it.

A pass says nothing about the EKA2L1 core or about any game. No audio is
asserted. The check has been observed only on emulated amd64. No native x86_64
result and no CI result exists until the workflow in
`.github/workflows/retroarch-check.yml` has run.

## How it runs

The script builds the host image from a recipe it holds, passed to Docker on
standard input, so the build has no context. The container runs without
network, with a read-only root, no capabilities and a non-root user. It sees
only these paths from the checkout, all read-only: `CMakeLists.txt`,
`include/`, `src/`, `tests/fixtures/`, `tests/scenarios/`,
`tests/retroarch_fault_core.c`, `tools/retroarch-check` and
`tools/tacoshell-launch`. RetroArch gets new config, system and save
directories for every launch, in the container's temporary file system.

Inside the container the script builds the fixture core, then:

1. Run A captures a picture, presses the button once, captures again and quits.
2. Run B starts from new directories holding only the save from run A,
   captures a picture and quits.

The expected rows, colours and save bytes are in
`tests/scenarios/keypad-counter.json`.

## Pins

| Item | Pin |
| --- | --- |
| Base image | `ubuntu@sha256:a8417def3fc37c2d8cf513fe69ef871d415a45a27847779fae461c5047710edd` |
| Package snapshot | `snapshot.ubuntu.com`, `20261214T000000Z` |
| Package | `retroarch=1.22.2+dfsg-2ubuntu1` |
| Package SHA-256 | `c711566739179484e8b078c484fdc021d4ecbcd3fbe1bfd86637e13acfeadb4d` |
| `/usr/bin/retroarch` SHA-256 | `b74b401106ecac95029737f859ef784ad9ac8f5a57651c39ff9769e370312fe5` |
| `libretro.h` source | RetroArch commit `69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576` |
| `libretro.h` SHA-256 | `bd3398d29c3763d18617087020ff56b5450a48a63123403a4b674f8e79947acb` |
| Reported frontend version | `1.22.2` |

The script checks the package digest during the build and the binary digest
before each check.

The image is not bit-reproducible. The pins fix the base image, the package set
and the frontend package. A rebuild depends on `snapshot.ubuntu.com` keeping
the snapshot of that date.

## Outcomes

| Outcome | Exit | Meaning |
| --- | --- | --- |
| `pass` | 0 | Input, picture and restored save all matched |
| `harness-error` | 2 | The check could not give a verdict: Docker, build, driver or interrupt |
| `hang` | 10 | A step or the container overran its deadline |
| `crash` | 11 | RetroArch exited with a failure or before it was asked to, or left a process behind |
| `missing-save` | 12 | No usable save, or the restart did not restore it |
| `missing-input` | 13 | The save shows that the press never arrived |
| `blank-frame` | 14 | A captured picture was a single colour |
| `stale-frame` | 15 | The save advanced but the picture did not |
| `mismatch` | 16 | Any other difference from the expected picture or save |

A bad command line also exits 2, with a usage message and no outcome line.

Several of these can be true at once, so the first rule that applies wins:

1. `hang`, if any launch overran a deadline, even when its save and pictures
   are good.
2. `crash`.
3. `missing-save`, if run A left no usable save.
4. `blank-frame`.
5. `missing-input`.
6. `stale-frame`.
7. `mismatch`, for run A.
8. `missing-save`, if run B did not restore the save and show it.
9. `pass`.

## Fault modes and self-test

The check has to be able to fail. `--fault NAME` produces one failure for real
in the pinned RetroArch:

| Fault | How it is produced | Outcome |
| --- | --- | --- |
| `no-input` | The press is sent but the frontend has nothing that receives it | `missing-input` |
| `blank` | The test core submits an all-black picture | `blank-frame` |
| `stale` | The test core keeps submitting its first picture | `stale-frame` |
| `no-save` | The test core reports no save memory | `missing-save` |
| `drop-save` | Run B starts without the save from run A | `missing-save` |
| `hang` | The test core stops in its frame loop on the press | `hang` |
| `hang-close` | The test core never returns when the game is unloaded | `hang` |

The test core is `tests/retroarch_fault_core.c`, a wrapper around `src/retro.c`.
Only the check builds it. It is not part of the CMake build. The verdict rules
are not told which fault was requested.

```sh
tools/retroarch-check --self-test
```

The self-test runs nine cases, each in its own container: a pass with each
input mode and the seven faults. It prints
`self-test: CASE expected NAME got NAME` for each, then `self-test: ok`
(exit 0) or `self-test: failed` (exit 1). An interrupt stops the whole sequence
with exit 2. The case list sets the input mode, so `--input` has no effect
here.

The two hang cases pass only when the check inside the container notices the
hang. A container that overruns `--container-deadline` is reported as
`got host-deadline`, which fails the self-test.

## Input mode and pacing

The press is sent through the RetroArch network remote pad. `--input xdotool`
sends a real key press on the virtual X display instead, with the remote pad
disabled.

`--measure-pacing` times a launch of 60 frames and one of 660 frames and prints
the frame rate over the difference, with the frontend configured for the
chosen `--input`. It reports a number and asserts nothing about it. No button
is pressed. Audio goes to the null driver.

`--self-test`, `--measure-pacing` and `--fault` exclude each other.

## Deadlines

Every wait has a limit, in seconds, above 0 and at most 3600.

| Flag | Default | Limits |
| --- | --- | --- |
| `--ready-deadline` | 30 | Waiting for RetroArch to answer, after start and again before quit |
| `--capture-deadline` | 10 | Waiting for one screenshot |
| `--quit-deadline` | 10 | Waiting for exit after the quit command |
| `--container-deadline` | 120 | One whole container run, enforced from the host |

After the last capture RetroArch must answer once more before it is told to
quit. One that left on its own is `crash`, even with exit status 0.

A RetroArch that had to be signalled is reported as `hang`, also when it then
exits cleanly. When the container deadline passes, the script kills its own
container by name. The image build has a fixed limit of 20 minutes.

## Configuration choices

- `video_driver = "glcore"`: the `sdl2` driver crashed at start under
  emulation.
- Readiness uses the `VERSION` command: `GET_STATUS` crashed RetroArch when the
  core had no info file.
- `vrr_runloop_enable = "true"`: the null audio driver does not pace the loop,
  and this setting does.
- `video_gpu_screenshot = "true"`: the other screenshot path reads the core's
  memory, not the presented picture, so it would miss a stale display.
- Each launch opens a new control socket: a reused socket still holds replies
  from the earlier process.

## Measured host evidence

Recorded on 2026-12-14 on emulated amd64 under Docker on Apple Silicon.

| Item | Value |
| --- | --- |
| Frontend | RetroArch 1.22.2, reporting `Git b2ceb50` |
| Renderer | `[GLCore] Vendor: Mesa, Renderer: llvmpipe (LLVM 22.1.2, 256 bits).` |
| Pacing | 60.4 fps |
| Image tag | `tacoshell-retroarch-check:f446c14a995f` |
| RetroArch binary SHA-256 | `b74b401106ecac95029737f859ef784ad9ac8f5a57651c39ff9769e370312fe5` |
| Fixture core SHA-256 | `19a23dd53fd99ec3f5c1b93cc2d872ae350fe89d381a0cb58525272f6ec9914c` |

The image tag is derived from the build recipe. The fixture core digest is of
the core built inside that image; the check prints it on every run.

## Removing the image

This removes the images of this check and nothing else:

```sh
docker image ls --quiet tacoshell-retroarch-check | xargs docker image rm
```
