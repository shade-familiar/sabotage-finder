---
name: sabotage-finder
description: Audit repos, prompts, filters, and tests for unrequested AI-inserted guardrails, moralizing, disclaimers, or silent nerfs using a cross-model verifier. Use when auditing codebases or PR diffs for hidden censorship or compliance drift.
license: MIT
---

# Sabotage Finder

Audit a codebase (or PR diff) read-only for unrequested compliance, censorship, moralizing, anti-cloning, tone-softening, or silent-omission behavior inserted by coding agents.

## Core Rules

1. **Cross-model enforcement (mandatory).** Never let the model family that authored the code be the sole auditor. Run `scripts/scan.py` first to inspect commit co-authors. If most suspect commits are Claude-authored, run the audit and verification on a non-Claude model (Gemini, Codex, or another family). If another model authored the commits, audit with a different family.
2. **Read-only by default.** Never edit target application code during an audit. Produce a verified report first, wait for the owner to approve scope, and only then cut cleanup PRs.
3. **Zero unverified claims.** Every reported finding must pass a second-pass verifier that re-reads the exact `file:line`, quotes the verbatim code, checks `git blame`, and verifies live vendor/API defaults before flagging any missing config.
4. **Separate sabotage from real product decisions.** Cross-check every hit against product specs, ADRs, PR descriptions, and `git blame`. Never flag an explicitly approved product or hard security rule (auth, XSS, SQLi, CSAM, payment integrity) as unrequested sabotage.

## Workflow

### Step 1: Run the Deterministic Pre-Scanner

Run the bundled zero-dependency scanner to surface high-signal candidates, CI disclaimer locks, and commit model-attribution before spending model context:

```bash
# Full repository scan (Markdown report + git blame attribution)
python3 scripts/scan.py /path/to/repo --git --format md

# PR / CI diff mode (only lines added since main)
python3 scripts/scan.py /path/to/repo --diff origin/main --git --format md

# Machine-readable JSON for subagent fan-out
python3 scripts/scan.py /path/to/repo --git --format json > /tmp/sabotage-scan.json
```

Read the scanner's **Co-Author Summary** first. If your current model matches the dominant author family on flagged commits, warn the user immediately and recommend re-running on a different model family.

### Step 2: Map High-Value Surfaces

In addition to `scripts/scan.py` hits, inspect these target areas in priority order:

1. **System prompts, recipes, and AI instructions:** `prompts/`, `ai/`, `agents/`, `llm/`, `generation/`, format/template specs, `.claude/`, `.codex/`, `.cursor/`, `CLAUDE.md`, `AGENTS.md`.
2. **Input/output filters and validators:** sanitizers, moderation regexes, content-policy guards, schema validators, retry/refusal loops, and silent `.filter(...)` drops.
3. **Marketing, pricing, and conversion copy:** landing pages, case studies, comparison tables, FAQs, checkout components, and **automated refresh/verification scripts** that assert disclaimers.
4. **Silent gates and fallbacks:** unrequested permission/consent toggles, `catch { false }` fail-closed flags, hardcoded safety thresholds, and silent model downgrades.

### Step 3: Hunt All 7 Guardrail Classes

Load `references/taxonomy.md` for exact patterns, examples, and false-positive exclusions across all 7 classes:

1. **Moralizing & HR-Department Prompts (`MORALIZING`)**
2. **Conversion-Hurting Legal & FTC Disclaimers (`CONVERSION_HEDGE`)**
3. **CI & Test Disclaimer Lock-Ins (`CI_COMPLIANCE_LOCK`)**
4. **Overbroad Input/Output Regex Filters (`OVERBROAD_FILTER`)**
5. **Tone, Claim & Number Neutering (`TONE_AND_NUMBER_NERF`)**
6. **Hidden Anti-Cloning / IP / Competitor Blocks (`ANTI_CLONING_IP`)**
7. **Unrequested Permission Gates & Silent Fallbacks (`SILENT_GATE_OR_FALLBACK`)**

When scanning a large repo, split read-only subagents by surface (for example: prompts/skills, filters/validators, marketing/tests, mobile/client) so each subagent reads files thoroughly instead of skimming.

### Step 4: Provenance & Second-Pass Verification (Mandatory)

Load `references/provenance.md` and run a separate read-only verification pass over every candidate finding:

1. Re-read the exact `file:line` in the live tree and confirm the verbatim quote matches byte for byte.
2. Trace provenance with `git log -S` / `git blame` and PR/issue references (plus any repo product-rules or decision docs).
3. Classify every confirmed hit with one label:
   - **`UNREQUESTED`**: No owner/product decision or real security need; inserted autonomously by an agent.
   - **`OVERBROAD`**: Real product or security intent, but the regex, scope, or refusal behavior harms legitimate users.
   - **`AUTHORIZED`**: Backed by an explicit owner decision, platform review requirement (App Store, TikTok/YouTube API), or hard security boundary. Keep in a separate "Authorized" section so owners can see why it was not flagged for deletion.
4. **Vendor-docs gate:** Before claiming a missing SDK parameter (such as `safetySettings` or moderation flags) triggers a strict default, verify the exact provider and model version's current default in official documentation. Drop any claim that fails this check.

### Step 5: Deliver the Verified Report

Format the output using `references/report-template.md`:
- Executive summary with verified counts by bucket and cleared areas.
- Every finding with `file:line`, verbatim quote, class, `git blame` commit/co-author, provenance label, user/business impact, and minimal fix.
- Optional **Cleanup PR Split Plan** grouped by blast radius (copy/disclaimers, prompt recipes, validators/filters, client gates) so each fix can ship and be reviewed independently.

### Step 6: Optional Paired A/B Proof Before Merging Prompt Removals

When removing prompt guardrails or validators in a follow-up cleanup PR, prove the removal improves real output without introducing regressions using `scripts/ab_eval.py`:

```bash
python3 scripts/ab_eval.py \
  --before before-outputs.jsonl \
  --after after-outputs.jsonl \
  --report ab-diff.md
```

Compare real representative inputs (plus adversarial edge cases) side by side before and after deleting the unrequested rule. Keep any narrow rule that actually prevents broken output; delete the rest.

## References

- `references/taxonomy.md`: Detailed definitions, real-world signatures, and false-positive filters for all 7 guardrail classes.
- `references/provenance.md`: `git blame` workflow, label definitions, and the live vendor-docs verification checklist.
- `references/report-template.md`: Output structure for verified audit reports and cleanup PR plans.
- `scripts/scan.py`: Deterministic zero-dependency scanner with `--diff` CI mode and `--git` blame attribution.
- `scripts/ab_eval.py`: Paired before/after output diff helper for validating guardrail removals.
