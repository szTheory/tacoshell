# Maintainer workflow

## Planning and public Git

The source repo ignores `.planning/`, `.local/` and `.gsd/`. Keep planning in a
separate checkout at `.planning/`. Project maintainers obtain its private
repository URL privately and can clone it into that directory in a fresh source
checkout. OpenGSD can read and write there with `commit_docs: false`. Save it
independently at useful checkpoints. Its save helper commits and pushes to the
private remote, refusing binary files, and the public `post-commit` hook runs it.
Run it yourself after work that changes only planning. Keep credentials, ROMs,
firmware, logs, inventory and machine-specific records in `.local/` or outside
both histories.

Install the public Git guards with `git config --local core.hooksPath .githooks`
from the source checkout. The commit guard checks the index. The push guard
checks the complete history of outgoing refs. The GitHub job checks history
without cloning the planning repo. These checks cover reserved paths including
a forced planning gitlink. Review content and staged diffs for sensitive data
in other locations, and keep local inputs out of release staging. List words
that must never be published, one per line, in `.local/private-terms`; the local
guards refuse them in file contents and history. CI can detect
a leak after a push, so run the local guards before sending refs. Avoid sweeping
ignored directories with `git clean -xdf`.

Full development and release checks should run from a public-only checkout
with synthetic or rights-cleared inputs. An owner-local gameplay run is a
separate manual check and can yield a minimized public regression without
publishing the original content or log.

## CI and releases

Pull requests are gated on Linux only, by the `ci` job in
`.github/workflows/ci.yml`. It fails unless every job it needs succeeded, so a
new pull-request job must be added to its `needs`. A Linux pass says nothing
about macOS. Pull requests also run the release package build, so a change that
breaks `tools/package-linux` fails before any tag exists.

`.github/workflows/platforms.yml` builds and tests on macOS weekly when `main`
has changed, and on demand. There is no Windows target.

`.github/workflows/release.yml` publishes a milestone's release. It runs on a
`v*` tag push or by hand, requires the tag to equal `v$(cat VERSION)`, calls
both `ci.yml` and `platforms.yml` with `uses:`, granting `actions: read` to the
latter, and its publishing job lists both calls in `needs`, so nothing is
published after a failed check. The package is built twice and must compare
byte-identical, and `tests/package_contents.py` checks the archive's file list
against CMake's `install()` directives. The release is created as a draft for a
maintainer to publish.
