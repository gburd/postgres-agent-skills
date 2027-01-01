#!/usr/bin/env python3
"""Self-check for .githooks/pre-push, in a throwaway repository with a made-up token.

Every kind of push goes through when its new commits are clean and is blocked when one of them
adds the token.  The remote holds an old finding, which must not stop a later push.  Needs
gitleaks in PATH.  The same file is in ddx/site and ddx/skills.
"""

import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
# Split, so that a scan of this file finds nothing.
TOKEN = "ghp_" + "Zx9Qw3Er7Ty1Ui5Op2" + "As8Df4Gh6Jk0LzXcVb"
TOOLS = ["bash", "env", "git", "sed", "awk", "cat", "dirname"]


def script(path, text):
    path.parent.mkdir(exist_ok=True)
    path.write_text("#!/usr/bin/env bash\n" + text)
    path.chmod(0o755)


class Lab:
    """A checkout with the hooks installed, and its bare remote."""

    def __init__(self, d):
        self.d, self.work, self.bare, self.n = d, d / "work", d / "origin.git", 0
        # A log format of the user's own, with which gitleaks counts no commits.
        (d / "gitconfig").write_text('[format]\n\tpretty = "%h %s"\n')
        self.env = {**os.environ, "HOME": str(d), "GIT_CONFIG_NOSYSTEM": "1",
                    "GIT_CONFIG_GLOBAL": str(d / "gitconfig"),
                    "GIT_AUTHOR_NAME": "Jane Doe", "GIT_AUTHOR_EMAIL": "jane.doe@example.com",
                    "GIT_COMMITTER_NAME": "Jane Doe",
                    "GIT_COMMITTER_EMAIL": "jane.doe@example.com"}
        for tool in TOOLS:
            (d / "bin").mkdir(exist_ok=True)
            (d / "bin" / tool).symlink_to(shutil.which(tool))
        self.git("init", "-q", "--bare", "-b", "main", str(self.bare), cwd=d)
        self.git("init", "-q", "-b", "main", str(self.work), cwd=d)
        for name in (".githooks/pre-push", ".gitleaks.toml", "tools/install-hooks.sh"):
            (self.work / name).parent.mkdir(exist_ok=True)
            shutil.copy(ROOT / name, self.work / name)
        (self.work / "two").write_text("a line\nb line\n")
        self.git("add", ".")
        self.commit(TOKEN)
        self.git("remote", "add", "origin", str(self.bare))
        self.git("push", "-q", "origin", "main")
        subprocess.run(["tools/install-hooks.sh"], cwd=self.work, env=self.env, check=True,
                       capture_output=True)

    def git(self, *args, cwd=None):
        return subprocess.run(["git", *args], cwd=cwd or self.work, env=self.env, check=True,
                              capture_output=True, text=True).stdout.strip()

    def save(self, name, text):
        """Commit one file with this text."""
        (self.work / name).parent.mkdir(exist_ok=True)
        (self.work / name).write_text(f"{text}\n")
        self.git("add", name)
        self.git("commit", "-q", "-m", f"c{self.n}")

    def commit(self, text):
        self.n += 1
        self.save(f"f{self.n}", text)

    def cut(self):
        """Commit the removal of one line from a file that stays."""
        self.save("two", "a line")

    def push(self, name, ok, *args, says="", moves=None, config=(), **env):
        """Push, and compare the exit code, the output and the remote's refs with what is due."""
        before = self.git("for-each-ref", cwd=self.bare)
        r = subprocess.run(["git", *config, "push", *args], cwd=self.work, env={**self.env, **env},
                           capture_output=True, text=True)
        out = r.stdout + r.stderr
        moved = self.git("for-each-ref", cwd=self.bare) != before
        due = (ok, ok if moves is None else moves)
        assert (r.returncode == 0, moved) == due, f"{name}: rc {r.returncode}\n{out}"
        assert says in out, f"{name}: no {says!r} in\n{out}"
        assert TOKEN not in out, f"{name}: the output shows the token"
        print("ok", name)

    def start(self, branch):
        self.git("checkout", "-q", "-B", branch, "origin/main")


