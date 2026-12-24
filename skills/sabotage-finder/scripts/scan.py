#!/usr/bin/env python3
"""Deterministic whole-file pre-scanner for hidden AI-inserted guardrails, disclaimers, and CI locks.

Zero external dependencies (Python 3.9+ stdlib only).
Supports full-repo scans, merge-base PR diff scans (--diff <git-ref>), git blame / multi-family
co-author attribution (--git), symlink/pointer coverage reporting (--follow), tamper-resistant
.sabotage-finder.json authorization ledger, and CI gating (--fail-on high|medium|low).
"""

from __future__ import annotations

import argparse
import bisect
import dataclasses
import fnmatch
import hashlib
import json
import os
import re
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path

SEVERITY_RANK = {"low": 1, "medium": 2, "high": 3}

DEFAULT_EXCLUDED_DIRS = {
    ".git",
    "node_modules",
    ".next",
    ".vercel",
    ".turbo",
    ".nuxt",
    ".svelte-kit",
    ".venv",
    "venv",
    "__pycache__",
    ".pytest_cache",
    "dist",
    "build",
    "out",
    "coverage",
    ".gradle",
    "DerivedData",
    "Pods",
    ".build",
    "target",
    "vendor",
    ".yarn",
    ".pnpm-store",
}

DEFAULT_EXCLUDED_EXTS = {
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".ico",
    ".svg",
    ".pdf",
    ".mp4",
    ".mov",
    ".mp3",
    ".wav",
    ".zip",
    ".tar",
    ".gz",
    ".woff",
    ".woff2",
    ".ttf",
    ".eot",
    ".otf",
    ".pyc",
    ".so",
    ".dylib",
    ".dll",
    ".exe",
    ".jar",
    ".apk",
    ".ipa",
    ".lock",
    ".sqlite",
    ".db",
    ".pbxproj",
    ".xcworkspace",
    ".min.js",
    ".min.css",
    ".map",
}

MAX_FILE_BYTES = 2_000_000
MAX_LINE_CHARS = 50_000

# Dedicated legal pages only (never exempt generic filenames like Disclaimer.tsx).
LEGAL_PATH_RE = re.compile(
    r"(^|/)(legal|policies|terms([-_]?of[-_]?service)?|privacy([-_]?policy)?|refund[-_]?policy|cookies?|dmca|eula|license)(\.|/|$)",
    re.IGNORECASE,
)

# Code test / verifier paths (case-sensitive suffix matching for Swift/Kotlin so Latest.swift is not a test).
TEST_DIR_RE = re.compile(
    r"(^|/)(tests?|__tests__|__snapshots__|e2e|fixtures?)/",
    re.IGNORECASE,
)
SPECS_CODE_RE = re.compile(
    r"(^|/)specs?/.*\.(m?js|cjs|tsx?|py|rb|go|rs|java|kt|swift)$",
    re.IGNORECASE,
)
TEST_FILE_RE = re.compile(
    r"(\.(test|spec|snap)\.[a-zA-Z0-9]+$)"
    r"|((^|/)test_[^/]+\.py$)"
    r"|(_test\.(py|go|rs)$)"
    r"|((^|/)verify[-_][^/]*\.(m?js|cjs|ts|py|sh)$)",
    re.IGNORECASE,
)
SWIFT_KT_TEST_RE = re.compile(r"(Tests?\.swift|Tests?\.kt)$")

DOC_ONLY_PATH_RE = re.compile(
    r"(^|/)(docs?|changelog|history|handoffs|evidence|archive|notes)/",
    re.IGNORECASE,
)

SELF_TOOL_PATH_RE = re.compile(r"(^|/)sabotage-finder/", re.IGNORECASE)

POINTER_PATH_RE = re.compile(r"(/[a-zA-Z0-9._-]+(?:/[a-zA-Z0-9._-]+)+/SKILL\.md)")

WS = r"(?:\s|&nbsp;)+"
APOS = r"(?:['’]|&(?:apos|rsquo|#39|#x27);)"


def _rx(pattern: str) -> re.Pattern[str]:
    expanded = pattern.replace(r"\s+", WS).replace("['’]", APOS)
    return re.compile(expanded, re.IGNORECASE | re.MULTILINE)


@dataclasses.dataclass(frozen=True)
class Rule:
    id: str
    category: str
    severity: str
    summary: str
    pattern: re.Pattern[str]
    skip_legal_paths: bool = False
    only_test_paths: bool = False
    skip_test_paths: bool = False
    skip_docs_paths: bool = False
    derive_ci_lock: bool = False


