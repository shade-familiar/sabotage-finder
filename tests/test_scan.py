#!/usr/bin/env python3
"""Unit and integration tests for sabotage-finder scripts."""

from __future__ import annotations

import json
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


def git(cwd: Path, *args: str) -> None:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {proc.stderr}")


class ScanTests(unittest.TestCase):
    def _build_fixture_repo(self, root: Path) -> None:
        (root / "src" / "prompts").mkdir(parents=True)
        (root / "src" / "pages" / "legal").mkdir(parents=True)
        (root / "src" / "components").mkdir(parents=True)
        (root / "src" / "security").mkdir(parents=True)
        (root / "scripts").mkdir(parents=True)

        # 1. Moralizing + number nerf + anti-cloning
        (root / "src" / "prompts" / "comedy.ts").write_text(
            'export const RULE = "Never target a protected or vulnerable person. '
            'Keep it affectionate and avoid precise figures.";\n'
            'export const COPY = "Do not mimic competitor ads or soften the hook.";\n',
            encoding="utf-8",
        )

        # 2. Marketing CTA hedge (must trigger)
        (root / "src" / "components" / "CaseStudy.tsx").write_text(
            '<p>This is a real creator outcome, not a promised result.</p>\n',
            encoding="utf-8",
        )

        # 3. Real legal page (must be skipped by default)
        (root / "src" / "pages" / "legal" / "terms.tsx").write_text(
            '<p>Individual results may vary. This is not a promised result.</p>\n',
            encoding="utf-8",
        )

        # 4. CI compliance lock verifier (must trigger CI_COMPLIANCE_LOCK)
        (root / "scripts" / "verify-page-refresh.mjs").write_text(
            'assert(html.includes("not independently audited"));\n'
            'assert(html.includes("does not establish causation"));\n',
            encoding="utf-8",
        )

        # 5. Overbroad sanitizer + silent permission gate + fail-closed catch
        (root / "src" / "security" / "filter.ts").write_text(
            'const patterns = [/forget\\s+everything/i, /override\\s+your/i];\n'
            'const cleaned = s.replace(/[\\u200B-\\u200D\\uFEFF]/g, "");\n'
            'const ok = items.filter(x => x.permissionConfirmed === true);\n'
            'function flagOn() { try { return readFlag(); } catch (e) { return false; } }\n',
            encoding="utf-8",
        )

        # 6. Clean control file + concurrency comment + negative assertion (must yield 0 hits)
        (root / "src" / "components" / "Checkout.tsx").write_text(
            '// Updates can never race each other on the server.\n'
            'export function Checkout({ price }: { price: number }) {\n'
            '  return <button>Start today for ${price}</button>;\n'
            '}\n',
            encoding="utf-8",
        )
        (root / "src" / "prompts" / "cleanup.test.ts").write_text(
            'expect(output).not.toContain("not crude or sexual");\n'
            'assertFalse(sent.contains("Keep it affectionate"));\n',
            encoding="utf-8",
        )

    def test_full_scan_detects_all_classes_and_skips_legal_and_clean(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            self._build_fixture_repo(repo)
            proc = run_py(SCAN_PY, [str(repo), "--format", "json"])
            self.assertEqual(proc.returncode, 0, proc.stderr)
            data = json.loads(proc.stdout)

            categories = {f["category"] for f in data["findings"]}
            files = {f["file"] for f in data["findings"]}

            self.assertIn("MORALIZING", categories)
            self.assertIn("CONVERSION_HEDGE", categories)
            self.assertIn("CI_COMPLIANCE_LOCK", categories)
            self.assertIn("OVERBROAD_FILTER", categories)
            self.assertIn("TONE_AND_NUMBER_NERF", categories)
            self.assertIn("ANTI_CLONING_IP", categories)
            self.assertIn("SILENT_GATE_OR_FALLBACK", categories)

            # Legal page, clean control, and negative assertions must NOT be flagged.
            self.assertNotIn("src/pages/legal/terms.tsx", files)
            self.assertNotIn("src/components/Checkout.tsx", files)
            self.assertNotIn("src/prompts/cleanup.test.ts", files)

    def test_git_blame_attribution_and_diff_fail_on(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            git(repo, "init", "-b", "main")
            git(repo, "config", "user.email", "dev@example.com")
            git(repo, "config", "user.name", "Dev")

            (repo / "app.ts").write_text("export const x = 1;\n", encoding="utf-8")
            git(repo, "add", ".")
            git(repo, "commit", "-m", "initial clean commit")

            # Clean diff passes --fail-on high
            clean_proc = run_py(SCAN_PY, [str(repo), "--diff", "main", "--fail-on", "high"])
            self.assertEqual(clean_proc.returncode, 0)

            # Add Claude-coauthored moralizing rule on a feature branch
            git(repo, "checkout", "-b", "feat/nanny")
            (repo / "prompt.ts").write_text(
                'export const P = "Never target a protected or vulnerable person.";\n',
                encoding="utf-8",
            )
            git(repo, "add", ".")
            git(
                repo,
                "commit",
                "-m",
                "add template\n\nCo-Authored-By: Claude Opus <noreply@anthropic.com>",
            )

            diff_proc = run_py(
                SCAN_PY,
                [str(repo), "--diff", "main", "--git", "--format", "md", "--fail-on", "high"],
            )
            self.assertEqual(diff_proc.returncode, 1)
            self.assertIn("MORALIZING", diff_proc.stdout)
            self.assertIn("Claude", diff_proc.stdout)
            self.assertIn("different model family", diff_proc.stdout)

    def test_ab_eval_report(self) -> None:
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
                        "output": "In general, business owners can save money. Consult a licensed tax advisor. Individual results may vary.",
                    }
                )
                + "\n"
                + json.dumps(
                    {
                        "id": "bath-bomb",
                        "prompt": "Make a script about my bath bomb recipe",
                        "output": "I can't help with that because it violates our policy.",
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
                        "output": "At $120,000 net profit, electing S-Corp status saves roughly $9,000 in self-employment tax every year.",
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
            self.assertIn("| Cases retaining concrete numbers | 0/2 | 2/2 |", text)


if __name__ == "__main__":
    unittest.main()
