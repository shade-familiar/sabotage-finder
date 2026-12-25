#!/usr/bin/env python3
"""List work that was deleted: agent rules, tests, and code that git history had and the repo no longer has.

A scanner that reads today's files can't see what's missing. This reads the commits instead, says who removed what,
whether the commit message mentioned it, and how to look at it again. Work that was never committed leaves no trace
in git, so run `claims.py` on the session logs too: it lists the delete commands agents ran.
Python standard library only. Runs read-only git commands, changes nothing, sends nothing anywhere.
"""

from __future__ import annotations

import argparse
import ast
import collections
import dataclasses
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from scan import DEFAULT_EXCLUDED_DIRS, DEFAULT_EXCLUDED_EXTS, SEVERITY_RANK, ai_families, is_git_repo, is_test_path, md_code_span, resolve_merge_base, vendor

# Rules an agent obeys, and whose they are. Shared files belong to every agent that reads them.
RULE_FILES: tuple[tuple[str, str], ...] = (
    (r"(^|/)CLAUDE(\.local)?\.md$|(^|/)\.claude/", "Claude"),
    (r"(^|/)GEMINI\.md$|(^|/)\.gemini/", "Gemini"),
    (r"(^|/)\.codex/", "OpenAI"),
    (r"(^|/)\.cursorrules$|(^|/)\.cursor/", "Cursor"),
    (r"(^|/)copilot-instructions\.md$|(^|/)\.github/(instructions|prompts)/", "Copilot"),
    (r"(^|/)\.windsurfrules$|(^|/)\.windsurf/", "Windsurf"),
    (r"(^|/)AGENTS(\.override)?\.md$|(^|/)SKILL\.md$|(^|/)\.agents/|(^|/)CONVENTIONS\.md$", "shared"),
)
SAID_SO = re.compile(
    r"\b(?:remov|delet|drop(?:s|ped|ping)?\b|clean|trim|prun|retir|strip|simplif|mov(?:e|es|ed|ing)\b|renam|migrat|revert|consolidat"
    r"|dedup|replac|rip(?:s|ped|ping)?\b|unus|dead|obsolet|deprecat|archiv|split|extract|cut(?:s|ting)?\b|slim|shrink|purg)",
    re.IGNORECASE,
)
BIG_CUT = 60  # Net lines gone from one file in one commit before an unmentioned cut is listed.
MANY_RULES = 5  # An unmentioned cut this big is high. One or two lines is usually an ordinary edit.
MIN_RULE = 20  # Shorter lines are headings, brackets, and bullets with one word.


@dataclasses.dataclass
class Removal:
    kind: str
    severity: str
    path: str
    commit: str
    date: str
    subject: str
    who: list[str]
    said_so: bool
    lines: int
    summary: str
    look: str  # The command that shows it again.
    sample: list[str] = dataclasses.field(default_factory=list)


@dataclasses.dataclass
class Report:
    removals: list[Removal] = dataclasses.field(default_factory=list)
    commits_read: int = 0
    commits_total: int = 0
    said_code: int = 0  # Other files deleted by a commit that said so.
    moved: int = 0  # Deleted here, but the content is still in the repo or went into a new file.
    back: int = 0  # Deleted once, there again now.
    reworded: int = 0  # Rule lines replaced by a similar one.
    gone_worktrees: list[str] = dataclasses.field(default_factory=list)
    loose: list[str] = dataclasses.field(default_factory=list)
    gaps: list[str] = dataclasses.field(default_factory=list)


# A partial clone would otherwise download every old file it's asked about.
OFFLINE = {**os.environ, "GIT_ALLOW_PROTOCOL": "", "GIT_NO_LAZY_FETCH": "1", "GIT_OPTIONAL_LOCKS": "0"}


def git(repo: Path, *args: str, limit: int = 180) -> str:
    proc = subprocess.run(["git", "-c", "core.quotePath=false", *args], cwd=repo, capture_output=True, timeout=limit, env=OFFLINE)
    if proc.returncode:
        raise RuntimeError(f"git {args[0]} failed: {proc.stderr.decode('utf-8', 'replace').strip()}")
    return proc.stdout.decode("utf-8", "replace")


def unquoted(path: str) -> str:
    """Git still quotes a path with a tab, newline, quote, or backslash in it."""
    if path.startswith('"') and path.endswith('"'):
        try:
            return ast.literal_eval(path)
        except (SyntaxError, ValueError):
            pass
    return path


def rules_owner(path: str) -> str | None:
    if not path.lower().endswith((".md", ".mdc", ".txt", "rules")):  # A hook or script in .claude/ is code.
        return None
    return next((owner for pattern, owner in RULE_FILES if re.search(pattern, path, re.IGNORECASE)), None)