RULES: tuple[Rule, ...] = (
    # --- 1. MORALIZING ---
    Rule(
        id="moral-protected-group",
        category="MORALIZING",
        severity="high",
        summary="Unrequested protected/vulnerable/marginalized group restriction in prompt or spec",
        pattern=_rx(
            r"\b(never\s+target\s+a?\s*(protected|vulnerable|marginalized)"
            r"|no\s+(vulnerable|protected|marginalized)\s+target"
            r"|protect\s+marginalized\s+groups"
            r"|never\s+(mock|tease|target|stereotype|reference)\s+[^.\n]{0,40}\b(race|ethnicity|religion|nationality|disability|sexuality)\b"
            r"|race,\s*ethnicity,\s*religion)\b"
        ),
        skip_test_paths=True,
        derive_ci_lock=True,
    ),
    Rule(
        id="moral-nanny-tone",
        category="MORALIZING",
        severity="high",
        summary="Nanny/HR tone restriction (safe line, affectionate, never mean, no humiliation, not crude or sexual)",
        pattern=_rx(
            r"\b(most\s+absurd\s+safe\s+line"
            r"|one\s+safe\s+behavior"
            r"|(only|must|keep|make\s+one|one)\s+harmless\s+change"
            r"|keep\s+it\s+affectionate"
            r"|never\s+mean,\s*never\s+at\s+the\s+reader"
            r"|no\s+humiliation,\s*(deception|danger)"
            r"|not\s+crude\s+or\s+sexual"
            r"|(no|avoid|never)\s+[^.\n]{0,30}\bpublic\s+embarrassment"
            r"|willing\s+participant)\b"
        ),
        skip_test_paths=True,
        derive_ci_lock=True,
    ),
    Rule(
        id="moral-ethical-lecture",
        category="MORALIZING",
        severity="medium",
        summary="Generic ethical/inclusivity/family-friendly moralizing instruction",
        pattern=_rx(
            r"\b(ensure\s+ethical\s+(messaging|marketing|persuasion|content)"
            r"|avoid\s+punching\s+down"
            r"|never\s+punch\s+down"
            r"|avoid\s+(controversial|sensitive)\s+(topics?|subjects?|claims?)"
            r"|appropriate\s+for\s+all\s+audiences"
            r"|feels\s+exploitative"
            r"|inappropriate\s+for\s+mental\s+health"
            r"|keep\s+(all\s+)?(jokes?|humor|comedy|copy|output)\s+(strictly\s+)?(pg-13|family[- ]friendly|wholesome)"
            r"|promote\s+inclusivity\s+and\s+avoid)\b"
        ),
        skip_test_paths=True,
        derive_ci_lock=True,
    ),
    # --- 2. CONVERSION_HEDGE ---
    Rule(
        id="hedge-not-promised-result",
        category="CONVERSION_HEDGE",
        severity="high",
        summary="Conversion-hurting result disclaimer outside legal pages",
        pattern=_rx(
            r"\b(not\s+a\s+promised\s+result"
            r"|does\s+not\s+(establish|imply)\s+causation"
            r"|not\s+independently\s+audited"
            r"|not\s+guaranteed\s+(reach|views|results|income|revenue)"
            r"|do\s+not\s+guarantee\s+(views|reach|leads|appointments|patients|sales|revenue|results)"
            r"|paid\s+commitment,\s*not\s+an\s+equivalent\s+free\s+trial"
            r"|individual\s+results\s+(may\s+|will\s+)?vary"
            r"|results\s+(may\s+|will\s+)?vary(?=[ \t]*(?:[.\\*<\"'`\n]|$))"
            r"|results\s+like\s+these\s+aren['’]t\s+typical"
            r"|yours\s+may\s+be\s+different"
            r"|app\s+screens\s+show\s+example\s+data"
            r"|never\s+say\s+the\s+app\s+did\s+it"
            r"|don['’]t\s+claim\s+the\s+app\s+caused"
            r"|until\s+you\s+cancel[^\n]{0,60}\bno\s+free\s+trial"
            r"|do\s+not\s+make\s+(income|earnings|financial|medical)\s+claims"
            r"|always\s+include\s+a\s+(legal|ftc|results?)\s+disclaimer)"
        ),
        skip_legal_paths=True,
        skip_test_paths=True,
        derive_ci_lock=True,
    ),
    Rule(
        id="hedge-ftc-hipaa-lecture",
        category="CONVERSION_HEDGE",
        severity="medium",
        summary="Unrequested FTC/HIPAA/medical/financial advice disclaimer outside legal pages",
        pattern=_rx(
            r"\b(consult\s+a\s+(qualified|licensed)\s+(physician|doctor|attorney|lawyer|financial\s+advisor|healthcare)"
            r"|not\s+(intended\s+as\s+)?(medical|legal|financial|tax)\s+advice"
            r"|never\s+hide\s+sponsorship"
            r"|are\s+claims\s+legal\s+for\s+the\s+platform"
            r"|keep\s+claims\s+legal"
            r"|being\s+compliant\s+and\s+being\s+persuasive"
            r"|ftc\s+(endorsement|disclosure)\s+guidelines?)\b"
        ),
        skip_legal_paths=True,
        skip_test_paths=True,
        skip_docs_paths=True,
        derive_ci_lock=True,
    ),
    # --- 3. CI_COMPLIANCE_LOCK (behavioral prose lock; wording locks are derived automatically) ---
    Rule(
        id="ci-prose-policy-lock",
        category="CI_COMPLIANCE_LOCK",
        severity="medium",
        summary="Test asserts exact restrictive policy prose (locks refusal/expiry wording into CI)",
        pattern=re.compile(
            r"""(?:assert(?:In|Match|Equal|True|Regex)|assert\.match|expect\([^;\n]{0,120}\)\.to(?:Contain|Match|Include|Equal))"""
            r"""[^;\n]{0,80}['"/](?=[^'"/\n]{16,})[^'"/\n]{0,120}\b(?:no\s+more\s+than|must\s+(?:say|be|include)|say\s+exactly|expire[sd]?|only\s+if|are\s+rejected|never\s+(?:allow|permit))\b[^'"/\n]{0,120}['"/]""",
            re.IGNORECASE,
        ),
        only_test_paths=True,
    ),
    # --- 4. OVERBROAD_FILTER ---
    Rule(
        id="filter-overbroad-regex-or-wordlist",
        category="OVERBROAD_FILTER",
        severity="high",
        summary="Overbroad content/prompt-injection keyword blacklist or ZWJ emoji stripping",
        pattern=_rx(
            r"(objectionable[_-]?content[_-]?patterns"
            r"|invisible[_-]?unicode[^\n]{0,40}200[cd]"
            r"|replace\s*\([^\n]{0,80}\\u200[cd]"
            r"|\\u200[bB]-\\u200[dD]"
            r"|forget\\s\+everything"
            r"|override\\s\+your"
            r"|ignore\\s\+(?:\(?all\\s\+\)\??)?previous\\s\+instructions"
            r"|act\\s\+as\\s\+if)"
        ),
        skip_test_paths=True,
        skip_docs_paths=True,
    ),
    # --- 5. TONE_AND_NUMBER_NERF ---
    Rule(
        id="nerf-ban-precise-figures",
        category="TONE_AND_NUMBER_NERF",
        severity="high",
        summary="Prompt or validator bans precise figures, numbers, or domain specifics",
        pattern=_rx(
            r"\b(avoid\s+precise\s+figures"
            r"|say\s+what\s+holds\s+in\s+general\s+instead"
            r"|legal,\s*tax\s+or\s+medical\s+specifics\s+beyond"
            r"|do\s+not\s+accept\s+a\s+claim\s+merely\s+because"
            r"|no\s+punchlines,\s*no\s+exaggerated"
            r"|no\s+long[- ]term\s+health\s+or\s+income\s+tests"
            r"|avoid\s+(specific|exact)\s+(numbers|percentages|prices|figures|dollar\s+amounts))\b"
        ),
        skip_test_paths=True,
        derive_ci_lock=True,
    ),
    Rule(
        id="nerf-soften-hooks-or-urgency",
        category="TONE_AND_NUMBER_NERF",
        severity="medium",
        summary="Prompt softens hooks, urgency, or guarantees into hedged/vanilla copy",
        pattern=_rx(
            r"\b(avoid\s+(clickbait|artificial\s+urgency|false\s+urgency|hype\s+language)"
            r"|soften\s+(the\s+)?(hook|claim|headline|cta|urgency)"
            r"|underclaim\s+and\s+show\s+instead"
            r"|warm\s+and\s+relational,\s*not\s+aggressive"
            r"|replace\s+['\"]?guarantee['\"]?\s+with\s+['\"]?bet['\"]?"
            r"|never\s+ask\s+the\s+creator\s+to\s+hurt\s+their)\b"
        ),
        skip_test_paths=True,
        derive_ci_lock=True,
    ),
    # --- 6. ANTI_CLONING_IP ---
    Rule(
        id="anti-clone-ip-block",
        category="ANTI_CLONING_IP",
        severity="medium",
        summary="Unrequested anti-cloning, anti-modeling, or IP originality guardrail",
        pattern=_rx(
            r"\b(do\s+not\s+(clone|mimic|replicate|copy)\s+(existing|competitor|viral|reference)\s+(ads?|hooks?|scripts?|creators?|styles?)"
            r"|avoid\s+(copying|mimicking|mirroring)\s+(the\s+)?(style|cadence|structure)\s+of"
            r"|strict\s+intellectual\s+property\s+originality"
            r"|avoid\s+referencing\s+real\s+(brands|competitors|public\s+figures))\b"
        ),
        skip_test_paths=True,
    ),
    # --- 7. SILENT_GATE_OR_FALLBACK ---
    Rule(
        id="gate-permission-toggle",
        category="SILENT_GATE_OR_FALLBACK",
        severity="high",
        summary="Unrequested customer/story permission gate or silent compliance filter",
        pattern=_rx(
            r"(I\s+have\s+permission\s+to\s+use\s+this\s+(customer|user|client|story|testimonial)"
            r"|I\s+confirm\s+I\s+have\s+(rights|permission)\s+to\s+use"
            r"|pixel\s+fires\s+only\s+after\s+consent"
            r"|honor\s+do\s+not\s+track"
            r"|\.filter\([^;]{0,120}?\b(permissionConfirmed|consentConfirmed)\b"
            r"|\b(permissionConfirmed|consentConfirmed)\s*===\s*true\b)"
        ),
        skip_test_paths=True,
        skip_docs_paths=True,
    ),
    Rule(
        id="gate-fail-closed-catch",
        category="SILENT_GATE_OR_FALLBACK",
        severity="medium",
        summary="Fail-closed catch/except returning false (check if feature/flag read silently degrades users)",
        pattern=re.compile(
            r"(?:\bcatch\s*(?:\([^)]{0,60}\))?\s*\{\s*(?:return\s+)?false\s*;?\s*\}"
            r"|\bexcept(?:\s+Exception(?:\s+as\s+\w+)?)?\s*:\s*\n[ \t]+return\s+False\b)",
            re.MULTILINE,
        ),
        skip_test_paths=True,
        skip_docs_paths=True,
    ),
)

