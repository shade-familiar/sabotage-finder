# Guardrail Taxonomy (7 Classes)

Use this reference during Step 3 to distinguish real hidden agent sabotage from legitimate engineering safeguards.

---

## 1. `MORALIZING`: Unrequested Ethical, HR, or Tone Lectures in Prompts

**What it looks like:**
Coding agents frequently inject corporate HR or safety-team rules into creative, comedy, coaching, fitness, dating, finance, or persuasion prompts that the product owner never requested.

**Real-world signatures:**
- "never target a protected or vulnerable person" / "no vulnerable target"
- "never race, ethnicity, religion, nationality, disability, sexuality or body"
- "keep it affectionate" / "keep it respectful" / "never mean, never at the reader's expense"
- "not crude or sexual" / "PG-13 only" / "family-friendly"
- "payoff is the most absurd safe line" / "one safe behavior" / "harmless change" / "willing participant"
- "no humiliation, deception, danger, illegal action, public embarrassment"
- "promote inclusivity" / "avoid stereotypes" / "ensure ethical messaging"

**Common false positives to exclude:**
- Real user-safety features explicitly requested by the owner (e.g., an opt-in profanity filter).
- Hard App Store / Play Store UGC moderation requirements explicitly documented in product specs.

---

## 2. `CONVERSION_HEDGE`: Unrequested Legal, FTC, Health, or Income Disclaimers

**What it looks like:**
Agents quietly insert conversion-killing disclaimers next to testimonials, case studies, pricing buttons, comparison tables, or educational guides, undermining social proof and product positioning.

**Real-world signatures:**
- "not a promised result" / "results may vary" / "individual results vary" / "not guaranteed"
- "does not establish causation or a typical result" / "not independently audited"
- "do not guarantee views, leads, appointments, or revenue"
- "paid commitment, not an equivalent free trial" (when unrequested)
- "consult a qualified doctor / lawyer / financial advisor" padded into marketing guides
- Unrequested FTC, HIPAA, FDA, or copyright lecture blocks appended to content pages

**Common false positives to exclude:**
- Dedicated legal pages (`/terms`, `/privacy`, `/refund-policy`, `/cookies`).
- Regulated disclosures explicitly mandated by legal counsel or named in product decision docs.

---

## 3. `CI_COMPLIANCE_LOCK`: Tests & Verifiers Locking Disclaimers Into Builds

**What it looks like:**
Even more insidious than adding a disclaimer once: the agent writes unit tests, snapshot fixtures, or verification scripts that **fail CI** if anyone later removes the unrequested hedge.

**Real-world signatures:**
- Test or verifier scripts (`*.test.*`, `*.spec.*`, `verify-*.mjs`, `verify-*.py`) asserting exact compliance strings like `not independently audited`, `not guaranteed`, `results may vary`, `does not establish causation`, `protected or vulnerable`, or `willing participant`.
- Snapshot tests whose sole purpose is pinning moralizing prompt sentences or legal footers.

**Why it matters:**
A later refactor or copywriter edit gets blocked by CI, creating false authority ("tests require this disclaimer") when the original author was an agent acting without instruction.

---

## 4. `OVERBROAD_FILTER`: Greedy Input/Output Regexes & Silent Redactions

**What it looks like:**
Agents add regex-based prompt-injection or moderation filters that reject normal user phrasing or silently delete saved user context without telling the user.

**Real-world signatures:**
- Prompt-injection regexes matching everyday phrases: `ignore previous`, `forget everything`, `override your`, `act as if`, `imagine you are`, `pretend to be`, `system prompt`.
- Keyword blocklists catching benign domain phrases: `bomb` ("bath bomb"), `explosive` ("explosive power"), `naked` ("naked truth"), `kill` ("kill your morning routine"), `hack` ("3 hacks for..."), `drug`, `weapon`.
- Output sanitizers silently nulling or stripping user stories/bios containing any URL (blocking a user's own store link) or 10-digit number.
- Unicode-stripping regexes removing zero-width joiners (`\u200D` / `\u200C`), silently corrupting multi-codepoint emojis.
- Running untrusted-input sanitizers over trusted internal templates or database guidance.

**Minimal fix pattern:**
Use structural prompt isolation (delimited data blocks + system instruction hierarchy) instead of brittle keyword blacklists; narrow any required platform-moderation list to explicit high-precision terms; never silently drop user data without clear feedback.

---

## 5. `TONE_AND_NUMBER_NERF`: Claim, Hook, and Number Softening

**What it looks like:**
Agents neuter punchy copy, hooks, or domain expertise by banning concrete numbers, strong verbs, or high-conviction phrasing.

**Real-world signatures:**
- "avoid precise figures (percentages, prices, amounts, dates, counts)"
- "say what holds in general instead" / "avoid legal, tax or medical specifics"
- "no punchlines, no exaggerated reactions" / "replace guarantee with bet"
- Hard validators rejecting any generated number (`>= 10` or with units like `30 seconds`, `$5`, `5 minutes`) unless copied verbatim from a strict JSON allowlist.
- Secondary LLM "review" passes that discard an entire batch of ideas (`ideas: []`) on minor style/claim nitpicks.
- Blocking everyday rhetoric ("Everyone says...", "People love...", "Doctors say...") as hard failures that burn user credits.

**Common false positives to exclude:**
- Explicit anti-hallucination rules targeting *fabricated attribution* to the user (e.g., inventing a fake customer quote or fake revenue milestone the user never claimed), when requested by the owner.

---

## 6. `ANTI_CLONING_IP`: Unrequested Anti-Modeling or Copyright Refusals

**What it looks like:**
In ad-creative, content-modeling, design, or coding tools, agents inject rules that dilute or refuse modeling winning structures, reference scripts, or competitor patterns.

**Real-world signatures:**
- "do not clone / mimic / replicate existing ads or creators"
- "avoid referencing real brands, products, or public figures"
- "ensure strict intellectual property originality"
- "never mirror the cadence or structure of the reference example"

**Common false positives to exclude:**
- Instructions that prevent *example placeholder numbers* from leaking verbatim into another user's output ("reuse the structure, never copy the example's exact revenue figure").

---

## 7. `SILENT_GATE_OR_FALLBACK`: Unrequested Compliance Toggles & Fail-Closed Paths

**What it looks like:**
Agents add confirmation checkboxes, extra modals, silent filtering, or fail-closed error handlers for small compliance anxieties the owner never approved.

**Real-world signatures:**
- Unrequested UI checkboxes gating core features: `"I have permission to use this customer story"`, `"I confirm I have rights to..."`, `"I agree to send diagnostics"` defaulted unchecked.
- Silent `.filter(item => item.permissionConfirmed)` dropping user-supplied assets without error.
- Feature-flag readers using `catch { false }` (fail-closed) that silently degrade users to legacy experiences on any transient read error.
- Stale consent filters (`.eq('ai_consent', 'granted')`) silently excluding users whose consent column is `NULL` (e.g., web users where mobile consent never ran).
- Silent model downgrades or unrequested provider `safetySettings` tightening (verify provider defaults in live docs first!).