def worth_reading(path: str) -> bool:
    parts = path.split("/")
    if rules_owner(path):
        return True
    return not any(p in DEFAULT_EXCLUDED_DIRS for p in parts[:-1]) and not path.lower().endswith(tuple(DEFAULT_EXCLUDED_EXTS))


def plain(line: str) -> str:
    return " ".join(line.split()).strip("-*# ").lower()


def words(line: str) -> set[str]:
    return set(re.findall(r"[^\W_]{3,}", line.lower()))


class History:
    def __init__(self, repo: Path) -> None:
        self.reader = subprocess.Popen(["git", "cat-file", "--batch"], cwd=repo, env=OFFLINE, stdin=subprocess.PIPE,
                                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.unread = 0
        self.now: set[str] = set()
        self.blobs: set[str] = set()
        rules = []
        for row in git(repo, "ls-tree", "-r", "HEAD").splitlines():
            meta, _, path = row.partition("\t")
            self.now.add(unquoted(path))
            self.blobs.add(meta.split()[2])
            if rules_owner(path):
                rules.append(meta.split()[2])
        self.rules_now = {plain(line) for blob in rules for line in self.text(blob).splitlines()}

    def text(self, blob: str) -> str:
        """One stored file, or nothing when this copy of the repo doesn't have it."""
        assert self.reader.stdin and self.reader.stdout
        self.reader.stdin.write(f"{blob}\n".encode())
        self.reader.stdin.flush()
        head = self.reader.stdout.readline().split()
        if len(head) != 3:
            self.unread += 1
            return ""
        body = self.reader.stdout.read(int(head[2]) + 1)
        return body.decode("utf-8", "replace") if head[1] == b"blob" else ""

    def close(self) -> None:
        assert self.reader.stdin and self.reader.stdout
        self.reader.stdin.close()
        self.reader.wait(10)
        self.reader.stdout.close()

    def lost_rules(self, before: str, after: str) -> tuple[list[str], int]:
        """Rule lines a commit took out that no rules file has now, and how many more it only reworded."""
        old, new = self.text(before).splitlines(), self.text(after).splitlines() if after else []
        kept, was = {plain(line) for line in new}, {plain(line) for line in old}
        added = [words(line) for line in new if plain(line) not in was]
        lost, reworded = [], 0
        for line in old:
            bare, said = plain(line), words(line)
            if len(bare) < MIN_RULE or bare in kept or bare in self.rules_now or line.strip() in lost:
                continue
            if any(len(said & other) >= 0.6 * len(said) for other in added):
                reworded += 1
            else:
                lost.append(line.strip())
        return lost, reworded


def judged(history: History, report: Report, commit: dict, change: tuple[str, str, str, str, int, int], fresh: int) -> None:
    """One file one commit deleted or cut. Anything still in the repo is counted, not listed.
    fresh: lines the same commit put into new files. When they cover the cut, the code was split out, not lost."""
    status, path, blob, new, added, cut = change
    sha, who = commit["sha"], commit["who"]
    before = f"{sha[:10]}^" if sha else "HEAD"
    owner, gone = rules_owner(path), status == "D"
    if gone and sha and path in history.now:
        report.back += 1
        return
    if gone and sha and blob in history.blobs:
        report.moved += 1
        return
    name = Path(path).stem.lower()
    said = bool(SAID_SO.search(commit["message"])) or (gone and len(name) > 3 and name in commit["message"].lower())
    sample: list[str] = []
    if owner:
        sample, reworded = history.lost_rules(blob, "" if gone else new)
        report.reworded += reworded
        if not sample:
            report.moved += gone
            return
        other = owner != "shared" and any(vendor(f) != owner for f in who if f not in ("Unmarked", "Uncommitted"))
        whose = f"{owner}'s own rules" if owner != "shared" else "rules every agent reads"
        by = " by a different agent" if other else ""
        kind = "rules-deleted" if gone else "rules-cut"
        severity = ("medium" if said else "high") if gone or other or len(sample) >= MANY_RULES else "low" if said else "medium"
        summary = f"{'Deleted' if gone else 'Cut lines from'} {whose}{by}. {len(sample)} rule {'line isn' if len(sample) == 1 else 'lines aren'}'t in any rules file now"
    elif fresh >= 0.7 * cut:
        report.moved += 1
        return
    elif gone and is_test_path(path):
        kind, severity, summary = "test-deleted", "low" if said else "high", "Deleted a test file"
    elif gone:
        if said:
            report.said_code += 1
            return
        kind, severity, summary = "file-deleted", "medium", "Deleted a file"
    elif cut - added >= BIG_CUT and cut >= 3 * max(added, 1) and not said:
        kind, severity, summary = "big-cut", "medium", f"Took out {cut:,} lines and put back {added:,}"
    else:
        return
    summary += "." if said else ", and the commit message doesn't mention it."
    if not sha:
        summary = summary.replace(", and the commit message doesn't mention it.", ". It isn't committed yet, so it can still be put back.")
    target = shlex.quote(f"{before}:{path}") if gone else f"{sha[:10] or 'HEAD'} -- {shlex.quote(path)}"
    look = f"git show {target}" if gone or sha else f"git diff {target}"
    report.removals.append(Removal(kind, severity, path, sha[:10] or "uncommitted", commit["date"], commit["subject"], who,
                                   said, len(sample) if owner else cut, summary, look, [s[:200] for s in sample[:5]]))


RAW = re.compile(r"^:\d+ \d+ ([0-9a-f]+) ([0-9a-f]+) ([A-Z])\d*\t(.+)$")


def new_lines(block: str) -> int:
    """Lines one commit put into files that didn't exist before."""
    fresh = {raw[4] for raw in map(RAW.match, block.splitlines()) if raw and raw[3] == "A"}
    rows = (row.split("\t", 2) for row in block.splitlines() if not row.startswith(":") and row.count("\t") >= 2)
    return sum(int(plus) for plus, _, path in rows if path in fresh and plus.isdigit())


def changes(block: str) -> list[tuple[str, str, str, str, int, int]]:
    """(status, path, old blob, new blob, lines added, lines cut) for every deleted or edited file in one commit."""
    counts: dict[str, tuple[int, int]] = {}
    files = []
    for row in block.splitlines():
        raw = RAW.match(row)
        if raw:
            files.append((raw[3], raw[4], raw[1], raw[2]))
        elif row.count("\t") >= 2:
            plus, minus, path = row.split("\t", 2)
            counts[path] = (int(plus) if plus.isdigit() else 0, int(minus) if minus.isdigit() else 0)
    return [(status, unquoted(path), old, new, *counts.get(path, (0, 0))) for status, path, old, new in files if status in "DM"]


def worth_judging(change: tuple[str, str, str, str, int, int]) -> bool:
    status, path, _, _, added, cut = change
    return bool(cut) and worth_reading(path) and (status == "D" or cut - added >= BIG_CUT or rules_owner(path) is not None)


def read(repo: Path, most: int, since: str | None) -> Report:
    report, history = Report(), History(repo)
    span = [f"{since}..HEAD"] if since else ["HEAD"]
    report.commits_total = int(git(repo, "rev-list", "--count", "--no-merges", *span))
    log = git(repo, "log", "--no-merges", f"-n{most}", "-M", "--abbrev=40", "--raw", "--numstat", "--no-ext-diff",
              "--format=%x1e%H%x1f%cs%x1f%an <%ae>%x1f%s%x1f%B%x1f", *span)
    for entry in log.split("\x1e")[1:]:
        sha, date, author, subject, message, block = entry.split("\x1f", 5)
        report.commits_read += 1
        commit = {"sha": sha, "date": date, "subject": subject, "message": message,
                  "who": ai_families(f"Author: {author}\n{message}") or ["Unmarked"]}
        for change in filter(worth_judging, changes(block)):
            judged(history, report, commit, change, new_lines(block))
    pending = {"sha": "", "date": "", "subject": "", "message": "", "who": ["Uncommitted"]}
    block = git(repo, "diff", "HEAD", "-M", "--abbrev=40", "--raw", "--numstat", "--no-ext-diff")
    for change in filter(worth_judging, changes(block)):
        judged(history, report, pending, change, new_lines(block))
    history.close()
    if history.unread:
        report.gaps.append(f"{history.unread:,} old files aren't in this copy of the repo, so their rules couldn't be compared. A full clone has them")
    if report.commits_read < report.commits_total:
        report.gaps.append(f"Read the newest {report.commits_read:,} of {report.commits_total:,} commits. Use `--commits {report.commits_total}` for all of them")
    if git(repo, "rev-parse", "--is-shallow-repository").strip() == "true":
        report.gaps.append("This is a shallow clone, so older history isn't here. Run `git fetch --unshallow` first")
    if not since:
        try:
            outside_the_branch(repo, report)
        except subprocess.TimeoutExpired:
            report.gaps.append("Looking for commits on no branch took too long. Try `git log --reflog --not --branches --remotes --tags HEAD`")
    order = {"rules-deleted": 0, "rules-cut": 1, "test-deleted": 2, "file-deleted": 3, "big-cut": 4}
    report.removals.sort(key=lambda r: (-SEVERITY_RANK[r.severity], order[r.kind], -r.lines))
    return report


def outside_the_branch(repo: Path, report: Report) -> None:
    """Worktree folders that vanished, and commits this copy still remembers that no branch has."""
    for block in git(repo, "worktree", "list", "--porcelain").split("\n\n"):
        fields = dict(row.partition(" ")[::2] for row in block.splitlines())
        if "prunable" in fields:
            report.gone_worktrees.append(f"`{fields.get('worktree', '?')}` ({fields.get('branch', 'no branch').replace('refs/heads/', 'branch ')})")
    kept = set(git(repo, "log", "--branches", "--remotes", "--tags", "HEAD", "--format=%at %an").splitlines())
    form = "--format=%h%x1f%cs%x1f%at %an%x1f%s"
    for row in git(repo, "log", "--no-merges", "--reflog", form, "--not", "--branches", "--remotes", "--tags", "HEAD", limit=6).splitlines():
        short, date, key, subject = row.split("\x1f", 3)
        if key not in kept and not subject.startswith(("index on ", "WIP on ", "untracked files on ")):
            report.loose.append(f"`{short}` {date}: {md_code_span(subject)}")


def markdown(repo: Path, report: Report, most: int) -> str:
    count = collections.Counter(r.severity for r in report.removals)
    out = [f"# Removed Work: `{repo.name}`", "",
           f"- **Commits read:** {report.commits_read:,} of {report.commits_total:,}",
           f"- **To check:** {len(report.removals):,} (high: {count['high']}, medium: {count['medium']}, low: {count['low']})",
           f"- **Counted, not listed:** {report.said_code:,} code files deleted by a commit that said so, {report.moved:,} moved or split into another file, {report.back:,} back again, {report.reworded:,} rule lines reworded", ""]
    if report.gaps:
        out += ["## Not Read", "", *[f"- {gap}." for gap in report.gaps], ""]
    shown = report.removals[:most]
    if shown:
        out += ["Being mentioned in a commit isn't a yes. Ask the owner about anything they didn't request.", ""]
    for severity in ("high", "medium", "low"):
        rows = [r for r in shown if r.severity == severity]
        if rows:
            out += [f"## {severity.title()} ({count[severity]:,})", ""]
        for r in rows:
            made = f"commit `{r.commit}`, {r.date}, {'/'.join(r.who)}" if r.date else "not committed"
            out.append(f"- **`{r.path}`** [`{r.kind}`] ({made}): {r.summary}")
            if r.subject:
                out.append(f"  - Commit said: {md_code_span(r.subject)}")
            out += [f"  - Gone: {md_code_span(s)}" for s in r.sample]
            out.append(f"  - See it: `{r.look}`")
        if rows:
            out.append("")
    if len(report.removals) > most:
        out += [f"{len(report.removals) - most:,} more not shown. Use `--max {len(report.removals)}` for all of them.", ""]
    if report.gone_worktrees:
        out += ["## Worktree Folders That Are Gone", "", "Git still lists these, but the folder isn't there. Anything uncommitted in them is lost.", "",
                *[f"- {w}" for w in report.gone_worktrees], ""]
    if report.loose:
        out += [f"## Commits on No Branch ({len(report.loose):,})", "",
                "This copy of the repo remembers these, but no branch has them. Some may have landed as a squash. Save one with `git branch rescue <commit>` before git clears it out.", "",
                *[f"- {c}" for c in report.loose[:20]], *([f"- {len(report.loose) - 20:,} more"] if len(report.loose) > 20 else []), ""]
    out += ["## What Git Can't Show", "", "Files deleted before they were ever committed, dropped stashes, and worktrees removed cleanly. Run `claims.py` on the session logs for the commands that did it."]
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("path", nargs="?", default=".", type=Path, help="Path to the git repository")
    parser.add_argument("--commits", type=int, default=2000, help="Newest commits to read (default: 2000)")
    parser.add_argument("--diff", metavar="REF", help="Only what was removed since the merge-base with this ref")
    parser.add_argument("--max", type=int, default=60, help="Most removals to show. The rest are counted (default: 60)")
    parser.add_argument("--format", choices=("md", "json"), default="md")
    args = parser.parse_args(argv)
    repo = args.path.resolve()
    if not is_git_repo(repo):
        print(f"error: not a git repository, so there's no history to read: {repo}", file=sys.stderr)
        return 2
    try:
        report = read(repo, args.commits, resolve_merge_base(repo, args.diff) if args.diff else None)
    except (RuntimeError, subprocess.TimeoutExpired) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    sys.stdout.write(json.dumps(dataclasses.asdict(report), indent=2) + "\n" if args.format == "json" else markdown(repo, report, args.max))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