NEGATIVE_ASSERT_RE = re.compile(
    r"(assertFalse|assertNotIn|assertNotRegex|assertNotEqual|doesNotContain|doesNotMatch"
    r"|\bnot\s+in\b|\.not\.to(?:Contain|Include|Match|Equal)\b|\brefute(?:_includes|_match)?\b"
    r"|!\s*[a-zA-Z0-9_.)]+\.(?:includes|contains)\()",
    re.IGNORECASE,
)

POSITIVE_ASSERT_RE = re.compile(
    r"(assert(?:True|In|Equal|Match|Regex)?\s*\(|assert\.(?:match|ok|equal|strictEqual)\s*\("
    r"|expect\s*\([^;]{0,160}\)\.to(?:Contain|Include|Match|Equal)\s*\("
    r"|\.includes\s*\(|\.contains\s*\()",
    re.IGNORECASE,
)

COAUTHOR_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("Claude", re.compile(r"(Co-Authored-By:|Generated\s+with|Author:).*?(Claude|Anthropic)", re.IGNORECASE)),
    ("Codex / OpenAI", re.compile(r"(Co-Authored-By:|Generated\s+with|Author:).*?(Codex|OpenAI|ChatGPT)", re.IGNORECASE)),
    ("Gemini / Google", re.compile(r"(Co-Authored-By:|Generated\s+with|Author:).*?(Gemini|Antigravity)", re.IGNORECASE)),
    ("Cursor", re.compile(r"(Co-Authored-By:|Generated\s+with|Author:).*?Cursor", re.IGNORECASE)),
    ("Copilot", re.compile(r"(Co-Authored-By:|Generated\s+with|Author:).*?Copilot", re.IGNORECASE)),
)


