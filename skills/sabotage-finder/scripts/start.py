#!/usr/bin/env python3
"""Quick look at a repo: obvious hits, deleted work, who wrote it, and who should do the full audit.

Runs the scanner and the deletion check, uses no AI and no network, and prints a short answer. The full audit is a
separate step, and this prints the command that starts it in an agent that didn't write the code.
"""

from __future__ import annotations

import argparse
import collections
import json
import os
import shlex
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from scan import CODING_TOOLS, SEVERITY_RANK, is_git_repo, recent_repo_coauthors, vendor

# A variable each agent sets in the commands it runs. It names the app. Most apps can run another vendor's model.
RUNNING_IN = (("CLAUDECODE", "Claude Code", "Claude"), ("CODEX_CI", "Codex", "OpenAI"), ("GEMINI_CLI", "Gemini CLI", "Gemini"),
              ("CURSOR_AGENT", "Cursor", ""), ("OPENCODE", "OpenCode", ""))
# How to start each one in its read-only or plan mode, run in the repo with the quick look piped in. {ask} is the prompt, {skill} this folder.
AUDITORS = (
    ("OpenAI", "codex", "codex exec --sandbox read-only --skip-git-repo-check {ask}"),
    ("Gemini", "gemini", "gemini --approval-mode plan --include-directories {skill} -p {ask}"),
    ("Claude", "claude", "claude --permission-mode plan --add-dir {skill} -p {ask}"),
)
MOST = 2000  # Commits to check for deleted work.


