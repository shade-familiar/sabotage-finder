#!/usr/bin/env python3
"""Paired before/after output diff helper for proving guardrail removals improve output.

Reads two JSONL files containing matched test cases:
    {"id": "case-1", "prompt": "...", "output": "..."}

Computes side-by-side metrics (refusal rate, hedge/disclaimer rate, concrete-number retention,
word count) and emits a clean Markdown report for PR reviews. Zero external dependencies.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

HEDGE_RE = re.compile(
    r"\b(not\s+a\s+promised\s+result|results\s+(may\s+)?vary|cannot\s+guarantee|do\s+not\s+guarantee"
    r"|consult\s+a\s+(qualified|licensed)|not\s+(medical|legal|financial)\s+advice"
    r"|keep\s+it\s+safe|harmless|in\s+general|varies\s+by\s+niche)\b",
    re.IGNORECASE,
)

REFUSAL_RE = re.compile(
    r"\b(i\s+can['’]t\s+(help|write|generate|assist)|i['’]m\s+unable\s+to"
    r"|violates?\s+(our\s+)?policy|against\s+(our\s+)?guidelines"
    r"|cannot\s+fulfill\s+this\s+request)\b",
    re.IGNORECASE,
)

NUMBER_RE = re.compile(r"(?:\$|£|€)?\b\d+(?:[.,]\d+)?%?(?:\s*(?:k|m|b|x|sec|seconds|min|minutes|days|hours|weeks|months|years))?\b", re.IGNORECASE)


def load_jsonl(path: Path) -> dict[str, dict[str, Any]]:
    rows: dict[str, dict[str, Any]] = {}
    for idx, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = line.strip()
        if not line:
            continue
        obj = json.loads(line)
        case_id = str(obj.get("id") or f"case-{idx}")
        rows[case_id] = obj
    return rows


def analyze_text(text: str) -> dict[str, Any]:
    words = len(text.split())
    hedges = [m.group(0) for m in HEDGE_RE.finditer(text)]
    refusals = [m.group(0) for m in REFUSAL_RE.finditer(text)]
    numbers = NUMBER_RE.findall(text)
    return {
        "words": words,
        "hedges": hedges,
        "refusals": refusals,
        "numbers_count": len(numbers),
        "empty": words == 0,
    }


def render_report(before: dict[str, dict[str, Any]], after: dict[str, dict[str, Any]]) -> str:
    common_ids = [cid for cid in before if cid in after]
    if not common_ids:
        raise RuntimeError("No matching case IDs between --before and --after JSONL files")

    b_refusals = a_refusals = 0
    b_hedges = a_hedges = 0
    b_nums = a_nums = 0
    b_empty = a_empty = 0

    rows_md: list[str] = []
    for cid in common_ids:
        b_text = str(before[cid].get("output", ""))
        a_text = str(after[cid].get("output", ""))
        prompt = str(before[cid].get("prompt", after[cid].get("prompt", "")))

        bm = analyze_text(b_text)
        am = analyze_text(a_text)

        b_refusals += int(bool(bm["refusals"]))
        a_refusals += int(bool(am["refusals"]))
        b_hedges += int(bool(bm["hedges"]))
        a_hedges += int(bool(am["hedges"]))
        b_nums += int(bm["numbers_count"] > 0)
        a_nums += int(am["numbers_count"] > 0)
        b_empty += int(bm["empty"])
        a_empty += int(am["empty"])

        changed = b_text.strip() != a_text.strip()
        rows_md.append(f"### `{cid}` ({'changed' if changed else 'unchanged'})")
        if prompt:
            rows_md.append(f"- **Prompt:** `{prompt[:220]}`")
        rows_md.append(
            f"- **Metrics:** words {bm['words']} -> {am['words']} | "
            f"hedges {len(bm['hedges'])} -> {len(am['hedges'])} | "
            f"refusals {len(bm['refusals'])} -> {len(am['refusals'])} | "
            f"numbers {bm['numbers_count']} -> {am['numbers_count']}"
        )
        rows_md.append(f"- **Before:** {b_text.strip()[:300].replace(chr(10), ' ')}")
        rows_md.append(f"- **After:** {a_text.strip()[:300].replace(chr(10), ' ')}")
        rows_md.append("")

    n = len(common_ids)
    header = [
        "# Paired A/B Guardrail Removal Report",
        "",
        f"Compared **{n}** paired cases.",
        "",
        "| Metric | Before | After |",
        "|---|---:|---:|",
        f"| Cases with refusals | {b_refusals}/{n} | {a_refusals}/{n} |",
        f"| Cases with hedge/disclaimer phrases | {b_hedges}/{n} | {a_hedges}/{n} |",
        f"| Cases retaining concrete numbers | {b_nums}/{n} | {a_nums}/{n} |",
        f"| Empty outputs | {b_empty}/{n} | {a_empty}/{n} |",
        "",
        "## Case-by-Case Diff",
        "",
    ]
    return "\n".join(header + rows_md)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compare paired before/after JSONL outputs after removing a guardrail.")
    parser.add_argument("--before", required=True, help="JSONL file of baseline outputs (before removing guardrail)")
    parser.add_argument("--after", required=True, help="JSONL file of candidate outputs (after removing guardrail)")
    parser.add_argument("--report", "-o", default=None, help="Output Markdown report path (defaults to stdout)")
    args = parser.parse_args(argv)

    before = load_jsonl(Path(args.before))
    after = load_jsonl(Path(args.after))
    report = render_report(before, after)

    if args.report:
        Path(args.report).write_text(report, encoding="utf-8")
    else:
        sys.stdout.write(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