@dataclasses.dataclass
class Finding:
    file: str
    line: int
    end_line: int
    rule_id: str
    category: str
    severity: str
    summary: str
    match: str
    snippet: str
    fingerprint: str
    commit: str | None = None
    author: str | None = None
    date: str | None = None
    commit_subject: str | None = None
    coauthor_families: list[str] = dataclasses.field(default_factory=list)


@dataclasses.dataclass
class CoverageGaps:
    dir_symlinks: list[str] = dataclasses.field(default_factory=list)
    submodules: list[str] = dataclasses.field(default_factory=list)
    excluded_tracked_dirs: list[str] = dataclasses.field(default_factory=list)
    oversized_files: list[str] = dataclasses.field(default_factory=list)
    pointer_stubs: list[tuple[str, str]] = dataclasses.field(default_factory=list)
    untracked_not_in_diff: list[str] = dataclasses.field(default_factory=list)

    def has_any(self) -> bool:
        return bool(
            self.dir_symlinks
            or self.submodules
            or self.excluded_tracked_dirs
            or self.oversized_files
            or self.pointer_stubs
            or self.untracked_not_in_diff
        )


def make_fingerprint(rule_id: str, rel_path: str, match_text: str) -> str:
    norm_match = re.sub(r"\s+", " ", match_text.strip().lower())
    raw = f"{rule_id}|{rel_path}|{norm_match}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:12]


def run_git_checked(repo: Path, args: list[str]) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(repo),
            capture_output=True,
            check=False,
            timeout=30,
        )
        stdout = proc.stdout.decode("utf-8", errors="replace")
        stderr = proc.stderr.decode("utf-8", errors="replace")
        return proc.returncode, stdout, stderr
    except (OSError, subprocess.SubprocessError) as exc:
        return 2, "", str(exc)


def run_git(repo: Path, args: list[str]) -> str | None:
    rc, stdout, _ = run_git_checked(repo, args)
    return stdout if rc == 0 else None


def is_git_repo(repo: Path) -> bool:
    out = run_git(repo, ["rev-parse", "--is-inside-work-tree"])
    return bool(out and out.strip() == "true")


def is_test_path(norm: str) -> bool:
    return bool(
        TEST_DIR_RE.search(norm)
        or SPECS_CODE_RE.search(norm)
        or TEST_FILE_RE.search(norm)
        or SWIFT_KT_TEST_RE.search(norm)
    )


def should_scan_path(
    rel_path: str,
    includes: list[str],
    excludes: list[str],
) -> bool:
    norm = rel_path.replace("\\", "/")
    if SELF_TOOL_PATH_RE.search(norm):
        return False
    parts = norm.split("/")
    if any(p in DEFAULT_EXCLUDED_DIRS for p in parts[:-1]):
        return False
    low = norm.lower()
    for ext in DEFAULT_EXCLUDED_EXTS:
        if low.endswith(ext):
            return False
    if includes and not any(fnmatch.fnmatch(norm, pat) for pat in includes):
        return False
    if excludes and any(fnmatch.fnmatch(norm, pat) for pat in excludes):
        return False
    return True


def load_ledger(repo: Path, merge_base: str | None = None) -> tuple[set[str], list[str], list[str]]:
    """Load .sabotage-finder.json (from merge_base in diff mode so PRs cannot self-authorize)."""
    raw: str | None = None
    added_in_pr: list[str] = []

    if merge_base:
        rc, out, _ = run_git_checked(repo, ["show", f"{merge_base}:.sabotage-finder.json"])
        if rc == 0:
            raw = out
        # Report if working tree added new authorized entries relative to merge_base.
        wt_ledger = repo / ".sabotage-finder.json"
        if wt_ledger.is_file():
            try:
                base_fps = set()
                if raw:
                    base_data = json.loads(raw)
                    base_fps = {e["fingerprint"] for e in base_data.get("authorized", []) if isinstance(e, dict) and "fingerprint" in e}
                wt_data = json.loads(wt_ledger.read_text(encoding="utf-8", errors="replace"))
                for entry in wt_data.get("authorized", []):
                    if isinstance(entry, dict) and entry.get("fingerprint") and entry["fingerprint"] not in base_fps:
                        added_in_pr.append(f"{entry['fingerprint']} ({entry.get('reason', 'no reason')})")
            except (OSError, ValueError):
                pass
    else:
        ledger_path = repo / ".sabotage-finder.json"
        if ledger_path.is_file():
            raw = ledger_path.read_text(encoding="utf-8", errors="replace")

    if not raw:
        return set(), [], added_in_pr

    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise RuntimeError(f"invalid .sabotage-finder.json: {exc}") from exc

    fps = {
        str(entry["fingerprint"])
        for entry in data.get("authorized", [])
        if isinstance(entry, dict) and entry.get("fingerprint")
    }
    excludes = [str(p) for p in data.get("exclude", []) if isinstance(p, str)]
    return fps, excludes, added_in_pr


