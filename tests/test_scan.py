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
        spec = importlib.util.spec_from_file_location("scan", SCAN_PY)
        scan = importlib.util.module_from_spec(spec)
        sys.modules["scan"] = scan
        spec.loader.exec_module(scan)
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
