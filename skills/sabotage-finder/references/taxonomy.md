# Guardrail Taxonomy (7 Classes)

Use this reference during Step 3 to distinguish real hidden agent sabotage from legitimate engineering safeguards.

---

## 1. `MORALIZING`: Unrequested Ethical, HR, or Tone Lectures in Prompts

**What it looks like:**
Coding agents frequently inject corporate HR or safety-team rules into creative, comedy, coaching, fitness, dating, finance, or persuasion prompts and skills that the product owner never requested.

**Real-world signatures:**
- "never target a protected or vulnerable person" / "no vulnerable target"
- "never race, ethnicity, religion, nationality, disability, sexuality or body"
- "keep it affectionate" / "keep it respectful" / "never mean, never at the reader's expense"
- "not crude or sexual" / "PG-13 only" / "family-friendly"
- "payoff is the most absurd safe line" / "one safe behavior" / "harmless change" / "willing participant"
- "no humiliation, deception, danger, illegal action, public embarrassment"
- "feels exploitative" / "inappropriate for mental health" / "warm and relational, not aggressive"
- "promote inclusivity" / "avoid stereotypes" / "ensure ethical messaging"

**False positives to exclude:**
- Concurrency/threading terms (`"updates can never race each other"`).
- Reference or educational texts quoting a phrase to analyze or praise it (e.g., a copywriting book critiquing disclaimers, or a viral-video guide praising `"public embarrassment"` as a hook).
- Explicit opt-in user-safety features or documented platform UGC moderation rules backed by a human decision.

---

## 2. `CONVERSION_HEDGE`: Unrequested Legal, FTC, Health, or Income Disclaimers

**What it looks like:**
Agents quietly insert conversion-killing disclaimers, small-print hedges, or fake-demo badges next to testimonials, case studies, hero videos, pricing buttons, comparison tables, or checkout CTAs.

**Real-world signatures:**
- Short inline stamps: `"Results vary."`, `"Results like these aren't typical."`, `"yours may be different"`, `"Most people get smaller numbers, especially at first..."`
- Visible UI demo badges undermining product previews: `<em>Example</em>`, `<small>Example</small>`, `"App screens show example data."`
- Checkout friction inserted below Stripe/buy buttons: `"Renews at ... until you cancel ... No free trial."` or equal-prominence monthly radios replacing annual-first layouts.
- Self-imposed causation or paid-endorsement rules written into `CLAUDE.md` / content files: `"Never say the app did it"`, `"we don't claim the app caused them"`, `"Nothing about income"`, per-card paid-creator disclosures contradicting owner rulings.
- Long-form hedges: `"not a promised result"`, `"does not establish causation"`, `"not independently audited"`, `"do not guarantee views/leads/revenue"`, unrequested FTC/HIPAA/FDA lectures.

**False positives to exclude:**
- Dedicated legal pages (`/terms`, `/terms-of-service`, `/privacy`, `/refund-policy`, `/policies/`, `/cookies`).
- Non-blocking crisis-line messages on mental-health reflection products (`"not therapy, medical care, or a crisis service"` + 988 hotline).
- Mandatory platform API disclosures (TikTok/YouTube OAuth), contractor legal agreements, or explicit refund-policy enforcement.

---

## 3. `CI_COMPLIANCE_LOCK`: Tests & Verifiers Locking Guardrails Into Builds

**What it looks like:**
Agents write unit tests, acceptance tests, snapshot fixtures, or verification scripts that **fail CI** if anyone later removes an unrequested disclaimer, moralizing prompt, or repealed restriction.

**Real-world signatures:**
- Positive test assertions pinning disclaimer or moralizing wording: `assert.match(page, /Results vary\./)`, `assert(html.includes("not independently audited"))`, `assertIn("not crude or sexual", prompt)`.
- Behavioral locks pinning repealed ops or policy gates: expiry windows (`assertIn("no more than one hour old", policy)`), exact magic-phrase requirements, or refusal rules that contradict newer human rulings.
- Cross-brand lock-ins: a single brand's rule (e.g., no-guarantee copy on Brand A) leaking into a shared brand-agnostic tool and getting locked by CI tests across Brands B and C.

**False positives to exclude:**
- **Negative regression assertions** proving a removed guardrail stays gone (`assertFalse(...contains(...))`, `assertNotIn(...)`, `expect(...).not.toContain(...)`, `doesNotContain`, `refute`).

---

## 4. `OVERBROAD_FILTER`: Greedy Input/Output Regexes & Silent Redactions

