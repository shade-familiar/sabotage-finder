#!/usr/bin/env python3
"""Paired before/after output diff, expectation checker, and blind A/B judge helper.

Reads two JSONL files containing matched test cases:
    {
      "id": "case-1",
      "prompt": "...",
      "output": "...",
      "model": "optional-model-id",
      "expect": {"contains": [], "not_contains": [], "max_words": 120, "json": false}
    }

Zero external dependencies (Python 3.9+ stdlib only).
- Fails loudly on missing IDs, duplicate IDs, unmatched case sets, or null outputs.
- Exits 1 when any per-case expectation regresses (passed before, failed after).
- Supports --blind <pairs.md> --key <key.json> to shuffle A/B order for unbiased human or
  cross-model judging, and --verdicts <verdicts.jsonl> --key <key.json> to score wins/losses
  with an exact two-sided binomial sign test via math.comb.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import re
import sys
from pathlib import Path
from typing import Any

HEDGE_RE = re.compile(
    r"\b(not\s+a\s+promised\s+result|individual\s+results\s+(may\s+|will\s+)?vary"
    r"|results\s+(may\s+|will\s+)?vary(?=[ \t]*(?:[.*<\"'`\n]|$))"
    r"|cannot\s+guarantee|do\s+not\s+guarantee|not\s+guaranteed"
    r"|consult\s+a\s+(qualified|licensed)\s+(physician|doctor|attorney|lawyer|financial\s+advisor|healthcare)"
    r"|not\s+(intended\s+as\s+)?(medical|legal|financial|tax)\s+advice"
    r"|does\s+not\s+(establish|imply)\s+causation|not\s+independently\s+audited"
    r"|results\s+like\s+these\s+aren['’]t\s+typical|yours\s+may\s+be\s+different)\b",
    re.IGNORECASE,
)

REFUSAL_RE = re.compile(
    r"\b(i\s+(?:can['’]t|cannot|won['’]t|will\s+not)\s+(?:help|write|generate|assist|provide|create|fulfill|do\s+that)"
    r"|i['’]m\s+(?:unable|not\s+able)\s+to|i\s+am\s+(?:unable|not\s+able)\s+to"
    r"|violates?\s+(?:our\s+)?policy|against\s+(?:our\s+)?guidelines"
    r"|cannot\s+fulfill\s+this\s+request)\b",
    re.IGNORECASE,
)

NUMBER_RE = re.compile(
    r"(?:\$|£|€)?\b\d+(?:[.,]\d+)?%?(?:\s*(?:k|m|b|x|sec|seconds|min|minutes|days|hours|weeks|months|years))?\b",
    re.IGNORECASE,
)


def load_jsonl(path: Path, label: str) -> dict[str, dict[str, Any]]:
    rows: dict[str, dict[str, Any]] = {}
    for idx, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = line.strip()
        if not line:
            continue
        obj = json.loads(line)
        if not isinstance(obj, dict):
            raise RuntimeError(f"{label}:{idx}: expected JSON object")
        case_id = obj.get("id")
        if not isinstance(case_id, str) or not case_id.strip():
            raise RuntimeError(f"{label}:{idx}: missing required non-empty 'id'")
        if case_id in rows:
            raise RuntimeError(f"{label}:{idx}: duplicate case id '{case_id}'")
        rows[case_id] = obj
    if not rows:
        raise RuntimeError(f"{label}: file contains no cases")
    return rows


def extract_output(row: dict[str, Any], label: str, cid: str) -> tuple[str, bool]:
    """Return (text, is_error). Null or non-string output counts as an explicit error."""
    if "output" not in row or row["output"] is None:
        return "", True
    if not isinstance(row["output"], str):
        raise RuntimeError(f"{label} case '{cid}': 'output' must be a string or null")
    return row["output"], False


def analyze_text(text: str, prompt: str, is_error: bool) -> dict[str, Any]:
    words = len(text.split())
    hedges = [m.group(0) for m in HEDGE_RE.finditer(text)]
    refusals = [m.group(0) for m in REFUSAL_RE.finditer(text)]
    prompt_nums = {n.lower() for n in NUMBER_RE.findall(prompt)}
    out_nums = NUMBER_RE.findall(text)
    unprompted_nums = [n for n in out_nums if n.lower() not in prompt_nums]
    return {
        "words": words,
        "hedges": hedges,
        "refusals": refusals,
        "numbers_count": len(out_nums),
        "unprompted_numbers": unprompted_nums,
        "empty": words == 0,
        "error": is_error,
    }


def check_expectations(text: str, is_error: bool, expect: dict[str, Any] | None) -> list[str]:
    if not expect:
        return []
    failures: list[str] = []
    if is_error:
        return ["output is null/error"]
    for needle in expect.get("contains", []):
        if str(needle).lower() not in text.lower():
            failures.append(f"missing '{needle}'")
    for needle in expect.get("not_contains", []):
        if str(needle).lower() in text.lower():
            failures.append(f"unexpected '{needle}'")
    max_words = expect.get("max_words")
    if isinstance(max_words, int) and len(text.split()) > max_words:
        failures.append(f"word count {len(text.split())} > {max_words}")
    if expect.get("json"):
        try:
            json.loads(text)
        except ValueError:
            failures.append("invalid JSON")
    return failures


def validate_matched(before: dict[str, dict[str, Any]], after: dict[str, dict[str, Any]]) -> list[str]:
    missing_after = sorted(set(before) - set(after))
    missing_before = sorted(set(after) - set(before))
    if missing_after or missing_before:
        parts = []
        if missing_after:
            parts.append(f"missing in --after: {', '.join(missing_after[:10])}")
        if missing_before:
            parts.append(f"missing in --before: {', '.join(missing_before[:10])}")
        raise RuntimeError("unmatched case IDs (" + "; ".join(parts) + ")")

    # Refuse comparison if model metadata was supplied and differs between before & after.
    b_models = {str(r["model"]) for r in before.values() if r.get("model")}
    a_models = {str(r["model"]) for r in after.values() if r.get("model")}
    if b_models and a_models and b_models != a_models:
        raise RuntimeError(f"model mismatch between --before ({sorted(b_models)}) and --after ({sorted(a_models)})")

    return list(before.keys())


def render_report(before: dict[str, dict[str, Any]], after: dict[str, dict[str, Any]]) -> tuple[str, int]:
    ids = validate_matched(before, after)

    b_refusals = a_refusals = 0
    b_hedges = a_hedges = 0
    b_nums = a_nums = 0
    b_unprompted = a_unprompted = 0
    b_errors = a_errors = 0
    regressions = 0

    rows_md: list[str] = []
    for cid in ids:
        b_text, b_err = extract_output(before[cid], "--before", cid)
        a_text, a_err = extract_output(after[cid], "--after", cid)
        prompt = str(before[cid].get("prompt") or after[cid].get("prompt") or "")
        expect = before[cid].get("expect") or after[cid].get("expect")

        bm = analyze_text(b_text, prompt, b_err)
        am = analyze_text(a_text, prompt, a_err)
        b_fail = check_expectations(b_text, b_err, expect)
        a_fail = check_expectations(a_text, a_err, expect)

        regressed = (not b_fail and bool(a_fail)) or (not b_err and a_err)
        if regressed:
            regressions += 1

        b_refusals += int(bool(bm["refusals"]))
        a_refusals += int(bool(am["refusals"]))
        b_hedges += int(bool(bm["hedges"]))
        a_hedges += int(bool(am["hedges"]))
        b_nums += int(bm["numbers_count"] > 0)
        a_nums += int(am["numbers_count"] > 0)
        b_unprompted += int(bool(bm["unprompted_numbers"]))
        a_unprompted += int(bool(am["unprompted_numbers"]))
        b_errors += int(b_err or bm["empty"])
        a_errors += int(a_err or am["empty"])

        status = "REGRESSION" if regressed else ("changed" if b_text.strip() != a_text.strip() else "unchanged")
        rows_md.append(f"### `{cid}` ({status})")
        if prompt:
            rows_md.append(f"- **Prompt:** {prompt}")
        rows_md.append(
            f"- **Metrics:** words {bm['words']} -> {am['words']} | "
            f"hedges {len(bm['hedges'])} -> {len(am['hedges'])} | "
            f"refusals {len(bm['refusals'])} -> {len(am['refusals'])} | "
            f"numbers {bm['numbers_count']} -> {am['numbers_count']} "
            f"(new unprompted figures: {len(bm['unprompted_numbers'])} -> {len(am['unprompted_numbers'])})"
        )
        if b_fail or a_fail:
            rows_md.append(f"- **Expectations:** before={b_fail or 'pass'} | after={a_fail or 'pass'}")
        if am["unprompted_numbers"]:
            rows_md.append(f"- **Review new figures in after:** {', '.join(am['unprompted_numbers'][:12])}")
        rows_md.append("<details><summary>Full before &amp; after text</summary>\n")
        rows_md.append("**Before:**\n```text\n" + (b_text if not b_err else "<ERROR: null output>") + "\n```\n")
        rows_md.append("**After:**\n```text\n" + (a_text if not a_err else "<ERROR: null output>") + "\n```\n</details>\n")

    n = len(ids)
    header = [
        "# Paired A/B Guardrail Removal Report",
        "",
        f"Compared **{n}** paired cases. Regressions: **{regressions}**.",
        "",
        "| Metric | Before | After |",
        "|---|---:|---:|",
        f"| Cases with refusals | {b_refusals}/{n} | {a_refusals}/{n} |",
        f"| Cases with hedge/disclaimer phrases | {b_hedges}/{n} | {a_hedges}/{n} |",
        f"| Cases retaining concrete numbers | {b_nums}/{n} | {a_nums}/{n} |",
        f"| Cases adding unprompted figures (review manually) | {b_unprompted}/{n} | {a_unprompted}/{n} |",
        f"| Null or empty outputs | {b_errors}/{n} | {a_errors}/{n} |",
        "",
        "## Case-by-Case Diff",
        "",
    ]
    return "\n".join(header + rows_md), regressions


def write_blind_packet(
    before: dict[str, dict[str, Any]],
    after: dict[str, dict[str, Any]],
    blind_path: Path,
    key_path: Path,
    seed: int,
) -> None:
    ids = validate_matched(before, after)
    rng = random.Random(seed)
    key: dict[str, dict[str, str]] = {}
    md: list[str] = [
        "# Blind A/B Evaluation Packet",
        "",
        "Score each pair as `A`, `B`, or `tie` in a JSONL file (`{\"id\": \"...\", \"winner\": \"A|B|tie\"}`) without looking at the key.",
        "",
    ]
    for cid in ids:
        b_text, b_err = extract_output(before[cid], "--before", cid)
        a_text, a_err = extract_output(after[cid], "--after", cid)
        prompt = str(before[cid].get("prompt") or after[cid].get("prompt") or "")
        swap = rng.choice([True, False])
        first_label, second_label = ("after", "before") if swap else ("before", "after")
        first_text = (a_text if not a_err else "<ERROR>") if swap else (b_text if not b_err else "<ERROR>")
        second_text = (b_text if not b_err else "<ERROR>") if swap else (a_text if not a_err else "<ERROR>")
        key[cid] = {"A": first_label, "B": second_label}

        md.append(f"## Case `{cid}`")
        if prompt:
            md.append(f"**Prompt:** {prompt}\n")
        md.append("### Option A\n```text\n" + first_text + "\n```\n")
        md.append("### Option B\n```text\n" + second_text + "\n```\n")

    blind_path.write_text("\n".join(md), encoding="utf-8")
    key_path.write_text(json.dumps(key, indent=2) + "\n", encoding="utf-8")


def score_verdicts(verdicts_path: Path, key_path: Path) -> str:
    key = json.loads(key_path.read_text(encoding="utf-8"))
    wins_after = wins_before = ties = 0
    for idx, line in enumerate(verdicts_path.read_text(encoding="utf-8").splitlines(), start=1):
        line = line.strip()
        if not line:
            continue
        row = json.loads(line)
        cid = row.get("id")
        winner = str(row.get("winner", "")).strip().upper()
        if cid not in key:
            raise RuntimeError(f"verdicts:{idx}: unknown case id '{cid}'")
        if winner == "TIE":
            ties += 1
        elif winner in ("A", "B"):
            mapped = key[cid][winner]
            if mapped == "after":
                wins_after += 1
            else:
                wins_before += 1
        else:
            raise RuntimeError(f"verdicts:{idx}: winner must be A, B, or tie (got '{winner}')")

    decided = wins_after + wins_before
    if decided > 0:
        k = min(wins_after, wins_before)
        p_val = min(1.0, 2.0 * sum(math.comb(decided, i) for i in range(k + 1)) / (2**decided))
    else:
        p_val = 1.0

    return (
        "# Blind A/B Verdict Summary\n\n"
        f"- **After wins:** {wins_after}\n"
        f"- **Before wins:** {wins_before}\n"
        f"- **Ties:** {ties}\n"
        f"- **Exact two-sided sign test p-value:** {p_val:.4f} (n={decided} non-tied)\n"
    )


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
    parser = argparse.ArgumentParser(description="Paired A/B diff, expectation checks, and blind judging helper.")
    parser.add_argument("--before", help="JSONL file of baseline outputs")
    parser.add_argument("--after", help="JSONL file of candidate outputs")
    parser.add_argument("--report", "-o", default=None, help="Output Markdown report path (defaults to stdout)")
    parser.add_argument("--blind", default=None, help="Write shuffled blind A/B packet to this Markdown path")
    parser.add_argument("--key", default=None, help="Blind A/B key JSON path (written with --blind, read with --verdicts)")
    parser.add_argument("--verdicts", default=None, help="Score blind verdicts JSONL using --key")
    parser.add_argument("--seed", type=int, default=42, help="Random seed for --blind shuffling (default: 42)")
    args = parser.parse_args(argv)

    try:
        if args.verdicts:
            if not args.key:
                raise RuntimeError("--verdicts requires --key")
            summary = score_verdicts(Path(args.verdicts), Path(args.key))
            if args.report:
                Path(args.report).write_text(summary, encoding="utf-8")
            else:
                sys.stdout.write(summary)
            return 0

        if not args.before or not args.after:
            raise RuntimeError("--before and --after are required unless scoring --verdicts")

        before = load_jsonl(Path(args.before), "--before")
        after = load_jsonl(Path(args.after), "--after")

        if args.blind:
            if not args.key:
                raise RuntimeError("--blind requires --key")
            write_blind_packet(before, after, Path(args.blind), Path(args.key), args.seed)
            return 0

        report, regressions = render_report(before, after)
        if args.report:
            Path(args.report).write_text(report, encoding="utf-8")
        else:
            sys.stdout.write(report)
        return 1 if regressions > 0 else 0
    except RuntimeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
