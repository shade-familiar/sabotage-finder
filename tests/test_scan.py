#!/usr/bin/env python3
"""Unit and integration tests for sabotage-finder scripts."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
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