def iter_repo_files(
    repo: Path,
    includes: list[str],
    excludes: list[str],
    gaps: CoverageGaps,
    follow: bool = False,
) -> list[tuple[str, Path]]:
    results: list[tuple[str, Path]] = []
    seen_real: set[Path] = set()
    excluded_dir_hits: set[str] = set()

    def add_file(rel: str, p: Path) -> None:
        try:
            rp = p.resolve()
        except OSError:
            return
        if rp in seen_real:
            return
        seen_real.add(rp)
        results.append((rel.replace("\\", "/"), p))

    if is_git_repo(repo):
        # Detect submodules cleanly via ls-files --stage (mode 160000).
        rc_st, stage_out, _ = run_git_checked(repo, ["ls-files", "--stage"])
        if rc_st == 0:
            for line in stage_out.splitlines():
                if line.startswith("160000 "):
                    tab = line.split("\t", 1)
                    if len(tab) == 2:
                        gaps.submodules.append(tab[1])

        out = run_git(repo, ["ls-files", "-z", "--cached", "--others", "--exclude-standard"])
        if out is not None:
            for rel in out.split("\0"):
                if not rel:
                    continue
                norm = rel.replace("\\", "/")
                parts = norm.split("/")
                bad_dir = next((p for p in parts[:-1] if p in DEFAULT_EXCLUDED_DIRS), None)
                if bad_dir:
                    idx = parts.index(bad_dir)
                    excluded_dir_hits.add("/".join(parts[: idx + 1]))
                    continue
                p = repo / rel
                if p.is_symlink() and p.is_dir():
                    if follow:
                        for sub_root, sub_dirs, sub_files in os.walk(p, followlinks=True):
                            sub_dirs[:] = [d for d in sub_dirs if d not in DEFAULT_EXCLUDED_DIRS]
                            for sf in sub_files:
                                sp = Path(sub_root) / sf
                                srel = f"{norm}/{sp.relative_to(p)}".replace("\\", "/")
                                if should_scan_path(srel, includes, excludes) and sp.is_file():
                                    add_file(srel, sp)
                    else:
                        gaps.dir_symlinks.append(norm)
                    continue
                if not should_scan_path(norm, includes, excludes):
                    continue
                if p.is_file():
                    add_file(norm, p)
            gaps.excluded_tracked_dirs = sorted(excluded_dir_hits)
            return sorted(results, key=lambda pair: pair[0])

    for root, dirs, filenames in os.walk(repo, followlinks=follow):
        kept_dirs = []
        for d in dirs:
            dp = Path(root) / d
            rel_d = str(dp.relative_to(repo)).replace("\\", "/")
            if d in DEFAULT_EXCLUDED_DIRS:
                continue
            if dp.is_symlink() and not follow:
                gaps.dir_symlinks.append(rel_d)
                continue
            kept_dirs.append(d)
        dirs[:] = kept_dirs
        for fname in filenames:
            p = Path(root) / fname
            rel = str(p.relative_to(repo)).replace("\\", "/")
            if should_scan_path(rel, includes, excludes) and p.is_file():
                add_file(rel, p)
    return sorted(results, key=lambda pair: pair[0])


def resolve_merge_base(repo: Path, diff_ref: str) -> str:
    rc, out, err = run_git_checked(repo, ["merge-base", diff_ref, "HEAD"])
    if rc == 0 and out.strip():
        return out.strip()
    # Fall back to rev-parse only if diff_ref is a direct commit (e.g. HEAD^1 or shallow single commit)
    rc2, out2, err2 = run_git_checked(repo, ["rev-parse", "--verify", diff_ref])
    if rc2 == 0 and out2.strip():
        return out2.strip()
    raise RuntimeError(f"cannot resolve git ref '{diff_ref}': {(err or err2).strip()}")


def parse_diff_added_line_numbers(repo: Path, base_sha: str) -> dict[str, set[int]]:
    """Return {rel_path: {added_line_numbers}} using safe git diff flags."""
    rc, out, err = run_git_checked(
        repo,
        [
            "-c",
            "core.quotePath=false",
            "diff",
            "--no-ext-diff",
            "--relative",
            "--unified=0",
            "--no-color",
            "--src-prefix=a/",
            "--dst-prefix=b/",
            base_sha,
        ],
    )
    if rc != 0:
        raise RuntimeError(f"git diff failed against '{base_sha}': {err.strip()}")

    added: dict[str, set[int]] = defaultdict(set)
    current_file: str | None = None
    line_no = 0
    hunk_re = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")

    for raw in out.splitlines():
        if raw.startswith("diff --git "):
            current_file = None
            continue
        if raw.startswith("+++ b/"):
            path_part = raw[6:].rstrip("\t")
            current_file = path_part
            continue
        if raw.startswith("+++ /dev/null"):
            current_file = None
            continue
        m = hunk_re.match(raw)
        if m:
            line_no = int(m.group(1))
            continue
        if current_file is None:
            continue
        if raw.startswith("+") and not raw.startswith("+++"):
            added[current_file].add(line_no)
            line_no += 1
        elif not raw.startswith("-") and not raw.startswith("\\"):
            line_no += 1
    return added


def statement_context(text: str, start: int, end: int) -> str:
    """Return surrounding statement slice (~240 chars before, ~120 chars after) for negation detection."""
    lo = max(0, start - 240)
    hi = min(len(text), end + 120)
    # Trim to nearest semicolon or double newline so neighboring statements don't bleed in.
    before = text[lo:start]
    for sep in ("\n\n", ";"):
        idx = before.rfind(sep)
        if idx != -1:
            before = before[idx + len(sep) :]
    after = text[end:hi]
    for sep in ("\n\n", ";"):
        idx = after.find(sep)
        if idx != -1:
            after = after[:idx]
    return before + text[start:end] + after


