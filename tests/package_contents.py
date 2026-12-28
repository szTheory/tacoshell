"""Check the packaged file list against CMake's install directives.

The release workflow builds the package twice and compares the two archives.
That proves the build is deterministic, not that it is complete: v1.9.0 shipped
without bin/tacoshell-save because both builds omitted it and compared equal.

This check supplies the independent reference. CMakeLists.txt says what gets
installed; tools/package-contents.txt says what gets archived. They must name
the same files.
"""

import re
import sys
from pathlib import Path

DIRECTIVE = re.compile(
    r"install\(\s*(TARGETS|PROGRAMS|FILES)\s+([^()]*?)\)", re.DOTALL
)


def installed(cmake_text):
    """Every archive path CMakeLists.txt's install() directives produce."""
    paths = set()
    for kind, body in DIRECTIVE.findall(cmake_text):
        words = body.split()
        destination = None
        for index, word in enumerate(words):
            if word == "DESTINATION" and index + 1 < len(words):
                destination = words[index + 1]
                break
        if destination is None:
            raise SystemExit(f"install({kind} ...) has no DESTINATION")
        if kind == "TARGETS":
            # TARGETS <name> RUNTIME DESTINATION <dir>
            target = words[0]
            paths.add(f"{destination}/{target}")
            continue
        # PROGRAMS <path...> DESTINATION <dir>, FILES <path...> DESTINATION <dir>
        names = []
        for word in words:
            if word == "DESTINATION":
                break
            names.append(word)
        for name in names:
            paths.add(f"{destination}/{Path(name).name}")
    return paths


def declared(contents_text):
    """Every path tools/package-contents.txt requires."""
    paths = set()
    for line in contents_text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        paths.add(line)
    return paths


def main(argv):
    if len(argv) != 3:
        raise SystemExit(f"usage: {argv[0]} CMAKELISTS PACKAGE-CONTENTS")
    cmake = Path(argv[1]).read_text(encoding="utf-8")
    contents_path = Path(argv[2])
    contents = contents_path.read_text(encoding="utf-8")

    want = installed(cmake)
    got = declared(contents)

    problems = []
    for path in sorted(want - got):
        problems.append(f"CMake installs {path} but the package list omits it")
    for path in sorted(got - want):
        problems.append(f"the package list names {path} but CMake installs nothing there")
    if problems:
        for problem in problems:
            print(f"package-contents: {problem}", file=sys.stderr)
        return 1

    if not want:
        print("package-contents: no install() directives found", file=sys.stderr)
        return 1

    print(f"package-contents: {len(want)} files agree")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
