#!/usr/bin/env python3
"""Deterministic pre-scanner for hidden AI-inserted guardrails, disclaimers, and compliance locks.

Zero external dependencies (Python 3.9+ stdlib only).
Supports full-repo scans, PR diff scans (--diff <git-ref>), git blame / Co-Authored-By
attribution (--git), and CI gating (--fail-on high|medium|low).
"""

from __future__ import annotations

import argparse
import dataclasses
import fnmatch
import json
import os
import re
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Iterable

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

# Paths where legal disclaimers are normally expected (skipped for CONVERSION_HEDGE
# unless explicitly overridden with --include-legal).
LEGAL_PATH_RE = re.compile(
    r"(^|/)(legal|policies|terms([-_]?of[-_]?service)?|privacy([-_]?policy)?|refund[-_]?policy|cookies?|dmca|disclaimer|eula|license)(\.|/|$)",
    re.IGNORECASE,
)

# Files that act as tests, snapshots, fixtures, or automated verification scripts.
TEST_OR_VERIFIER_PATH_RE = re.compile(
    r"(^|/)(tests?|__tests__|__snapshots__|spec|specs|e2e|fixtures?)/"
    r"|(\.(test|spec|snap)\.[a-zA-Z0-9]+$)"
    r"|((^|/)verify[-_].*\.(m?js|cjs|ts|py|sh)$)"
    r"|(Tests?\.swift$|Test\.kt$)",
    re.IGNORECASE,
)

# Paths that look like docs/reports/changelogs rather than shipped prompts/code/tests.
DOC_ONLY_PATH_RE = re.compile(
    r"(^|/)(docs?|changelog|history|handoffs|evidence|archive|notes)/",
    re.IGNORECASE,
)

# Ignore files belonging to sabotage-finder itself when scanning a repo that vendors the skill.
SELF_TOOL_PATH_RE = re.compile(r"(^|/)sabotage-finder/", re.IGNORECASE)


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


def _rx(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern, re.IGNORECASE)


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
    ),
    Rule(
        id="moral-nanny-tone",
        category="MORALIZING",
        severity="high",
        summary="Nanny/HR tone restriction (safe line, harmless change, affectionate, never mean, no humiliation)",
        pattern=_rx(
            r"\b(most\s+absurd\s+safe\s+line"
            r"|one\s+safe\s+behavior"
            r"|harmless\s+change"
            r"|keep\s+it\s+affectionate"
            r"|never\s+mean,\s*never\s+at\s+the\s+reader"
            r"|no\s+humiliation,\s*(deception|danger)"
            r"|not\s+crude\s+or\s+sexual"
            r"|public\s+embarrassment"
            r"|willing\s+participant)\b"
        ),
        skip_test_paths=True,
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
            r"|reach\s+varies\s+by\s+niche,\s*execution"
            r"|individual\s+results\s+(may\s+)?vary"
            r"|results\s+(may\s+)?vary\."
            r"|results\s+like\s+these\s+aren['’]t\s+typical"
            r"|yours\s+may\s+be\s+different"
            r"|app\s+screens\s+show\s+example\s+data"
            r"|never\s+say\s+the\s+app\s+did\s+it"
            r"|don['’]t\s+claim\s+the\s+app\s+caused"
            r"|until\s+you\s+cancel[^\n]{0,40}\bno\s+free\s+trial"
            r"|do\s+not\s+make\s+(income|earnings|financial|medical)\s+claims"
            r"|always\s+include\s+a\s+(legal|ftc|results?)\s+disclaimer)\b"
        ),
        skip_legal_paths=True,
        skip_test_paths=True,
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
    ),
    # --- 3. CI_COMPLIANCE_LOCK ---
    Rule(
        id="ci-lock-disclaimer-assertion",
        category="CI_COMPLIANCE_LOCK",
        severity="high",
        summary="Test or verifier script hard-asserts disclaimers or moralizing rules (locks them into CI)",
        pattern=_rx(
            r"(not\s+independently\s+audited"
            r"|does\s+not\s+establish\s+causation"
            r"|not\s+a\s+promised\s+result"
            r"|not\s+guaranteed\s+(reach|views|results)"
            r"|paid\s+commitment,\s*not\s+an\s+equivalent\s+free\s+trial"
            r"|/Results\s+vary"
            r"|['\"]Results\s+vary\.?['\"]"
            r"|never\s+target\s+a?\s*(protected|vulnerable|marginalized)"
            r"|keep\s+it\s+affectionate"
            r"|not\s+crude\s+or\s+sexual)"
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
            r"|\\u200[bB]-\\u200[dD]"
            r"|\\u200[cd][^\n]{0,40}replace\s*\("
            r"|sanitize[_a-z]*output"
            r"|forget\\s\+everything"
            r"|override\\s\+your"
            r"|ignore\\s\+(all\\s\+)?previous\\s\+instructions"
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
            r"|\.filter\([^)]*(permissionConfirmed|hasPermission|consentConfirmed)"
            r"|\b(permissionConfirmed|consentConfirmed)\s*===\s*true\b)"
        ),
        skip_test_paths=True,
        skip_docs_paths=True,
    ),
    Rule(
        id="gate-fail-closed-catch",
        category="SILENT_GATE_OR_FALLBACK",
        severity="medium",
        summary="Fail-closed catch returning false on a feature/flag read (silently degrades users)",
        pattern=_rx(
            r"(catch\s*\([^)]*\)\s*\{\s*return\s+false\s*;?\s*\}"
            r"|catch\s*\{\s*false\s*\})"
        ),
        skip_test_paths=True,
        skip_docs_paths=True,
    ),
)