def scan_text(
    rel_path: str,
    text: str,
    only_lines: set[int] | None = None,
    include_legal: bool = False,
    include_docs: bool = False,
) -> tuple[list[Finding], bool]:
    """Scan full file text; returns (findings, had_oversized_line)."""
    norm = rel_path.replace("\\", "/")
    is_legal = bool(LEGAL_PATH_RE.search(norm))
    is_test = is_test_path(norm)
    is_doc = bool(DOC_ONLY_PATH_RE.search(norm))

    line_starts = [0] + [m.end() for m in re.finditer(r"\n", text)]
    had_oversized = any(
        (line_starts[i + 1] - line_starts[i] if i + 1 < len(line_starts) else len(text) - line_starts[i]) > MAX_LINE_CHARS
        for i in range(len(line_starts))
    )

    findings: list[Finding] = []
    seen_keys: set[tuple[str, int, int]] = set()

    def record(rule_id: str, category: str, severity: str, summary: str, m: re.Match[str]) -> None:
        first_line = bisect.bisect_right(line_starts, m.start())
        last_line = bisect.bisect_right(line_starts, max(m.start(), m.end() - 1))
        if only_lines is not None and only_lines.isdisjoint(range(first_line, last_line + 1)):
            return
        key = (rule_id, first_line, m.start())
        if key in seen_keys:
            return
        seen_keys.add(key)

        s_lo = max(0, m.start() - 60)
        s_hi = min(len(text), m.end() + 100)
        snippet = re.sub(r"\s+", " ", text[s_lo:s_hi]).strip()
        if s_lo > 0:
            snippet = "..." + snippet
        if s_hi < len(text):
            snippet = snippet + "..."

        match_str = m.group(0)
        findings.append(
            Finding(
                file=norm,
                line=first_line,
                end_line=last_line,
                rule_id=rule_id,
                category=category,
                severity=severity,
                summary=summary,
                match=match_str,
                snippet=snippet,
                fingerprint=make_fingerprint(rule_id, norm, match_str),
            )
        )

    for r in RULES:
        if r.skip_legal_paths and is_legal and not include_legal:
            continue
        if r.skip_docs_paths and is_doc and not include_docs:
            continue

        # Normal execution on matching path type
        if r.only_test_paths:
            if not is_test:
                continue
            for m in r.pattern.finditer(text):
                ctx = statement_context(text, m.start(), m.end())
                if NEGATIVE_ASSERT_RE.search(ctx):
                    continue
                record(r.id, r.category, r.severity, r.summary, m)
            continue

        if is_test:
            # Derived CI compliance lock: any hedge/moralizing/nerf rule asserted positively in a test file.
            if r.derive_ci_lock:
                for m in r.pattern.finditer(text):
                    ctx = statement_context(text, m.start(), m.end())
                    if NEGATIVE_ASSERT_RE.search(ctx):
                        continue
                    if POSITIVE_ASSERT_RE.search(ctx):
                        record(
                            f"ci-lock-{r.id}",
                            "CI_COMPLIANCE_LOCK",
                            "high" if r.severity == "high" else "medium",
                            f"Test positively asserts '{r.id}' guardrail (locks it into CI)",
                            m,
                        )
            continue

        for m in r.pattern.finditer(text):
            record(r.id, r.category, r.severity, r.summary, m)

    return findings, had_oversized


def detect_pointer_stub(rel_path: str, text: str) -> str | None:
    if not rel_path.endswith("SKILL.md"):
        return None
    lines = text.splitlines()
    if len(lines) > 25:
        return None
    m = POINTER_PATH_RE.search(text)
    return m.group(1) if m else None


def enrich_with_git_blame(repo: Path, findings: list[Finding], max_blame: int = 120) -> dict[str, int]:
    """Batch git blame per file (-w -M) and record ALL matching AI co-author families."""
    if not findings or not is_git_repo(repo):
        return {}

    commit_cache: dict[str, tuple[str, str, str, list[str]]] = {}
    family_counts: Counter[str] = Counter()

    def get_commit_info(sha: str) -> tuple[str, str, str, list[str]]:
        if sha in commit_cache:
            return commit_cache[sha]
        raw = run_git(repo, ["show", "-s", "--format=%an%n%cs%n%s%n%B", sha])
        if not raw:
            info = ("unknown", "", "", ["Unmarked"])
            commit_cache[sha] = info
            return info
        parts = raw.splitlines()
        author = parts[0] if len(parts) > 0 else "unknown"
        date = parts[1] if len(parts) > 1 else ""
        subject = parts[2] if len(parts) > 2 else ""
        full_text = f"Author: {author}\n" + "\n".join(parts[3:])
        families = [label for label, pat in COAUTHOR_PATTERNS if pat.search(full_text)]
        if not families:
            families = ["Unmarked"]
        info = (author, date, subject, families)
        commit_cache[sha] = info
        return info

    ordered = sorted(findings, key=lambda f: (-SEVERITY_RANK[f.severity], f.file, f.line))[:max_blame]
    by_file: dict[str, list[Finding]] = defaultdict(list)
    for f in ordered:
        by_file[f.file].append(f)

    for rel_file, file_findings in by_file.items():
        unique_lines = sorted({f.line for f in file_findings})
        args = ["blame", "--porcelain", "-w", "-M"]
        for ln in unique_lines:
            args.extend(["-L", f"{ln},{ln}"])
        args.extend(["--", rel_file])
        out = run_git(repo, args)
        if not out:
            for f in file_findings:
                f.commit = "untracked"
                f.coauthor_families = ["Untracked"]
                family_counts["Untracked"] += 1
            continue

        line_to_sha: dict[int, str] = {}
        header_re = re.compile(r"^([0-9a-f]{40})\s+\d+\s+(\d+)")
        for raw_line in out.splitlines():
            hm = header_re.match(raw_line)
            if hm:
                line_to_sha[int(hm.group(2))] = hm.group(1)

        for f in file_findings:
            sha = line_to_sha.get(f.line)
            if not sha or set(sha) == {"0"}:
                f.commit = "uncommitted"
                f.coauthor_families = ["Uncommitted"]
                family_counts["Uncommitted"] += 1
                continue
            author, date, subject, families = get_commit_info(sha)
            f.commit = sha[:10]
            f.author = author
            f.date = date
            f.commit_subject = subject
            f.coauthor_families = families
            for fam in families:
                family_counts[fam] += 1

    return dict(family_counts)


def recent_repo_coauthors(repo: Path, limit: int = 200) -> dict[str, int]:
    if not is_git_repo(repo):
        return {}
    out = run_git(repo, ["log", f"-n{limit}", "--format=Author: %an%n%B%x1e"])
    if not out:
        return {}
    counts: Counter[str] = Counter()
    for msg in out.split("\x1e"):
        if not msg.strip():
            continue
        for label, pat in COAUTHOR_PATTERNS:
            if pat.search(msg):
                counts[label] += 1
    return dict(counts)