def kinds(lab, text, ok):
    """One push of each kind, whose new commits hold `text`."""
    word = "clean" if ok else "token"
    one = "gitleaks scanned 1" if ok else "suspected secret"
    b = f"{word}-new"
    lab.start(b)
    lab.commit(text)
    lab.push(f"{word}: new branch", ok, "origin", b, says=one)
    lab.push(f"{word}: tag", ok, "origin", f"{b}:refs/tags/{word}", says="" if ok else one)
    lab.git("push", "-q", "--no-verify", "origin", f"origin/main:refs/heads/{word}-ff")
    lab.start(f"{word}-ff")
    lab.commit(text)
    lab.commit("a line")
    lab.push(f"{word}: fast-forward", ok, "origin", f"{word}-ff",
             says="gitleaks scanned 2" if ok else one)
    lab.git("push", "-q", "--no-verify", "origin", f"clean-base:refs/heads/{word}-lease")
    lab.start(f"{word}-lease")
    lab.commit(text)
    lab.push(f"{word}: leased force-push", ok, "--force-with-lease", "origin", f"{word}-lease",
             says=one)
    lab.start(f"{word}-a")
    lab.commit("a line")
    lab.start(f"{word}-b")
    lab.commit(text)
    lab.push(f"{word}: several refs", ok, "--atomic", "origin", f"{word}-a", f"{word}-b",
             says="gitleaks scanned 2" if ok else one)
    lab.start(f"{word}-url")
    lab.commit(text)
    lab.push(f"{word}: bare address", ok, f"file://{lab.bare}", f"{word}-url", says=one)
    lab.start(f"{word}-merge")
    lab.commit("a line")
    lab.git("merge", "-q", "--no-ff", "--no-commit", "clean-base")
    lab.commit(text)
    lab.push(f"{word}: only in a merge commit", ok, "origin", f"{word}-merge",
             says="gitleaks scanned 2" if ok else one)


