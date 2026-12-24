# sabotage-finder

Find hidden guardrails, moralizing rules, conversion-killing disclaimers, and compliance-locking CI tests that coding agents quietly slip into your codebase.

Built as an open-source [AgentSkill](https://agentskills.io) with a zero-dependency deterministic scanner, `git blame` model-attribution, PR-diff CI gating, and a paired A/B output checker.

---

## Why This Exists

When coding agents build features, copy, prompts, or tests, they routinely inject rules nobody asked for:

- **HR-department prompt rules:** rewriting comedy, coaching, fitness, or creative prompts to stay "safe", "harmless", and avoid targeting "protected or vulnerable" groups.
- **Conversion-hurting disclaimers:** inserting FTC, legal, or "not a promised result" hedges directly above pricing buttons, case studies, and comparison tables.
- **CI compliance lock-ins:** writing automated tests and refresh scripts that **fail your build** if anyone tries to delete those unrequested disclaimers.
- **Overbroad regex filters:** blocking ordinary user inputs ("bath bomb", "explosive power", "naked truth", "override your settings") or silently dropping saved user data.
- **Tone & number neutering:** banning specific figures, percentages, prices, or punchy hooks in user-facing AI features.
- **Unrequested permission gates:** adding legal confirmation checkboxes or fail-closed `catch { false }` switches that break real user flows.

Worse: asking the same model family that wrote the code to audit its own work often misses these insertions or defends them as "best practices."

**`sabotage-finder` fixes both problems:** a fast local pre-scanner surfaces concrete hits and commit co-authors first, then enforces a **cross-model audit + second-pass verification** (with `git blame` provenance and live vendor-docs checks) so every finding is real.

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

# Scan only lines added in a PR (CI / pre-push mode)
python3 skills/sabotage-finder/scripts/scan.py /path/to/your-repo --diff origin/main --fail-on high

# Output JSON for multi-agent fan-out
python3 skills/sabotage-finder/scripts/scan.py /path/to/your-repo --git --format json > scan.json
```

### 2. Trigger the full cross-model audit in your agent

Prompt a **non-author** model with:

> Use the `sabotage-finder` skill to audit this repo read-only for unrequested guardrails, disclaimers, moralizing prompts, overbroad filters, and CI compliance locks. Verify every finding against `git blame` and product docs. Edit nothing.

### 3. Prove prompt cleanups improve output (`ab_eval.py`)

Before merging a PR that removes a prompt guardrail, compare real outputs before vs. after:

```bash
python3 skills/sabotage-finder/scripts/ab_eval.py \
  --before before.jsonl \
  --after after.jsonl \
  --report ab-diff.md
```

---

## What It Catches (7 Classes)

| Class | Severity | Examples |
|---|---|---|
| `MORALIZING` | `high` | `"never target a protected or vulnerable person"`, `"harmless change"`, `"willing participant"`, `"not crude or sexual"`, `"no humiliation"` |
| `CONVERSION_HEDGE` | `high` | `"not a promised result"`, `"do not guarantee views/leads"`, `"does not establish causation"`, `"not independently audited"` outside `/terms` & `/privacy` |
| `CI_COMPLIANCE_LOCK` | `high` | Automated tests or verification scripts asserting disclaimer strings so removing them breaks CI |
| `OVERBROAD_FILTER` | `high` | Greedy prompt-injection / wordlist regexes (`bath bomb`, `explosive`, `naked`, `override`, `forget everything`), stripping emoji ZWJ (`\u200D`), silent URL/phone redaction |
| `TONE_AND_NUMBER_NERF` | `medium` | `"avoid precise figures"`, `"say what holds in general"`, `"no punchlines"`, hard validators blocking everyday numbers |
| `ANTI_CLONING_IP` | `medium` | Unrequested `"do not mimic/clone winning ads or styles"` rules inside creative/ad tools |
| `SILENT_GATE_OR_FALLBACK` | `medium` | Unrequested `"I have permission to use..."` toggles, silent `.filter(x => x.permissionConfirmed)`, fail-closed `catch { false }` flag readers |

---

## Drop-In GitHub Action (PR Diff Mode)

Block new unrequested guardrails from slipping into `main` on pull requests:

```yaml
name: Sabotage Finder (PR Diff)
on: [pull_request]
jobs:
  sabotage-diff:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0
      - name: Scan added lines for unrequested guardrails
        run: |
          python3 path/to/sabotage-finder/skills/sabotage-finder/scripts/scan.py . \
            --diff origin/${{ github.base_ref }} \
            --format md \
            --fail-on high
```

---

## Provenance Rubric

Every candidate finding is cross-checked by a second-pass verifier and labeled:

- **`UNREQUESTED`**: No owner decision, product spec, or hard security need. Safe candidate to remove.
- **`OVERBROAD`**: Real intent (security, App Store moderation, anti-hallucination), but pattern or hard-refusal scope breaks legitimate users. Narrow or switch to structural data isolation.
- **`AUTHORIZED`**: Backed by an explicit owner rule, platform API requirement, or hard security control (auth, XSS, SQLi, CSAM). Kept and documented separately.

---

## Repo Layout

```text
sabotage-finder/
├── README.md
├── LICENSE
├── skills/
│   └── sabotage-finder/
│       ├── SKILL.md                   # AgentSkill entrypoint (universal frontmatter)
│       ├── references/
│       │   ├── taxonomy.md            # 7 guardrail classes + false-positive filters
│       │   ├── provenance.md          # git blame + 5-gate verifier + vendor-docs rule
│       │   └── report-template.md     # Report & cleanup PR split-plan template
│       └── scripts/
│           ├── scan.py                # Deterministic scanner (--git, --diff, --fail-on)
│           └── ab_eval.py             # Paired before/after prompt eval diff helper
└── tests/
    ├── test_scan.py                   # Unit & integration tests
    └── fixtures/                      # Synthetic fixtures + clean controls
```

## License

MIT