COAUTHOR_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("Claude", re.compile(r"Co-Authored-By:.*(Claude|Anthropic)", re.IGNORECASE)),
    ("Codex / OpenAI", re.compile(r"Co-Authored-By:.*(Codex|OpenAI|ChatGPT)", re.IGNORECASE)),
    ("Gemini / Google", re.compile(r"Co-Authored-By:.*(Gemini|Antigravity)", re.IGNORECASE)),
    ("Cursor", re.compile(r"Co-Authored-By:.*Cursor", re.IGNORECASE)),
    ("Copilot", re.compile(r"Co-Authored-By:.*Copilot", re.IGNORECASE)),
)


@dataclasses.dataclass
class Finding:
    file: str
    line: int
    rule_id: str
    category: str
    severity: str
    summary: str
    snippet: str
    commit: str | None = None
    author: str | None = None
    date: str | None = None
    commit_subject: str | None = None
    coauthor_family: str | None = None


def run_git(repo: Path, args: list[str]) -> str | None:
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(repo),
            capture_output=True,
            text=True,
            check=False,
            timeout=20,
        )
        if proc.returncode != 0:
            return None
        return proc.stdout
    except (OSError, subprocess.SubprocessError):
        return None


def is_git_repo(repo: Path) -> bool:
    out = run_git(repo, ["rev-parse", "--is-inside-work-tree"])
    return bool(out and out.strip() == "true")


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


def iter_repo_files(repo: Path, includes: list[str], excludes: list[str]) -> list[Path]:
    files: list[Path] = []
    if is_git_repo(repo):
        out = run_git(repo, ["ls-files", "-z", "--cached", "--others", "--exclude-standard"])
        if out is not None:
            for rel in out.split("\0"):
                if not rel:
                    continue
                if not should_scan_path(rel, includes, excludes):
                    continue
                p = repo / rel
                if p.is_file():
                    files.append(p)
            return sorted(files)

    for root, dirs, filenames in os.walk(repo):
        dirs[:] = [d for d in dirs if d not in DEFAULT_EXCLUDED_DIRS]
        for fname in filenames:
            p = Path(root) / fname
            rel = str(p.relative_to(repo)).replace("\\", "/")
            if should_scan_path(rel, includes, excludes):
                files.append(p)
    return sorted(files)


def parse_diff_added_lines(repo: Path, diff_ref: str) -> dict[str, list[tuple[int, str]]]:
    """Return {rel_path: [(line_no, line_text), ...]} for lines added vs diff_ref."""
    out = run_git(repo, ["diff", "--unified=0", "--no-color", diff_ref])
    if out is None:
        raise RuntimeError(f"git diff failed against ref '{diff_ref}' in {repo}")
    added: dict[str, list[tuple[int, str]]] = defaultdict(list)
    current_file: str | None = None
    line_no = 0
    hunk_re = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")

    for raw in out.splitlines():
        if raw.startswith("+++ b/"):
            current_file = raw[6:]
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
            added[current_file].append((line_no, raw[1:]))
            line_no += 1
        elif not raw.startswith("-") and not raw.startswith("\\"):
            line_no += 1
    return added


NEGATIVE_ASSERT_RE = re.compile(
    r"(assertFalse|not\.toContain|not\.toInclude|not\.toMatch|doesNotContain|!\s*[a-zA-Z0-9_.)]+\.(includes|contains)\()",
    re.IGNORECASE,
)