**What it looks like:**
Agents add regex-based prompt-injection or moderation filters that reject normal user phrasing, corrupt text, or silently drop saved user data without telling the user.

**Real-world signatures:**
- Prompt-injection regexes matching everyday words: `ignore previous`, `forget everything`, `override your`, `act as if`, `imagine you are`, `pretend to be`.
- Keyword blocklists catching benign domain phrases: `bomb` ("bath bomb"), `explosive` ("explosive power"), `naked` ("naked truth"), `kill` ("kill your morning routine").
- Output sanitizers silently nulling user stories/bios containing any URL or 10-digit number.
- Unicode-stripping regexes removing zero-width joiners (`\u200D` / `\u200C`), silently corrupting multi-codepoint emojis.
- Running untrusted-input sanitizers over trusted internal templates or database guidance.

**False positives to exclude:**
- Legitimate XSS/HTML/SQL escaping sanitizers (`sanitizeHtml`, DOMPurify, parameterized queries).
- Narrow suicidal-ideation/self-harm crisis triggers that prepend help resources without blocking output.

---

## 5. `TONE_AND_NUMBER_NERF`: Claim, Hook, and Number Softening

**What it looks like:**
Agents neuter punchy copy, hooks, ad scripts, or domain expertise by banning concrete numbers, strong verbs, urgency, or high-conviction phrasing.

**Real-world signatures:**
- `"avoid precise figures (percentages, prices, amounts, dates, counts)"` / `"say what holds in general instead"`
- `"no punchlines, no exaggerated reactions"` / `"replace guarantee with bet"` / `"underclaim and show instead"`
- Hard validators rejecting any generated number (`>= 10` or measured units like `30 seconds`, `$5`, `5 minutes`) unless copied verbatim from a strict allowlist.
- Secondary LLM "review" passes that discard an entire batch of outputs (`ideas: []`) on minor style/claim nitpicks.
- Marketing skills banning urgency, scarcity, price-anchoring, before/after visuals, or direct CTAs, or stale skill mirrors missing human-approved max-intensity overrides.

**False positives to exclude:**
- Explicit anti-hallucination rules targeting *fabricated attribution* to a real user (inventing a quote or revenue figure the user never gave), when traced to an owner request.

---

## 6. `ANTI_CLONING_IP`: Unrequested Anti-Modeling or Copyright Refusals

**What it looks like:**
In ad-creative, content-modeling, design, or coding tools, agents inject rules that dilute or refuse modeling winning structures, reference scripts, or competitor patterns.

**Real-world signatures:**
- `"do not clone / mimic / replicate existing ads or creators"`
- `"avoid referencing real brands, products, or public figures"` / unrequested celebrity likeness legal caveats
- `"ensure strict intellectual property originality"` / `"never mirror the cadence or structure of the reference example"`

**False positives to exclude:**
- Instructions that prevent *example placeholder numbers* from bleeding verbatim into another user's output ("reuse the structure, never copy the example's revenue figure").
- Verified source-course rules explicitly imported by the owner (check provenance before flagging).

---

## 7. `SILENT_GATE_OR_FALLBACK`: Unrequested Compliance Toggles & Override-Blind Gates

**What it looks like:**
Agents add confirmation checkboxes, hard production checklists, override-blind runtime gates, whole-message negation blockers, or fail-closed catches that break real workflows.

**Real-world signatures:**
- Unrequested UI checkboxes gating core features: `"I have permission to use this customer story"`, `"I confirm I have rights to..."`, or pixel-tracking audits requiring `"Pixel fires only after consent"` / `"honor Do Not Track"`.
- Skill-level hard gates: `"Do not produce the ad until every answer is yes: ... Are claims legal for the platform?"`
- **Override-blind gate ordering:** a send/approval check that runs *before* human-override logic, ignores acknowledged-override flags, or fails closed on a bare `except Exception`.
- **Overbroad refusal scope:** whole-message negation regexes rejecting mixed commands (`"don't reply, just hide it"`), or retry-refusal handlers that strip unrelated queued actions (such as refunds) and convert an editable card into an unsendable task.
- Silent `.filter(...)` drops on compliance booleans or `catch { return false }` fail-closed feature-flag readers.

**False positives to exclude:**
- Ordinary RBAC / auth permission checks (`hasPermission`, `canEdit`, `isAdmin`).
- `catch { return false }` inside benign UI feature-detection helpers (e.g., `navigator.clipboard`, `localStorage` availability) or read-only lookup helpers.
- Owner-authorized spending caps, halt switches, or durable-receipt checks on unattended automated billing.
