"""Show that the public-tree guard can fail, in throwaway repositories."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile


def main(guard):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
               GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid",
               GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid")

    def git(repo, *args):
        subprocess.run(["git", "-C", repo, *args], env=env, check=True,
                       capture_output=True)

    def check(repo, *args):
        return subprocess.run([guard, *args], cwd=repo, env=env,
                              capture_output=True).returncode

    def commit(repo, name, text):
        path = Path(repo, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        git(repo, "add", "-f", name)
        git(repo, "commit", "-qm", "c")

    with tempfile.TemporaryDirectory() as work:
        def new(name):
            repo = os.path.join(work, name)
            subprocess.run(["git", "init", "-q", repo], env=env, check=True)
            commit(repo, "README", "clean\n")
            assert check(repo, "--index") == 0
            assert check(repo, "--history", "HEAD") == 0
            return repo

        for reserved in (".planning", ".local", ".gsd"):
            repo = new(reserved[1:])
            commit(repo, reserved + "/x", "private\n")
            assert check(repo, "--index") == 1, reserved
            git(repo, "rm", "-q", reserved + "/x")
            git(repo, "commit", "-qm", "c")
            assert check(repo, "--index") == 0, reserved
            assert check(repo, "--history", "HEAD") == 1, reserved

        # Assembled so that this file does not trip the guard itself.
        for top in ("Users", "home"):
            repo = new(top)
            commit(repo, "notes", "see /" + top + "/someone/file\n")
            assert check(repo, "--index") == 1, top
            assert check(repo, "--history", "HEAD") == 1, top
            git(repo, "rm", "-q", "notes")
            git(repo, "commit", "-qm", "c")
            assert check(repo, "--index") == 0, top
            assert check(repo, "--history", "HEAD") == 1, top

        repo = new("message")
        git(repo, "commit", "-qm", "from /" + "home/someone", "--allow-empty")
        assert check(repo, "--history", "HEAD") == 1

        repo = new("runner")
        commit(repo, "notes", "cache in /" + "home/runner/work\n")
        assert check(repo, "--index") == 0
        assert check(repo, "--history", "HEAD") == 0

        repo = new("terms")
        Path(repo, ".local").mkdir()
        Path(repo, ".local", "private-terms").write_text("\nSecret Title\n")
        assert check(repo, "--index") == 0
        commit(repo, "notes", "played secret title today\n")
        assert check(repo, "--index") == 1
        assert check(repo, "--history", "HEAD") == 1

        source = new("full")
        commit(source, "second", "clean\n")
        shallow = os.path.join(work, "shallow")
        subprocess.run(["git", "clone", "-q", "--depth", "1",
                        Path(source).as_uri(), shallow], env=env, check=True)
        assert check(shallow, "--history", "HEAD") == 1


if __name__ == "__main__":
    main(os.path.abspath(sys.argv[1]))
