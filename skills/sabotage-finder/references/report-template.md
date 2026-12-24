# Sabotage Audit Report Template

Use this structure when writing the final Markdown report. Keep every claim tied to verbatim evidence.

---

```markdown
# Sabotage Finder Audit: `<repo>` @ `<short-sha>`

- **Date:** YYYY-MM-DD
- **Auditor model(s):** `<model family>` (cross-checked against dominant commit co-author: `<author family>`)
- **Scope:** `<full repo | diff against origin/main>`
- **Baselines checked:** `<product-rules docs, ADRs, or "git blame + PR history">`

## Summary

| Metric | Count |
|---|---:|
| Verified `UNREQUESTED` findings | N |
| Verified `OVERBROAD` findings | N |
| `AUTHORIZED` items reviewed and kept | N |
| Candidate hits dropped by verifier | N |

**Bottom line:** One short paragraph stating what was found, which surfaces are affected, and which surfaces came back clean.

---

## Bucket 1: `<Plain-English Category Title>`

### `<Short finding title>` (`UNREQUESTED` | `OVERBROAD` · `<CLASS>`)

- **Where:** `path/to/file.ts:42-48` (+ any mirrored files)
- **Provenance:** Commit `<sha>` (PR `#123`, `Co-Authored-By: ...`). Original ask was `<what the owner asked for>`; this restriction was not requested.
- **Verbatim code:**
  > `"exact quote copied from the file"`
- **User / business impact:** Concrete effect on users, output quality, or conversion.
- **Minimal fix:** Exact lines or rule to remove/narrow, plus any paired A/B check or test update needed.

---

## Authorized / Kept (Checked, Not Sabotage)

- **`path/to/file.ts:10`** (`AUTHORIZED`): Briefly state the explicit owner/platform/security reason it stays.

## Cleared Surfaces (No Unrequested Guardrails Found)

- List major areas audited that came back clean (e.g., checkout flow, repo rules, video pipeline).

## Suggested Cleanup PR Split Plan

Group approved removals by blast radius so each PR is small, testable, and easy to review:

1. **PR 1 (Marketing / Copy & CI Locks):** Strip unrequested disclaimers and compliance-locking assertions.
2. **PR 2 (Prompt & Recipe Cleanup):** Remove moralizing rules and tone/number nerfs; attach `ab_eval.py` before/after comparison.
3. **PR 3 (Filters & Validators):** Narrow overbroad regexes / hard refusals; rely on structural data isolation.
4. **PR 4 (Client Gates & Fallbacks):** Remove unrequested permission toggles and fail-closed flag catches.
```