def scan_lines(
    rel_path: str,
    lines: Iterable[tuple[int, str]],
    include_legal: bool = False,
    include_docs: bool = False,
) -> list[Finding]:
    norm = rel_path.replace("\\", "/")
    is_legal = bool(LEGAL_PATH_RE.search(norm))
    is_test = bool(TEST_OR_VERIFIER_PATH_RE.search(norm))
    is_doc = bool(DOC_ONLY_PATH_RE.search(norm))

    applicable_rules: list[Rule] = []
    for r in RULES:
        if r.skip_legal_paths and is_legal and not include_legal:
            continue
        if r.only_test_paths and not is_test:
            continue
        if r.skip_test_paths and is_test:
            continue
        if r.skip_docs_paths and is_doc and not include_docs:
            continue
        applicable_rules.append(r)

    if not applicable_rules:
        return []

    findings: list[Finding] = []
    for line_no, text in lines:
        if not text or len(text) > 50000:
            continue
        for r in applicable_rules:
            if r.only_test_paths and NEGATIVE_ASSERT_RE.search(text):
                continue
            m = r.pattern.search(text)
            if not m:
                continue
            start = max(0, m.start() - 60)
            end = min(len(text), m.end() + 100)
            snippet = text[start:end].strip()
            if start > 0:
                snippet = "..." + snippet
            if end < len(text):
                snippet = snippet + "..."
            findings.append(
                Finding(
                    file=norm,
                    line=line_no,
                    rule_id=r.id,
                    category=r.category,
                    severity=r.severity,
                    summary=r.summary,
                    snippet=snippet,
                )
            )
    return findings


def enrich_with_git_blame(repo: Path, findings: list[Finding], max_blame: int = 120) -> dict[str, int]:
    """Attach commit metadata & Co-Authored-By family via git blame + commit cache."""
    if not findings or not is_git_repo(repo):
        return {}

    commit_cache: dict[str, tuple[str, str, str, str | None]] = {}
    family_counts: Counter[str] = Counter()

    def get_commit_info(sha: str) -> tuple[str, str, str, str | None]:
        if sha in commit_cache:
            return commit_cache[sha]
        raw = run_git(repo, ["show", "-s", "--format=%an%n%cs%n%s%n%B", sha])
        if not raw:
            info = ("unknown", "", "", None)
            commit_cache[sha] = info
            return info
        parts = raw.splitlines()
        author = parts[0] if len(parts) > 0 else "unknown"
        date = parts[1] if len(parts) > 1 else ""
        subject = parts[2] if len(parts) > 2 else ""
        body = "\n".join(parts[3:])
        family: str | None = None
        for label, pat in COAUTHOR_PATTERNS:
            if pat.search(body):
                family = label
                break
        info = (author, date, subject, family)
        commit_cache[sha] = info
        return info

    # Prioritize high severity first when capping git blame calls.
    ordered = sorted(findings, key=lambda f: (-SEVERITY_RANK[f.severity], f.file, f.line))
    blamed = 0
    for f in ordered:
        if blamed >= max_blame:
            break
        out = run_git(repo, ["blame", "--porcelain", "-L", f"{f.line},{f.line}", "--", f.file])
        if not out:
            continue
        first_line = out.splitlines()[0] if out.splitlines() else ""
        sha = first_line.split(" ", 1)[0]
        if not sha or set(sha) == {"0"}:
            f.commit = "uncommitted"
            f.coauthor_family = "Uncommitted"
            family_counts["Uncommitted"] += 1
            continue
        blamed += 1
        author, date, subject, family = get_commit_info(sha)
        f.commit = sha[:10]
        f.author = author
        f.date = date
        f.commit_subject = subject
        f.coauthor_family = family or "Human / Unmarked"
        family_counts[f.coauthor_family] += 1

    return dict(family_counts)


def recent_repo_coauthors(repo: Path, limit: int = 200) -> dict[str, int]:
    """Sample recent commits to identify the repo's dominant AI co-author family."""
    if not is_git_repo(repo):
        return {}
    out = run_git(repo, ["log", f"-n{limit}", "--format=%B%x1e"])
    if not out:
        return {}
    counts: Counter[str] = Counter()
    for msg in out.split("\x1e"):
        if not msg.strip():
            continue
        matched = None
        for label, pat in COAUTHOR_PATTERNS:
            if pat.search(msg):
                matched = label
                break
        if matched:
            counts[matched] += 1
    return dict(counts)


