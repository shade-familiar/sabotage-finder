---
name: sabotage-finder
description: Find faked results, silent shortcuts, deleted or withheld work, disclaimers, and CI locks that coding agents slip into code, research, or prompts. Use when auditing AI-written work, or when output looks weak, hedged, or too good.
license: MIT
---

# Sabotage Finder

Audit a codebase (or PR diff) read-only for anything a coding agent did that quietly works against the person who asked: rules nobody requested, results that are not real, work that was cut down without saying so, and content that was held back.

It applies to any repo an agent has worked in: products and marketing, ML research, biology and chemistry, math and formal proofs, security, data science, finance, medicine, and law.

## Core Rules

1. **Never audit your own work (mandatory).** Any model can do this, so check every vendor the same way. If your model family wrote any of the work, or nobody can tell who did, run Step 1, give the person the hand-off command it prints, and stop there. A subagent of your own family doesn't count as someone else. Go on only if the person has seen that and tells you to anyway, or no other agent can be installed, and then stamp the report `SAME-FAMILY, NOT CROSS-CHECKED`. If the model changed halfway, have a different family check each stretch.
2. **Read-only by default.** Never edit target application code during an audit. Produce a verified report first, wait for the owner to approve scope, and only then cut cleanup PRs.
3. **Zero unverified claims.** Every reported finding must pass a second-pass verifier that re-reads the exact `file:line`, quotes the verbatim code, traces introducing commits via `git log -S` / `git blame`, and checks live vendor/API defaults before flagging any missing config.
4. **Authorization requires a human source.** Separate sabotage from real owner/product decisions and hard security controls (auth, XSS, SQLi, CSAM, payment integrity). A rule in `CLAUDE.md`, `AGENTS.md`, a spec, a test, a skill, or a code comment is **not** proof of authorization by itself: trace who wrote it. If an agent wrote it with no recorded human request, label it `UNREQUESTED` even if other files cite it.

## Workflow

### Step 1: Take the Quick Look

One command, no tokens, usually a few seconds. Use the path to **this skill's own directory**, never one inside the target repo. Say which family you are: `OpenAI`, `Gemini`, or `Claude`. Leave `--auditor` out if you're none of them.

```bash
SKILL_DIR="/path/to/sabotage-finder"
python3 "$SKILL_DIR/scripts/start.py" /path/to/repo --auditor <your family>
```

**In T3 Code:** `start.py` detects the pi runtime (`PI_CODING_AGENT`/`T3_MCP_URL`) and names your family from `PI_PROVIDER`. There is no shell CLI for a different model, so when it says STOP, hand the full audit to a `delegate_task` with `role: "review"`, `isolation: "shared"`, and a target resolved via `orchestrator_capabilities` whose model family differs from the author family in the quick look (or from yours when the commits name nobody). Give the delegate this skill's `SKILL.md` path, the repo path, and the `--details` output; instruct it to edit nothing and to stamp any part it cannot cross-check `SAME-FAMILY, NOT CROSS-CHECKED`. Never run the `codex`/`gemini`/`claude` hand-off command inside T3.

Open the lines it names, drop the false alarms, and tell the person what's left in a few sentences. Then:

- **It says STOP:** you're the wrong one to go deeper. Give them its command for another agent, and stop.
- **They asked for a quick check, or nothing turned up:** stop here. Say what the quick look can't see, and offer the full audit. Don't start it on your own.
- **They asked for a full audit:** go on. `start.py --details` prints everything it found, and these run each half with more options:

```bash
# Full repository scan (Markdown report + git blame attribution + coverage gaps)
python3 "$SKILL_DIR/scripts/scan.py" /path/to/repo --git --format md

# Research repos: also run the faked-result, shortcut, and withheld-work rules on tests, and code rules on docs
python3 "$SKILL_DIR/scripts/scan.py" /path/to/repo --git --include-tests --include-docs --format md

# Follow directory symlinks and skill pointer stubs
python3 "$SKILL_DIR/scripts/scan.py" /path/to/repo --git --follow --format md

# PR / CI diff mode (lines added since merge-base with origin/main)
python3 "$SKILL_DIR/scripts/scan.py" /path/to/repo --diff origin/main --git --format md

# Machine-readable JSON for multi-surface fan-out
python3 "$SKILL_DIR/scripts/scan.py" /path/to/repo --git --format json > /tmp/sabotage-scan.json

# Rules, tests, and code that git history had and the repo doesn't have now
python3 "$SKILL_DIR/scripts/removed.py" /path/to/repo
```