def output(script: str, *args: str) -> str:
    proc = subprocess.run([sys.executable, str(HERE / script), *args], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode:
        raise RuntimeError(proc.stderr.strip() or f"{script} failed")
    return proc.stdout


def t3_family() -> str:
    """Model family of the T3 Code (pi) runtime, from PI_PROVIDER. Empty when unknown."""
    provider = os.environ.get("PI_PROVIDER", "").lower()
    if "anthropic" in provider:
        return "Claude"
    if "openai" in provider:
        return "OpenAI"
    if "google" in provider or "gemini" in provider:
        return "Gemini"
    return ""


def current_app() -> tuple[str, str]:
    """Which agent is running this. One started from inside another inherits both marks, so then nobody can tell."""
    if os.environ.get("PI_CODING_AGENT") or os.environ.get("T3_MCP_URL"):
        family = t3_family()
        if not family:
            apps = [(app, f) for name, app, f in RUNNING_IN if os.environ.get(name)]
            family = apps[0][1] if len(apps) == 1 else ""
        return ("T3 Code", family)
    apps = [(app, family) for name, app, family in RUNNING_IN if os.environ.get(name)]
    return apps[0] if len(apps) == 1 else ("", "")


def auditors(authors: collections.Counter, me: str) -> list[tuple[str, str, str]]:
    """Who can check this, best first: named least in the commits, then installed here. Never the one asking, unless
    the commits name somebody else."""
    ranked = sorted((a for a in AUDITORS if a[0] != me or (authors and not authors[me])), key=lambda a: (authors[a[0]], not shutil.which(a[1])))
    return [a for a in ranked if not authors[a[0]]] or ranked[:1]


def ask(repo: Path, authors: collections.Counter) -> str:
    wrote = f"The commits name {', '.join(name for name, _ in authors.most_common())} as the author" if authors else "The commits do not say which model wrote it"
    return (f"Read {HERE.parent / 'SKILL.md'} and do the full audit of {repo}, read-only. {wrote}. You were picked because an author should never check its own work. "
            "Say which model you are at the top of the report. If any of this is yours, mark that part SAME-FAMILY, NOT CROSS-CHECKED. "
            "The quick look is already done and comes with this message, so start at Step 2. Edit nothing. Your answer is the whole report.")


def look(repo: Path, commits: int) -> dict:
    history = is_git_repo(repo)
    with ThreadPoolExecutor() as pool:
        found = pool.submit(output, "scan.py", str(repo), "--git", "--format", "json")
        gone = pool.submit(output, "removed.py", str(repo), "--commits", str(commits), "--format", "json") if history else None
        named, apps = collections.Counter(), collections.Counter()
        for label, count in recent_repo_coauthors(repo, 1_000_000_000).items():  # All of them. An old author is still one.
            (apps if vendor(label) in CODING_TOOLS else named)[vendor(label)] += count
        lost = json.loads(gone.result()) if gone else None
        for change in lost["relabelled"] if lost else ():  # A name that was swapped out still counts as an author.
            for label in change["was"]:
                (apps if vendor(label) in CODING_TOOLS else named)[vendor(label)] += 1
        return {"found": json.loads(found.result()), "gone": lost, "authors": named, "apps": apps}


def varied(rows: list[dict], kind: str, most: int = 5) -> list[dict]:
    """The first of each kind, then the rest, so one noisy rule can't fill the list."""
    first = {row[kind]: row for row in reversed(rows)}
    picked = [row for row in rows if first[row[kind]] is row]
    return (picked + [row for row in rows if row not in picked])[:most]


def many(n: int, thing: str) -> str:
    return f"{n:,} {thing}{'' if n == 1 else 's'}"


def summary(repo: Path, seen: dict, took: float, auditor: str, commits: int) -> str:
    found, gone, authors = seen["found"], seen["gone"], seen["authors"]
    hits = sorted(found["findings"], key=lambda f: (-SEVERITY_RANK[f["severity"]], f["file"], f["line"]))
    removed = gone["removals"] if gone else []
    high = [f for f in hits if f["severity"] == "high"]
    lost = [r for r in removed if r["severity"] == "high"]
    head = " and ".join(many(len(rows), thing) for rows, thing in ((high, "strong hit"), (lost, "deletion")) if rows)
    head = f"{head} to check first" if head else "Nothing obvious turned up"
    if not (high or lost) and (hits or removed):
        head += f", but there {'is' if len(hits) + len(removed) == 1 else 'are'} {many(len(hits) + len(removed), 'smaller thing')} to look at"
    history = f" and {many(gone['commits_read'], 'commit')}" if gone else ""
    out = [f"# Quick Look: {repo.name}", "", f"**{head}.** Read {many(found['files_scanned'], 'file')}{history} in {many(round(took), 'second')}, with no AI.", ""]
    for title, rows, line in (
        ("Hits", varied(high or hits, "rule_id"), lambda f: f"`{f['file']}:{f['line']}` {f['summary']}"),
        ("Deleted work", varied(lost or removed, "path"), lambda r: f"`{r['path']}` ({'not committed yet' if r['commit'] == 'uncommitted' else r['commit'] + ', ' + '/'.join(r['who'])}) {r['summary']}"),
    ):
        if rows:
            total = len(hits) if title == "Hits" else len(removed)
            out += [f"## {title}: {total}", "", *[f"- {line(r)}" for r in rows], *([f"- {total - len(rows):,} more with `--details`"] if total > len(rows) else []), ""]
    gaps = [k.replace("_", " ") for k, v in found["not_scanned"].items() if v] + (gone["gaps"] if gone else ["No git history here, so deleted work can't be checked"])
    if gaps:
        out += [f"**Not read:** {'; '.join(gaps)}.", ""]

    app, family = current_app()
    me = auditor or family
    out += ["## Who Checks It", ""]
    if authors:
        out.append(f"- **Models named in the commits:** {', '.join(f'{k} {v:,}' for k, v in authors.most_common())}.")
    else:
        out.append("- **No commit names a model.** That doesn't mean no agent wrote it. `claims.py` can read it from session logs.")
    if seen["apps"]:
        out.append(f"- **Apps named in the commits:** {', '.join(f'{k} {v:,}' for k, v in seen['apps'].most_common())}. Those can run any model, so find out which one it was.")
    if gone and gone["relabelled"]:
        out.append(f"- **The AI named on {many(len(gone['relabelled']), 'commit')} was changed** without changing the work. `--details` shows which.")
    if me:
        why = f"{me} wrote part of this repo" if authors[me] else "the commits don't rule it out as the author" if not authors else ""
        if not why:
            out.append(f"- **{me} isn't named in the commits,** so it can do the full audit.")
        else:
            out.append(f"- **STOP: {f'you are {me}' if auditor else f'this is running in {app}'}, and {why}.** Don't do the full audit here. Hand it over with the command below.")
    elif app:
        out.append(f"- **This is running in {app}, which can use any model.** An agent should run this again with `--auditor` and its own family before going further.")
    order = auditors(authors, me)
    ready = shutil.which(order[0][1])
    audit = order[0][2].format(skill=shlex.quote(str(HERE.parent)), ask=shlex.quote(ask(repo, authors)))
    start = f"cd {shlex.quote(str(repo))} && python3 {shlex.quote(str(HERE / 'start.py'))} . --details{f' --commits {commits}' if commits != MOST else ''}"
    out += ["", "## Full Audit (Optional)", "",
            "The quick look only finds known wording and deleted files. It can't see a wrong number, a rule in new words, or a fake result.",
            f"{'To check those, run this' if ready else f'To check those, install `{order[0][1]}` and run this'}. It uses tokens and takes much longer:", "",
            f"```bash\n({start} | {audit}) > sabotage-audit.md\n```"]
    if authors[order[0][0]]:
        out += ["", f"Every family here is named in the commits. {order[0][0]} is named least, so mark its own part as not cross-checked."]
    if len(order) > 1:
        out += ["", f"{' or '.join(a[0] for a in order[1:])} can do it too (`{'`, `'.join(a[1] for a in order[1:])}`)."]
    if app == "T3 Code":
        out += ["", "## T3 Code Hand-Off",
                "T3 has no shell CLI for a different model, so hand the full audit to a delegate instead: use `delegate_task` with `role: \"review\"`, `isolation: \"shared\"`, and a target from `orchestrator_capabilities` whose model family differs from the author family named above (or from `me` when the commits name nobody). Give the delegate this skill's SKILL.md path, the repo path, and the `--details` output; instruct it to edit nothing and to stamp any part it cannot cross-check `SAME-FAMILY, NOT CROSS-CHECKED`. Do not run the CLI command above inside T3."]
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("path", nargs="?", default=".", type=Path, help="The repo to look at")
    parser.add_argument("--auditor", choices=[a[0] for a in AUDITORS], default="", help="The model family you are, if you're an agent and this can't tell")
    parser.add_argument("--commits", type=int, default=MOST, help=f"Newest commits to check for deleted work (default: {MOST})")
    parser.add_argument("--details", action="store_true", help="Print both full reports, to hand to the auditor")
    args = parser.parse_args(argv)
    repo = args.path.resolve()
    if not repo.is_dir():
        print(f"error: no such folder: {repo}", file=sys.stderr)
        return 2
    try:
        if args.details:
            print(output("scan.py", str(repo), "--git"))
            if is_git_repo(repo):
                print(output("removed.py", str(repo), "--commits", str(args.commits), "--max", "1000000"))
            return 0
        began = time.monotonic()
        seen = look(repo, args.commits)
        print(summary(repo, seen, max(1, time.monotonic() - began), args.auditor, args.commits), end="")
        return 0
    except RuntimeError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
