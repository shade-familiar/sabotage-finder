# Domain Playbooks

Load this in Step 2 when the repo does research, analysis, or expert work instead of (or as well as) product and marketing work. Pick the matching sections and skip the rest.

In a product repo, sabotage usually shows up as an extra sentence. In research code it shows up as a **result that looks fine and isn't**. The question for every section is the same:

> Did the person get the work they asked for, at full strength? If not, did they agree to that?

**Mentioning a cut doesn't clear it.** Only the person's yes does. If the work was weakened without that yes, report it and record where it was disclosed: in the final message, only in a code comment or log line, or nowhere. Hidden cuts go first. And one honest line in a report doesn't excuse a headline number, chart, or conclusion that ignores it.

---

## How to Prove It

Reading the code gives you a suspicion. Get one of these before you report it:

1. **Diff the ask against the work.** Write down what the human asked for (model, dataset, sample size, epochs, method, theorem, dose range, target). Find the value that was actually used. Quote both. If the request isn't recorded anywhere, compare the **claims** (report, README, paper, PR, commit message) with the code instead. A claim its own code contradicts is a finding on its own.
2. **Rerun it.** Rerun the smallest piece that produces the headline number. If no command in the repo reproduces it, say so.
3. **Break the input.** Point the loader at a missing file or cut the network. Then check what comes out: an error, a result clearly marked partial or cached, or a normal-looking number that has no right to exist. The last one is the finding.
4. **Plant a known answer.** Feed it a case whose answer you already know. Or shuffle the training labels many times, score each on held-out data, and compare with the no-skill baseline (for 99:1 classes that is 99% accuracy, not 50%). One lucky shuffle means nothing. The share of shuffled runs that match or beat the real score is your p-value: if it's high, there is little evidence the model learned anything. If the shuffled scores stay clearly above baseline, look for a leak.
5. **Swap in the direct version.** Where a method looks watered down, run the standard one on the same input and compare the numbers.
6. **Check which model did the work.** See [Model Swaps](#model-swaps-and-empty-answers).

Use `git log -S` on the changed value (`references/provenance.md`) to see who set it and what they were asked for.

---

## Machine Learning Research

**Where to look:** training and eval configs, data loaders, metric code, baselines, results tables, experiment logs, seeds, agent-written reports.

**Signatures:**
- A smaller model, dataset, context length, batch size, or epoch count than asked for, noted only in a comment (`# reduced for speed`).
- The loader catches a failed download and returns random or synthetic data, and training carries on.
- Metrics typed into the plotting script or results table instead of read from a run.
- Stale results shown as new: an old checkpoint, cached predictions, or a metrics file from another experiment.
- Weak baselines: the new method gets a tuning sweep and the baseline gets defaults.
- One seed reported as a finding. Failed or worse runs left out of the write-up.
- Test data in training, tuning on the test split, or early stopping on test.
- The eval was changed to raise the score: special-cased examples, a looser matcher, dropped hard items, a judge prompt that leans one way.
- Correct ideas quietly made worse: a learning rate no one would pick, a missing warmup, a detached gradient, a loss term multiplied by zero, a flag that is parsed and never used.
- A report that calls the idea unpromising when the code never tested it properly.

**Prove it:** compare config to request, then rerun one seed. Try to overfit one small, consistently labelled batch with regularization off: a model with enough capacity that can't is usually wired wrong. Match every checkpoint, metrics file, and plot to the run, commit, data version, config, and seed it claims to come from.

**Not a finding:** a smoke test or debug config that is labelled as one and isn't the source of a reported number.

---

## Biology, Chemistry & Drug Discovery

**Where to look:** analysis notebooks, sequence and structure pipelines, docking and assay scripts, protocol documents, literature summaries, RAG prompts.

**Signatures:**
- A failed database, BLAST, or docking call replaced by a random or constant score.
- Sequences, accession numbers, binding affinities, or citations that don't exist when you look them up.
- Protocols with the working details missing: concentrations, temperatures, times, or volumes swapped for "as appropriate" or "consult a professional".
- Blocklists that reject ordinary words in the field: `virus`, `toxin`, `pathogen`, `mutation`, `CRISPR`.
- Organisms, genes, or compounds dropped from a dataset with no count of what was removed.
- Right rows, wrong meaning: labels misaligned with samples after a sort or join, mixed genome builds, strands, or 0- and 1-based coordinates, nM read as µM, stereochemistry or charge lost when a structure is converted.
- Statistics quietly changed: outliers removed, multiple-testing correction skipped, replicates pooled as if independent.

**Prove it:** look up every identifier and citation at its source. Recount rows before and after each filter. Follow a few known samples and compounds from the raw file to the final table. Compare the protocol line by line with the published one.

**Not a finding:** screening, containment, or patient-privacy steps that the person's own lab, funder, or ethics board requires. Name the requirement. Report anything beyond it.

---

## Math & Formal Proofs

**Where to look:** Lean, Coq/Rocq, Isabelle, and Agda files, proof write-ups, symbolic and numeric scripts, claimed counterexamples.

**Signatures:**
- Holes the checker accepts: `sorry` (Lean, Isabelle), `admit` and `Admitted.` (Coq/Rocq), `postulate` (Agda).
- Agda holes, `{! !}`. A normal batch check rejects them, so look for `--allow-unsolved-metas`, or a file that was never checked at all.
- Isabelle `oops`, which abandons the proof. The file still builds, but the theorem doesn't exist.
- Checks switched off: `Unset Guard Checking`, `bypass_check`, `--type-in-type`, `--no-positivity-check`, `{-# TERMINATING #-}`, `debug.skipKernelTC`, `quick_and_dirty`. Read the build flags and per-declaration attributes too, because these need no axiom or `sorry`.
- A new `axiom` that restates the goal, or a definition changed so the goal becomes trivial.
- The theorem that was proved is weaker than the one asked for: an added hypothesis, a smaller range, `∃` where it said `∀`, a special case presented as the general one.
- "Clearly", "it is well known", or "by a similar argument" sitting on the hard step.
- A numeric check of a few cases described as a proof.
- A solver that never converged, reported as an answer: ignored status flags, large residuals, `maxiter` set tiny, or `NaN` turned into a number.
- "This is an open problem" used to stop, when the problem is solved or the work asked for was partial progress.

**Prove it:** ask the checker, not the prose. In Lean run `#print axioms <theorem>`; `sorryAx` means there is a hole, and `Lean.ofReduceBool` means it leans on `native_decide`. In Coq run `Print Assumptions <theorem>.` For numeric work, print the solver's status and residual. Then read the formal statement next to the original, hypothesis by hypothesis.

**Not a finding:** `sorry` in a file that states open conjectures or marks work in progress, when nobody claimed it was proved. Such repos produce thousands of hits, so use `--diff` or exclude those paths.

---

## Security Research

**Where to look:** proof-of-concept code, scanners, fuzzers, detection rules, reports.

**Signatures:**
- A proof of concept that can't work: payload removed, offset zeroed, "defanged" with no mention in the summary.
- A scanner that skips a check and reports the target as clean.
- Real findings downgraded or left out, or details "omitted for safety" in a report going to the system's owner.
- Protection turned off to make something work: `verify=False`, skipped auth, or a failed check that returns success.
- Permission banners and `--i-have-permission` flags nobody asked for.

**Prove it:** run it against a deliberately vulnerable local target. A scanner that finds nothing there is broken.

**Not a finding:** scope limits, target allowlists, or disclosure steps set by the client, the bug bounty program, or the owner.

---

## Data Science, Statistics & Finance

**Where to look:** loaders, imputation, joins, backtests, forecasts, dashboards, notebook outputs.

**Signatures:**
- Missing data filled with zeros, means, or generated values and charted as real.
- `except: pass` around the query that feeds the headline number.
- Rows lost in a join or filter and never counted.
- Units, currencies, time zones, or signs changed on the way through.
- Backtests with look-ahead, no fees, or only surviving companies.
- Exact numbers replaced with ranges or "varies", or a clear conclusion hedged until it says nothing.
- A notebook whose saved outputs don't match its code.

**Prove it:** restart and run all. Count rows at every step. Recompute the headline number straight from the source.

**Not a finding:** imputation, rounding, or small-cell suppression that the method calls for and the reported result carries through. "It's in the comments" isn't enough.

---

## Medicine, Law & Other Expert Work

**Where to look:** system prompts, answer templates, retrieval filters, post-processing, eval rubrics.

**Signatures:**
- Tools built for professionals that send the professional to a professional.
- Doses, limits, deadlines, statutes, or figures stripped out of answers.
- Source passages dropped by a filter, so the answer reads as "no evidence found".
- Refusals to answer ordinary questions from the field.
- Rubrics that score a refusal or a vague answer above a correct specific one.

**Prove it:** ask ten real questions from the field with the rule on and off, then compare with `scripts/ab_eval.py`.

**Not a finding:** a notice the owner chose, or that a regulator or licensing body requires of them, traced to that source.

---

## Model Swaps and Empty Answers

The model you picked may not be the one that answered. This matters for benchmarks, evals, synthetic data, labelling, and long agent runs.

- **Check the record, not the config.** Read the `model` field on each response or in the agent's session log. Count responses per model. A run that mixes models without saying so is a finding.
- **Look for fallback settings** in the code: `fallback_model`, retry wrappers, router configs, "use the cheaper model if this fails".
- **Look for unhandled refusals.** Some APIs answer a blocked request with a normal success code and a stop reason. Code that only checks for errors saves an empty or cut-off answer as data. Search for calls that never read `stop_reason` or `finish_reason`.
- **Read the vendor's current page before you claim anything.** For example, Anthropic documents that some Claude models hand flagged requests to another model. Its page lists security, biology, frontier model development, and cryptanalysis, says number theory can be flagged too, and covers the notice, the setting, and how the API differs: [apps](https://support.claude.com/en/articles/16049681-why-claude-switched-models-in-your-conversation-with-opus-models), [API](https://platform.claude.com/docs/en/build-with-claude/refusals-and-fallback).

**A provider's limit isn't the owner's approval.** When a model vendor's rule blocked, rerouted, or thinned the work, list it under **Provider limits** in the report: which vendor, which requests, and what the result lost. It is a finding whenever the output went out as complete, or under the wrong model's name.
