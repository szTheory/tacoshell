# TacoShell

An emulator project for games built for the original Nokia N-Gage hardware
family. The first proposed slice targets one Symbian Series 60 1st Edition
device profile. Planned host work includes a native session interface, a
Steam Deck launch route and a separate libretro fit check.

## Firmware-free diagnostic

Build and test with CMake, a C11 compiler and Python 3 on Linux or macOS.

```sh
cmake -S . -B build
cmake --build build
ctest --test-dir build --output-on-failure
build/tacoshell-diagnostic tacoshell-fixture keypad-counter build/fixture.save press
build/tacoshell-diagnostic tacoshell-fixture keypad-counter build/fixture.save observe
```

The authored fixture changes the marker in a 176 × 208 frame and emits a
short PCM cue on a keypad press. Its diagnostic reports those signals as
text. Run one writer per save path. An atomic replace keeps the prior save
readable if a write fails before commit. The fixture exercises TacoShell's
host boundary using project-authored inputs. Real Symbian execution and
commercial game compatibility require a qualified device runtime.

Build the separate fixture core by setting `TACOSHELL_LIBRETRO_INCLUDE` to
a directory containing the frontend's `libretro.h`. For example, the header
from [RetroArch 1.22.2](https://github.com/libretro/RetroArch/blob/69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576/libretro-common/include/libretro.h)
provides the interface. Load `tests/fixtures/keypad-counter.taco` with
the resulting `tacoshell_libretro` core. The frontend persists fixture
progress using libretro save RAM.

## RetroArch fixture check

With Docker and Python 3, check the fixture's input, picture and restored save
in a pinned RetroArch.

```sh
tools/retroarch-check
```

See [the fixture check](docs/retroarch-check.md) for what a pass proves, the
outcomes and the pins.

## Linux mounted launcher

The installed `tacoshell-launch` requires Python 3.9 or newer. It implements
the RH-29 mounted command for a user-supplied EKA2L1 executable and locally
authorized media. Provide both SHA-256 digests, the exact app name, and an
empty writable TacoShell profile. For the first launch use an initialized
EKA2L1 seed profile, arranged as `data/EKA2L1`, `config` and `state`
where applicable.

```sh
out/bin/tacoshell-launch \
  --runtime "/path/to/EKA2L1.AppImage" --runtime-sha256 "$RUNTIME_SHA256" \
  --device RH-29 --media "/path/to/game.zip" --media-sha256 "$MEDIA_SHA256" \
  --app "App name" --profile "/path/to/tacoshell-profile" \
  --seed-profile "/path/to/seed"
```

The launcher passes arguments directly and gives the child an isolated
working copy of the mounted media and profile. A clean child exit advances
the committed profile. A failed or interrupted attempt leaves the previous
commit available. This is host-process recovery with a trusted runtime.
The automated checks use an authored stand-in. Actual EKA2L1 game launch,
guest save behavior and Steam Deck compatibility still require qualification.

## License

TacoShell's own code and documentation are licensed under the
[Apache License 2.0](LICENSE). Emulator cores, frontends and other third-party
components are not part of this repository and keep their own licenses.