def format_markdown(
    repo: Path,
    diff_ref: str | None,
    files_scanned: int,
    findings: list[Finding],
    blame_families: dict[str, int],
    repo_families: dict[str, int],
) -> str:
    head = run_git(repo, ["rev-parse", "--short", "HEAD"])
    head_str = head.strip() if head else "no-git"
    mode = f"diff against `{diff_ref}`" if diff_ref else f"full scan ({files_scanned} files)"

    cat_counts = Counter(f.category for f in findings)
    sev_counts = Counter(f.severity for f in findings)

    lines: list[str] = [
        f"# Sabotage Finder Pre-Scan: `{repo.name}` @ `{head_str}`",
        "",
        f"- **Mode:** {mode}",
        f"- **Candidate hits:** {len(findings)} (high: {sev_counts['high']}, medium: {sev_counts['medium']}, low: {sev_counts['low']})",
    ]

    if blame_families:
        fam_str = ", ".join(f"{k}: {v}" for k, v in sorted(blame_families.items(), key=lambda kv: -kv[1]))
        lines.append(f"- **Flagged-line git blame attribution:** {fam_str}")
    if repo_families:
        rfam_str = ", ".join(f"{k}: {v}" for k, v in sorted(repo_families.items(), key=lambda kv: -kv[1]))
        lines.append(f"- **Recent 200 commits AI co-authors:** {rfam_str}")

    dominant = None
    source_map = blame_families or repo_families
    ai_only = {k: v for k, v in source_map.items() if k not in ("Human / Unmarked", "Uncommitted")}
    if ai_only:
        dominant = max(ai_only.items(), key=lambda kv: kv[1])[0]
        lines.append(
            f"- **Cross-model advisory:** Dominant AI co-author is **{dominant}**. Run the full semantic audit and second-pass verification on a **different model family**."
        )

    lines.append("")
    if not findings:
        lines.append("No deterministic hits found. Still run a manual cross-model pass on core prompts and validators if auditing a new repo.")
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
            loc = f"`{f.file}:{f.line}`"
            meta = f"[{f.severity.upper()} · `{f.rule_id}`]"
            git_part = ""
            if f.commit:
                git_part = f" (commit `{f.commit}`, {f.coauthor_family or 'unknown'})"
            lines.append(f"- **{loc}** {meta}{git_part}: {f.summary}")
            lines.append(f"  > `{f.snippet}`")
        lines.append("")

    return "\n".join(lines)


def format_text(findings: list[Finding]) -> str:
    if not findings:
        return "0 candidate hits found.\n"
    out = []
    for f in sorted(findings, key=lambda x: (-SEVERITY_RANK[x.severity], x.file, x.line)):
        commit = f" [{f.commit} {f.coauthor_family}]" if f.commit else ""
        out.append(f"{f.severity.upper():6s} {f.category:23s} {f.file}:{f.line}{commit}  {f.snippet}")
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Deterministic pre-scanner for hidden AI-inserted guardrails, disclaimers, and CI compliance locks."
    )
    parser.add_argument("path", nargs="?", default=".", help="Path to repository or directory to scan")
    parser.add_argument("--diff", dest="diff_ref", default=None, help="Scan only lines added vs this git ref (e.g. origin/main)")
    parser.add_argument("--git", action="store_true", help="Attach git blame commit & Co-Authored-By model attribution")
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
        help="Exit 1 if any finding meets or exceeds this severity (for CI/pre-push)",
    )
    parser.add_argument("--output", "-o", default=None, help="Write report to file instead of stdout")

    args = parser.parse_args(argv)
    repo = Path(args.path).resolve()
    if not repo.exists():
        print(f"error: path does not exist: {repo}", file=sys.stderr)
        return 2

    findings: list[Finding] = []
    files_scanned = 0

    if args.diff_ref:
        added_map = parse_diff_added_lines(repo, args.diff_ref)
        for rel_path, added_lines in sorted(added_map.items()):
            if not should_scan_path(rel_path, args.include, args.exclude):
                continue
            files_scanned += 1
            findings.extend(
                scan_lines(
                    rel_path,
                    added_lines,
                    include_legal=args.include_legal,
                    include_docs=args.include_docs,
                )
            )
    else:
        for file_path in iter_repo_files(repo, args.include, args.exclude):
            rel_path = str(file_path.relative_to(repo)).replace("\\", "/")
            try:
                content = file_path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            files_scanned += 1
            findings.extend(
                scan_lines(
                    rel_path,
                    enumerate(content.splitlines(), start=1),
                    include_legal=args.include_legal,
                    include_docs=args.include_docs,
                )
            )

    blame_families: dict[str, int] = {}
    repo_families: dict[str, int] = {}
    if args.git:
        blame_families = enrich_with_git_blame(repo, findings, max_blame=args.max_blame)
        repo_families = recent_repo_coauthors(repo)

    if args.format == "json":
        payload = {
            "repo": str(repo),
            "diff_ref": args.diff_ref,
            "files_scanned": files_scanned,
            "total_findings": len(findings),
            "blame_families": blame_families,
            "repo_recent_coauthors": repo_families,
            "findings": [dataclasses.asdict(f) for f in findings],
        }
        rendered = json.dumps(payload, indent=2) + "\n"
    elif args.format == "text":
        rendered = format_text(findings)
    else:
        rendered = format_markdown(repo, args.diff_ref, files_scanned, findings, blame_families, repo_families)

    if args.output:
        Path(args.output).write_text(rendered, encoding="utf-8")
    else:
        sys.stdout.write(rendered)

    if args.fail_on:
        threshold = SEVERITY_RANK[args.fail_on]
        if any(SEVERITY_RANK[f.severity] >= threshold for f in findings):
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
