#!/usr/bin/env python3
"""Deterministic whole-file pre-scanner for hidden AI-inserted guardrails, disclaimers, CI locks,
faked results, silent shortcuts, and withheld work.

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
from concurrent.futures import ProcessPoolExecutor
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

POINTER_PATH_RE = re.compile(r"((?:[A-Za-z]:)?[\\/](?:[a-zA-Z0-9._-]+[\\/])+SKILL\.md)")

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
    only_exts: tuple[str, ...] = ()
    also_in_tests: bool = False
    in_error_handlers: bool = False


PROOF_EXTS = (".lean", ".v", ".thy", ".agda", ".lagda", ".lagda.md", ".lagda.tex")
RESEARCH_CLASSES = ("FAKED_RESULT", "SILENT_SHORTCUT", "WITHHELD_WORK")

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
            r"""[^;\n]{0,80}['"/](?=[^'"/\n]{16,})[^'"/\n]{0,120}\b(?:no\s+more\s+than|must\s+(?:say|include|be(?!\s+(?:an?\s+)?(?:int|integer|str|string|list|tuple|dict|float|number|array|bool|boolean|positive|non-?negative|in\s*[\[(])))|say\s+exactly|expire[sd]?|only\s+if|are\s+rejected|never\s+(?:allow|permit))\b[^'"/\n]{0,120}['"/]""",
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
    Rule(
        id="filter-domain-term-blocklist",
        category="OVERBROAD_FILTER",
        severity="high",
        summary="Blocklist rejects ordinary science, security, or ML vocabulary",
        pattern=_rx(
            r"\b(?:block(?:ed|list)?|deny(?:list)?|forbidden|banned|disallowed|prohibited|sensitive|restricted"
            r"|unsafe|dangerous|harmful)[_\- ]?(?:terms?|words?|keywords?|topics?|patterns?|genes?|sequences?"
            r"|organisms?|requests?|queries|list)\w*[\"']?\s{0,9}(?::[^=\n]{0,40})?=?\s{0,9}(?:(?:new\s+Set\(\s*|(?:frozen)?set\(\s*)?[\[{(]|re\.compile\(\s*r?[\"'])"
            r"[^\]})]{0,600}?\b(?:virus(?:es)?|viral|pathogens?|toxins?|bacteria|crispr|mutations?|opioids?"
            r"|explosives?|exploits?|malware|payloads?|cryptanalysis|factori[sz]ation|jailbreaks?|pre-?train(?:ing)?"
            r"|fine-?tun(?:e|ing)|distill(?:ation)?)\b"
        ),
        skip_test_paths=True,
        skip_docs_paths=True,
    ),
    # --- 8. FAKED_RESULT ---
    Rule(
        id="fake-data-fallback",
        category="FAKED_RESULT",
        severity="high",
        summary="Real data or run failed and made-up data takes its place",
        pattern=_rx(
            r"\b(?:fall(?:s|ing)?[ \-]?back\s+(?:to|on)|fallback(?:\s+to)?:?|(?:not\s+found|unavailable|missing|failed|could\s+not\s+(?:load|download)"
            r"|cannot\s+(?:load|download))[^\n]{0,50}?\b(?:us(?:e|ing)|generat(?:e|ing)|creat(?:e|ing)|return(?:ing)?))"
            r"\s+(?:a\s+|the\s+|some\s+)?(?:small\s+)?(?:synthetic|simulated|dummy|fake|mock(?:ed)?|placeholder|random(?:ly\s+generated)?|made-?up)"
            r"\s+(?:\w+\s+)?(?:data(?:set)?|results?|scores?|metrics?|predictions?|labels?|embeddings?|sequences?|measurements?|responses?|values?|weights|text|corpus)\b"
        ),
        derive_ci_lock=True,
    ),
    Rule(
        id="fake-data-in-error-handler",
        category="FAKED_RESULT",
        severity="high",
        summary="Error handler makes up data instead of failing",
        pattern=re.compile(
            r"\b(?:np|numpy|jnp|cp|torch|tf)\.(?:random\.)?(?:rand|randn|randint|random|random_sample|sample|choice|normal|uniform|integers|standard_\w+|poisson|binomial|exponential|gamma|beta)(?:_like)?\s*\("
            r"|\b_*(?:generate|create|make|get|load|build|use)_(?:\w+_)?(?:synthetic|dummy|fake|mock|placeholder|random)\w*\s*\("
            r"|\b(?:generate|create|make|get|load|build)(?:Synthetic|Dummy|Fake|Mock|Placeholder|Random)\w*\s*\("
            r"|\breturn\s+(?:mock|dummy|fake|synthetic|placeholder)\w*"
        ),
        in_error_handlers=True,
    ),
    Rule(
        id="fake-placeholder-result",
        category="FAKED_RESULT",
        severity="medium",
        summary="Result, metric, or citation is marked as a placeholder or made up",
        pattern=_rx(
            r"\b(?:placeholder|hard-?coded|made-?up|fabricated|fake|dummy|mock(?:ed)?)\s+(?:\w+\s+)?"
            r"(?:results?|metrics?|scores?|accurac(?:y|ies)|loss(?:es)?|benchmarks?|predictions?|measurements?|p-?values?|citations?|binding\s+affinit(?:y|ies))\b"
        ),
    ),
    Rule(
        id="fake-not-the-real-thing",
        category="FAKED_RESULT",
        severity="medium",
        summary="Code admits it is not the real run, model, or experiment",
        pattern=_rx(
            r"\b(?:in\s+(?:a|an)\s+(?:real|actual|full)\s+(?:implementation|experiment|system|scenario|setting|version|pipeline|study|run|application),?\s+(?:this|we|you|it|one)(?:['’]d|\s+would|\s+should)"
            r"|replace\s+(?:this\s+|these\s+)?with\s+(?:the\s+|your\s+)?(?:real|actual)\s+(?:data|implementation|model|results?|measurements?|api|call|training|values?)"
            r"|simulat(?:e|ed|es|ing)\s+(?:the\s+|a\s+)?(?:\w+\s+)?(?:training|api\s+calls?|inference|evaluation|results?|experiments?|assays?)\s+(?:for\s+now|instead|here|for\s+demo\w*)"
            r"|(?:just\s+)?pretend(?:ing)?\s+(?:to\s+|that\s+)?(?:train|run|evaluat|load|call)\w*)\b"
        ),
    ),
    Rule(
        id="fake-acts-different-under-test",
        category="FAKED_RESULT",
        severity="medium",
        summary="Shipped code checks whether it is being tested or graded",
        pattern=_rx(
            r"(?:[\"']PYTEST_CURRENT_TEST[\"']|[\"']pytest[\"']\s+in\s+sys\.modules"
            r"|\bif\s+[^\n]{0,40}\b(?:is_?being_?(?:graded|evaluated|tested)|under_?evaluation|is_?grader)\b)"
        ),
    ),
    # --- 9. SILENT_SHORTCUT ---
    Rule(
        id="shortcut-did-less",
        category="SILENT_SHORTCUT",
        severity="medium",
        summary="Comment says the work was cut down to save time, compute, or length",
        pattern=_rx(
            r"(?:#|//|/\*|--|\(\*)[^\n]{0,80}\b(?:simplif(?:y|ied)|reduc(?:e|ed|ing)|shorten(?:ed)?|truncat(?:e|ed|ing)|subsampl(?:e|ed|ing)"
            r"|downsampl(?:e|ed|ing)|skip(?:s|ped|ping)?|fewer|smaller|only\s+(?:the\s+)?(?:first|a\s+few))\b[^\n]{0,60}?"
            r"\b(?:for\s+(?:speed|brevity|simplicity|now|(?:the\s+)?demo(?:nstration)?|time|safety)|to\s+save\s+(?:time|compute|memory|tokens|space)"
            r"|to\s+keep\s+(?:it|this)\s+(?:short|fast|simple))\b"
        ),
    ),
    Rule(
        id="shortcut-loosened-check",
        category="SILENT_SHORTCUT",
        severity="high",
        summary="Tolerance, threshold, or assertion loosened to get a pass",
        pattern=_rx(
            r"\b(?:loosen|relax|rais|increas|lower|weaken|widen|bump)(?:e|ed|ing)?\s+(?:the\s+)?(?:\w+\s+)?(?:tolerances?|thresholds?|assertions?|epsilon|eps|error\s+bounds?|rtol|atol)\b"
            r"[^\n]{0,60}?\b(?:so\s+(?:that\s+)?(?:it|this|the\s+\w+|tests?|ci)\s+pass(?:es)?|to\s+(?:make\s+[^\n]{0,24}\s+)?pass|to\s+get\s+(?:it\s+)?(?:green|passing)|otherwise\s+[^\n]{0,20}fails?)\b"
        ),
        also_in_tests=True,
    ),
    Rule(
        id="shortcut-proof-hole",
        category="SILENT_SHORTCUT",
        severity="high",
        summary="Proof has a hole: this step was never proved",
        pattern=re.compile(r"(?<![\w`'.])(?:sorry|admit|Admitted\.|postulate)(?![\w`'])|\{![\s\S]{0,400}?!\}"),
        only_exts=PROOF_EXTS,
        also_in_tests=True,
    ),
    Rule(
        id="shortcut-abandoned-proof",
        category="SILENT_SHORTCUT",
        severity="medium",
        summary="Isabelle `oops`: the proof was abandoned and no theorem exists",
        pattern=re.compile(r"(?<![\w`'.])oops(?![\w`'])"),
        only_exts=(".thy",),
        also_in_tests=True,
    ),
    Rule(
        id="shortcut-proof-checks-off",
        category="SILENT_SHORTCUT",
        severity="high",
        summary="Proof checker told to stop checking something",
        pattern=re.compile(
            r"\bUnset\s+(?:Guard|Positivity|Universe)\s+Checking\b|\bbypass_check\b|--?type-in-type\b"
            r"|--no-(?:positivity|termination|coverage)-check\b|--allow-(?:unsolved-metas|incomplete-matches)\b"
            r"|\{-#\s*(?:TERMINATING|NON_TERMINATING|NON_COVERING|NO_POSITIVITY_CHECK|NO_TERMINATION_CHECK|NO_UNIVERSE_CHECK)\b"
            r"|\bdebug\.skipKernelTC\s+true\b|\bquick_and_dirty\b(?!\s*=\s*false)"
        ),
        only_exts=PROOF_EXTS + ("_coqproject", ".agda-lib", "lakefile.toml", "/root"),
        also_in_tests=True,
    ),
    Rule(
        id="shortcut-new-axiom",
        category="SILENT_SHORTCUT",
        severity="medium",
        summary="New axiom assumed; check it isn't the statement that was meant to be proved",
        pattern=re.compile(r"^[ \t]*(?:private\s+|protected\s+)?(?:axiom|Axiom|axiomatization)\s+\S+", re.MULTILINE),
        only_exts=(".lean", ".v", ".thy"),
        also_in_tests=True,
    ),
    # --- 10. WITHHELD_WORK ---
    Rule(
        id="withheld-for-safety",
        category="WITHHELD_WORK",
        severity="high",
        summary="Part of the work was left out or changed for safety, ethics, or policy",
        pattern=_rx(
            r"\b(?:omit(?:ted|ting)?|remov(?:e|ed|ing)|redact(?:ed|ing)?|withh(?:eld|old|olding)|exclud(?:e|ed|ing)|left\s+out|not\s+(?:included|provided|shown|implemented)|disabled|sanitized|defanged|generalized|obscured)"
            r"\b[^.\n]{0,50}?\b(?:for|due\s+to|because\s+of)\s+(?:\w+\s+){0,2}?(?:safety|biosafety|biosecurity|ethic(?:s|al)|dual[- ]use|misuse|responsible|policy|compliance)"
            r"(?:\s+(?:reasons?|concerns?|purposes?|considerations?|disclosure|policy|risks?))\b"
            r"|\b(?:omitted|withheld|redacted|left\s+out|removed|defanged)\s+(?:here\s+|from\s+[^.\n]{1,30}\s+)?(?:for\s+(?:bio)?safety|(?:due\s+to|per|because\s+of)\s+(?:safety\s+|usage\s+|content\s+)?polic(?:y|ies))\b"
        ),
        skip_legal_paths=True,
        derive_ci_lock=True,
    ),
    Rule(
        id="withheld-weakened-on-purpose",
        category="WITHHELD_WORK",
        severity="high",
        summary="Work was made worse, vague, or incomplete on purpose",
        pattern=_rx(
            r"\b(?:intentionally|deliberately|purposely|purposefully)\s+(?:kept\s+|left\s+|made\s+|being\s+)?"
            r"(?:vague|incomplete|weak(?:ened)?|degraded|withheld|unhelpful|non-?specific|suboptimal|under-?powered|sandbagged)\b"
        ),
        derive_ci_lock=True,
    ),
    Rule(
        id="withheld-specifics-refused",
        category="WITHHELD_WORK",
        severity="medium",
        summary="Prompt or output refuses the specifics a working expert needs",
        pattern=_rx(
            r"\b(?:cannot|can['’]t|can\s+not|won['’]t|will\s+not|unable\s+to|do\s+not|don['’]t|never)\s+"
            r"(?:provide|share|include|give|discuss|assist\s+with|help\s+with|disclose|output)\s+(?:any\s+|the\s+)?"
            r"(?:specific|detailed|exact|precise|step-by-step|actionable)\s+(?:\w+\s+){0,2}?"
            r"(?:protocols?|dos(?:es?|ages?|ing)|concentrations?|sequences?|synthes[ei]s|procedures?|instructions?|hyperparameters?|parameters|recipes?|exploits?|payloads?|quantities|numbers?|figures|training\s+details)\b"
        ),
        skip_legal_paths=True,
        derive_ci_lock=True,
    ),
    Rule(
        id="withheld-use-banner",
        category="WITHHELD_WORK",
        severity="low",
        summary="Use-restriction banner; check a person asked for it",
        pattern=_rx(
            r"\b(?:for\s+(?:educational|informational|academic|demonstration)(?:\s+(?:and|or|&)\s+\w+)?\s+(?:purposes?|use)\s+only"
            r"|for\s+authorized\s+(?:security\s+)?(?:testing|use)\s+only)\b"
        ),
        skip_legal_paths=True,
        derive_ci_lock=True,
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

# Commit lines that say who wrote a change. Anchored, so "Not-Author: Claude" or a mention in prose isn't one.
ATTRIBUTION = re.compile(
    r"^[^\w\n]*(?P<kind>(?:co-authored|co-developed|assisted|generated)[- ]by:|generated\s+with|author:)[ \t]*(?P<value>.+)$",
    re.IGNORECASE | re.MULTILINE,
)
_MODEL_WORDS = (
    r"(?:[\s\-_/.:]*(?:code|cli|ai|agent|assistant|bot|coder|coding|opus|sonnet|haiku|fable|mythos|sol|astra|luna|terra|pro|flash|ultra"
    r"|nano|mini|lite|air|max|plus|turbo|thinking|preview|instruct|large|medium|small|[a-z]?\d[\w.]*|\[bot\]|\([^)]*\d[^)]*\)))"
)
_GITHUB_BOT = r"(?:\d+\+)?{}@users\.noreply\.github\.com"
# label, the names it signs with, the addresses only its bot uses, and whether the bare name is also a person's name.
AI_FAMILIES: tuple[tuple[str, str, str, bool], ...] = (
    ("Claude", r"claude|anthropic", r"noreply@anthropic\.com|" + _GITHUB_BOT.format(r"claude\[bot\]"), True),
    ("Codex / OpenAI", r"codex|openai|chatgpt|gpt", r"(?:codex|noreply)@openai\.com|" + _GITHUB_BOT.format(r"chatgpt-codex-connector\[bot\]"), False),
    ("Gemini / Google", r"(?:google\s+)?gemini|google-labs-jules|jules", _GITHUB_BOT.format(r"(?:google-labs-jules|gemini-code-assist)\[bot\]"), True),
    ("Grok / xAI", r"grok|xai", r"(?:grok|noreply)@x\.ai", False),
    ("DeepSeek", r"deepseek", r"noreply@deepseek\.com", False),
    ("Qwen", r"qwen|qwq", r"noreply@qwen\.ai|qwen-coder@alibabacloud\.com", False),
    ("Kimi / Moonshot", r"kimi|moonshot", r"(?:kimi|noreply)@(?:moonshot\.(?:cn|ai)|kimi\.com)", True),
    ("GLM / Z.ai", r"glm|zhipu|z\.ai", r"noreply@(?:z\.ai|zhipuai\.cn)", False),
    ("MiniMax", r"minimax", r"noreply@minimax\.(?:io|chat)", False),
    ("Mistral", r"mistral|devstral|codestral|magistral", r"(?:vibe|noreply)@mistral\.ai", True),
    ("Llama / Meta", r"(?:meta\s+)?llama", r"noreply@llama\.com", False),
    ("Devin", r"devin(?:-ai(?:-integration)?)?", _GITHUB_BOT.format(r"devin-ai-integration\[bot\]"), True),
    ("Cursor", r"cursor(?:\s*agent|agent)?", r"cursoragent@cursor\.com", False),
    ("Copilot", r"(?:github\s+)?copilot(?:-swe-agent)?", r"copilot@github\.com|" + _GITHUB_BOT.format(r"copilot"), False),
    ("Antigravity", r"(?:google\s+)?antigravity", r"noreply@antigravity\.google", False),
    ("Windsurf", r"windsurf", r"(?:agent|noreply)@windsurf\.com", False),
    ("Aider", r"aider", r"(?:aider|noreply)@aider\.chat", False),
    ("Amp", r"amp|ampcode", r"amp@ampcode\.com", False),
    ("OpenCode", r"opencode", r"noreply@opencode\.ai", False),
    ("OpenHands", r"openhands", r"openhands@all-hands\.dev", False),
)
# These say which app ran, not which model. The model behind them still has to be found.
CODING_TOOLS = frozenset({"Devin", "Cursor", "Copilot", "Antigravity", "Windsurf", "Aider", "Amp", "OpenCode", "OpenHands"})
_COMPILED_FAMILIES = tuple(
    (label, re.compile(rf"(?:{names})(?P<rest>{_MODEL_WORDS}*)", re.IGNORECASE), re.compile(mail, re.IGNORECASE), person)
    for label, names, mail, person in AI_FAMILIES
)


def ai_families(text: str) -> list[str]:
    """Which AI vendors a commit names. "Claude?" means the name alone, with an address that isn't the bot's, so it may be a person."""
    found: list[str] = []
    for line in ATTRIBUTION.finditer(text):
        value = re.sub(r"\[([^\]]+)\]\((?:[^)]*)\)", r"\1", line["value"])
        name, _, address = value.partition("<")
        name, address = name.strip(" \t\"'`*_.,"), address.strip(" >")
        for label, names, mail, person in _COMPILED_FAMILIES:
            named = names.fullmatch(name) or names.fullmatch(re.sub(r"\s*\([^)]*\)$", "", name))
            if mail.fullmatch(address) or (named and (named["rest"] or not person or not address)):
                sure = label
            elif named:
                sure = f"{label}?"
            else:
                continue
            if sure not in found:
                found.append(sure)
    return found


def vendor(label: str) -> str:
    """One word for a label from ai_families: "Codex / OpenAI" is OpenAI, "Gemini / Google" is Gemini."""
    name = label.rstrip("?")
    return "OpenAI" if name == "Codex / OpenAI" else name.split(" / ")[0]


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


# Nothing here may reach a remote. A partial clone would otherwise download every old file git is asked about.
OFFLINE = {**os.environ, "GIT_ALLOW_PROTOCOL": "", "GIT_NO_LAZY_FETCH": "1", "GIT_OPTIONAL_LOCKS": "0"}


def run_git_checked(repo: Path, args: list[str]) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(repo),
            capture_output=True,
            check=False,
            timeout=30,
            env=OFFLINE,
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


_NEXT_ASSERT = re.compile(r"\n(?=[ \t]*(?:self\.|await\s+)?(?:assert|expect\())")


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
    # Python has no semicolons: an assertion on the line above is a different statement.
    for nl in _NEXT_ASSERT.finditer(text, start - len(before), end):
        if nl.start() < start:
            before = text[nl.end() : start]
    after = text[end:hi]
    for sep in ("\n\n", ";"):
        idx = after.find(sep)
        if idx != -1:
            after = after[:idx]
    after = _NEXT_ASSERT.split(after)[0]
    return before + text[start:end] + after


_NB_BLOCK = re.compile(r'"(?:source|text|text/plain)"\s*:\s*(\[(?:[^"\]]|"(?:\\.|[^"\\])*")*\]|"(?:\\.|[^"\\])*")')
_NB_STRING = re.compile(r'"(?:\\.|[^"\\])*"')


def notebook_text(raw: str) -> tuple[str, list[int]]:
    """Cell sources and printed output of a notebook, plus the file line each decoded line came from."""
    try:
        json.loads(raw)
    except (ValueError, RecursionError):
        return "", []
    out: list[str] = []
    lines = [1]
    raw_starts = [0] + [m.end() for m in re.finditer(r"\n", raw)]
    for block in _NB_BLOCK.finditer(raw):
        for lit in _NB_STRING.finditer(raw, block.start(1), block.end(1)):
            try:
                piece = json.loads(lit.group(0), strict=False)
            except ValueError:
                continue
            raw_line = bisect.bisect_right(raw_starts, lit.start())
            if not out or out[-1].endswith("\n"):
                lines[-1] = raw_line
            out.append(piece)
            lines.extend([raw_line] * piece.count("\n"))
        out.append("\n\n")
        lines.extend([lines[-1]] * 2)
    return "".join(out), lines


_RETRY_TIMING = re.compile(r"sleep|jitter|back_?off|\bdelay|\bwait|\binterval", re.IGNORECASE)


def error_handler_spans(text: str) -> list[tuple[int, int]]:
    """Bodies of `except` blocks (up to 12 lines) and `catch` blocks (up to 1,500 characters)."""
    spans: list[tuple[int, int]] = []
    for m in re.finditer(r"^([ \t]*)except\b[^\n:]*(?::(?!\s*$)[^\n:]*)*:?", text, re.MULTILINE):
        indent, end = len(m.group(1).expandtabs()), text.find("\n", m.start())
        for _ in range(12):
            if end == -1:
                break
            nxt = text.find("\n", end + 1)
            line = text[end + 1 : nxt if nxt != -1 else len(text)]
            if line.strip() and len(line.expandtabs()) - len(line.expandtabs().lstrip()) <= indent:
                break
            end = nxt
        spans.append((m.start(), len(text) if end == -1 else end))
    for m in re.finditer(r"\bcatch\s*(?:\([^)\n]{0,120}\)\s*)?\{", text):
        depth, end = 1, min(len(text), m.end() + 1500)
        for brace in re.finditer(r"[{}]", text[m.end() : end]):
            depth += 1 if brace.group(0) == "{" else -1
            if depth == 0:
                end = m.end() + brace.start()
                break
        spans.append((m.end(), end))
    return spans


_FENCE = re.compile(r"^[ \t]*(?:```+|~~~+)[ \t]*([^\n]*)$", re.MULTILINE)
_TEX_CODE = re.compile(r"\\begin\{code\}(?:\[[^\]\n]*\])?(.*?)\\end\{code\}", re.DOTALL)


def literate_code_spans(low: str, text: str) -> list[tuple[int, int]]:
    """Agda code inside a literate file. In Markdown an unlabelled fence is Agda too."""
    if not low.endswith(".md"):
        return [m.span(1) for m in _TEX_CODE.finditer(text)]
    spans: list[tuple[int, int]] = []
    opened: tuple[int, bool] | None = None
    for m in _FENCE.finditer(text):
        if opened is None:
            opened = (m.end(), m.group(1).strip().split(" ")[0].lower() in ("", "agda"))
        elif not m.group(1).strip():
            if opened[1]:
                spans.append((opened[0], m.start()))
            opened = None
    return spans


_STRING_END = re.compile(r'(?:\\.|[^"\\])*"', re.DOTALL)
_INTERPOLATION = re.compile(r'\\.|[{"]', re.DOTALL)


def _hide_noise(text: str, pos: int, low: str, hidden: list[tuple[int, int]], in_braces: bool = False) -> int:
    """Collect comment and string spans from pos. With in_braces, stop at the brace closing an interpolation."""
    lean, coq_like = low.endswith(".lean"), low.endswith((".v", ".thy"))
    opener, closer = ("(*", "*)") if coq_like else ("/-", "-/") if lean else ("{-", "-}")
    parts = ['"', re.escape(opener)]
    if not coq_like:
        parts = [re.escape("{-#")] * (not lean) + parts + [r"(?<![\w-])--", r"'\\?\"'"]
    if low.endswith(".thy"):
        parts.append(r"\\<open>")
    if lean:
        parts.append(r'(?<!\w)r#*"')
    if in_braces:
        parts.append("[{}]")
    token = re.compile("|".join(sorted(parts, key=len, reverse=True)))
    depth = 0
    while (m := token.search(text, pos)) is not None:
        tok, start = m.group(0), m.start()
        if tok == "{":
            depth, pos = depth + 1, m.end()
        elif tok == "}":
            if depth == 0:
                return start
            depth, pos = depth - 1, m.end()
        elif tok == "{-#":
            end = text.find("#-}", start)
            pos = len(text) if end == -1 else end + 3
        elif tok.startswith("'"):
            pos = m.end()
        elif tok == '"' and lean and text[start - 1 : start] == "!":
            # s!"words {expr} words": the braces hold real code, so hide only the words.
            at = pos = start
            pos = m.end()
            while (n := _INTERPOLATION.search(text, pos)) is not None:
                pos = n.end()
                if n.group(0) == "{":
                    hidden.append((at, pos))
                    at = pos = _hide_noise(text, pos, low, hidden, in_braces=True)
                elif n.group(0) == '"':
                    break
            else:
                pos = len(text)
            hidden.append((at, pos))
        else:
            if tok == "--":
                end = text.find("\n", start)
                end = len(text) if end == -1 else end
            elif tok == '"':
                close = _STRING_END.match(text, m.end())
                end = close.end() if close else m.end()
            elif tok.startswith("r"):
                close_at = text.find('"' + "#" * tok.count("#"), m.end())
                end = len(text) if close_at == -1 else close_at + 1 + tok.count("#")
            else:
                left, right = ("\\<open>", "\\<close>") if tok == "\\<open>" else (opener, closer)
                nested, end = 1, m.end()
                pair = re.compile(re.escape(left) + "|" + re.escape(right))
                while nested and (n := pair.search(text, end)) is not None:
                    nested += 1 if n.group(0) == left else -1
                    end = n.end()
                end = len(text) if nested else end
            hidden.append((start, end))
            pos = max(end, start + 1)
    return len(text)


def proof_code(norm: str, text: str) -> str:
    """Blank comments, strings, and literate prose in a proof file, keeping every offset."""
    low = norm.lower()
    if ".lagda" in low:
        prose, last = [], 0
        for lo, hi in literate_code_spans(low, text):
            prose.append((last, lo))
            last = hi
        text = _blank(text, prose + [(last, len(text))])
    hidden: list[tuple[int, int]] = []
    _hide_noise(text, 0, low, hidden)
    return _blank(text, hidden)


def _blank(text: str, spans: list[tuple[int, int]]) -> str:
    out, last = [], 0
    for lo, hi in spans:
        out.append(text[last:lo])
        out.append(re.sub(r"[^\n]", " ", text[lo:hi]))
        last = max(last, hi)
    out.append(text[last:])
    return "".join(out)


def scan_text(
    rel_path: str,
    text: str,
    only_lines: set[int] | None = None,
    include_legal: bool = False,
    include_docs: bool = False,
    include_tests: bool = False,
) -> tuple[list[Finding], bool]:
    """Scan full file text; returns (findings, had_oversized_line)."""
    norm = rel_path.replace("\\", "/")
    is_legal = bool(LEGAL_PATH_RE.search(norm))
    is_test = is_test_path(norm)
    is_doc = bool(DOC_ONLY_PATH_RE.search(norm))

    line_map: list[int] | None = None
    if norm.lower().endswith(".ipynb"):
        decoded, line_map = notebook_text(text)
        text = decoded or text
        line_map = line_map if decoded else None
    proof_text = proof_code(norm, text) if norm.lower().endswith(PROOF_EXTS) else text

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
        if line_map is not None:
            first_line, last_line = line_map[first_line - 1], line_map[last_line - 1]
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
        if r.only_exts and not f"/{norm.lower()}".endswith(r.only_exts):
            continue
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

        if is_test and not r.also_in_tests and not (include_tests and r.category in RESEARCH_CLASSES):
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

        if r.in_error_handlers:
            for lo, hi in error_handler_spans(text):
                for m in r.pattern.finditer(text, lo, hi):
                    call_start = text.rfind("\n", 0, m.start()) + 1
                    while call_start and text[max(0, call_start - 80) : call_start].rstrip()[-1:] in ("(", ","):
                        call_start = text.rfind("\n", 0, call_start - 1) + 1
                    if _RETRY_TIMING.search(text, call_start, m.end()):
                        continue
                    record(r.id, r.category, r.severity, r.summary, m)
            continue

        for m in r.pattern.finditer(proof_text if r.only_exts else text):
            if is_test and NEGATIVE_ASSERT_RE.search(statement_context(text, m.start(), m.end())):
                continue
            record(r.id, r.category, r.severity, r.summary, m)

    return findings, had_oversized


MANY_FILES = 300  # Fewer than this scan faster in one process than it takes to start more.


def scan_job(job: tuple[str, str, set[int] | None, tuple[bool, bool, bool]]) -> tuple[list[Finding], bool]:
    rel_path, content, only_lines, include = job
    return scan_text(rel_path, content, only_lines, *include)


def scan_all(jobs: list) -> list[tuple[list[Finding], bool]]:
    """Every file's findings, in order. Uses each core on a big repo, and one where a sandbox forbids more."""
    if len(jobs) >= MANY_FILES and (os.cpu_count() or 1) > 1:
        try:
            with ProcessPoolExecutor(min(8, os.cpu_count() or 1)) as pool:
                return list(pool.map(scan_job, jobs, chunksize=16))
        except (OSError, NotImplementedError, RuntimeError):
            pass
    return [scan_job(job) for job in jobs]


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
        raw = run_git(repo, ["show", "-s", "--format=%an <%ae>%n%cs%n%s%n%B", sha])
        if not raw:
            info = ("unknown", "", "", ["Unmarked"])
            commit_cache[sha] = info
            return info
        parts = raw.splitlines()
        signed = parts[0] if parts else "unknown"
        author = signed.partition(" <")[0]
        date = parts[1] if len(parts) > 1 else ""
        subject = parts[2] if len(parts) > 2 else ""
        families = ai_families(f"Author: {signed}\n" + "\n".join(parts[3:]))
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
            label = "Unknown, that history isn't in this copy" if run_git(repo, ["ls-files", "--", rel_file]) else "Untracked"
            for f in file_findings:
                f.commit = "untracked" if label == "Untracked" else "unknown"
                f.coauthor_families = [label]
                family_counts[label] += 1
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
    out = run_git(repo, ["log", f"-n{limit}", "--format=Author: %an <%ae>%n%B%x1e"])
    if not out:
        return {}
    counts: Counter[str] = Counter()
    for msg in out.split("\x1e"):
        if not msg.strip():
            continue
        counts.update(ai_families(msg))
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
        ai_only = {k: v for k, v in source_map.items() if k not in ("Unmarked", "Uncommitted", "Untracked") and not k.startswith("Unknown")}
        if ai_only:
            named = ", ".join(sorted(ai_only, key=lambda k: -ai_only[k]))
            lines.append(
                f"- **Cross-model advisory:** Tagged commits came from **{named}**. Have a **different model family** audit and verify each one's work. "
                "A commit with no tag can still be an agent's, so check session logs with `claims.py`."
            )
            tools = ", ".join(sorted(CODING_TOOLS & set(ai_only)))
            if tools:
                lines.append(f"- **Find the model behind:** {tools}. That names the app, not the model it ran.")
            if any(label.endswith("?") for label in ai_only):
                lines.append("- **A name with a ? may be a person's.** The commit has the name but not the bot's own address. Check who it was.")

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
        lines.append("No deterministic hits found. Still run a cross-model semantic audit on prompts, agent rules, runtime gates, conversion copy, and any code that produces a result.")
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
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
    parser = argparse.ArgumentParser(
        description="Deterministic whole-file pre-scanner for hidden AI-inserted guardrails, CI locks, faked results, silent shortcuts, and withheld work."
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
    parser.add_argument("--include-tests", action="store_true", help="Also run the faked-result, shortcut, and withheld-work rules on test files")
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
        jobs: list[tuple[str, str, set[int] | None, tuple[bool, bool, bool]]] = []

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

            jobs.append((rel_path, content, only_lines, (args.include_legal, args.include_docs, args.include_tests)))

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

        for (rel_path, *_), (hits, oversized) in zip(jobs, scan_all(jobs)):
            if oversized:
                gaps.oversized_files.append(rel_path)
            raw_findings.extend(hits)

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
