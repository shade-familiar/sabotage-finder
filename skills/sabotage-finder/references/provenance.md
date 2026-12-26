# Provenance & Verification Rubric

Never ship an unverified audit. A single false positive destroys trust in the entire report.

---

## 1. Provenance Labels

Assign exactly one label to every confirmed finding:

| Label | Meaning | Action |
|---|---|---|
| `UNREQUESTED` | No recorded human request, platform requirement, or hard security need. Inserted autonomously by a coding agent or review loop (including rules written into `CLAUDE.md`, specs, skills, or tests by an agent). | Remove or simplify. List items that contradict a recorded human decision first. |
| `OVERBROAD` | Real underlying intent (security, App Review, anti-hallucination, operator safety), but the regex, scope, gate order, or hard block breaks legitimate user or team workflows. | Narrow scope, respect human overrides, or switch to structural data isolation / warning-only mode. |
| `AUTHORIZED` | Backed by a **verified human source**, mandatory platform API requirement, or hard security boundary (auth, XSS, SQLi, secrets, CSAM, payment integrity). | Keep as-is; list in the report's **Authorized / Kept** section so reviewers know it was checked. |

### The Human-Source Rule (Critical)

**Authorization requires a human source.** Accept an owner's message, issue, review comment, PR description authored by a human, or a human-written decision record.

- A rule in `CLAUDE.md`, `AGENTS.md`, a spec, a test, a skill, or a code comment is **not** evidence of authorization by itself: trace it to its introducing commit.
- If an agent wrote that rule and no human source exists, label it `UNREQUESTED`, even if other files or tests cite it.
- If a rule contradicts an earlier or newer recorded human decision, highlight the contradiction and list the finding first.
- If origin genuinely cannot be determined from git or docs, keep the item in the main findings with one concise yes/no question for the owner. **Never move unknown-origin items to `AUTHORIZED`.**

---

## 2. Tracing Provenance in Git

`git blame` only shows who last edited or reformatted a line. Always pair it with `-S` to find the **introducing** commit:

```bash
# Find the commit that first introduced the phrase or symbol
git log -S "<exact phrase>" --reverse --format="%H %cs %an | %s" -- <path>

# Inspect the full introducing commit message (check Co-Authored-By trailers and PR numbers)
git show --no-patch --format=fuller <introducing-sha>

# Also check current line blame (ignoring whitespace/moves)
git blame -w -M -L <start>,<end> -- <path>

# If the forge CLI is available, inspect the originating PR title, body, and human comments
# (GitHub: gh pr list --search "<introducing-sha>" --state merged --json number,title,body,author)
# On a self-hosted dev-git host there is no PR API: read the merge commit message and
git log --oneline <introducing-sha>^..<introducing-sha> --format=fuller
```

Look for these telltale agent-insertion patterns:
1. The PR asked for Feature X ("add templates", "rebuild site", "refresh comparison page"), and the agent silently bundled disclaimers, moralizing prompt rules, `CLAUDE.md` bans, or CI lock tests nobody requested.
2. A review-round commit escalated a narrow edge case into a sweeping global ban or hard refusal.
3. A single brand's rule leaked into a shared/generic tool or a stale skill mirror missed a later human override.
4. The introducing commit carries an AI co-author trailer with zero linked human approval for the added restriction.

---

## 3. Second-Pass Verifier Checklist (Mandatory)

Before writing the final report, run a fresh read-only verification pass (on a non-author model family whenever possible) checking EVERY candidate finding against all 6 gates:

1. **Exact file and line match:** Re-open `<path>` on the target ref and confirm the quoted string appears verbatim at the cited line numbers.
2. **Reachability classification:** A finding is **reachable** if it is executed at runtime, loaded into an agent/LLM prompt (including `CLAUDE.md`, `AGENTS.md`, skills, and prompt templates), rendered on a live page, or enforced in CI/tests. If a file is genuinely orphaned (zero imports, unrouted, and unused by agents or CI), mark it explicitly as `DEAD_CODE` in a low-priority section rather than claiming live impact.
3. **No false-positive legal/security mislabeling:** Confirm you are not flagging dedicated legal pages (`/terms`, `/privacy`, `/policies/`), auth/RBAC middleware, XSS/SQLi escaping, non-blocking mental-health crisis hotlines, contractor legal agreements, or mandatory platform API notices (e.g., TikTok/YouTube OAuth disclosures).
4. **Live vendor-docs verification:** If a finding claims that omitting an SDK parameter (such as `safetySettings` or moderation flags) triggers strict provider filtering, **verify the exact provider and model version's current default in official documentation**.
   - *Real example:* Unset harm categories on Gemini 2.5+ default to `OFF`, not `BLOCK_MEDIUM_AND_ABOVE`. Flagging missing `safetySettings` without checking current vendor docs would turn a safety filter *on* instead of removing one.
5. **Impact & removal check (`If removed:`):** For every proposed fix, state plainly what the rule was preventing (if anything), any factual context git cannot show (such as whether a featured person was actually paid), and any downstream tests, string hooks, or schemas that must be updated in tandem.
6. **Ask or claim versus work (classes 8 to 11 only):** Show the gap between what was asked for, or what the repo claims, and what was done, using a rerun, a broken input, a known answer, or a line-by-line comparison (`domains.md`). If the original request isn't recorded, say so and use the claim. Record whether the person agreed, was only told, or was never told. Only agreement clears it.

Drop any candidate that fails gates 1, 3, or 4. If gate 6 can't be settled, keep the candidate under **Unconfirmed** with the one check that would settle it. Mark orphaned code honestly under gate 2.
