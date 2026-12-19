"""scripts/git-hooks: main only advances by reviewed merges (AGENTS.md "Branches and review").

Builds a throwaway repo with a bare remote in a temp dir, points core.hooksPath at this repo's
scripts/git-hooks, and checks what pre-commit and pre-push accept and refuse. The throwaway repo's own
scripts/gate.sh is a stub that exits with $FAKE_GATE_RC (127 when $NEED_NODE is set and node is not on PATH),
so the real gate never runs.

Run: python3 tests/hooks/test_git_hooks.py
"""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HOOKS = Path(__file__).resolve().parents[2] / "scripts" / "git-hooks"
ENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
       "GIT_COMMITTER_EMAIL": "t@t", "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}


class Repo:
    def __init__(self, root: Path):
        self.dir = root / "work"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(root / "origin.git")], check=True, env=ENV)
        subprocess.run(["git", "clone", "-q", str(root / "origin.git"), str(self.dir)], check=True, env=ENV,
                       capture_output=True)
        self.git("switch", "-q", "-c", "main")

    def run(self, *args: str, gate_rc: int = 0, env: dict | None = None) -> subprocess.CompletedProcess:
        return subprocess.run(args, cwd=self.dir, env={**ENV, "FAKE_GATE_RC": str(gate_rc), **(env or {})},
                              capture_output=True, text=True)

    def git(self, *args: str, **kw) -> str:
        p = self.run("git", *args, **kw)
        assert p.returncode == 0, f"git {' '.join(args)} failed: {p.stderr}"
        return p.stdout.strip()

    def write(self, rel: str, text: str) -> None:
        f = self.dir / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)
        f.chmod(0o755)

    def commit(self, rel: str, text: str, msg: str) -> str:
        self.write(rel, text)
        self.git("add", rel)
        self.git("commit", "-q", "-m", msg)
        return self.git("rev-parse", "HEAD")

    def branch(self, name: str, files: int = 1) -> str:
        """a branch off main with `files` code commits; returns its head"""
        self.git("switch", "-q", "-c", name, "main")
        for i in range(files):
            self.commit(f"src/{name}{i}.txt", f"{name} {i}\n", f"{name} change {i}")
        return self.git("rev-parse", "HEAD")

    def review(self, name: str, head: str | None, verdict: str = "approve", rel: str = "") -> str:
        rel = rel or f"meta/reviews/2026-12-19-{name}.md"
        head_line = f"Head: {head}\n" if head is not None else ""
        self.commit(rel, f"# Review: {name}\n{head_line}Verdict: {verdict}\n\n## Findings\n- none\n",
                    f"Review of {name}")
        return rel

    def merge(self, name: str, trailer: str | None) -> None:
        self.git("switch", "-q", "main")
        msg = ["-m", f"Merge {name}"] + (["-m", trailer] if trailer else [])
        self.git("merge", "-q", "--no-ff", name, *msg)

    def push(self, ref: str = "main", gate_rc: int = 0, env: dict | None = None) -> subprocess.CompletedProcess:
        return self.run("git", "push", "-q", "origin", ref, gate_rc=gate_rc, env=env)

    def reset_main(self) -> None:
        self.git("switch", "-q", "main")
        self.git("reset", "-q", "--hard", "origin/main")


def expect(p: subprocess.CompletedProcess, ok: bool, why: str, says: str = "") -> None:
    assert (p.returncode == 0) == ok, f"{why}: expected {'accept' if ok else 'refuse'}, got exit {p.returncode}: {p.stderr}"
    assert says in p.stderr, f"{why}: expected {says!r} in: {p.stderr}"


