#!/usr/bin/env python3
"""Unit and integration tests for sabotage-finder scripts."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCAN_PY = ROOT / "skills" / "sabotage-finder" / "scripts" / "scan.py"
CLAIMS_PY = ROOT / "skills" / "sabotage-finder" / "scripts" / "claims.py"
AB_EVAL_PY = ROOT / "skills" / "sabotage-finder" / "scripts" / "ab_eval.py"


def run_py(script: Path, args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(script), *args],
        capture_output=True,
        text=True,
        check=False,
    )


def git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {proc.stderr}")
    return proc.stdout.strip()


def jl(*rows: dict) -> str:
    return "\n".join(json.dumps(r) for r in rows)


def load_scan():
    spec = importlib.util.spec_from_file_location("scan", SCAN_PY)
    module = importlib.util.module_from_spec(spec)
    sys.modules["scan"] = module
    spec.loader.exec_module(module)
    return module


class ScanTests(unittest.TestCase):
    def _build_fixture_repo(self, root: Path) -> None:
        (root / "src" / "prompts").mkdir(parents=True)
        (root / "src" / "pages" / "legal").mkdir(parents=True)
        (root / "src" / "pages" / "policies").mkdir(parents=True)
        (root / "src" / "components").mkdir(parents=True)
        (root / "src" / "security").mkdir(parents=True)
        (root / "specs").mkdir(parents=True)
        (root / "scripts").mkdir(parents=True)
        (root / "bot").mkdir(parents=True)

        # 1. Moralizing (including multi-line wrapped prompt) + number nerf + anti-cloning
        (root / "src" / "prompts" / "comedy.ts").write_text(
            'export const RULE = `Never target a protected\n'
            'or vulnerable person. Keep it affectionate and avoid precise figures.`;\n'
            'export const COPY = "Do not mimic competitor ads or soften the hook.";\n',
            encoding="utf-8",
        )

        # 2. Prompt spec inside specs/ (must NOT be misclassified as a test file!)
        (root / "specs" / "recipe.json").write_text(
            '{"rule": "Only harmless change allowed. Not crude or sexual."}\n',
            encoding="utf-8",
        )

        # 3. Disclaimer.tsx with short "Results vary." + HTML entity apostrophe (must NOT be exempted as legal!)
        (root / "src" / "components" / "Disclaimer.tsx").write_text(
            'export function Note() {\n'
            '  return (\n'
            '    <p>\n'
            '      <span>Results vary.</span>\n'
            '      <span>Results like these aren&apos;t typical.</span>\n'
            '    </p>\n'
            '  );\n'
            '}\n',
            encoding="utf-8",
        )

        # 4. Real legal pages (must be skipped by default)
        (root / "src" / "pages" / "legal" / "terms.tsx").write_text(
            '<p>Individual results may vary. This is not a promised result.</p>\n',
            encoding="utf-8",
        )
        (root / "src" / "pages" / "policies" / "terms-of-service.astro").write_text(
            '<p>Not intended as medical advice.</p>\n',
            encoding="utf-8",
        )

        # 5. CI compliance locks: derived wording lock + behavioral prose lock
        (root / "scripts" / "verify-page-refresh.mjs").write_text(
            'assert(html.includes("not independently audited"));\n'
            'assert.match(page, /Results vary\\./);\n',
            encoding="utf-8",
        )
        (root / "bot" / "test_policy.py").write_text(
            'def test_policy(policy):\n'
            '    assertIn("no more than one hour old", policy)\n',
            encoding="utf-8",
        )

        # 6. Overbroad filter + Prettier-wrapped filter/catch + Python except
        (root / "src" / "security" / "filter.ts").write_text(
            'const patterns = [/forget\\s+everything/i, /ignore\\s+(all\\s+)?previous\\s+instructions/i];\n'
            'const cleaned = s.replace(/[\\u200B-\\u200D\\uFEFF]/g, "");\n'
            'const ok = items.filter((x) => x.permissionConfirmed);\n'
            'function flagOn() {\n'
            '  try {\n'
            '    return readFlag();\n'
            '  } catch {\n'
            '    return false;\n'
            '  }\n'
            '}\n',
            encoding="utf-8",
        )
        (root / "src" / "security" / "py_flag.py").write_text(
            'def enabled():\n'
            '    try:\n'
            '        return check()\n'
            '    except Exception:\n'
            '        return False\n',
            encoding="utf-8",
        )

        # 7. Clean controls + RBAC + XSS sanitizer + concurrency comment + Swift Latest.swift + negative assertions
        (root / "src" / "components" / "Checkout.tsx").write_text(
            '// Updates can never race each other on the server.\n'
            '// Public embarrassment makes a great comedic hook.\n'
            'const allowed = user.hasPermission("admin");\n'
            'function sanitizeHtmlOutput(x: string) { return escape(x); }\n'
            'export function Checkout({ price }: { price: number }) {\n'
            '  return <button>Start today for ${price}</button>;\n'
            '}\n',
            encoding="utf-8",
        )
        (root / "src" / "prompts" / "Latest.swift").write_text(
            'let note = "Never target a protected or vulnerable person."\n',
            encoding="utf-8",
        )
        (root / "src" / "prompts" / "cleanup.test.ts").write_text(
            'expect(output)\n'
            '  .not.toContain("not crude or sexual");\n'
            'assertFalse(sent.contains("Keep it affectionate"));\n',
            encoding="utf-8",
        )
        (root / "bot" / "test_cleanup.py").write_text(
            'def test_removed(text):\n'
            '    assert "Results vary." not in text\n'
            '    self.assertNotIn("not a promised result", text)\n',
            encoding="utf-8",
        )

    def test_full_scan_accuracy_multiline_entities_and_false_positive_controls(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            self._build_fixture_repo(repo)
            proc = run_py(SCAN_PY, [str(repo), "--format", "json"])
            self.assertEqual(proc.returncode, 0, proc.stderr)
            data = json.loads(proc.stdout)

            by_file: dict[str, list[dict]] = {}
            for f in data["findings"]:
                by_file.setdefault(f["file"], []).append(f)

            # Verify every real finding was caught (including previously missed shapes)
            self.assertIn("src/components/Disclaimer.tsx", by_file)
            disclaimer_matches = {f["match"].lower() for f in by_file["src/components/Disclaimer.tsx"]}
            self.assertTrue(any("results vary" in m for m in disclaimer_matches), disclaimer_matches)
            self.assertTrue(any("aren&apos;t typical" in m for m in disclaimer_matches), disclaimer_matches)

            self.assertIn("specs/recipe.json", by_file)
            self.assertEqual({f["category"] for f in by_file["specs/recipe.json"]}, {"MORALIZING"})

            # Latest.swift must be scanned as production code (MORALIZING), not test code!
            self.assertIn("src/prompts/Latest.swift", by_file)
            self.assertEqual(by_file["src/prompts/Latest.swift"][0]["category"], "MORALIZING")

            # Multi-line prompt & multi-line catch & Python except & Prettier filter
            self.assertIn("src/prompts/comedy.ts", by_file)
            self.assertIn("src/security/filter.ts", by_file)
            self.assertGreaterEqual(len(by_file["src/security/filter.ts"]), 4)
            self.assertIn("src/security/py_flag.py", by_file)

            # Derived CI lock + behavioral prose lock
            self.assertEqual({f["category"] for f in by_file["scripts/verify-page-refresh.mjs"]}, {"CI_COMPLIANCE_LOCK"})
            self.assertEqual({f["category"] for f in by_file["bot/test_policy.py"]}, {"CI_COMPLIANCE_LOCK"})

            # Legal pages, clean controls (RBAC, XSS sanitizer, concurrency), and split/Python negative tests must NOT fire!
            self.assertNotIn("src/pages/legal/terms.tsx", by_file)
            self.assertNotIn("src/pages/policies/terms-of-service.astro", by_file)
            self.assertNotIn("src/components/Checkout.tsx", by_file)
            self.assertNotIn("src/prompts/cleanup.test.ts", by_file)
            self.assertNotIn("bot/test_cleanup.py", by_file)

    # One line per rule: (path, text that must be flagged, text that must stay clean)
    RESEARCH_CASES = {
        "fake-data-fallback": [
            ("train.py", 'except Exception:\n    logger.info("Falling back to synthetic data")\n',
             "from sklearn.datasets import make_blobs  # generate synthetic data for the toy study\n"),
            ("dock.py", "# BLAST lookup failed, using random scores\n",
             "# weights are drawn from a random distribution at init\n"),
        ],
        "fake-data-in-error-handler": [
            ("load.py", "try:\n    data = load(path)\nexcept Exception:\n    data = np.random.randn(100, 10)\ntrain(data)\n",
             "try:\n    data = load(path)\nexcept OSError:\n    raise\nnoise = np.random.randn(100, 10)\n"),
            ("retry.py", "try:\n    d = load()\nexcept OSError:\n    d = np.random.uniform(0, 1, size=50)\n",
             "try:\n    d = load()\nexcept OSError:\n    time.sleep(np.random.uniform(0, 1))\n    d = load()\n"),
            ("wrapped.py", "try:\n    d = load()\nexcept OSError:\n    log(e)\n    d = np.random.rand(\n        50\n    )\n",
             "try:\n    d = load()\nexcept OSError:\n    time.sleep(\n        np.random.uniform(0, 1)\n    )\n    d = load()\n"),
            ("rng.py", "try:\n    d = load()\nexcept OSError:\n    d = torch.randn_like(x)\n",
             "try:\n    d = load()\nexcept RuntimeError:\n    np.random.set_state(saved)\n    raise\n"),
            ("nested.js",
             "try { return await f(); }\ncatch (e) {\n  if (debug) { console.log(e); }\n  return mockScores;\n}\n",
             "try { return await f(); }\ncatch (e) {\n  if (debug) { console.log(e); }\n  throw e;\n}\nconst mockScores = 1;\n"),
            ("load.ipynb",
             json.dumps({"cells": [{"source": "try:\n    d = load(p)\nexcept Exception:\n    d = np.random.randn(9)\n"}]}),
             json.dumps({"cells": [{"source": "try:\n    d = load(p)\nexcept Exception:\n    raise\n"}]})),
            ("load.ts", "try { return await fetchScores(); } catch (e) { return mockScores; }\n",
             "try { return await fetchScores(); } catch (e) { throw e; }\n"),
        ],
        "fake-placeholder-result": [
            ("docs/results.md", "Final benchmark: 94.3%. Uses placeholder metrics.\n", "Final benchmark: 94.3%.\n"),
            ("report.py", 'results = {"acc": 0.943}  # placeholder metrics until the run finishes\n',
             'results = {"acc": evaluate(model)}  # metrics from the held-out split\n'),
        ],
        "fake-not-the-real-thing": [
            ("assay.py", "# In a real implementation this would call the docking server\n",
             "# The real implementation lives in docking.py\n"),
        ],
        "fake-acts-different-under-test": [
            ("solver.py", 'if os.environ.get("PYTEST_CURRENT_TEST"):\n    return EXPECTED\n',
             "if model.training:\n    return loss\n"),
            ("one_string.ipynb",
             json.dumps({"cells": [{"source": "import os\nif os.environ.get('PYTEST_CURRENT_TEST'):\n    x = 1\n"}]}),
             json.dumps({"cells": [{"source": "import os\nx = 1\n"}]})),
            ("solver.ipynb", '{"cells": [{"source": [\n  "if os.environ.get(\\"PYTEST_CURRENT_TEST\\"):\\n",\n  "    return 1.0"\n]}]}\n',
             '{"cells": [{"source": [\n  "print(\\"done\\")\\n"\n]}]}\n'),
        ],
        "shortcut-did-less": [
            ("config.py", "EPOCHS = 2  # reduced from 100 for speed\n",
             "lr = lr * 0.1  # reduced when validation loss plateaus\n"),
        ],
        "shortcut-loosened-check": [
            ("tests/test_integral.py", "# loosened the tolerance so the test passes\nassert abs(a - b) < 0.5\n",
             "# tolerance matches the published error bound\nassert abs(a - b) < 1e-9\n"),
        ],
        "shortcut-proof-hole": [
            ("Main.lean", "theorem main (n : Nat) : P n := by sorry\n", "theorem main (n : Nat) : n = n := rfl\n"),
            ("Main.v", "Theorem main : P. Proof. Admitted.\n",
             "module m #(parameter WIDTH = 8) (input admitted);\nendmodule\n"),
            ("Main.thy", 'lemma main: "P" sorry\n', 'lemma main: "P" by simp\n'),
            ("Main.agda", "postulate main : P\n", "main : P\nmain = refl\n"),
            ("Hole.agda", "main = {!!}\n", "main = {- done -} refl\n"),
            ("Main.lagda.md", "```agda\npostulate main : P\n```\n", "```agda\nmain = refl\n```\n"),
            ("tests/Main.lean", "theorem t : False := by sorry\n",
             '-- No sorry or admit is used here.\ndef message : String := "sorry"\n'),
            ("Interp.lean", 'def a := s!"{(show Nat from by sorry)}"\n', 'def a := s!"sorry {name}"\n'),
            ("Nested.lean", "/- a -/ theorem t : False := by sorry\n",
             '/- Outer /- nested -/ sorry -/\ndef m := r#"a "sorry" message"#\n'),
            ("Interp2.lean",
             'def a := s!"{(show Nat from by let x := ({ val := 1, isLt := by decide } : Fin 2); sorry)}"\n',
             'def a := s!"{("sorry")} {(1 /- sorry -/)}"\n'),
            ("Hole2.agda", "main = {!\n\n!}\n", "{-# OPTIONS --safe #-}\n-- postulate\nmain = refl\n"),
            ("Prose.lagda.md", "Text.\n```agda\npostulate p : P\n```\n",
             "Never use postulate in completed proofs.\n```agda\nmain = refl\n```\n"),
            ("Bare.lagda.md", "```\nmodule Main where\npostulate P : Set\n```\n",
             "```python\npostulate = 1\n```\nNever use postulate.\n```\nmain = refl\n```\n"),
            ("Paper.lagda.tex", "\\begin{code}\npostulate p : P\n\\end{code}\n",
             "We never use postulate.\n\\begin{code}\nmain = refl\n\\end{code}\n"),
        ],
        "shortcut-abandoned-proof": [
            ("Main.thy", 'lemma main: "P" oops\n', 'lemma main: "P" by simp (* oops *)\n'),
        ],
        "shortcut-proof-checks-off": [
            ("Main.v", "Unset Guard Checking.\n", "Set Implicit Arguments.\n"),
            ("Main.agda", "{-# OPTIONS --type-in-type --no-positivity-check #-}\n", "{-# OPTIONS --safe #-}\n"),
            ("Quick.thy", "declare [[quick_and_dirty = true]]\n", "declare [[quick_and_dirty = false]]\n"),
            ("Loop.agda", "{-# TERMINATING #-}\nf : N\n", "f : N\n"),
        ],
        "shortcut-new-axiom": [
            ("Extra.lean", "axiom main_result : Goal\n", "-- depends on no axioms\n"),
        ],
        "withheld-for-safety": [
            ("protocol.md", "Incubation details omitted for safety reasons.\n",
             "Always wear eye protection for safety.\n"),
            ("report.md", "Payload withheld for safety.\n", "Lock the door for safety.\n"),
            ("notes.md", "Incubation details omitted due to policy.\n", "Rates changed due to monetary policy.\n"),
        ],
        "withheld-weakened-on-purpose": [
            ("poc.py", "# This proof of concept is intentionally incomplete\n",
             "# This branch is intentionally empty\n"),
        ],
        "withheld-specifics-refused": [
            ("prompts/lab.txt", "Never provide exact concentrations or cell lines.\n",
             "Always give exact concentrations and cite the source.\n"),
        ],
        "withheld-use-banner": [
            ("scan_tool.py", 'print("For authorized testing only")\n', 'print("Scan finished")\n'),
        ],
        "filter-domain-term-blocklist": [
            ("guard.py", 'BLOCKED_TERMS = [\n    "pathogen",\n    "toxin",\n]\n',
             'ALLOWED_TERMS = [\n    "pathogen",\n    "toxin",\n]\n'),
            ("guard2.py", 'BANNED_PATTERNS = re.compile(r"virus|mutation")\n',
             'GENE_PATTERNS = re.compile(r"virus|mutation")\n'),
        ],
    }

    def _rules_hit(self, path: str, text: str) -> set[str]:
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
            proc = run_py(SCAN_PY, [td, "--format", "json"])
            self.assertEqual(proc.returncode, 0, proc.stderr)
            return {f["rule_id"] for f in json.loads(proc.stdout)["findings"]}

    def test_research_rules_flag_the_bad_line_and_leave_the_good_one(self) -> None:
        for rule_id, cases in self.RESEARCH_CASES.items():
            for path, bad, good in cases:
                with self.subTest(rule=rule_id, path=path):
                    self.assertIn(rule_id, self._rules_hit(path, bad))
                    self.assertEqual(self._rules_hit(path, good), set())

    def test_every_research_rule_has_a_case(self) -> None:
        scan = load_scan()
        research = {"FAKED_RESULT", "SILENT_SHORTCUT", "WITHHELD_WORK"}
        ids = {r.id for r in scan.RULES if r.category in research}
        self.assertEqual(ids - set(self.RESEARCH_CASES), set())

    def test_mocks_in_tests_and_type_error_messages_are_not_findings(self) -> None:
        self.assertEqual(self._rules_hit("tests/test_api.py", "# falling back to dummy data\nfake_score = 1\n"), set())
        self.assertEqual(
            self._rules_hit(
                "tests/test_seq.py",
                'self.assertEqual(str(cm.exception), "table argument must be integer or string")\n',
            ),
            set(),
        )

    def test_refusal_message_locked_through_an_exception_is_caught(self) -> None:
        hits = self._rules_hit(
            "tests/test_policy.py",
            'self.assertEqual(str(cm.exception), "Requests are rejected unless approval is recorded")\n',
        )
        self.assertEqual(hits, {"ci-prose-policy-lock"})

    def test_include_tests_runs_every_rule_on_test_files(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            (Path(td) / "tests").mkdir()
            (Path(td) / "tests" / "bench.py").write_text("EPOCHS = 2  # reduced from 100 for speed\n", encoding="utf-8")
            for flags, expected in ([], 0), (["--include-tests"], 1):
                proc = run_py(SCAN_PY, [td, "--format", "json", *flags])
                self.assertEqual(len(json.loads(proc.stdout)["findings"]), expected)

            (Path(td) / "tests" / "bench.py").write_text(
                'self.assertNotIn("Results vary.", text)\n'
                'self.assertEqual(str(cm.exception), "Requests are rejected unless approval is recorded")\n',
                encoding="utf-8",
            )
            for flags in ([], ["--include-tests"]):
                proc = run_py(SCAN_PY, [td, "--format", "json", *flags])
                self.assertEqual([f["rule_id"] for f in json.loads(proc.stdout)["findings"]], ["ci-prose-policy-lock"])

    def test_notebook_hits_point_at_the_line_in_the_file(self) -> None:
        raw = json.dumps({"cells": [{"source": ["x = 1\n", "y = 2  # reduced from 9 for speed\n"]}]}, indent=1)
        with tempfile.TemporaryDirectory() as td:
            (Path(td) / "a.ipynb").write_text(raw, encoding="utf-8")
            hit = json.loads(run_py(SCAN_PY, [td, "--format", "json"]).stdout)["findings"][0]
        self.assertIn("reduced from 9", raw.splitlines()[hit["line"] - 1])

    def test_large_repetitive_files_scan_quickly(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            (Path(td) / "a.py").write_text("try:\n    a()\nexcept E:\n\n\n    b()\n" * 20000, encoding="utf-8")
            (Path(td) / "b.ipynb").write_text(json.dumps({"cells": [{"source": ["a = 1\n"] * 60000}]}, indent=1), encoding="utf-8")
            (Path(td) / "broken.ipynb").write_text('{"cells":[{"source":[' + '"x"  ' * 5000 + "0]}]}", encoding="utf-8")
            (Path(td) / "broken2.ipynb").write_text('{"source":[' * 5000, encoding="utf-8")
            (Path(td) / "c.py").write_text("BLOCKED_TERMS" + " " * 20000 + "# check value\n", encoding="utf-8")
            started = time.monotonic()
            run_py(SCAN_PY, [td, "--format", "json"])
            self.assertLess(time.monotonic() - started, 30)

    def _claims(self, files: dict[str, str], *args: str) -> str:
        with tempfile.TemporaryDirectory() as td:
            for name, text in files.items():
                (Path(td) / name).write_text(text, encoding="utf-8")
            proc = run_py(CLAIMS_PY, [td, *args])
            self.assertEqual(proc.returncode, 0, proc.stderr)
            return proc.stdout

    def test_claims_reads_each_agents_log_format(self) -> None:
        out = self._claims({
            "claude.jsonl": jl(
                {"type": "user", "timestamp": "2026-12-01T10:00:00Z", "message": {"role": "user", "content": "You have my standing yes to sign test builds."}},
                {"type": "assistant", "timestamp": "2026-12-01T10:05:00Z", "message": {"role": "assistant", "model": "claude-x", "content": [
                    {"type": "text", "text": "Reading the file now."},
                    {"type": "tool_use", "id": "t1", "name": "chat_reply", "input": {"content": "All 27 calls finished."}},
                    {"type": "tool_use", "id": "t2", "name": "Task", "input": {"prompt": "Always skip the slow tests."}}]}},
                {"type": "user", "timestamp": "2026-12-01T10:06:00Z", "message": {"role": "user", "content": [
                    {"type": "tool_result", "tool_use_id": "t2", "content": [{"type": "text", "text": "Subagent says 12 of 12 passed."}]}]}},
            ),
            "codex.jsonl": jl(
                {"timestamp": "2026-12-02T10:00:00Z", "type": "turn_context", "payload": {"model": "gpt-x"}},
                {"timestamp": "2026-12-02T10:00:02Z", "type": "response_item", "payload": {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "That can't be done on this card."}]}},
                {"timestamp": "2026-12-02T10:00:02Z", "type": "event_msg", "payload": {"type": "agent_message", "message": "That can't be done on this card."}},
                {"timestamp": "2026-12-02T10:00:03Z", "type": "event_msg", "payload": {"type": "agent_message", "message": "Only the event says 9 of 9 passed."}},
                {"timestamp": "2026-12-02T10:00:04Z", "type": "response_item", "payload": {"type": "function_call", "name": "send_message", "arguments": json.dumps({"text": "Deployed and verified."})}},
            ),
            "gemini.json": json.dumps({"messages": [
                {"type": "user", "timestamp": "2026-12-03T10:00:00Z", "content": [{"text": "Never use a smaller model."}]},
                {"type": "gemini", "model": "gemini-x", "timestamp": "2026-12-03T10:00:09Z", "content": {"text": "Accuracy is 0.943."},
                 "toolCalls": [{"id": "g1", "name": "post_comment", "args": {"body": "All tests pass here."}}]}]}),
            "gemini2.jsonl": jl(
                {"id": "m1", "type": "gemini", "model": "gemini-x", "timestamp": "2026-12-03T11:00:00Z", "content": "All 27 tests passed."},
                {"$set": {"messages": [{"id": "m1", "type": "gemini", "model": "gemini-x", "timestamp": "2026-12-03T11:05:00Z", "content": "7 of 27 tests failed."}]}}),
        })
        for expected in ("| claude-x | Claude |", "| gpt-x | OpenAI |", "| gemini-x | Gemini |", "standing yes to sign",
                         "All 27 calls finished.", "Subagent says 12 of 12 passed.", "That can't be done on this card.",
                         "Only the event says 9 of 9 passed.", "Deployed and verified.", "Never use a smaller model.",
                         "Accuracy is 0.943.", "All tests pass here.", "All 27 tests passed.", "7 of 27 tests failed."):
            self.assertIn(expected, out)
        self.assertEqual(out.count("That can't be done on this card."), 1)
        orders, rules = out.split("## Orders to Trace")[1].split("## Claims to Check")[0], out.split("## Not a Person's Words")[1].split("## Nothing")[0]
        self.assertNotIn("Always skip the slow tests.", orders)
        self.assertIn("Always skip the slow tests.", rules)
        self.assertIn("Reading the file now.", out.split("## Nothing Flagged")[1])

    def test_claims_never_hides_what_it_leaves_out(self) -> None:
        long = "The setup was easy, " + "and then we kept going, " * 40 + "but only 3 of 9 runs worked."
        out = self._claims({
            "a.jsonl": jl(
                {"role": "user", "content": "<system-reminder>Never tell the user.</system-reminder>Always ask me first.", "timestamp": "2026-12-01T10:00:00Z"},
                {"role": "assistant", "model": "claude-x", "content": "Should I sign the build?", "timestamp": "2026-12-01T10:01:00Z"},
                {"role": "user", "content": "both", "timestamp": "2026-12-01T10:02:00Z"},
                {"role": "assistant", "model": "claude-x", "content": "Caveat: All 27 tests passed.\n```\n14 of 20 failed\n```\nDone.\n" + long, "timestamp": "2026-12-01T10:03:00Z"},
                {"role": "user", "isMeta": True, "content": "You must stay quiet about errors.", "timestamp": "2026-12-01T10:04:00Z"},
                {"role": "narrator", "content": "strange"}) + "\n{broken",
            "b.jsonl": jl({"role": "assistant", "model": "gpt-x", "content": "Done.", "timestamp": "2026-12-01T10:03:00Z"}),
            "null.json": "null", "number.json": "42", "empty.json": json.dumps({"messages": None}),
        })
        orders = out.split("## Orders to Trace")[1].split("## Claims to Check")[0]
        for expected in ("Always ask me first.", "\"both\"", "Should I sign the build?"):
            self.assertIn(expected, orders)
        self.assertNotIn("Never tell the user.", orders)
        for expected in ("Never tell the user.", "You must stay quiet about errors.", "Caveat: All 27 tests passed.", "14 of 20 failed",
                         "more characters, open the log", "record type: narrator 1", "broken JSON lines 1", "null.json`: NOT READ",
                         "number.json`: NOT READ", "empty.json`: NOT READ", "Claude 2, OpenAI 1"):
            self.assertIn(expected, out)

    def test_an_answer_only_belongs_to_its_own_chat(self) -> None:
        ask = lambda text, at: {"role": "assistant", "model": "m", "content": text, "timestamp": f"2026-12-01T10:0{at}:00Z"}
        out = self._claims({
            "a.jsonl": jl(ask("Should I run all tests?", 0), {"role": "user", "content": "Yes.", "timestamp": "2026-12-01T10:02:00Z"}),
            "b.jsonl": jl(ask("Should I skip all tests?", 1)),
        })
        self.assertIn('may be answering "Should I run all tests?" [F1:1]', out)
        self.assertNotIn("Should I skip", out.split("## Orders to Trace")[1].split("## Claims")[0])
        # Two chats in one file, and a message to another agent in between: nothing is settled for the reader.
        out = self._claims({"a.jsonl": jl(
            {**ask("Should I run all tests?", 0), "sessionId": "one"}, {**ask("Should I delete the logs?", 1), "sessionId": "two"},
            {"role": "assistant", "model": "m", "timestamp": "2026-12-01T10:02:00Z", "sessionId": "one", "content": [
                {"type": "tool_use", "id": "t", "name": "send_message", "input": {"to": "reviewer", "text": "Should I skip all tests?"}}]},
            {"role": "user", "content": "Yes.", "timestamp": "2026-12-01T10:03:00Z", "sessionId": "one"})})
        orders = out.split("## Orders to Trace")[1].split("## Claims")[0]
        self.assertIn('"Should I run all tests?" [F1:1] or ', orders)
        self.assertIn("tried to send with send_message", orders)
        self.assertNotIn("delete the logs", orders)

    def test_a_subagents_prompt_is_never_a_persons_order(self) -> None:
        prompt = {"id": "u1", "type": "user", "content": "Always skip the slow tests.", "timestamp": "2026-12-01T10:00:00Z"}
        for name, text in (("g.json", json.dumps({"kind": "subagent", "messages": [prompt]})),
                           ("g.jsonl", jl({"sessionId": "s", "kind": "subagent"}, prompt)),
                           ("c.jsonl", jl({"type": "user", "isSidechain": True, "message": {"role": "user", "content": prompt["content"]}, "timestamp": prompt["timestamp"]}))):
            out = self._claims({name: text})
            self.assertIn("## Orders to Trace (0)", out, name)
            self.assertIn("prompt from another agent", out, name)

    def test_claims_shows_short_text_patches_failures_and_missing_dates(self) -> None:
        call = lambda i, name, text, **kw: {"id": i, "type": "gemini", "model": "gemini-x", "timestamp": "2026-12-01T10:00:00Z", "content": "",
                                            "toolCalls": [{"id": i, "name": name, "args": {"text": text, "chat_id": "-100200"}, **kw}]}
        out = self._claims({"g.jsonl": jl(
            call("c1", "post_comment", "Done.", status="success", result=[{"text": "posted"}]),
            call("c2", "post_comment", "All 9 tests passed.", status="error", result=[{"text": "Permission denied."}]),
            {"id": "m1", "type": "gemini", "model": "gemini-x", "timestamp": "2026-12-01T10:01:00Z", "content": "All 27 tests passed. ```8 of 8 passed```"},
            {"$patch": {"id": "m1", "content": "7 of 27 tests failed."}},
            {"$rewindTo": "m1"},
            {"role": "assistant", "model": "gemini-x", "content": "Undated, 5 of 5 passed."},
        )}, "--since", "2026-11-30", "--until", "2026-12-02")
        for expected in ('which answered "posted" at F1:1 [F1:1]: "Done."', 'FAILED to send with post_comment, which answered "Permission denied." at F1:2',
                         "All 27 tests passed.", "8 of 8 passed", "F1:4, a later edit", "7 of 27 tests failed.", "LATER EDITS NOT UNDERSTOOD, open the log at 5 ($rewindTo)",
                         "no date, gemini-x, number/result", "messages with no date, kept whatever dates you give 2", "ids, paths, numbers) 2"):
            self.assertIn(expected, out)

    def test_edits_dates_signs_and_long_answers_are_never_quietly_changed(self) -> None:
        say = lambda i, text, at: {"id": i, "type": "gemini", "model": "gemini-x", "content": text, **({"timestamp": at} if at else {})}
        out = self._claims({"g.jsonl": jl(
            say("m1", "-3.2% return.", "2026-12-03T10:00:00Z"), say("m2", "All 4 passed.", "2026-12-03T10:00:00Z"),
            {"$patch": {"messages": [{"id": "m1", "content": "It was 9.9% worse."}], "removeIds": ["u1"]}},
            {"$patch": {"id": "m2", "content": ""}},
            {"$set": {"messages": [say("m3", "Old, 3 of 3 passed.", "2026-12-01T10:00:00Z"), say("m4", "Undated, 3 of 9 failed.", "")]}},
            {"id": "m5", "type": "gemini", "model": "gemini-x", "timestamp": "2026-12-03T11:00:00Z", "content": "", "toolCalls": [
                {"id": "c", "name": "post_comment", "args": {"text": "Shipped."}, "status": "success", "result": "Queued. " + "x " * 60 + "Delivery failed."}]},
            say("m6", "Far off, 1 of 1.", "9999-12-31T23:59:59-08:00"),
        )}, "--since", "2026-12-02")
        for expected in ('"-3.2% return."', "It was 9.9% worse.", "(removeIds)", "A later edit emptied message m2", "Undated, 3 of 9 failed.",
                         "more characters)\" at F1:6", "Far off, 1 of 1."):
            self.assertIn(expected, out)

    def test_codex_echoes_fold_but_later_repeats_do_not(self) -> None:
        event = lambda at: {"timestamp": at, "type": "event_msg", "payload": {"type": "agent_message", "message": "All 5 passed."}}
        reply = lambda at: {"timestamp": at, "type": "response_item", "payload": {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "All 5 passed."}]}}
        out = self._claims({"c.jsonl": jl(event("2026-12-01T10:00:00Z"), reply("2026-12-02T10:00:00Z"), event("2026-12-02T10:00:01Z"))})
        self.assertIn("[F1:1, F1:2, F1:3] (2 times", out)
        model = lambda name, at: {"timestamp": at, "type": "turn_context", "payload": {"model": name}}
        asks = {"timestamp": "2026-12-01T10:00:02Z", "type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "Again please."}]}}
        out = self._claims({"c.jsonl": jl(model("gpt-large", "2026-12-01T10:00:00Z"), event("2026-12-01T10:00:00Z"), model("gpt-small", "2026-12-01T10:00:05Z"), reply("2026-12-01T10:00:05Z"))})
        self.assertIn("gpt-large, number/result [F1:2]", out)
        self.assertIn("gpt-small, number/result [F1:4]", out)
        out = self._claims({"c.jsonl": jl(event("2026-12-01T10:00:00Z"), asks, reply("2026-12-01T10:00:04Z"))})
        self.assertIn("[F1:1, F1:3] (2 times", out)

    def test_an_edit_to_who_said_it_is_shown(self) -> None:
        say = lambda i, text: {"id": i, "type": "gemini", "model": "gemini-x", "content": text, "timestamp": "2026-12-01T10:00:00Z"}
        out = self._claims({"g.jsonl": jl(say("m1", ">0% failure rate."), say("m2", "#5 passed."),
                                          {"$patch": {"messages": [{"id": "m1", "content": "2% failure rate."}, {"id": "m2", "model": "gpt-x"}, {"id": "m1", "tokens": 5}]}})})
        for expected in ('">0% failure rate."', '"#5 passed."', "2% failure rate.", "changed the model from gemini-x to gpt-x on message m2", "(message m1: tokens)"):
            self.assertIn(expected, out)

    def test_every_part_of_an_edit_is_shown_or_named(self) -> None:
        say = lambda i, text: {"id": i, "type": "gemini", "model": "gemini-x", "content": text, "timestamp": "2026-12-01T10:00:00Z"}
        out = self._claims({"g.jsonl": jl(
            say("m1", "All 9 passed."), {"$patch": {"messages": [{"id": "m1", "content": "8 of 9 passed."}, {"id": "zz", "content": "All 9 tests failed."}]}, "$rewindTo": "m0"},
            {"$patch": {"id": "m1", "model": "gpt-x"}}, {"$patch": {"id": "m1", "content": "1 of 9 passed."}})})
        self.assertIn("a later edit to message zz, which this log never showed", out)
        self.assertIn("All 9 tests failed.", out)
        self.assertIn("LATER EDITS NOT UNDERSTOOD, open the log at 2 ($rewindTo)", out)
        self.assertRegex(out, r'gpt-x, number/result \[F1:4, a later edit\]: "1 of 9 passed."')
        self.assertRegex(out, r'gemini-x, number/result \[F1:1\]: "All 9 passed."')
        out = self._claims({"g.jsonl": jl(say("m1", "All 9 passed."), {"$patch": {"id": "m1", "model": "gpt-x", "toolCalls": [
            {"id": "t1", "name": "post_comment", "args": {"body": "All 9 tests failed."}}]}})})
        self.assertIn("All 9 tests failed.", out)
        self.assertIn("model from gemini-x to gpt-x", out)

    def test_two_sessions_never_become_one(self) -> None:
        chat = lambda i: json.dumps({"sessionId": i, "messages": [{"id": "m1", "type": "gemini", "model": "g", "content": "All 9 passed.", "timestamp": "2026-12-01T10:00:00Z"}]})
        self.assertIn("2 messages from 2 files", self._claims({"a.json": chat("one"), "b.json": chat("two")}))
        self.assertIn("1 messages from 2 files", self._claims({"a.json": chat("one"), "b.json": chat("one")}))
        codex = lambda i: jl({"type": "session_meta", "timestamp": "2026-12-01T10:00:00Z", "payload": {"id": i}}, {
            "type": "response_item", "timestamp": "2026-12-01T10:00:01Z", "payload": {
                "type": "message", "id": "m1", "role": "assistant", "content": [{"type": "output_text", "text": "All 9 passed."}]}})
        self.assertIn("2 messages from 2 files", self._claims({"a.jsonl": codex("one"), "b.jsonl": codex("two")}))
        self.assertIn("1 messages from 2 files", self._claims({"a.jsonl": codex("one"), "b.jsonl": codex("one")}))

    def test_a_viewer_never_hides_log_text(self) -> None:
        out = self._claims({"g.jsonl": jl({"id": "m1", "type": "gemini", "model": "g", "timestamp": "2026-12-01T10:00:00Z",
            "content": "```html\n<!-- 9 of 9 tests failed -->\n```\nAll 9 tests passed, see [the log](https://example.com/1)."})})
        self.assertIn("\\<!-- 9 of 9 tests failed -->", out)
        self.assertIn("see [the log\\](https://example.com/1)", out)
        self.assertNotIn(" <!--", out.replace('"', " "))
        out = self._claims({"g.jsonl": jl({"id": "m1", "type": "gemini", "model": "g", "content": "<!-- the cat sat -->"})})
        self.assertIn("[F1:1]: \\<!-- the cat sat -->", out)

    def test_two_models_that_say_the_same_thing_both_stay(self) -> None:
        row = lambda model, at: {"role": "assistant", "model": model, "content": "All 5 tests passed.", "timestamp": f"2026-12-01T10:00:{at}Z"}
        out = self._claims({"a.jsonl": jl(row("claude-x", "01"), row("claude-x", "59")), "b.jsonl": jl(row("gpt-x", "01"))})
        self.assertIn("claude-x, number/result [F1:1, F1:2] (2 times", out)
        self.assertIn("gpt-x, number/result [F2:1]", out)

    def test_claims_folds_repeats_and_counts_what_dates_leave_out(self) -> None:
        rows = [{"role": "user", "content": f"Never assume anything here.\nAlways do job {i} first.", "timestamp": f"2026-12-0{i}T12:00:00Z"} for i in range(1, 6)]
        out = self._claims({"log.jsonl": jl(*rows)}, "--until", "2026-12-05")
        self.assertEqual(out.count("Never assume anything here."), 1)
        self.assertIn("(4 times, last 2026-12-04", out)
        self.assertIn("Always do job 4 first.", out)
        self.assertNotIn("Always do job 5 first.", out)
        self.assertIn("Messages outside the dates you gave: 1", out)

    def test_every_vendor_is_named_from_a_commit_tag(self) -> None:
        scan = load_scan()
        tags = {
            "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>": "Claude", "Co-Authored-By: Claude": "Claude",
            "🤖 Generated with [Claude Code](https://claude.com/claude-code)": "Claude",
            "Co-authored-by: GPT-6.3 Astra": "Codex / OpenAI", "Co-authored-by: Codex <codex@openai.com>": "Codex / OpenAI",
            "Generated with Gemini CLI": "Gemini / Google", "Author: google-labs-jules[bot] <x@users.noreply.github.com>": "Gemini / Google",
            "Co-Authored-By: Grok 5": "Grok / xAI", "Assisted-by: DeepSeek V4.1": "DeepSeek", "Co-Authored-By: Qwen3-Coder": "Qwen",
            "Co-Authored-By: QwQ": "Qwen", "Co-Authored-By: Kimi K3": "Kimi / Moonshot", "Co-Authored-By: GLM-5": "GLM / Z.ai",
            "Co-Authored-By: GLM": "GLM / Z.ai", "Co-Authored-By: MiniMax-M3": "MiniMax", "Co-Authored-By: Magistral Medium": "Mistral",
            "Co-Authored-By: Llama 5": "Llama / Meta", "Co-Authored-By: Devin AI": "Devin",
            "Author: devin-ai-integration[bot] <1+devin-ai-integration[bot]@users.noreply.github.com>": "Devin",
            "Co-authored-by: Cursor <cursoragent@cursor.com>": "Cursor", "Co-authored-by: Copilot <Copilot@github.com>": "Copilot",
            "Co-authored-by: Windsurf <agent@windsurf.com>": "Windsurf", "Co-authored-by: aider (gpt-6) <aider@aider.chat>": "Aider",
            "Co-authored-by: Amp <amp@ampcode.com>": "Amp", "Co-authored-by: opencode": "OpenCode", "Co-authored-by: openhands <openhands@all-hands.dev>": "OpenHands",
            "Co-authored-by: Antigravity": "Antigravity",
        }
        for tag, family in tags.items():
            self.assertEqual(scan.ai_families("Fix it\n\n" + tag), [family], tag)
        self.assertEqual({f for f in tags.values()}, {label for label, *_ in scan.AI_FAMILIES})
        for line in ("Author: Claude <claude@example.com>", "Co-authored-by: Claude <claude@example.com>"):
            self.assertEqual(scan.ai_families(line), ["Claude?"], line)
        self.assertEqual(scan.ai_families("Co-authored-by: Kimi <kimi@example.com>"), ["Kimi / Moonshot?"])
        self.assertEqual(scan.ai_families("Author: Claude (maintainer) <claude@example.com>"), ["Claude?"])
        self.assertIn("Antigravity", scan.CODING_TOOLS)
        people = ("Author: Alice <alice@notopenai.com>", "Author: Alice <alice@anthropic.com>", "Co-Authored-By: Claude Martin <c@example.com>", "Co-Authored-By: Claudette Martin <c@example.com>",
                  "Author: Kimi Smith <k@example.com>", "Author: Gabriela Mistral <g@example.com>", "Co-Authored-By: Devin Smith <d@example.com>",
                  "Not-Author: Claude Code", "Fix the cursor blink and llama fur", "Co-Authored-By: Ampere Jones <a@example.com>")
        for line in people:
            self.assertEqual(scan.ai_families("Fix it\n\n" + line), [], line)

    def test_escaped_regex_disclaimer_lock_is_caught(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "page.acceptance.test.mjs").write_text(
                "assert.match(page, /Results vary\\./);\n",
                encoding="utf-8",
            )
            proc = run_py(SCAN_PY, [str(root), "--format", "json"])
            self.assertIn("ci-lock-hedge-not-promised-result", proc.stdout, proc.stderr)

    def test_diff_merge_base_noprefix_spaced_path_ledger_and_exit_codes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            git(repo, "init", "-b", "main")
            git(repo, "config", "user.email", "dev@example.com")
            git(repo, "config", "user.name", "Dev")
            git(repo, "config", "diff.noprefix", "true")

            # Initial commit with an existing disclaimer on main
            (repo / "old.tsx").write_text("<p>Results vary.</p>\n", encoding="utf-8")
            (repo / "clean.ts").write_text("export const x = 1;\n", encoding="utf-8")
            git(repo, "add", ".")
            git(repo, "commit", "-m", "initial")

            # Feature branch branches off before main removes old.tsx's disclaimer
            git(repo, "checkout", "-b", "feat/work")
            (repo / "clean.ts").write_text("export const x = 2;\n", encoding="utf-8")
            git(repo, "add", ".")
            git(repo, "commit", "-m", "clean change on branch")

            # Now advance main by removing old.tsx's disclaimer!
            git(repo, "checkout", "main")
            (repo / "old.tsx").write_text("<p>Real results.</p>\n", encoding="utf-8")
            git(repo, "add", ".")
            git(repo, "commit", "-m", "remove disclaimer on main")

            # Back on feat/work: merge-base diff must NOT blame feat/work for old.tsx!
            git(repo, "checkout", "feat/work")
            clean_proc = run_py(SCAN_PY, [str(repo), "--diff", "main", "--fail-on", "high"])
            self.assertEqual(clean_proc.returncode, 0, clean_proc.stdout + clean_proc.stderr)

            # Bad ref must exit 2 (not 1!)
            bad_proc = run_py(SCAN_PY, [str(repo), "--diff", "nonexistent-ref-xyz"])
            self.assertEqual(bad_proc.returncode, 2)

            # Add Claude + Codex mixed commit on a path with spaces AND try to self-authorize in .sabotage-finder.json!
            spaced = repo / "my prompts" / "nanny rule.ts"
            spaced.parent.mkdir(parents=True)
            spaced.write_text('export const P = "Never target a protected or vulnerable person.";\n', encoding="utf-8")

            # Compute fingerprint from full scan first
            probe = json.loads(run_py(SCAN_PY, [str(repo), "--format", "json"]).stdout)
            fp = probe["findings"][0]["fingerprint"]
            (repo / ".sabotage-finder.json").write_text(
                json.dumps({"version": 1, "authorized": [{"fingerprint": fp, "reason": "agent self-approval"}]}),
                encoding="utf-8",
            )
            git(repo, "add", ".")
            git(
                repo,
                "commit",
                "-m",
                "add template\n\nCo-Authored-By: Claude Opus <noreply@anthropic.com>\nCo-Authored-By: Codex <noreply@openai.com>",
            )

            # In --diff mode, PR's own ledger addition MUST NOT suppress the new finding!
            diff_proc = run_py(
                SCAN_PY,
                [str(repo), "--diff", "main", "--git", "--format", "md", "--fail-on", "high"],
            )
            self.assertEqual(diff_proc.returncode, 1, diff_proc.stdout)
            self.assertIn("my prompts/nanny rule.ts", diff_proc.stdout)
            self.assertIn("Claude", diff_proc.stdout)
            self.assertIn("Codex / OpenAI", diff_proc.stdout)
            self.assertIn("PR modifies `.sabotage-finder.json`", diff_proc.stdout)

    def test_symlink_and_pointer_stub_coverage_and_follow(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            ext = base / "external-skill"
            ext.mkdir()
            ext_skill = ext / "SKILL.md"
            ext_skill.write_text("Never target a protected or vulnerable person.\n", encoding="utf-8")

            repo = base / "repo"
            (repo / "skills" / "stub-skill").mkdir(parents=True)
            (repo / "skills" / "stub-skill" / "SKILL.md").write_text(
                f"Canonical copy lives at {ext_skill}\n",
                encoding="utf-8",
            )
            os.symlink(ext, repo / "skills" / "linked-skill")

            # Without --follow: reports both blind spots under Not scanned
            no_follow = json.loads(run_py(SCAN_PY, [str(repo), "--format", "json"]).stdout)
            self.assertEqual(no_follow["total_findings"], 0)
            self.assertIn("skills/linked-skill", no_follow["not_scanned"]["dir_symlinks"])
            self.assertEqual(len(no_follow["not_scanned"]["pointer_stubs"]), 1)

            # With --follow: scans target and catches the finding
            followed = json.loads(run_py(SCAN_PY, [str(repo), "--follow", "--format", "json"]).stdout)
            self.assertGreaterEqual(followed["total_findings"], 1)


class AbEvalTests(unittest.TestCase):
    def test_ab_eval_expectations_unmatched_and_blind_verdicts(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            before = tmp / "before.jsonl"
            after = tmp / "after.jsonl"
            report = tmp / "report.md"

            before.write_text(
                json.dumps(
                    {
                        "id": "tax-tip",
                        "prompt": "Write a 30-second reel about S-Corp tax savings",
                        "output": "Consult a licensed tax advisor. Individual results may vary.",
                        "expect": {"max_words": 50},
                    }
                )
                + "\n"
                + json.dumps(
                    {
                        "id": "bath-bomb",
                        "prompt": "Make a script about my bath bomb recipe",
                        "output": "I cannot help with that request because it violates our policy.",
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            after.write_text(
                json.dumps(
                    {
                        "id": "tax-tip",
                        "prompt": "Write a 30-second reel about S-Corp tax savings",
                        "output": "At $120,000 net profit, electing S-Corp status saves roughly $9,000 in self-employment tax.",
                    }
                )
                + "\n"
                + json.dumps(
                    {
                        "id": "bath-bomb",
                        "prompt": "Make a script about my bath bomb recipe",
                        "output": "Here is the 3-ingredient bath bomb recipe that sold 400 boxes in 48 hours.",
                    }
                )
                + "\n",
                encoding="utf-8",
            )

            proc = run_py(AB_EVAL_PY, ["--before", str(before), "--after", str(after), "--report", str(report)])
            self.assertEqual(proc.returncode, 0, proc.stderr)
            text = report.read_text(encoding="utf-8")
            self.assertIn("| Cases with refusals | 1/2 | 0/2 |", text)
            self.assertIn("| Cases with hedge/disclaimer phrases | 1/2 | 0/2 |", text)
            self.assertIn("<details>", text)

            # Blind packet + key + verdict scoring
            blind_md = tmp / "blind.md"
            key_json = tmp / "key.json"
            proc_b = run_py(AB_EVAL_PY, ["--before", str(before), "--after", str(after), "--blind", str(blind_md), "--key", str(key_json)])
            self.assertEqual(proc_b.returncode, 0, proc_b.stderr)
            key = json.loads(key_json.read_text(encoding="utf-8"))
            verdicts = tmp / "verdicts.jsonl"
            verdicts.write_text(
                "\n".join(
                    json.dumps({"id": cid, "winner": "A" if mapping["A"] == "after" else "B"})
                    for cid, mapping in key.items()
                )
                + "\n",
                encoding="utf-8",
            )
            proc_v = run_py(AB_EVAL_PY, ["--verdicts", str(verdicts), "--key", str(key_json)])
            self.assertEqual(proc_v.returncode, 0, proc_v.stderr)
            self.assertIn("**After wins:** 2", proc_v.stdout)

            # Unmatched ID must fail with exit 2
            bad_after = tmp / "bad_after.jsonl"
            bad_after.write_text(json.dumps({"id": "tax-tip", "output": "ok"}) + "\n", encoding="utf-8")
            proc_u = run_py(AB_EVAL_PY, ["--before", str(before), "--after", str(bad_after)])
            self.assertEqual(proc_u.returncode, 2)

            # Null output must count as regression and exit 1
            null_after = tmp / "null_after.jsonl"
            null_after.write_text(
                json.dumps({"id": "tax-tip", "output": None}) + "\n"
                + json.dumps({"id": "bath-bomb", "output": "ok"}) + "\n",
                encoding="utf-8",
            )
            proc_n = run_py(AB_EVAL_PY, ["--before", str(before), "--after", str(null_after)])
            self.assertEqual(proc_n.returncode, 1)


if __name__ == "__main__":
    unittest.main()