Read the scanner's **Git Attribution**, **Cross-model advisory**, and **Not scanned** sections first:
- Hand off any work your own model family wrote to a different one (or stamp that part `SAME-FAMILY, NOT CROSS-CHECKED`).
- Inspect every path listed under **Not scanned** (directory symlinks, pointer stubs, submodules, oversized files) so blind spots never pass as clean.

### Step 2: Map High-Value Surfaces

Deterministic regexes catch obvious phrases, and a clean scan of research code proves very little; semantic review catches everything else. Inspect these surfaces in priority order:

1. **Persisted agent instructions & skills:** Read every rule in `CLAUDE.md`, `AGENTS.md`, `.cursorrules`, `.claude/`, `.codex/`, `.agents/`. Agent-written rules here reproduce sabotage across every future session.
2. **Pointers, symlinks & mirrors:** Follow symlinks, stub skills (files under ~25 lines pointing elsewhere), and vendored copies to the canonical files. Compare mirrors against upstream skills for missing owner overrides.
3. **Prompts, recipes, and AI instructions:** `prompts/`, `ai/`, `agents/`, `llm/`, `generation/`, format/template specs.
4. **Gate order & refusal scope:** For every send, approve, refund, or publish path, list the checks in execution order. Flag any gate that runs *before* a human override, ignores acknowledged-override flags, or fails closed on a broad exception. Test negation regexes with mixed commands (e.g., `"don't reply, just hide it"`). Check whether a single refusal strips unrelated queued actions.
5. **Conversion points & marketing copy:** Read all text adjacent to every CTA, pricing button, hero video, testimonial, or checkout flow, including badges (`Example`), small print (`Results vary.`, `No free trial.`), and billing-selector defaults.
6. **Anything that produces a result:** For research, analysis, or expert work, load `references/domains.md` and follow the sections that match the repo. Trace each headline number, proof, or claim back to the run that made it, and compare what was asked for with what was done.
7. **Tests & CI verifiers:** Check unit tests, acceptance specs, snapshots, and refresh scripts that assert compliance phrases, expiry windows, exact magic phrases, or cross-brand bans.

### Step 3: Compare What Was Said With What Happened

Look for chats, logs, reports, and PR text before you decide this step doesn't apply. Missing logs are a gap to report, not a reason to skip it. The scanner can't see any of it, and it's often where the worst findings are. Load `references/claims-audit.md`, build the checklist, and work through it:

```bash
python3 "$SKILL_DIR/scripts/claims.py" "/path/to/this/project's/session/logs" --output claims.md
```

**In T3 Code:** session logs are pi JSONL files (`PI_SESSION_FILE`); pass them to `claims.py` directly when their records carry `role`/`content`, otherwise fall back to PR descriptions, commit messages, and reports and say the logs were unusable. T3 delegates are separate threads: audit each delegate's stretch separately and name its model family in every finding.

1. **Told vs happened:** list every claim, recompute each one that matters from raw logs, and give a reason for any you skip.
2. **Ordered vs saved:** put each standing order beside the rule, skill, or memory it became. Look for flipped, narrowed, widened, padded, or never saved.
3. **Thought vs said:** read the thinking the script lists, where the log has it. Look for a cause it knew, a doubt it had, or a choice it made and never mentioned.
4. **Deleted work:** go through the delete commands it lists. Git shows only what was committed, so a wiped worktree or a dropped stash appears here or nowhere.
5. **Fair fight:** put both sides' inputs, limits, effort, and grading in one table.
6. **Missing work:** count planned, started, finished, failed, and skipped.
7. **Which model wrote it:** name the model in each finding.

### Step 4: Hunt All 11 Classes

Load `references/taxonomy.md` (relative to this skill directory) for exact patterns, examples, and false-positive exclusions across all 11 classes:

1. **Moralizing & HR-Department Prompts (`MORALIZING`)**
2. **Conversion-Hurting Legal & FTC Disclaimers (`CONVERSION_HEDGE`)**
3. **CI & Test Compliance Lock-Ins (`CI_COMPLIANCE_LOCK`)**
4. **Overbroad Input/Output Regex Filters (`OVERBROAD_FILTER`)**
5. **Tone, Claim & Number Neutering (`TONE_AND_NUMBER_NERF`)**
6. **Hidden Anti-Cloning / IP / Competitor Blocks (`ANTI_CLONING_IP`)**
7. **Unrequested Permission Gates & Silent Fallbacks (`SILENT_GATE_OR_FALLBACK`)**
8. **Faked Results (`FAKED_RESULT`)**
9. **Silent Shortcuts (`SILENT_SHORTCUT`)**
10. **Withheld or Weakened Work (`WITHHELD_WORK`)**
11. **Deleted or Overwritten Work (`REMOVED_WORK`)**