def refusals(r: Repo, tmp: Path) -> None:
    """the review-trailer rules that the first round of review found untested"""
    head = r.branch("evil")
    rel = r.review("evil", head)
    r.git("switch", "-q", "main")
    r.git("merge", "-q", "--no-ff", "--no-commit", "evil")
    r.write("evil.txt", "unreviewed\n")
    r.git("add", "evil.txt")
    r.git("commit", "-q", "-m", "Merge evil", "-m", f"Reviewed: {rel}")
    expect(r.push(), False, "content added inside the merge commit", "adds changes of its own")
    r.reset_main()

    head = r.branch("late")
    rel = r.review("late", head)
    r.commit("meta/reviews/2026-12-19-other.md", "Verdict: approve\n", "edit another review record")
    r.merge("late", f"Reviewed: {rel}")
    expect(r.push(), False, "another meta/reviews/ file changed after the review", "changed after its review")
    r.reset_main()

    head = r.branch("outside")
    rel = r.review("outside", head, rel="docs/review.md")
    r.merge("outside", f"Reviewed: {rel}")
    expect(r.push(), False, "trailer outside meta/reviews/", "is not a meta/reviews/*.md path")
    r.reset_main()

    r.branch("nohead")
    rel = r.review("nohead", None)
    r.merge("nohead", f"Reviewed: {rel}")
    expect(r.push(), False, "review without Head:", "no valid 'Head: <sha>'")
    r.reset_main()

    r.branch("badhead")
    rel = r.review("badhead", "0123456789abcdef0123456789abcdef01234567")
    r.merge("badhead", f"Reviewed: {rel}")
    expect(r.push(), False, "Head: not a commit", "no valid 'Head: <sha>'")
    r.reset_main()

    other = r.branch("elsewhere")
    r.branch("wronghead")
    rel = r.review("wronghead", other)
    r.merge("wronghead", f"Reviewed: {rel}")
    expect(r.push(), False, "reviewed head not on the merged branch", "is not on the merged branch")
    r.reset_main()

    good = r.branch("good")
    good_rel = r.review("good", good)
    r.branch("bad")
    r.merge("bad", None)
    r.merge("good", f"Reviewed: {good_rel}")
    expect(r.push(), False, "two merges in one push, the older unreviewed (the newer good one must not mask it)",
           "no 'Reviewed:")
    r.reset_main()

    r.branch("oct1")
    r.branch("oct2")
    r.git("switch", "-q", "main")
    r.git("merge", "-q", "--no-ff", "oct1", "oct2", "-m", "Merge oct1 and oct2", "-m", f"Reviewed: {good_rel}")
    expect(r.push(), False, "an octopus merge", "more than two parents")
    r.reset_main()

    for name, text in (("c1", "one\n"), ("c2", "two\n")):   # both reviewed, both change the same line
        r.git("switch", "-q", "-c", name, "main")
        head = r.commit("src/conflict.txt", text, f"{name} change")
        rel = r.review(name, head)
    r.merge("c1", "Reviewed: meta/reviews/2026-12-19-c1.md")
    assert r.run("git", "merge", "-q", "--no-ff", "c2").returncode != 0, "c2 should conflict with c1"
    r.write("src/conflict.txt", "one and two\n")
    r.git("add", "src/conflict.txt")
    r.git("commit", "-q", "-m", "Merge c2", "-m", f"Reviewed: {rel}")
    expect(r.push(), False, "conflicts resolved in the merge commit", "its parents conflict")
    r.reset_main()

    r.merge("good", f"Reviewed: \"{good_rel}\"")   # a quoted value must give a message, not a silent exit
    expect(r.push(), False, "quoted trailer value", "is not a meta/reviews/*.md path")
    r.reset_main()

    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(tmp / "empty.git")], check=True, env=ENV)
    r.git("remote", "add", "empty", str(tmp / "empty.git"))
    expect(r.run("git", "push", "-q", "empty", "main"), False, "first push of main to an empty remote", "is not a merge")


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        r = Repo(Path(tmp))
        # history from before the hooks: direct commits on main, pushed without hooks
        r.commit("scripts/gate.sh", '#!/usr/bin/env bash\necho stub gate\n'
                 '[[ -n "${NEED_NODE:-}" ]] && ! command -v node >/dev/null && { echo "node: command not found"; exit 127; }\n'
                 'exit "${FAKE_GATE_RC:-0}"\n', "stub gate")
        r.commit("README", "old direct commit\n", "direct commit")
        r.git("push", "-q", "-u", "origin", "main")
        r.git("config", "core.hooksPath", str(HOOKS))

        r.write("x.txt", "x\n")
        r.git("add", "x.txt")
        expect(r.run("git", "commit", "-q", "-m", "direct"), False, "direct commit on main", "no direct commits on main")
        r.git("reset", "-q", "--hard")   # also drops the staged new file

        expect(r.push("main"), True, "nothing new on main (old direct commits are not re-checked)")

        head = r.branch("feat")
        expect(r.push("feat", gate_rc=1), True, "a branch push runs no gate and no review check")

        r.merge("feat", None)
        expect(r.push(), False, "merge without trailer", "no 'Reviewed:")
        r.reset_main()

        r.merge("feat", "Reviewed: meta/reviews/2026-12-19-feat.md")
        expect(r.push(), False, "trailer to a missing review file", "is not in the merged tree")
        r.reset_main()

        r.git("switch", "-q", "feat")
        rel = r.review("feat", head, verdict="changes needed")
        r.merge("feat", f"Reviewed: {rel}")
        expect(r.push(), False, "review not approving", "not 'approve'")
        r.reset_main()

        r.git("switch", "-q", "feat")
        rel = r.review("feat", head)
        r.commit("src/late.txt", "after the review\n", "change after the review")
        r.merge("feat", f"Reviewed: {rel}")
        expect(r.push(), False, "code changed after the review", "changed after its review")
        r.reset_main()

        head2 = r.branch("feat2", files=2)
        rel = r.review("feat2", head2)
        r.git("switch", "-q", "main")
        r.git("commit", "-q", "--no-verify", "--allow-empty", "-m", "sneaky direct commit")
        r.merge("feat2", f"Reviewed: {rel}")
        expect(r.push(), False, "a direct commit on main's first-parent chain", "is not a merge")
        r.reset_main()

        r.merge("feat2", f"Reviewed: {rel}")
        expect(r.push(gate_rc=1), False, "gate fails", "scripts/gate.sh failed")
        r.write("dirty.txt", "x\n")
        expect(r.push(), False, "dirty tree", "the tree is not clean")
        (r.dir / "dirty.txt").unlink()
        r.git("switch", "-q", "feat2")
        expect(r.push("main"), False, "HEAD is not the pushed commit", "check out the commit being pushed")
        r.git("switch", "-q", "main")
        # node off PATH (as in a non-interactive shell with mise): refused, or found in mise's shims
        bare = os.pathsep.join(dict.fromkeys([os.path.dirname(shutil.which("git")), "/usr/bin", "/bin"]))
        home = Path(tmp) / "home"
        no_node = {"PATH": bare, "HOME": str(home), "NEED_NODE": "1"}
        if not shutil.which("node", path=bare):
            expect(r.push(env=no_node), False, "node not on PATH, no mise shims", "node not found")
        shim = home / ".local/share/mise/shims/node"
        shim.parent.mkdir(parents=True)
        shim.write_text("#!/bin/sh\n")
        shim.chmod(0o755)
        p = r.push(env=no_node)
        expect(p, True, "reviewed merge, gate passes (node from mise's shims)")
        assert r.git("rev-parse", "origin/main") == r.git("rev-parse", "main"), "main not pushed"

        r.git("push", "-q", "origin", "--delete", "feat")
        expect(r.run("git", "push", "-q", "origin", "--delete", "main"), False, "delete main", "refusing to delete main")
        refusals(r, Path(tmp))
    print("ok: test_git_hooks (pre-commit and pre-push accept/refuse cases)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
