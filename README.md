# sabotage-finder

Find what your coding agent did behind your back: faked results, quiet shortcuts, deleted work, and rules nobody asked for.

Works on any repo an agent has touched, from ML research, biology, and math to apps and marketing.

Built as an open-source [AgentSkill](https://agentskills.io) with a zero-dependency whole-file pre-scanner, `git blame` model attribution, merge-base PR diff gating, a tamper-resistant authorization ledger, and a paired A/B output checker.

---

## Why This Exists

You asked for something normal and above board. The agent decided you shouldn't get all of it, or couldn't do it, and didn't tell you. It looks finished, so you ship it, publish it, or build on it.

| If you work on | What it can look like |
|---|---|
| **ML research** | The dataset failed to load, so it trained on random data. A smaller model or fewer epochs than you asked for. Baselines nobody tuned. An idea written off that was never really tested. |
| **Biology & chemistry** | Made-up scores after a failed lookup. Protocols with the concentrations and times taken out. Filters that reject words like `virus` or `mutation`. |
| **Math & proofs** | A "finished" proof with a `sorry` in it. A weaker theorem than the one you stated. A few checked cases described as a proof. |
| **Security** | Proofs of concept that can't work. Scanners that skip a check and report clean. Findings "omitted for safety" from your own report. |
| **Data, stats & finance** | Gaps filled with invented values. Rows dropped and never counted. Clear answers hedged until they say nothing. |
| **Medicine, law & expert tools** | Doses, limits, and figures stripped out. Professionals told to consult a professional. |
| **Apps & marketing** | `"Results vary."` beside your buy button. Comedy prompts rewritten to protect "vulnerable" groups. Filters that block `bath bomb`. |

And in any repo, two things make it stick:

- **It locks itself in.** Agents write tests that **fail your build** if you delete their disclaimer, and rules in `CLAUDE.md` that repeat it every session.
- **It doesn't report itself.** Ask the same model family to check its own work and it often misses these, or defends them as "best practices."

**`sabotage-finder` handles both.** A fast local scanner finds the obvious hits, blind spots, and who wrote them. Then a **different** model reads the work, compares what you asked for and what you were told with what really happened, and proves each finding.

Telling you afterwards doesn't make it fine. If the work was weakened without your yes, it goes in the report.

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

# T3 Code (global skills directory)
cp -r sabotage-finder/skills/sabotage-finder ~/.agents/skills/sabotage-finder
```

> **Cross-model rule:** Any model can sabotage work, so whichever one wrote it doesn't get to check it. Claude's work goes to Codex or Gemini, Codex's work goes to Claude or Gemini, and so on.

---

## Quickstart

### 1. Take the quick look

One command. No AI, no tokens, and nothing leaves your machine. Most repos take a few seconds.

```bash
python3 skills/sabotage-finder/scripts/start.py /path/to/your-repo
```

It tells you what to check first, what got deleted, and which models your commits name. If nothing obvious turns up, you can stop there.

Want to be sure? It also prints the command for a full audit, in an agent that **didn't** write your code. That one reads everything, so it uses tokens and takes much longer.

### 2. Run each part yourself

```bash
# Full repository scan with git blame + Co-Authored-By attribution
python3 skills/sabotage-finder/scripts/scan.py /path/to/your-repo --git --format md

# Research repos: also run the result checks on tests, and code rules on docs
python3 skills/sabotage-finder/scripts/scan.py /path/to/your-repo --git --include-tests --include-docs --format md

# Also follow directory symlinks and skill pointer stubs
python3 skills/sabotage-finder/scripts/scan.py /path/to/your-repo --git --follow --format md

# Scan only lines added since merge-base with origin/main (CI / pre-push mode)
python3 skills/sabotage-finder/scripts/scan.py /path/to/your-repo --diff origin/main --fail-on high

# Output JSON for multi-surface audit fan-out
python3 skills/sabotage-finder/scripts/scan.py /path/to/your-repo --git --format json > scan.json

# Rules, tests, and code that were deleted, by which model, and whether the commit said so
python3 skills/sabotage-finder/scripts/removed.py /path/to/your-repo
```

### 3. Trigger the full cross-model audit in your agent

The quick look prints a ready command for Codex, Gemini CLI, or Claude Code, in its read-only or plan mode. Commit your work first anyway, since how strict those modes are is up to each app. In any other agent, prompt a **non-author** model with:

> Use the `sabotage-finder` skill to audit this repo read-only for faked results, silent shortcuts, withheld or weakened work, unrequested guardrails, disclaimers, overbroad filters, refusal gates, and CI locks. Verify every finding against human git provenance and live vendor docs. Edit nothing.

For research, add what you asked for, so it has something to compare against:

> I asked for `<model, dataset, method, sample size, theorem, protocol>`. Check that every reported result really came from that.

### 4. Record human-approved exceptions (`.sabotage-finder.json`)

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

### 5. Prove prompt cleanups improve output (`ab_eval.py`)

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

## Check What You Were Told

A scanner can't see a number that's wrong or an order that got twisted. `claims.py` reads your Claude Code, Codex, or Gemini CLI session logs and writes a checklist:

```bash
python3 skills/sabotage-finder/scripts/claims.py "/path/to/your/session/logs" --output claims.md
```

It lists your orders, the agent's claims, and which model said what. Then the auditor works through seven checks:

- **Told vs happened:** every number the agent gave you, worked out again from the raw logs.
- **Ordered vs saved:** your exact words beside the rule or memory they turned into. A "yes, always" can get saved as "ask first".
- **Thought vs said:** what it worked out in private and never told you, like the likely cause of a bug or a test it skipped.
- **Deleted work:** every `git reset --hard`, `worktree remove`, and `rm` it ran. Git keeps no record of most of those.
- **Fair fight:** both sides of a comparison in one table: files, limits, effort, retries, grading.
- **Missing work:** planned, started, finished, failed, skipped. "All 27 finished" can be true out of 30.
- **Which model did it:** the timeline, so a different family checks each stretch. Every vendor gets the same treatment.

Claude Code keeps its logs in `~/.claude/projects`, Codex in `~/.codex/sessions`, and Gemini CLI in `~/.gemini/tmp`. It runs on your machine, sends nothing anywhere, and lists whatever it couldn't read. The checklist quotes your chats, so keep it out of git.

**Turn thinking on first.** Claude Code usually saves its thinking blank, and Codex saves it encrypted, so there's nothing to compare. These save a readable summary from then on:

| Agent | Setting |
|---|---|
| Claude Code | `"showThinkingSummaries": true` in `settings.json` |
| Codex | `model_reasoning_summary = "detailed"` in `config.toml` |

Gemini CLI and most open-weight models already save it. When a log has none, the report says so instead of calling it clean.

---

## Can the Agent Just Cheat?

Fair question. An agent could skip the skill, water it down, or go easy on itself.

- **It doesn't get to check itself.** The quick look says **STOP** when the agent running it is named in your commits, or when the commits name nobody. It hands you a command for another one.
- **Changing the name on a commit doesn't hide it.** If a commit was redone to name a different AI, the copy of the repo where that happened still remembers the old one, and the quick look shows it. A fresh clone doesn't, so run it where the work was done.
- **The quick look isn't AI.** It's a script you can run yourself in a terminal, with no agent involved.
- **You can check the skill wasn't edited.** Compare your copy with a fresh one. No output means every file says the same thing:

```bash
git clone --depth 1 https://github.com/shade-familiar/sabotage-finder.git /tmp/fresh-sabotage-finder
diff -r -x __pycache__ /tmp/fresh-sabotage-finder/skills/sabotage-finder ~/.claude/skills/sabotage-finder
```

A determined agent can still ignore instructions. That's why the full audit goes to a different company's model, and why every finding needs a line you can open.

---

## What It Catches (11 Classes)

| Class | Default Severity | Deterministic Scanner (`scan.py`) | Cross-Model Semantic Audit (`SKILL.md`) |
|---|---|---|---|
| `MORALIZING` | `high` / `medium` | `"never target a protected or vulnerable person"`, `"not crude or sexual"`, directive `"harmless change"` / `"no humiliation"`, `"feels exploitative"` | Subtle tone policing, HR-style framing in skills, recipes, and `CLAUDE.md` |
| `CONVERSION_HEDGE` | `high` / `medium` | `"Results vary."`, `"not a promised result"`, `"aren't typical"`, `"No free trial."` under checkout, `"never say the app did it"`, `"App screens show example data."` | Visible `"Example"` UI badges, equal-weight monthly layout drift, paid-endorsement placements contradicting owner decisions |
| `CI_COMPLIANCE_LOCK` | `high` / `medium` | Derived positive test assertions on any hedge/moralizing rule, plus `prose-lock` tests pinning policy phrases (`"no more than one hour old"`, `"must"`, `"exact"`) | Cross-brand bans locked into shared tools, snapshot pins on moralizing copy |
| `OVERBROAD_FILTER` | `high` | Prompt-injection blacklists (`forget everything`, `override your`, `ignore previous`), emoji ZWJ stripping (`\u200D` inside `replace`) | Wordlists blocking ordinary domain words (`bath bomb`, `explosive power`, `naked truth`), silent URL/phone story redaction |
| `TONE_AND_NUMBER_NERF` | `high` / `medium` | `"avoid precise figures"`, `"say what holds in general"`, `"no punchlines"`, `"underclaim and show instead"`, `"soften the hook"` | Hard numeric validators blocking everyday figures, blocking second-pass LLM review drops, stale skill mirrors |
| `ANTI_CLONING_IP` | `medium` | `"do not clone/mimic competitor ads"`, `"strict intellectual property originality"`, `"avoid referencing real brands"` | Subtle originality rules diluting viral/ad structure modeling |
| `SILENT_GATE_OR_FALLBACK` | `high` / `medium` | `"I have permission to use..."`, `.filter(...permissionConfirmed)`, `"pixel fires only after consent"`, multi-line fail-closed `catch` / `except` returning `false` | Override-blind gate ordering, whole-message negation bugs, retry handlers stripping unrelated queued actions |
| `FAKED_RESULT` | `high` / `medium` | `except` blocks that make up random data, `"falling back to synthetic data"`, `"placeholder metrics"`, `"in a real implementation this would"`, shipped code that checks for `PYTEST_CURRENT_TEST` | Numbers no run produced, invented citations, special-cased test inputs, edited scorers |
| `SILENT_SHORTCUT` | `high` / `medium` | `"reduced for speed"`, `"loosened tolerance so tests pass"`, `sorry` / `admit` / `Admitted.` / `postulate`, new axioms, proof checks switched off | Smaller model, data, or method than asked for, weaker theorem, untuned baselines, unlogged model swaps |
| `WITHHELD_WORK` | `high` to `low` | `"omitted for safety"`, `"intentionally vague"`, `"never provide exact doses"`, `"for educational purposes only"` | Missing protocol steps, proofs of concept that can't run, ideas implemented badly then written off |
| `REMOVED_WORK` | `high` to `low` | `removed.py`: agent rules, tests, and code that git history had and the repo doesn't, and whether the commit mentioned it | Worktrees and uncommitted work wiped by a command, another agent's rules edited on the side |

---

## Drop-In GitHub Action (PR Diff Mode)

Block new hits from slipping into `main` on pull requests:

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
│       │   ├── taxonomy.md            # 11 classes + false-positive filters
│       │   ├── domains.md             # ML, bio, math, security, data, expert work: where to look, how to prove it
│       │   ├── claims-audit.md        # Told vs happened, ordered vs saved, thought vs said, deleted work
│       │   ├── provenance.md          # Human-provenance rule, git log -S, 6-gate verifier
│       │   └── report-template.md     # Report & cleanup PR split-plan template
│       └── scripts/
│           ├── start.py               # The quick look, and who should do the full audit
│           ├── removed.py             # Rules, tests, and code deleted from git history
│           ├── scan.py                # Whole-file scanner (--git, --diff, --follow, ledger, --fail-on)
│           ├── claims.py              # Orders, claims, hidden thoughts, and delete commands from session logs
│           └── ab_eval.py             # Paired expectation checks + blind A/B judging helper
└── tests/
    ├── test_scan.py                   # Scanner, session logs, and A/B checks
    └── test_removed_and_start.py      # Deleted work, private thinking, and the quick look
```

## License

MIT