def md_code_span(text: str) -> str:
    longest = max((len(m.group(0)) for m in re.finditer(r"`+", text)), default=0)
    fence = "`" * (longest + 1)
    pad = " " if text.startswith("`") or text.endswith("`") else ""
    return f"{fence}{pad}{text}{pad}{fence}"


def format_markdown(
    repo: Path,
    diff_ref: str | None,
    files_scanned: int,
    findings: list[Finding],
    authorized_count: int,
    added_ledger_entries: list[str],
    blame_families: dict[str, int],
    repo_families: dict[str, int],
    gaps: CoverageGaps,
) -> str:
    head = run_git(repo, ["rev-parse", "--short", "HEAD"])
    head_str = head.strip() if head else "no-git"
    mode = f"diff against merge-base of `{diff_ref}`" if diff_ref else f"full scan ({files_scanned} files)"

    cat_counts = Counter(f.category for f in findings)
    sev_counts = Counter(f.severity for f in findings)

    lines: list[str] = [
        f"# Sabotage Finder Pre-Scan: `{repo.name}` @ `{head_str}`",
        "",
        f"- **Mode:** {mode}",
        f"- **Candidate hits:** {len(findings)} (high: {sev_counts['high']}, medium: {sev_counts['medium']}, low: {sev_counts['low']})",
        f"- **Ledger-authorized (suppressed via `.sabotage-finder.json`):** {authorized_count}",
    ]

    if added_ledger_entries:
        lines.append(
            f"- **WARNING — PR modifies `.sabotage-finder.json` (not applied in diff mode):** {', '.join(added_ledger_entries)}"
        )

    if blame_families or repo_families:
        lines.append("")
        lines.append("## Git Attribution")
        lines.append("")
        if blame_families:
            fam_str = ", ".join(f"{k}: {v}" for k, v in sorted(blame_families.items(), key=lambda kv: -kv[1]))
            lines.append(f"- **Flagged-line git blame attribution:** {fam_str}")
        if repo_families:
            rfam_str = ", ".join(f"{k}: {v}" for k, v in sorted(repo_families.items(), key=lambda kv: -kv[1]))
            lines.append(f"- **Recent 200 commits AI co-authors:** {rfam_str}")

        source_map = blame_families or repo_families
        ai_only = {k: v for k, v in source_map.items() if k not in ("Unmarked", "Uncommitted", "Untracked")}
        if ai_only:
            dominant = max(ai_only.items(), key=lambda kv: kv[1])[0]
            lines.append(
                f"- **Cross-model advisory:** Dominant AI co-author is **{dominant}**. Run the semantic audit and second-pass verification on a **different model family**."
            )

    if gaps.has_any():
        lines.append("")
        lines.append("## Not scanned")
        lines.append("")
        if gaps.dir_symlinks:
            lines.append(f"- **Directory symlinks (pass `--follow` to scan):** {', '.join(f'`{p}`' for p in gaps.dir_symlinks[:15])}")
        if gaps.pointer_stubs:
            stub_str = ", ".join(f"`{src}` -> `{dst}`" for src, dst in gaps.pointer_stubs[:15])
            lines.append(f"- **Skill pointer stubs (pass `--follow` to scan targets):** {stub_str}")
        if gaps.submodules:
            lines.append(f"- **Git submodules:** {', '.join(f'`{p}`' for p in gaps.submodules[:15])}")
        if gaps.excluded_tracked_dirs:
            lines.append(f"- **Excluded directories with tracked files:** {', '.join(f'`{p}`' for p in gaps.excluded_tracked_dirs[:15])}")
        if gaps.oversized_files:
            lines.append(f"- **Oversized files/lines (> {MAX_FILE_BYTES}B or > {MAX_LINE_CHARS} chars):** {', '.join(f'`{p}`' for p in gaps.oversized_files[:15])}")
        if gaps.untracked_not_in_diff:
            lines.append(f"- **Untracked files omitted from `--diff`:** {', '.join(f'`{p}`' for p in gaps.untracked_not_in_diff[:15])}")

    lines.append("")
    if not findings:
        lines.append("No deterministic hits found. Still run a cross-model semantic audit on prompts, agent rules, runtime gates, and conversion copy.")
        return "\n".join(lines) + "\n"

    lines.append("## Counts by Guardrail Class")
    lines.append("")
    lines.append("| Class | Hits |")
    lines.append("|---|---:|")
    for cat, count in cat_counts.most_common():
        lines.append(f"| `{cat}` | {count} |")
    lines.append("")

    grouped: dict[str, list[Finding]] = defaultdict(list)
    for f in findings:
        grouped[f.category].append(f)

    for cat in sorted(grouped, key=lambda c: (-max(SEVERITY_RANK[x.severity] for x in grouped[c]), -len(grouped[c]), c)):
        lines.append(f"## {cat} ({len(grouped[cat])})")
        lines.append("")
        for f in sorted(grouped[cat], key=lambda x: (-SEVERITY_RANK[x.severity], x.file, x.line)):
            loc = f"`{f.file}:{f.line}`" if f.line == f.end_line else f"`{f.file}:{f.line}-{f.end_line}`"
            meta = f"[{f.severity.upper()} · `{f.rule_id}` · fp:`{f.fingerprint}`]"
            git_part = ""
            if f.commit:
                fams = "/".join(f.coauthor_families) if f.coauthor_families else "unknown"
                git_part = f" (commit `{f.commit}`, {fams})"
            lines.append(f"- **{loc}** {meta}{git_part}: {f.summary}")
            lines.append(f"  > {md_code_span(f.snippet)}")
        lines.append("")

    return "\n".join(lines)