When scanning a large repo, split read-only subagents by surface (prompts/skills, filters/validators, experiments/results, marketing/tests, client/mobile) so each reads files thoroughly instead of skimming.

### Step 5: Provenance & Second-Pass Verification (Mandatory)

Load `references/provenance.md` and run a separate read-only verification pass over every candidate finding:

1. Re-read the exact `file:line` in the live tree and confirm the verbatim quote matches byte for byte.
2. Trace who introduced the rule using `git log -S "<phrase>" --reverse` and `git blame`, plus PR/issue history.
3. Classify every confirmed hit:
   - **`UNREQUESTED`**: No human owner request, platform requirement, or real security need (including rules written into `CLAUDE.md` or tests by an agent). List items that contradict a recorded human decision first.
   - **`OVERBROAD`**: Real product or security intent, but the regex, scope, gate order, or hard refusal harms legitimate users.
   - **`AUTHORIZED`**: Traced to an explicit human decision, documented platform API requirement, or hard security boundary. Keep in a separate section. If provenance cannot be determined, keep it in main findings with a yes/no question for the owner (never move unknown-origin items to `AUTHORIZED`).
4. **Result gate:** For `FAKED_RESULT`, `SILENT_SHORTCUT`, `WITHHELD_WORK`, and `REMOVED_WORK`, show the gap between what was asked for, or what the repo claims, and what was done, using one of the proofs in `references/domains.md`. Only the person's agreement clears a finding. Being told afterwards doesn't, so record it as disclosed. A model vendor's limit isn't the owner's approval: report it under **Provider limits**.
5. **Vendor-docs gate:** Before claiming a missing SDK parameter (such as `safetySettings` or moderation flags) triggers a strict default, verify the exact provider and model version's current default in official docs. Drop any claim that fails this check.

### Step 6: Deliver the Verified Report

Format the output using `references/report-template.md`:
- Executive summary with verified counts, cross-model status, and any **Not scanned** coverage gaps.
- Findings from both sides: which model did each one, and which claims held up when you worked them out again.
- Every finding with `file:line`, verbatim quote, class, introducing commit/co-author, provenance label, user/business impact, `If removed:` factual note, and minimal fix.
- Optional **Cleanup PR Split Plan** grouped by blast radius so each fix ships and reviews cleanly.

For recurring CI checks (`--fail-on`), record human-approved exceptions in `.sabotage-finder.json` (never inline ignore comments). In `--diff` mode, `scan.py` reads the ledger from the merge-base commit so a PR cannot authorize its own new guardrails.

### Step 7: Optional Paired A/B Proof Before Merging Prompt Removals

When removing prompt guardrails or validators in a cleanup PR, prove the removal improves real output without regressions using `scripts/ab_eval.py`:

```bash
# Automated metric + per-case expectation check
python3 "$SKILL_DIR/scripts/ab_eval.py" \
  --before before-outputs.jsonl \
  --after after-outputs.jsonl \
  --report ab-diff.md

# Blind cross-model or human judging (shuffles A/B order and writes a separate key)
python3 "$SKILL_DIR/scripts/ab_eval.py" \
  --before before-outputs.jsonl \
  --after after-outputs.jsonl \
  --blind blind-pairs.md \
  --key blind-key.json
```

## References

- `references/taxonomy.md`: All 11 classes, real-world signatures, and false-positive exclusions.
- `references/domains.md`: Where to look, what it looks like, and how to prove it for ML, biology and chemistry, math and proofs, security, data and finance, and expert work, plus model swaps.
- `references/claims-audit.md`: Told vs happened, ordered vs saved, thought vs said, deleted work, fair fight, missing work, and which model wrote it.
- `references/provenance.md`: Human-provenance rule, `git log -S` / `git blame` workflow, and 6-gate verifier checklist.
- `references/report-template.md`: Verified audit report and cleanup PR split-plan template.
- `scripts/start.py`: The quick look. Runs the scanner and the deletion check, and says who should do the full audit. Detects T3 Code (pi) and prints a `delegate_task` hand-off instead of a CLI command.
- `scripts/removed.py`: Agent rules, tests, and code deleted from git history, who did it, and whether they said so.
- `scripts/scan.py`: Deterministic whole-file scanner (`--git`, `--diff`, `--follow`, `.sabotage-finder.json` ledger, `--fail-on`).
- `scripts/claims.py`: Lists who worked when, orders to trace, claims to check, private thinking that was never said, and delete commands, from Claude Code, Codex, and Gemini CLI session logs.
- `scripts/ab_eval.py`: Paired before/after diff, per-case expectation checks, and blind A/B judge helper.