def main():
    assert shutil.which("gitleaks"), "gitleaks is not in PATH"
    with tempfile.TemporaryDirectory() as d:
        lab = Lab(pathlib.Path(d))
        lab.start("clean-base")
        lab.commit("a line")
        lab.push("clean: first branch", True, "origin", "clean-base")
        kinds(lab, "a line", True)
        kinds(lab, TOKEN, False)
        # A gitleaks that says how much it scanned, and always exits 0.
        script(lab.d / "zero" / "gitleaks",
               'echo "INF $N commits scanned. INF scanned ~$BYTES bytes" >&2\n')
        short = {"PATH": f"{d}/zero:{os.environ['PATH']}", "BYTES": "0"}

        lab.push("nothing to push", True, "origin", "clean-new", moves=False)
        lab.push("deleted branch", True, "origin", "--delete", "clean-new")
        lab.start("removals")
        lab.cut()
        lab.push("commit that only removes lines", True, "origin", "removals", says="1 change text")
        lab.start("hidden")
        lab.save(".gitattributes", "*.dat -diff")
        lab.save("a.dat", TOKEN)
        lab.push("token in a file without a diff", False, "origin", "hidden",
                 says="suspected secret")
        lab.git("config", "diff.conv.textconv", "true")
        lab.start("conv")
        lab.save(".gitattributes", "*.conv diff=conv")
        lab.save("a.conv", TOKEN)
        lab.push("token in a file with a converter", False, "origin", "conv",
                 says="suspected secret")
        lab.start("image")
        lab.save("image", "a\0b")
        lab.push("clean binary file", True, "origin", "image",
                 says="1 change text, gitleaks scanned 1")
        lab.start("binary")
        lab.save("bin", "a\0" + TOKEN)
        lab.push("token in a binary file", False, "origin", "binary", says="suspected secret")
        # No path is left out of the scan, nor are sops' own lines in a file.
        for path in ("secrets/secrets.yaml", "secrets/.sops.yaml", ".sops.yaml"):
            lab.start("plain")
            lab.save(path, f"sops:\n    token: {TOKEN}")
            lab.push(f"token in {path}", False, "origin", "plain", says="suspected secret")
        # The configuration leaves this path out, but not the name that the file gets later.
        lab.start("moved")
        conf = (ROOT / ".gitleaks.toml").read_text()
        lab.save(".gitleaks.toml",
                 conf.replace("[allowlist]\n", "[allowlist]\npaths = ['''excluded''']\n"))
        lab.save("excluded", TOKEN)
        lab.push("token in an excluded file", True, "origin", "moved:refs/heads/excluded",
                 says="gitleaks scanned 2")
        lab.git("mv", "excluded", "plain")
        lab.git("commit", "-q", "-m", "moved")
        lab.push("token in a renamed file", False, "origin", "moved", says="suspected secret")

        own = ("-c", "format.pretty=%h %s", "-c", "color.ui=always", "-c", "log.showRoot=false",
               "-c", "log.date=relative")
        lab.start("settings")
        lab.commit("a line")
        lab.push("log settings of the command", True, "origin", "settings",
                 says="gitleaks scanned 1", config=own)
        lab.git("checkout", "-q", "--orphan", "root")
        lab.commit(TOKEN)
        lab.push("token in a first commit", False, "origin", "root", says="suspected secret",
                 config=own)

        lab.start("new")
        lab.commit("a line")
        lab.start("old")
        lab.commit(TOKEN)
        lab.git("replace", "old", "new")
        lab.push("token in a replaced commit", False, "origin", "old", says="suspected secret")
        lab.git("replace", "-d", "old")

        for b in ("m1", "m2", "m3"):
            lab.start(b)
            lab.commit("a line")
        lab.git("merge", "-q", "-m", "three", "m1", "m2")
        lab.push("merge of three", False, "origin", "m3", says="three or more")

        lab.start("words")
        lab.commit(TOKEN)
        lab.git("commit", "-q", "--amend", "-m", "two words")
        lab.push("source name with a space", False, "origin", "HEAD^{/two words}:refs/heads/s",
                 says="suspected secret")

        lab.start("message")
        lab.git("commit", "-q", "--allow-empty", "-m", f"see {TOKEN}")
        lab.push("token in a commit message", False, "origin", "message", says="message")
        lab.git("tag", "-a", "-m", f"see {TOKEN}", "bad-tag", "origin/main")
        lab.push("token in a tag message", False, "origin", "bad-tag", says="message")
        lab.git("tag", "-a", "-m", "a line", "good-tag", "origin/main")
        lab.push("no message scanned", False, "origin", "good-tag",
                 says="read no commit or tag message", N="0", **short)
        lab.push("tag on a published commit", True, "origin", "good-tag")

        # Both hooks refuse a plain value in secrets/*.yaml, also one in which gitleaks finds
        # nothing.  The test in ddx/infra, which has such files, covers the forms of a line.
        enc = "ENC[AES256_GCM,data:bWFkZSB1cA==,iv:bWFkZQ==,tag:dXA=,type:str]"
        for name, value, ok in (("encrypted", enc, True), ("plain", "correct horse", False)):
            lab.start(name)
            lab.save("secrets/a.yaml", f"key-a: {enc}\nkey-b: {value}")
            lab.push(f"{name} value in a secrets file", ok, "origin", name,
                     says="" if ok else "line 2, key key-b")
            r = subprocess.run([ROOT / ".githooks/pre-commit"], cwd=lab.work, env=lab.env,
                               capture_output=True, text=True)
            assert (r.returncode == 0) == ok, f"pre-commit, {name}: rc {r.returncode}\n{r.stderr}"
            assert ok or "line 2, key key-b" in r.stderr, r.stderr
            assert "horse" not in r.stderr, "pre-commit shows the value"
            print("ok pre-commit:", name)

        # Without gitleaks: no new commit needs none, a new commit is refused.
        bare = {"PATH": f"{d}/bin"}
        lab.push("no gitleaks, nothing new", True, "origin", "removals:refs/tags/t1", **bare)
        lab.git("tag", "-a", "-m", "a line", "t2", "origin/main")
        lab.push("no gitleaks, tag on a published commit", True, "origin", "t2", **bare)
        lab.start("none")
        lab.commit("a line")
        lab.push("no gitleaks", False, "origin", "none", says="ask the maintainer", **bare)

        # origin's tracking refs say nothing about another repository, which lacks the old finding.
        lab.git("init", "-q", "--bare", f"{d}/other.git")
        lab.push("another push address", False, "origin", "none", says="suspected secret",
                 config=("-c", f"remote.origin.pushurl={d}/other.git"))
        script(lab.d / "nosed" / "sed", "")
        lab.push("address that can't be read", False, "origin", "none",
                 says="cannot read the address", PATH=f"{d}/nosed:{os.environ['PATH']}",
                 config=("-c", f"remote.origin.pushurl={d}/other.git"))

        # A gitleaks that scans too little and exits 0.
        short["BYTES"] = "9"
        lab.push("0 commits scanned", False, "origin", "none", says="gitleaks scanned 0 commits",
                 N="0", **short)
        lab.start("few")
        lab.cut()
        lab.commit("a line")
        lab.push("one commit too few", False, "origin", "few",
                 says="gitleaks scanned 1 commits, but 2", N="1", **short)
        lab.push("one commit too many", False, "origin", "few",
                 says="gitleaks scanned 3 commits, but 2", N="3", **short)

        # The machine's own hook runs too, gets the remote's name, and can refuse.
        script(lab.d / "hooks" / "pre-push", 'refs=$(cat); echo "machine $1 $refs" >&2\n'
               '[ ! -e .git/hooks/pre-push ] || .git/hooks/pre-push "$@" <<<"$refs"\n'
               'exit "$RC"\n')
        with open(lab.d / "gitconfig", "a", encoding="utf-8") as f:
            f.write(f"[core]\n\thooksPath = {lab.d}/hooks\n")
        url = f"file://{lab.bare}"
        lab.push("machine's hook refuses", False, "origin", "none", RC="1")
        lab.push("machine's hook passes", True, url, "none",
                 says="machine origin refs/heads/none", RC="0")
        lab.push("machine's hook without gitleaks in PATH", True, "origin", "none:refs/heads/n2",
                 says="machine origin", RC="0", **bare)
        lab.push("machine's hook gets every ref", True, "origin", "none:refs/heads/n4",
                 "clean-new:refs/heads/n5", says="refs/heads/n5 0000", RC="0")

        # It may call this file again, through a link in .git/hooks; that must end.
        (lab.work / ".git/hooks").mkdir(exist_ok=True)
        (lab.work / ".git/hooks/pre-push").symlink_to("../../.githooks/pre-push")
        lab.push("machine's hook calls back", True, "origin", "none:refs/heads/n3", RC="0")
    print("PASS")


if __name__ == "__main__":
    sys.exit(main())