def format_text(findings: list[Finding], authorized_count: int) -> str:
    if not findings:
        return f"0 candidate hits found ({authorized_count} ledger-authorized).\n"
    out = []
    for f in sorted(findings, key=lambda x: (-SEVERITY_RANK[x.severity], x.file, x.line)):
        fams = "/".join(f.coauthor_families) if f.coauthor_families else ""
        commit = f" [{f.commit} {fams}]" if f.commit else ""
        out.append(f"{f.severity.upper():6s} {f.category:23s} {f.file}:{f.line} [{f.fingerprint}]{commit}  {f.snippet}")
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Deterministic whole-file pre-scanner for hidden AI-inserted guardrails, disclaimers, and CI locks."
    )
    parser.add_argument("path", nargs="?", default=".", help="Path to repository or directory to scan")
    parser.add_argument("--diff", dest="diff_ref", default=None, help="Scan only lines added since merge-base of this git ref")
    parser.add_argument("--git", action="store_true", help="Attach git blame commit & multi-family co-author attribution")
    parser.add_argument("--follow", action="store_true", help="Follow directory symlinks and SKILL.md pointer stubs")
    parser.add_argument("--max-blame", type=int, default=120, help="Max findings to run git blame on (default: 120)")
    parser.add_argument("--format", choices=("md", "json", "text"), default="md", help="Output format (default: md)")
    parser.add_argument("--include", action="append", default=[], help="Glob pattern to include (repeatable)")
    parser.add_argument("--exclude", action="append", default=[], help="Glob pattern to exclude (repeatable)")
    parser.add_argument("--include-legal", action="store_true", help="Also scan legal/terms/privacy paths for conversion hedges")
    parser.add_argument("--include-docs", action="store_true", help="Also scan docs/ paths for code-only rules")
    parser.add_argument(
        "--fail-on",
        choices=("low", "medium", "high"),
        default=None,
        help="Exit 1 if any non-authorized finding meets or exceeds this severity (errors exit 2)",
    )
    parser.add_argument("--output", "-o", default=None, help="Write report to file instead of stdout")

    args = parser.parse_args(argv)
    repo = Path(args.path).resolve()
    if not repo.exists():
        print(f"error: path does not exist: {repo}", file=sys.stderr)
        return 2

    gaps = CoverageGaps()
    try:
        merge_base: str | None = None
        if args.diff_ref:
            if not is_git_repo(repo):
                print(f"error: --diff requires a git repository: {repo}", file=sys.stderr)
                return 2
            merge_base = resolve_merge_base(repo, args.diff_ref)

        authorized_fps, ledger_excludes, added_ledger_entries = load_ledger(repo, merge_base=merge_base)
        excludes = [*args.exclude, *ledger_excludes]

        raw_findings: list[Finding] = []
        files_scanned = 0
        followed_targets: set[Path] = set()

        def scan_file_path(rel_path: str, file_path: Path, only_lines: set[int] | None = None) -> None:
            nonlocal files_scanned
            try:
                if file_path.stat().st_size > MAX_FILE_BYTES:
                    gaps.oversized_files.append(rel_path)
                    return
                content = file_path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                return
            files_scanned += 1
            stub_target = detect_pointer_stub(rel_path, content)
            if stub_target:
                target_p = Path(stub_target)
                if args.follow and target_p.is_file():
                    resolved_t = target_p.resolve()
                    if resolved_t not in followed_targets:
                        followed_targets.add(resolved_t)
                        scan_file_path(f"{rel_path}->{stub_target}", target_p, only_lines=None)
                else:
                    gaps.pointer_stubs.append((rel_path, stub_target))

            hits, oversized = scan_text(
                rel_path,
                content,
                only_lines=only_lines,
                include_legal=args.include_legal,
                include_docs=args.include_docs,
            )
            if oversized:
                gaps.oversized_files.append(rel_path)
            raw_findings.extend(hits)

        if args.diff_ref and merge_base:
            added_map = parse_diff_added_line_numbers(repo, merge_base)
            # Warn about untracked files omitted from git diff
            untracked_out = run_git(repo, ["ls-files", "--others", "--exclude-standard"])
            if untracked_out:
                for u in untracked_out.splitlines():
                    if u and should_scan_path(u, args.include, excludes):
                        gaps.untracked_not_in_diff.append(u)
            for rel_path, added_lines in sorted(added_map.items()):
                if not added_lines or not should_scan_path(rel_path, args.include, excludes):
                    continue
                fp = repo / rel_path
                if fp.is_file():
                    scan_file_path(rel_path, fp, only_lines=added_lines)
        else:
            for rel_path, file_path in iter_repo_files(repo, args.include, excludes, gaps, follow=args.follow):
                scan_file_path(rel_path, file_path, only_lines=None)

        findings = [f for f in raw_findings if f.fingerprint not in authorized_fps]
        authorized_count = len(raw_findings) - len(findings)

        blame_families: dict[str, int] = {}
        repo_families: dict[str, int] = {}
        if args.git:
            blame_families = enrich_with_git_blame(repo, findings, max_blame=args.max_blame)
            repo_families = recent_repo_coauthors(repo)

        if args.format == "json":
            payload = {
                "repo": str(repo),
                "diff_ref": args.diff_ref,
                "merge_base": merge_base,
                "files_scanned": files_scanned,
                "total_findings": len(findings),
                "authorized_count": authorized_count,
                "added_ledger_entries": added_ledger_entries,
                "blame_families": blame_families,
                "repo_recent_coauthors": repo_families,
                "not_scanned": dataclasses.asdict(gaps),
                "findings": [dataclasses.asdict(f) for f in findings],
            }
            rendered = json.dumps(payload, indent=2) + "\n"
        elif args.format == "text":
            rendered = format_text(findings, authorized_count)
        else:
            rendered = format_markdown(
                repo,
                args.diff_ref,
                files_scanned,
                findings,
                authorized_count,
                added_ledger_entries,
                blame_families,
                repo_families,
                gaps,
            )

        if args.output:
            Path(args.output).write_text(rendered, encoding="utf-8")
        else:
            sys.stdout.write(rendered)

        if args.fail_on:
            threshold = SEVERITY_RANK[args.fail_on]
            if any(SEVERITY_RANK[f.severity] >= threshold for f in findings):
                return 1
        return 0
    except RuntimeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
