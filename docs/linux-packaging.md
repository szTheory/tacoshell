# Reproduce the Linux diagnostic archive

Use Git, curl and Docker with Linux amd64 execution enabled. Work from a
clean, full checkout at the source revision in the candidate's provenance.
Run this from the checkout root:

```sh
tools/package-linux /path/to/output
```

The script exports the committed source and fetches the CMake wheel pinned
by URL and SHA-256 in the script. Docker runs the digest-pinned Ubuntu build
image with networking disabled while CMake configures, builds, tests and
installs the tools. The image pins GCC, glibc, Python, make, tar and gzip.
The build needs no additional project dependencies. The commands emit the
source revision, pins and tool versions to stderr.

To reproduce the candidate, run the command from two clean checkouts at the
same revision into separate output directories. Each invocation uses a new
container and fresh build directories. Compare SHA-256 and then compare bytes:

```sh
sha256sum first/tacoshell-diagnostic-linux-x86_64.tar.gz \
          second/tacoshell-diagnostic-linux-x86_64.tar.gz
cmp first/tacoshell-diagnostic-linux-x86_64.tar.gz \
    second/tacoshell-diagnostic-linux-x86_64.tar.gz
```

On macOS, use `shasum -a 256` in place of `sha256sum`.

The archive contains `bin/tacoshell-diagnostic`, `bin/tacoshell-launch`,
`bin/tacoshell-save` and `share/doc/tacoshell/LICENSE`. The list lives in
`tools/package-contents.txt`; `tests/package_contents.py` checks it against
CMake's `install()` directives, so a missing entry fails the build rather than
shipping an incomplete archive.
Extract with `tar -xzf tacoshell-diagnostic-linux-x86_64.tar.gz`. Use a Linux
x86_64 host with compatible glibc and Python 3.9 or newer. See the
[project README](../README.md) for both command lines and their inputs.
