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
import re
import shlex
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from scan import DEFAULT_EXCLUDED_DIRS, DEFAULT_EXCLUDED_EXTS, OFFLINE, SEVERITY_RANK, ai_families, is_git_repo, is_test_path, md_code_span, resolve_merge_base, run_git, vendor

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
    moved: int = 0  # Deleted here, but most of its lines are still in the repo or went into another file.
    back: int = 0  # Deleted once, there again now.
    reworded: int = 0  # Rule lines replaced by a similar one.
    gone_worktrees: list[str] = dataclasses.field(default_factory=list)
    loose: list[str] = dataclasses.field(default_factory=list)
    relabelled: list[dict] = dataclasses.field(default_factory=list)  # Same work and author, but the AI named on it changed.
    gaps: list[str] = dataclasses.field(default_factory=list)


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
        self.repo = repo
        self.reader = self.open()
        self.unread = 0
        # What's here now is the working folder, not the last commit. A file deleted and not committed yet is gone too.
        self.missing = set(map(unquoted, git(repo, "ls-files", "-d").splitlines()))
        self.untracked = [unquoted(p) for p in git(repo, "ls-files", "-o", "--exclude-standard").splitlines()]
        here = {unquoted(path): meta.split()[1] for meta, _, path in (row.partition("\t") for row in git(repo, "ls-files", "-s").splitlines())}
        here = {path: blob for path, blob in here.items() if path not in self.missing}
        self.now, self.blobs = here.keys() | set(self.untracked), set(here.values())
        self.rules_now = {plain(line) for path in self.now if rules_owner(path) for line in self.current(path, here.get(path, "")).splitlines()}

    def open(self) -> subprocess.Popen:
        return subprocess.Popen(["git", "cat-file", "--batch"], cwd=self.repo, env=OFFLINE, stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

    def current(self, path: str, blob: str = "") -> str:
        """A file as it is on disk, or as git has it when a sparse checkout left it out."""
        file = self.repo / path
        try:
            return file.read_text(encoding="utf-8", errors="replace") if file.stat().st_size < 2_000_000 else ""
        except OSError:
            return self.text(blob) if blob else ""

    def text(self, blob: str) -> str:
        """One stored file, or nothing when this copy of the repo doesn't have it."""
        assert self.reader.stdin and self.reader.stdout
        self.reader.stdin.write(f"{blob}\n".encode())
        self.reader.stdin.flush()
        head = self.reader.stdout.readline().split()
        if len(head) != 3:
            self.unread += 1
            if not head:  # In a partial clone git quits at a file it would have to download.
                self.close()
                self.reader = self.open()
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
        old, new = before.splitlines(), after.splitlines()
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


@dataclasses.dataclass
class Change:
    status: str  # D deleted, M edited, R renamed and edited, A anything new
    path: str
    old: list[str]  # One blob for each parent, so a merge has two.
    new: str
    added: int
    cut: int
    to: str = ""


def lines_of(text: str) -> set[str]:
    """The lines that tell one file from another. Brackets and blanks are in all of them."""
    every = {line.strip() for line in text.splitlines()} - {""}
    return {line for line in every if len(line) >= 8} or every


def judged(history: History, report: Report, commit: dict, change: Change, landed: Callable[[], set[str]]) -> None:
    """One file one commit deleted or cut. Anything still in the repo is counted, not listed.
    landed: the lines that commit put into other files, to tell code that moved from code that's lost."""
    path, added, cut = change.path, change.added, change.cut
    sha, who = commit["sha"], commit["who"]
    before = f"{sha[:10]}^" if sha else "HEAD"
    owner, gone = rules_owner(path), change.status == "D"
    if gone and sha and path in history.now and not owner:
        report.back += 1
        return
    if gone and sha and change.old[0] in history.blobs:
        report.moved += 1
        return
    name = Path(path).stem.lower()
    said = bool(SAID_SO.search(commit["message"])) or (gone and len(name) > 3 and name in commit["message"].lower())
    unread = history.unread
    was, *others = map(history.text, change.old)
    for other in others:  # In a merge, a line only counts as lost when both sides had it.
        both = set(other.splitlines())
        was = "\n".join(line for line in was.splitlines() if line in both)
    now = "" if gone else history.text(change.new) if sha else history.current(change.to or path)
    unknown = history.unread > unread
    if others:
        cut, added = len(set(was.splitlines()) - set(now.splitlines())), len(set(now.splitlines()) - set(was.splitlines()))
    sample: list[str] = []
    if owner:
        sample, reworded = history.lost_rules(was, now)
        report.reworded += reworded
        if gone and path in history.now and len(sample) <= 0.5 * len(lines_of(was)):
            report.back += 1
            return
        if not sample and not (gone and unknown):
            report.moved += gone
            return
        other = owner != "shared" and any(vendor(f) != owner for f in who if f not in ("Unmarked", "Uncommitted"))
        whose = f"{owner}'s own rules" if owner != "shared" else "rules every agent reads"
        by = " by a different agent" if other else ""
        kind = "rules-deleted" if gone else "rules-cut"
        severity = ("medium" if said else "high") if gone or other or len(sample) >= MANY_RULES else "low" if said else "medium"
        left = f"{len(sample)} rule {'line isn' if len(sample) == 1 else 'lines aren'}'t in any rules file now" if sample else "This copy doesn't have the old file, so what it said can't be compared"
        summary = f"{'Deleted' if gone else 'Cut lines from'} {whose}{by}. {left}"
    elif gone or (cut - added >= BIG_CUT and cut >= 3 * max(added, 1) and not said):
        if gone and said and not is_test_path(path):
            report.said_code += 1
            return
        lost = lines_of(was) - lines_of(now)
        if lost and len(lost & landed()) >= 0.6 * len(lost):
            report.moved += 1
            return
        if gone and is_test_path(path):
            kind, severity, summary = "test-deleted", "low" if said else "high", "Deleted a test file"
        elif gone:
            kind, severity, summary = "file-deleted", "medium", "Deleted a file"
        else:
            kind, severity, summary = "big-cut", "medium", f"Took out {cut:,} lines and put back {added:,}"
    else:
        return
    summary += "." if said else ", and the commit message doesn't mention it."
    if not sha:
        summary = summary.replace(", and the commit message doesn't mention it.", ". It can still be put back.")
    whole = gone or change.status == "R"
    target = shlex.quote(f"{before}:{path}") if whole else f"{sha[:10] or 'HEAD'} -- {shlex.quote(path)}"
    look = f"git show {change.old[0][:12]}" if others else f"git show {target}" if whole or sha else f"git diff {target}"
    report.removals.append(Removal(kind, severity, path, sha[:10] or "uncommitted", commit["date"], commit["subject"], who,
                                   said, len(sample) if owner else cut, summary, look, [s[:200] for s in sample[:5]]))


def changes(block: str) -> list[Change]:
    """Every file one commit touched, from git's raw and numstat rows. A merge row starts with a colon for each parent
    and lists only what matches neither side, so what one branch already did isn't blamed on the merge."""
    counts: dict[str, tuple[int, int]] = {}
    files = []
    for row in block.splitlines():
        head, _, path = row.partition("\t")
        if row.startswith(":"):
            parents = len(head) - len(head.lstrip(":"))
            fields = head[parents:].split(" ")
            blobs, letters = fields[parents + 1:2 * parents + 2], set(re.sub(r"\d", "", fields[-1]))
            files.append((letters.pop() if len(letters) == 1 else "A", path, blobs))
        elif "\t" in path:
            minus, _, name = path.partition("\t")
            counts[name] = (int(head) if head.isdigit() else 0, int(minus) if minus.isdigit() else 0)
    found = []
    for status, path, blobs in files:
        path, _, to = path.partition("\t")
        found.append(Change(status, unquoted(path), blobs[:-1], blobs[-1], *counts.get(path, (0, 1)), unquoted(to)))
    return found


def worth_judging(change: Change) -> bool:
    rules, merge = rules_owner(change.path) is not None, len(change.old) > 1
    if change.status == "D":
        return worth_reading(change.path) and bool(change.cut)
    if change.status == "M":
        return worth_reading(change.path) and (merge or bool(change.cut) and (rules or change.cut - change.added >= BIG_CUT))
    return rules and change.status in "MR"


def read(repo: Path, most: int, since: str | None) -> Report:
    report = Report()
    if not run_git(repo, ["rev-parse", "--verify", "-q", "HEAD"]):
        report.gaps.append("Nothing is committed yet, so there's no history to check")
        return report
    repo = Path(git(repo, "rev-parse", "--show-toplevel").rstrip("\n"))
    history = History(repo)
    span = [f"{since}..HEAD"] if since else ["HEAD"]
    report.commits_total = int(git(repo, "rev-list", "--count", *span))
    walk = ["log", "-c", f"-n{most}", "--abbrev=40", "--raw", "--no-ext-diff", "--format=%x1e%H%x1f%cs%x1f%an <%ae>%x1f%s%x1f%B%x1f"]
    try:
        log = git(repo, *walk, "-M", "--numstat", *span)
    except RuntimeError:  # Counting lines and matching renames needs every old file. A partial clone doesn't have them.
        try:
            log = git(repo, *walk, "--no-renames", *span)
            report.gaps.append("This copy leaves out old files, so lines cut from code weren't counted, and a renamed file can look deleted")
        except RuntimeError:
            log = git(repo, *(part for part in walk if part not in ("-c", "--raw")), *span)
            report.gaps.append("This copy leaves out what each old commit changed, so nothing deleted before now could be checked. A full clone has it")

    def judge(commit: dict, block: str) -> None:
        files = changes(block)
        kept: set[str] | None = None

        def landed() -> set[str]:
            nonlocal kept
            if kept is None:
                kept = set()
                for c in files:
                    if c.status != "D":  # A line that was there all along didn't come from anywhere.
                        now = history.text(c.new) if commit["sha"] else history.current(c.to or c.path)
                        kept |= lines_of(now) - lines_of(history.text(c.old[0]) if c.old[0].strip("0") else "")
                if not commit["sha"]:
                    kept = kept.union(*(lines_of(history.current(path)) for path in history.untracked[:500]))
            return kept

        for change in filter(worth_judging, files):
            judged(history, report, commit, change, landed)

    for entry in log.split("\x1e")[1:]:
        sha, date, author, subject, message, block = entry.split("\x1f", 5)
        report.commits_read += 1
        judge({"sha": sha, "date": date, "subject": subject, "message": message,
               "who": ai_families(f"Author: {author}\n{message}") or ["Unmarked"]}, block)
    judge({"sha": "", "date": "", "subject": "", "message": "", "who": ["Uncommitted"]},
          git(repo, "diff", "HEAD", "-M", "--abbrev=40", "--raw", "--numstat", "--no-ext-diff"))
    history.close()
    if history.unread:
        report.gaps.append(f"{history.unread:,} old files aren't in this copy of the repo, so what was in them couldn't be compared. A full clone has them")
    if report.commits_read < report.commits_total:
        report.gaps.append(f"Read the newest {report.commits_read:,} of {report.commits_total:,} commits. Use `--commits {report.commits_total}` for all of them")
    if git(repo, "rev-parse", "--is-shallow-repository").strip() == "true":
        report.gaps.append("This is a shallow clone, so older history isn't here. Run `git fetch --unshallow` first")
    for check, what in (() if since else ((outside_the_branch, "commits on no branch"), (renamed_authors, "commits whose AI name was changed"))):
        try:
            check(repo, report)
        except (RuntimeError, subprocess.TimeoutExpired):
            report.gaps.append(f"Looking for {what} failed or took too long")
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


def renamed_authors(repo: Path, report: Report) -> None:
    """Commits here now whose earlier version, with the same files, author, and time, named a different AI. The earlier
    one can still be on another branch, or only in this copy's memory of what was checked out."""
    form = "--format=%x1e%at %an%x1f%T%x1f%h%x1f%s%x1f%an <%ae>%n%B"
    earlier = collections.defaultdict(list)
    for row in git(repo, "log", "--reflog", "--branches", "--remotes", "--tags", form, "--not", "HEAD", limit=20).split("\x1e")[1:]:
        key, tree, short, _, message = row.split("\x1f", 4)
        earlier[key, tree].append((short, message))
    for row in git(repo, "log", "HEAD", form, limit=20).split("\x1e")[1:] if earlier else ():
        key, tree, short, subject, message = row.split("\x1f", 4)
        for before, words_then in earlier.get((key, tree), ()):
            was, now = ai_families(f"Author: {words_then}"), ai_families(f"Author: {message}")
            if was and set(was) != set(now):
                report.relabelled.append({"commit": short, "before": before, "was": was, "now": now, "subject": subject})
                break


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
    if report.relabelled:
        out += ["## The AI Named on a Commit Was Changed", "", "Same work, committed again with a different name on it. Find out who really wrote it before picking an auditor.", "",
                *[f"- `{r['commit']}` {md_code_span(r['subject'])} says {'/'.join(r['now']) or 'no AI'} now. `{r['before']}` said {'/'.join(r['was'])}." for r in report.relabelled[:20]],
                *([f"- {len(report.relabelled) - 20:,} more"] if len(report.relabelled) > 20 else []), ""]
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
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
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
