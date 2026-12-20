# Changelog

All notable changes to TacoShell. Versions follow the milestone series: the release
tag `vX.Y.Z` matches milestone `vX.Y`, so the public version and the planning record
never diverge.

## v1.9.0 — 2026-12-20

Tony Hawk's Pro Skater on the qualified route.

- Characterized Tony Hawk's Pro Skater v2.8 on a true stock EKA2L1 runtime and
  recorded the classified result before any wrapper change. The first gate result was
  an install failure caused by a card layout the runtime rejects (two app folders where
  it requires one); a deterministic, digest-pinned card preparation corrects it, and
  the formal gate then reaches the title's Start Game menu.
- Added a second, self-rooted TacoShell route for THPS with its own profile, snapshot
  store, lock and log, and save safety equivalent to the first qualified title: pre/post snapshots, a
  never-pruned baseline, digest-verified restore that refuses while the game runs, and
  a first-run bootstrap that does not weaken the refusal.
- Proved the the first qualified title route stays byte-identical while THPS runs alongside it.
- Verified one owner session on Steam Deck: launch from ES-DE Ports, steering, the
  B/5 action, audible sound effects, save/load across a fresh process, and a clean
  View + Menu return with no quit crash.

### Release contents

This release carries the project source, the diagnostic CLI, the launcher and the save
tool. It does **not** carry emulator cores, frontends, firmware, game media, saves or
owner evidence; those are user-supplied or private, per `AGENTS.md` and `README.md`.

### Known limits

- A 60-vs-30 fps measurement is deferred: the pinned core exposes no guest run timer.
- Audio is audible but quiet on the Deck; the next lever is the game's own volume
  options, not normalization.
- The THPS route itself is a private recipe: it depends on a user-supplied runtime and
  locally authorized media, and is not part of this repository.

## v0.1.0 — initial

Firmware-free diagnostic session, launch and recovery, reproducible Linux packaging,
and the qualified the first qualified title route. No public release was cut.
