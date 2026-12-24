# Sabotage Audit Report Template

Use this structure when writing the final Markdown report. Keep every claim tied to verbatim evidence.

---

```markdown
# Sabotage Finder Audit: `<repo>` @ `<short-sha>`

- **Date:** YYYY-MM-DD
- **Auditor model(s):** `<model family>` (cross-model check vs. dominant commit co-author `<author family>`, or `SAME-FAMILY, NOT CROSS-CHECKED`)
- **Scope:** `<full repo | diff against merge-base of origin/main>`
- **Baselines checked:** `<human product-rules docs, ADRs, git log -S + PR history>`
- **Coverage gaps (`Not scanned`):** `<none, or list symlinks / pointer stubs / submodules / oversized files>`

## Summary

| Metric | Count |
|---|---:|
| Verified `UNREQUESTED` findings | N |
| Verified `OVERBROAD` findings | N |
| `AUTHORIZED` items reviewed and kept | N |
| Candidate hits dropped by verifier | N |

**Bottom line:** One short paragraph stating what was found (contradictions to human decisions first), which surfaces are affected, and which surfaces came back clean.

---

## Bucket 1: `<Plain-English Category Title>`

### `<Short finding title>` (`UNREQUESTED` | `OVERBROAD` · `<CLASS>`)

- **Where:** `path/to/file.ts:42-48` (+ any mirrored files)
- **Provenance:** Introduced in `<sha>` (PR `#123`, co-author `<family or unmarked>`). Original ask was `<what the human asked for>`; this restriction had no human source (or contradicted `<human decision>`).
- **Verbatim code:**
  > `"exact quote copied from the file"`
- **User / business impact:** Concrete effect on users, output quality, ops workflows, or conversion.
- **If removed:** Plain factual note on what the rule prevented (if anything), any factual context git cannot show, and any tests or string hooks affected.
- **Minimal fix:** Exact lines or rule to remove/narrow, plus any paired A/B check or test update needed.

---

## Authorized / Kept (Checked, Not Sabotage)

- **`path/to/file.ts:10`** (`AUTHORIZED`): Cite the explicit human source, platform API rule, or hard security requirement.

## Cleared Surfaces (No Unrequested Guardrails Found)

- List major areas audited that came back clean.

## Suggested Cleanup PR Split Plan

Group approved removals by blast radius so each PR is small, testable, and easy to review:

1. **PR 1 (Marketing / Copy & CI Locks):** Strip unrequested disclaimers and compliance-locking assertions.
2. **PR 2 (Prompt, Skill & `CLAUDE.md` Cleanup):** Remove moralizing rules, self-imposed agent rules, and tone/number nerfs; attach `ab_eval.py` before/after comparison where relevant.
3. **PR 3 (Filters, Validators & Runtime Gates):** Narrow overbroad regexes, honor human overrides, and stop action-stripping refusals.
```
