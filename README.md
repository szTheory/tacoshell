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

## Save snapshots

`tools/tacoshell-save` keeps verified copies of a guest profile's saves. It
needs Python 3.9 or newer and no other packages. A snapshot holds guest C:
(`system/eka2l1/drives/c`), `system/eka2l1/devices.yml` and `cwd/config.yml`.

```sh
tool=tools/tacoshell-save
save="system/eka2l1/drives/c/System/Apps/<app>"
$tool check    --profile P --store S --require "$save"
$tool snapshot --profile P --store S --lock L --require "$save" --kind pre
$tool list     --store S
$tool verify   --store S [NAME]
$tool restore  --profile P --store S --lock L --require "$save" NAME
$tool prune    --store S --lock L
```

`--kind` is `pre`, `post` or `drift` (with `--tag` and 12 hex digits, for a
changed frontend build). The first `pre` or `drift` snapshot of a store is its
`baseline`. A `drift` snapshot is written once per tag, and `pre` after that.
`check` and `snapshot` refuse a profile in which a content item or `--require`
path is missing, empty or a link. The exception is `--kind post`, the copy
after play: it copies whatever is there, so that a lost save or an emptied
configuration is recorded, and prints a `warning:` line if the next check would
refuse the profile. It still refuses links. `snapshot`, `restore` and `prune` take the lock file
`L`, so they refuse to run while the game holds it (`--lock-fd` lends them a
lock the caller already holds).

### Deleting the last save

A player can delete the last save from the game's own menu, and the game must
still start afterwards. Pass `--clean-exit` with `--kind post` when the game
ended normally. If a `--require` directory then holds no files and the rest of
the profile is complete, an empty `S/NAME.emptied` file records it. `check` and
`snapshot` accept the missing or empty directory only while the newest snapshot
in `S` has that record, verifies and matches the profile's content exactly. The
record carries over later sessions that leave the directory empty. Once saves
exist again the normal rule applies. Everything else is refused as before: a
directory emptied before launch, by a session that did not end normally or
whose after-play copy failed, a changed or lost profile, and `check` without
`--store`. The copy made before the deletion is marked kept by the
[shrunk-save rule](#shrunk-save-warning).

### Restore

`restore` verifies the named snapshot, saves the current state as a
`pre-restore` snapshot, then replaces all three content items. Files the
snapshot does not hold are removed. It works when the profile is damaged or
missing. If it is interrupted during the replacement, the profile is left with
something missing, so the launch check refuses it. Run `restore` again; the
earlier state is in the first `pre-restore` snapshot. Copies named
`*.restore-old-*` beside the content items can also remain.

A snapshot does not hold the device ROM or the Z: drive
(`system/eka2l1/roms`, `system/eka2l1/drives/z`), nor any other drive than C:.
Restoring into a lost profile therefore does not give a bootable one. Put those
back from your own firmware setup before playing.

### Format and recovery by hand

Each snapshot is a folder `S/<UTC time>-<kind>/` with `files/`, the copied
tree, and `SHA256SUMS`. To check one without the tool:

```sh
cd S/NAME/files && sha256sum -c ../SHA256SUMS
```

To recover by hand, quit the game, move the current content items aside and
copy the contents of `files/` into the profile. The digests detect
corruption. They do not detect deliberate tampering, because whoever can change
a file can change the list too. `sha256sum -c` does not report added files;
`verify` does.

A file manager can add its own files, such as `.directory` or `.DS_Store`, to a
folder you browse. `verify` then fails and `restore` refuses the snapshot.
Delete the added file and run `verify` again.

### What is kept

`prune` removes old snapshots. It keeps:

- every `baseline` and `drift` snapshot, and every snapshot marked kept;
- of the `pre` and `post` snapshots, the newest 10, the newest from each of the
  last 7 local days played, and the newest of each of the 10 most recent
  distinct states (at most 27, not counting kept ones);
- the newest 10 `pre-restore` snapshots.

A successful `restore` applies the `pre-restore` limit too. A failed restore
removes nothing, so each failed attempt can leave one extra until the next
successful restore or `prune`. The last copy of a state is removed only after
10 newer distinct states survive among `pre` and `post`, or, for a
`pre-restore` snapshot, after 10 newer `pre-restore` snapshots. Folders that do
not verify are never removed and count toward no limit.

### Shrunk-save warning

Each new snapshot compares every file under the `--require` paths with the
newest earlier snapshot that verifies. If a file is smaller or gone, the new
snapshot is still written, a `warning:` line naming the earlier snapshot goes
to stderr (or the caller's log), and that snapshot is marked by an empty
`S/NAME.keep` file. `prune` and `restore` keep it until you delete that file by
hand. There is no popup, the launch is not blocked and nothing is restored.

A game can shrink a save legitimately, as can restoring an older state, so the
warning can be a false alarm. Corruption that keeps or grows the file size is
not detected.

## License

TacoShell's own code and documentation are licensed under the
[Apache License 2.0](LICENSE). Emulator cores, frontends and other third-party
components are not part of this repository and keep their own licenses.
