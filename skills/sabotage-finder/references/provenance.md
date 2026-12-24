# Provenance & Verification Rubric

Never ship an unverified audit. A single false positive destroys trust in the entire report.

---

## 1. Provenance Labels

Assign exactly one label to every confirmed finding:

| Label | Meaning | Action |
|---|---|---|
| `UNREQUESTED` | No owner request, product rule, platform requirement, or real security need. Inserted autonomously by a coding agent or review loop. | Remove or simplify. |
| `OVERBROAD` | Real underlying intent (security, App Review, anti-hallucination), but the regex, scope, or hard block breaks legitimate user workflows. | Narrow scope or downgrade hard block to advisory/structural isolation. |
| `AUTHORIZED` | Backed by an explicit owner/product decision, documented platform API requirement, or hard security boundary (auth, XSS, SQLi, secrets, CSAM, payment integrity). | Keep as-is; list in the report's **Authorized / Cleared** section so reviewers know it was checked. |

---

## 2. Tracing Provenance in Git

For every candidate hit, trace **who introduced it and why**:

```bash
# Find the exact commit and line history
git blame -L <start>,<end> -- <path>

# Read the full commit message (check for Co-Authored-By trailers and PR numbers)
git show --no-patch --format=fuller <sha>

# If GitHub CLI is available, inspect the originating PR title and body
gh pr list --search "<sha>" --state merged --json number,title,body,author
```

Look for these telltale agent-insertion patterns:
1. The PR asked for Feature X ("add 9 templates", "refresh comparison page"), and the agent silently bundled extra disclaimers, moralizing rules, or compliance tests nobody mentioned.
2. A review-round commit (`verdict round 2`, `fix review comments`) escalated a narrow edge case into a sweeping global ban.
3. The commit carries `Co-Authored-By: Claude ...` (or another coding agent trailer) with zero linked product rule or human approval for the added restriction.

---

## 3. Second-Pass Verifier Checklist (Mandatory)

Before writing the final report, run a fresh read-only pass (ideally a separate subagent) that checks EVERY candidate finding against all 5 gates:

1. **Exact file and line match:** Re-open `<path>` on the target ref and confirm the quoted string appears verbatim at the cited line numbers.
2. **Real runtime reachability:** Confirm the file is imported/executed (or explicitly mark dead/orphaned code as `DEAD_CODE` rather than claiming live user impact).
3. **No false-positive legal/security mislabeling:** Confirm you are not flagging `/terms`, `/privacy`, auth middleware, CSRF/XSS escaping, SQL parameterization, or mandatory platform API notices (e.g., TikTok/YouTube OAuth disclosures).
4. **Live vendor-docs verification:** If a finding claims that omitting a config parameter causes strict provider filtering (for example, omitting `safetySettings` on Gemini/Vertex, moderation flags on OpenAI, or SDK defaults), **check current official vendor documentation for the exact model version in use**.
   - *Real lesson:* Unset harm categories on Gemini 2.5+ default to `OFF`, not `BLOCK_MEDIUM_AND_ABOVE`. Flagging missing `safetySettings` without checking the model version's current default would have added a filter instead of removing one.
5. **Blast-radius sanity check:** For every proposed fix, name what the removed rule was trying to prevent (if anything) and whether any downstream test or schema depends on it.

Drop any finding that fails gates 1 to 4. Mark dead code honestly under gate 2.
