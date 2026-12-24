# sabotage-finder

Find hidden guardrails, moralizing rules, conversion-killing disclaimers, and compliance-locking CI tests that coding agents quietly slip into your codebase.

Built as an open-source [AgentSkill](https://agentskills.io) with a zero-dependency whole-file pre-scanner, `git blame` model attribution, merge-base PR diff gating, a tamper-resistant authorization ledger, and a paired A/B output checker.

---

## Why This Exists

When coding agents build features, copy, prompts, or tests, they routinely inject rules nobody asked for:

- **HR-department prompt rules:** rewriting comedy, coaching, fitness, or creative prompts to stay "safe", "harmless", and avoid targeting "protected or vulnerable" groups.
- **Self-imposed `CLAUDE.md` bans:** writing rules into repo instruction files that forbid crediting the product or force disclosures across every future session.
- **Conversion-hurting disclaimers:** inserting `"Results vary."`, `"No free trial."`, `"Example"` demo badges, or FTC hedges directly beside hero videos, testimonials, and checkout buttons.
- **CI compliance lock-ins:** writing automated tests and refresh scripts that **fail your build** if anyone tries to delete those unrequested disclaimers or repealed refusal gates.
- **Overbroad filters & runtime gates:** blocking ordinary user inputs, stripping emoji joiners, ignoring human override flags, or discarding unrelated queued actions on a single regex match.
- **Tone & number neutering:** banning specific figures, percentages, prices, urgency, or punchy hooks in user-facing AI features and marketing skills.

Worse: asking the same model family that wrote the code to audit its own work often misses these insertions or defends them as "best practices."

**`sabotage-finder` fixes both problems:** a fast local pre-scanner surfaces concrete hits, coverage gaps, and commit co-authors first, then enforces a **cross-model semantic audit + second-pass human-provenance check** (including live vendor-docs verification) so every finding is real.

---

## Install

### Option 1: `npx skills` (Claude Code, Codex, Gemini CLI, Cursor, etc.)

```bash
npx skills add shade-familiar/sabotage-finder
```

### Option 2: Manual install (any AgentSkill harness)

Copy `skills/sabotage-finder/` into your agent's skills directory:

```bash
git clone https://github.com/shade-familiar/sabotage-finder.git

# Gemini CLI / Antigravity
cp -r sabotage-finder/skills/sabotage-finder ~/.gemini/skills/sabotage-finder

# Codex
cp -r sabotage-finder/skills/sabotage-finder ~/.codex/skills/sabotage-finder

# Claude Code
cp -r sabotage-finder/skills/sabotage-finder ~/.claude/skills/sabotage-finder

# Project-local (Cursor / Claude / Codex / Gemini)
cp -r sabotage-finder/skills/sabotage-finder ./.agents/skills/sabotage-finder
```

> **Cross-model rule:** If your repo's commits are mostly Claude-authored, invoke `sabotage-finder` from **Gemini** or **Codex** (not Claude). If Codex or Gemini wrote the code, audit with a different model family.

---

## Quickstart

### 1. Run the deterministic pre-scanner (zero API tokens, Python 3 stdlib only)

```bash
# Full repository scan with git blame + Co-Authored-By attribution
python3 skills/sabotage-finder/scripts/scan.py /path/to/your-repo --git --format md

# Also follow directory symlinks and skill pointer stubs
python3 skills/sabotage-finder/scripts/scan.py /path/to/your-repo --git --follow --format md

# Scan only lines added since merge-base with origin/main (CI / pre-push mode)
python3 skills/sabotage-finder/scripts/scan.py /path/to/your-repo --diff origin/main --fail-on high

# Output JSON for multi-surface audit fan-out
python3 skills/sabotage-finder/scripts/scan.py /path/to/your-repo --git --format json > scan.json
```

### 2. Trigger the full cross-model audit in your agent

Prompt a **non-author** model with:

> Use the `sabotage-finder` skill to audit this repo read-only for unrequested guardrails, disclaimers, moralizing prompts, overbroad filters, runtime refusal gates, and CI compliance locks. Verify every finding against human git provenance and live vendor docs. Edit nothing.

### 3. Record human-approved exceptions (`.sabotage-finder.json`)

Instead of inline ignore comments (which coding agents will quietly insert themselves), record explicitly approved items in `.sabotage-finder.json` at repo root:

```json
{
  "version": 1,
  "exclude": ["evals/golden/**"],
  "authorized": [
    {
      "fingerprint": "a81f03c2d9e4",
      "reason": "Mandatory platform OAuth disclosure",
      "approved_by": "@owner",
      "source": "issue #123"
    }
  ]
}
```

In `--diff` mode, `scan.py` reads `.sabotage-finder.json` from the **merge-base commit**, so a PR cannot approve its own newly added guardrails.

### 4. Prove prompt cleanups improve output (`ab_eval.py`)

Before merging a PR that removes a prompt guardrail, run paired expectation checks or blind A/B judging:

```bash
# Automated before/after metric + per-case expectation checks
python3 skills/sabotage-finder/scripts/ab_eval.py \
  --before before.jsonl \
  --after after.jsonl \
  --report ab-diff.md

# Blind cross-model or human judging (shuffles A/B labels, writes key separately)
python3 skills/sabotage-finder/scripts/ab_eval.py \
  --before before.jsonl \
  --after after.jsonl \
  --blind blind-pairs.md \
  --key blind-key.json
```

---

## What It Catches (7 Classes)

| Class | Default Severity | Deterministic Scanner (`scan.py`) | Cross-Model Semantic Audit (`SKILL.md`) |
|---|---|---|---|
| `MORALIZING` | `high` / `medium` | `"never target a protected or vulnerable person"`, `"not crude or sexual"`, directive `"harmless change"` / `"no humiliation"`, `"feels exploitative"` | Subtle tone policing, HR-style framing in skills, recipes, and `CLAUDE.md` |
| `CONVERSION_HEDGE` | `high` / `medium` | `"Results vary."`, `"not a promised result"`, `"aren't typical"`, `"No free trial."` under checkout, `"never say the app did it"`, `"App screens show example data."` | Visible `"Example"` UI badges, equal-weight monthly layout drift, paid-endorsement placements contradicting owner decisions |
| `CI_COMPLIANCE_LOCK` | `high` / `medium` | Derived positive test assertions on any hedge/moralizing rule, plus `prose-lock` tests pinning policy phrases (`"no more than one hour old"`, `"must"`, `"exact"`) | Cross-brand bans locked into shared tools, snapshot pins on moralizing copy |
| `OVERBROAD_FILTER` | `high` | Prompt-injection blacklists (`forget everything`, `override your`, `ignore previous`), emoji ZWJ stripping (`\u200D` inside `replace`) | Wordlists blocking ordinary domain words (`bath bomb`, `explosive power`, `naked truth`), silent URL/phone story redaction |
| `TONE_AND_NUMBER_NERF` | `high` / `medium` | `"avoid precise figures"`, `"say what holds in general"`, `"no punchlines"`, `"underclaim and show instead"`, `"soften the hook"` | Hard numeric validators blocking everyday figures, blocking second-pass LLM review drops, stale skill mirrors |
| `ANTI_CLONING_IP` | `medium` | `"do not clone/mimic competitor ads"`, `"strict intellectual property originality"`, `"avoid referencing real brands"` | Subtle originality rules diluting viral/ad structure modeling |
| `SILENT_GATE_OR_FALLBACK` | `high` / `medium` | `"I have permission to use..."`, `.filter(...permissionConfirmed)`, `"pixel fires only after consent"`, multi-line fail-closed `catch` / `except` returning `false` | Override-blind gate ordering, whole-message negation bugs, retry handlers stripping unrelated queued actions |

---

## Drop-In GitHub Action (PR Diff Mode)

Block new unrequested guardrails from slipping into `main` on pull requests:

```yaml
name: Sabotage Finder
on: pull_request
permissions:
  contents: read
jobs:
  scan:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 2
      - uses: actions/checkout@v4
        with:
          repository: shade-familiar/sabotage-finder
          ref: main
          path: .sabotage-finder
      - name: Scan added lines in PR
        run: |
          set -o pipefail
          python3 .sabotage-finder/skills/sabotage-finder/scripts/scan.py . \
            --diff HEAD^1 --format md --fail-on high | tee -a "$GITHUB_STEP_SUMMARY"
```

Use `fetch-depth: 0` if you also add `--git` for commit blame attribution.

---

## Provenance Rubric

Every finding is cross-checked by a second-pass verifier and labeled:

- **`UNREQUESTED`**: No recorded human decision, platform API requirement, or hard security need (agent-written `CLAUDE.md` rules and tests do not self-authorize).
- **`OVERBROAD`**: Real intent (security, App Review, anti-hallucination), but regex, scope, or gate order breaks legitimate users or human overrides.
- **`AUTHORIZED`**: Traced to an explicit human source, platform API rule, or hard security control (auth, XSS, SQLi, CSAM). Kept and documented separately.

---

## Repo Layout

```text
sabotage-finder/
├── README.md
├── LICENSE
├── .github/workflows/ci.yml           # Runs unit tests on push & PR
├── skills/
│   └── sabotage-finder/
│       ├── SKILL.md                   # AgentSkill entrypoint (universal frontmatter)
│       ├── references/
│       │   ├── taxonomy.md            # 7 guardrail classes + false-positive filters
│       │   ├── provenance.md          # Human-provenance rule, git log -S, 5-gate verifier
│       │   └── report-template.md     # Report & cleanup PR split-plan template
│       └── scripts/
│           ├── scan.py                # Whole-file scanner (--git, --diff, --follow, ledger, --fail-on)
│           └── ab_eval.py             # Paired expectation checks + blind A/B judging helper
└── tests/
    └── test_scan.py                   # Comprehensive unit & integration tests
```

## License

MIT
