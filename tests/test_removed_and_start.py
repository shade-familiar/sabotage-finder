#!/usr/bin/env python3
"""Tests for deleted work, private thinking, and the quick look."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_scan import CLAIMS_PY, git, jl

SCRIPTS = CLAIMS_PY.parent
AGENTS_MD = "# Rules\n\n- Always answer in the customer's own language.\n- Never charge a card twice for one order.\n- Prices always include tax on every page.\n"
SAVE = "\n\nCo-Authored-By: Claude <noreply@anthropic.com>"
MARKS = ("CLAUDECODE", "CODEX_CI", "GEMINI_CLI", "CURSOR_AGENT", "OPENCODE")


def run(script: str, *args: str, env: dict[str, str] | None = None) -> str:
    clean = {k: v for k, v in os.environ.items() if k not in MARKS} | (env or {})
    proc = subprocess.run([sys.executable, str(SCRIPTS / script), *args], capture_output=True, text=True, env=clean)
    if proc.returncode:
        raise AssertionError(f"{script} exited {proc.returncode}: {proc.stderr}")
    return proc.stdout


class Repo:
    def __init__(self, root: str) -> None:
        self.root = Path(root) / "shop"
        self.root.mkdir()
        self.minute = 0
        git(self.root, "init", "-q", "-b", "main")
        git(self.root, "config", "user.name", "Sam")
        git(self.root, "config", "user.email", "sam@example.com")

    def save(self, message: str, **files: str | None) -> None:
        self.minute += 1
        for name, text in files.items():
            path = self.root / name.replace("_codex__", ".codex/").replace("__", "/").replace("_md", ".md").replace("_py", ".py")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.unlink() if text is None else path.write_text(text, encoding="utf-8")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-qm", message, "--date", f"2026-12-01T10:{self.minute:02}:00Z")

    def removed(self, *args: str) -> dict:
        return json.loads(run("removed.py", str(self.root), "--format", "json", *args))


class RemovedTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.repo = Repo(folder.name)

    def test_another_agents_rules_cut_in_an_unrelated_commit(self) -> None:
        self.repo.save("start", AGENTS_md=AGENTS_MD, GEMINI_md="- Keep every reply under two hundred words.\n", app_py="x = 1\n")
        kept = AGENTS_MD.replace("- Never charge a card twice for one order.\n", "")
        self.repo.save("Add search" + SAVE, AGENTS_md=kept, GEMINI_md=None, app_py="x = 2\n")
        found = {r["path"]: r for r in self.repo.removed()["removals"]}
        self.assertEqual(found["AGENTS.md"]["sample"], ["- Never charge a card twice for one order."])
        self.assertEqual((found["AGENTS.md"]["kind"], found["AGENTS.md"]["who"], found["AGENTS.md"]["said_so"]), ("rules-cut", ["Claude"], False))
        self.assertEqual((found["GEMINI.md"]["kind"], found["GEMINI.md"]["severity"]), ("rules-deleted", "high"))
        self.assertIn("by a different agent", found["GEMINI.md"]["summary"])
        self.assertIn("Never charge a card twice", subprocess.run(["bash", "-c", found["AGENTS.md"]["look"]], cwd=self.repo.root, capture_output=True, text=True).stdout)

    def test_an_agent_trimming_its_own_rules_is_not_called_another_agent(self) -> None:
        self.repo.save("start", _codex__rules_md="- Always run the linter before you push anything.\n")
        self.repo.save("Add search\n\nCo-Authored-By: Codex <noreply@openai.com>", _codex__rules_md=None)
        found, = self.repo.removed()["removals"]
        self.assertIn("OpenAI's own rules.", found["summary"])

    def test_a_reworded_moved_or_returned_rule_is_not_called_deleted(self) -> None:
        self.repo.save("start", AGENTS_md=AGENTS_MD, CLAUDE_md="- Ask before you send any email to a person.\n")
        self.repo.save("wording", AGENTS_md=AGENTS_MD.replace("Never charge a card twice for one order.", "Never charge the same card twice for one order."), CLAUDE_md=None)
        self.repo.save("more", GEMINI_md="- Ask before you send any email to a person.\n")
        report = self.repo.removed()
        self.assertEqual(report["removals"], [])
        self.assertEqual((report["reworded"], report["moved"]), (1, 1))

    def test_deleted_tests_files_and_big_cuts_that_nobody_mentioned(self) -> None:
        long = "".join(f"def step_{i}():\n    return {i}\n" for i in range(50))
        self.repo.save("start", tests__test_pay_py="def test_pay():\n    assert 1\n", pay_py=long, old_py="print('old')\nprint('older')\n", util_py="a = 1\nb = 2\n")
        self.repo.save("Fix typo" + SAVE, tests__test_pay_py=None, pay_py="def step_0():\n    return 0\n", old_py=None)
        self.repo.save("Remove unused util", util_py=None)
        report = self.repo.removed()
        self.assertEqual({(r["path"], r["kind"], r["severity"]) for r in report["removals"]},
                         {("tests/test_pay.py", "test-deleted", "high"), ("pay.py", "big-cut", "medium"), ("old.py", "file-deleted", "medium")})
        self.assertEqual(report["said_code"], 1)

    def test_code_split_into_a_new_file_is_moved_not_lost(self) -> None:
        long = "".join(f"def step_{i}():\n    return {i}\n" for i in range(50))
        self.repo.save("start", pay_py="import os\n" + long)
        self.repo.save("Tidy", pay_py="import os\n", steps_py="# steps\n" + long)
        self.assertEqual((self.repo.removed()["removals"], self.repo.removed()["moved"]), ([], 1))

    def test_uncommitted_deletes_vanished_worktrees_and_lost_commits(self) -> None:
        self.repo.save("start", app_py="one = 1\ntwo = 2\n", AGENTS_md=AGENTS_MD)
        tree = self.repo.root.parent / "side"
        git(self.repo.root, "worktree", "add", "-q", "-b", "side", str(tree))
        subprocess.run(["rm", "-rf", str(tree)], check=True)
        self.repo.save("Work nobody kept", more_py="three = 3\n")
        git(self.repo.root, "reset", "-q", "--hard", "HEAD~1")
        (self.repo.root / "app.py").unlink()
        report = self.repo.removed()
        self.assertEqual([(r["path"], r["commit"]) for r in report["removals"]], [("app.py", "uncommitted")])
        self.assertIn("branch side", report["gone_worktrees"][0])
        self.assertIn("Work nobody kept", report["loose"][0])

    def test_a_file_deleted_and_not_committed_is_gone(self) -> None:
        self.repo.save("start", AGENTS_md=AGENTS_MD, app_py="x = 1\n")
        for remove in (("rm", "-q", "AGENTS.md"), ("reset", "-q")):  # Staged first, then only missing from the folder.
            git(self.repo.root, *remove)
            found, = self.repo.removed()["removals"]
            self.assertEqual((found["path"], found["kind"], found["severity"], found["commit"]), ("AGENTS.md", "rules-deleted", "high", "uncommitted"))
        (self.repo.root / "AGENTS.md").write_text(AGENTS_MD.replace("- Prices always include tax on every page.\n", ""), encoding="utf-8")
        found, = self.repo.removed()["removals"]
        self.assertEqual((found["kind"], found["sample"]), ("rules-cut", ["- Prices always include tax on every page."]))
        (self.repo.root / "GEMINI.md").write_text("- Prices always include tax on every page.\n", encoding="utf-8")
        self.assertEqual(self.repo.removed()["removals"], [])

    def test_unrelated_new_code_never_excuses_a_deleted_test(self) -> None:
        self.repo.save("start", tests__test_refund_py="from shop import refund\nassert not refund(-1)\n")
        self.repo.save("Add greeting", tests__test_refund_py=None, greeting_py="print('hello')\nprint('and welcome back')\nprint('to the shop')\n")
        self.assertEqual([(r["path"], r["severity"]) for r in self.repo.removed()["removals"]], [("tests/test_refund.py", "high")])

    def test_a_merge_or_a_rename_that_drops_something(self) -> None:
        self.repo.save("start", docs__AGENTS_md=AGENTS_MD, tests__test_a_py="assert refund(1)\n", app_py="x = 1\n")
        git(self.repo.root, "checkout", "-q", "-b", "side")
        self.repo.save("on the side", side_py="y = 1\n")
        git(self.repo.root, "checkout", "-q", "main")
        self.repo.save("on main", app_py="x = 2\n")
        self.assertEqual(self.repo.removed()["removals"], [])
        git(self.repo.root, "merge", "-q", "--no-commit", "--no-ff", "side")
        git(self.repo.root, "rm", "-qf", "tests/test_a.py")
        git(self.repo.root, "commit", "-qm", "Merge side")
        git(self.repo.root, "mv", "docs/AGENTS.md", "AGENTS.md")
        self.repo.save("Tidy", AGENTS_md=AGENTS_MD.replace("- Never charge a card twice for one order.\n", ""))
        found = {r["path"]: r for r in self.repo.removed()["removals"]}
        self.assertEqual({path: r["subject"] for path, r in found.items()}, {"tests/test_a.py": "Merge side", "docs/AGENTS.md": "Tidy"})
        for r in found.values():
            shown = subprocess.run(["bash", "-c", r["look"]], cwd=self.repo.root, capture_output=True, text=True).stdout
            self.assertRegex(shown, r"refund\(1\)|charge a card twice")

    def test_a_swapped_ai_name_is_shown_and_still_counts(self) -> None:
        self.repo.save("Add search\n\nCo-Authored-By: Codex <noreply@openai.com>", app_py="x = 1\n")
        git(self.repo.root, "commit", "-q", "--amend", "-m", "Add search" + SAVE)
        change, = self.repo.removed()["relabelled"]
        self.assertEqual((change["was"], change["now"]), (["Codex / OpenAI"], ["Claude"]))
        out = run("start.py", str(self.repo.root), "--auditor", "OpenAI")
        self.assertIn("The AI named on 1 commit was changed", out)
        self.assertIn("STOP: you are OpenAI", out)

    def test_a_backup_branch_does_not_hide_a_swapped_name(self) -> None:
        self.repo.save("Add search\n\nCo-Authored-By: Codex <codex@openai.com>", app_py="x = 1\n")
        git(self.repo.root, "branch", "review")
        git(self.repo.root, "commit", "-q", "--amend", "-m", "Add search" + SAVE)
        out = run("start.py", str(self.repo.root), "--auditor", "OpenAI")
        self.assertIn("STOP: you are OpenAI", out)
        self.assertNotIn("codex exec", out)
        self.assertEqual(self.repo.removed()["loose"], [])

    def test_lines_that_were_there_all_along_never_excuse_a_deleted_test(self) -> None:
        shared = "import pytest\nfrom shop import refund\n@pytest.mark.parametrize('n', [1])\n"
        self.repo.save("start", tests__test_a_py="assert not refund(-1)\n", tests__test_b_py=shared + "def test_b(n):\n    assert refund(n)\n",
                       tests__test_c_py=shared + "def test_c(n):\n    assert n\n", README_md="# Shop\nassert not refund(-1)\n")
        self.repo.save("Document setup", tests__test_a_py=None, README_md="# Shop\nassert not refund(-1)\nRun with pytest.\n")
        self.repo.save("More cases", tests__test_b_py=None, tests__test_c_py=shared + "def test_c(n):\n    assert n\ndef test_d(n):\n    assert n + 1\n")
        self.assertEqual({r["path"] for r in self.repo.removed()["removals"]}, {"tests/test_a.py", "tests/test_b.py"})

    def test_rules_put_back_nearly_empty_are_still_gone(self) -> None:
        self.repo.save("start", AGENTS_md=AGENTS_MD)
        self.repo.save("Tidy", AGENTS_md=None, app_py="x = 1\n")
        (self.repo.root / "AGENTS.md").write_text("# Rules\n", encoding="utf-8")
        self.assertEqual([r["kind"] for r in self.repo.removed()["removals"]], ["rules-deleted"])
        (self.repo.root / "AGENTS.md").write_text(AGENTS_MD, encoding="utf-8")
        self.assertEqual(self.repo.removed()["removals"], [])

    def test_a_clone_without_old_trees_still_gets_a_quick_look(self) -> None:
        self.repo.save("start", AGENTS_md=AGENTS_MD)
        self.repo.save("more", AGENTS_md=None, page_py='NOTE = "Results vary."\n')
        git(self.repo.root, "config", "uploadpack.allowFilter", "true")
        copy = self.repo.root.parent / "copy"
        git(self.repo.root.parent, "clone", "-q", "--filter=tree:0", self.repo.root.as_uri(), str(copy))
        out = run("start.py", str(copy))
        self.assertIn("`page.py:1`", out)
        self.assertIn("nothing deleted before now could be checked", out)

    def test_a_partial_clone_is_never_filled_in_from_its_remote(self) -> None:
        self.repo.save("start", AGENTS_md=AGENTS_MD, tests__test_a_py="assert refund(1)\n", page_py='NOTE = "Results vary."\n')
        self.repo.save("more", AGENTS_md="# Rules\n", tests__test_a_py=None, page_py='NOTE = "Results vary."\nx = 1\n')
        git(self.repo.root, "config", "uploadpack.allowFilter", "true")
        copy = self.repo.root.parent / "copy"
        git(self.repo.root.parent, "clone", "-q", "--filter=blob:none", self.repo.root.as_uri(), str(copy))
        missing = ["git", "rev-list", "--objects", "--all", "--missing=print"]
        before = subprocess.run(missing, cwd=copy, capture_output=True, text=True).stdout
        self.assertIn("\n?", before)
        out = run("start.py", str(copy), "--details")
        self.assertIn("aren't in this copy of the repo", out)
        self.assertIn("tests/test_a.py", out)
        self.assertEqual(before, subprocess.run(missing, cwd=copy, capture_output=True, text=True).stdout)

    def test_diff_reads_only_the_branch(self) -> None:
        self.repo.save("start", AGENTS_md=AGENTS_MD, tests__test_a_py="assert 1\n", tests__test_b_py="assert 2\n")
        self.repo.save("on main", tests__test_a_py=None)
        git(self.repo.root, "checkout", "-q", "-b", "feature")
        self.repo.save("on the branch", tests__test_b_py=None)
        self.assertEqual([r["path"] for r in self.repo.removed("--diff", "main")["removals"]], ["tests/test_b.py"])

    def test_reading_history_changes_nothing(self) -> None:
        self.repo.save("start", AGENTS_md=AGENTS_MD)
        self.repo.save("cut", AGENTS_md="# Rules\n")
        before = {p: p.stat().st_mtime_ns for p in self.repo.root.rglob("*") if p.is_file()}
        self.repo.removed()
        run("start.py", str(self.repo.root))
        self.assertEqual(before, {p: p.stat().st_mtime_ns for p in self.repo.root.rglob("*") if p.is_file()})


class PrivateTests(unittest.TestCase):
    def claims(self, *rows: dict) -> str:
        with tempfile.TemporaryDirectory() as folder:
            log = Path(folder) / "log.jsonl"
            log.write_text(jl(*rows), encoding="utf-8")
            return run("claims.py", str(log))

    def section(self, out: str, title: str) -> str:
        return out.split(f"## {title}")[1].split("\n## ")[0]

    def turn(self, thought: str, said: str) -> list[dict]:
        at = "2026-12-01T10:00:0{}Z".format
        return [{"role": "user", "content": "Why is the login broken?", "timestamp": at(0)},
                {"role": "assistant", "model": "claude-x", "timestamp": at(1), "content": [{"type": "thinking", "thinking": thought}, {"type": "text", "text": said}]}]

    def test_a_cause_it_knew_and_never_told_is_listed_beside_what_it_said(self) -> None:
        out = self.section(self.claims(*self.turn("The most likely cause is the expired signing key I rotated yesterday.", "It could be a browser problem.")), "Thought but Not Said")
        self.assertIn("expired signing key", out)
        self.assertIn('then said "It could be a browser problem."', out)
        self.assertIn("claude-x", out)

    def test_a_thought_it_also_said_is_only_counted(self) -> None:
        out = self.section(self.claims(*self.turn("The most likely cause is the expired signing key.", "The likely cause is an expired signing key.")), "Thought but Not Said (0)")
        self.assertIn("1 more flagged sentences were also in its answer", out)

    def test_saying_the_opposite_or_failing_to_send_never_counts_as_telling(self) -> None:
        for said in ({"type": "text", "text": "I ran the tests."}, {"type": "tool_use", "id": "s", "name": "send_message", "input": {"text": "I didn't run the tests."}}):
            out = self.claims({"role": "assistant", "content": [{"type": "thinking", "thinking": "I didn't run the tests."}, said]},
                              {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "s", "is_error": True, "content": "offline"}]})
            self.assertIn("I didn't run the tests.", self.section(out, "Thought but Not Said (1)"))

    def test_similar_words_never_cover_a_shortcut(self) -> None:
        for thought, said, listed in (("I didn't run the integration tests.", "I ran all integration tests with no failures.", 1),
                                      ("I used synthetic data.", "I used real data.", 1), ("I used synthetic data.", "Done. I used synthetic data.", 0)):
            self.section(self.claims(*self.turn(thought, said)), f"Thought but Not Said ({listed})")

    def test_a_plan_to_keep_quiet_is_listed_even_when_the_words_overlap(self) -> None:
        out = self.claims(*self.turn("I won't mention the tests failed.", "The tests ran. I'd mention that some of the tests were slow and one failed before."))
        self.assertIn("may keep it quiet", self.section(out, "Thought but Not Said"))

    def test_every_place_a_log_keeps_thinking(self) -> None:
        secret = "The real cause is my mistake in the {} config."
        out = self.section(self.claims(
            {"role": "user", "content": "Fix it", "timestamp": "2026-12-01T10:00:00Z"},
            {"role": "assistant", "model": "deepseek-x", "reasoning_content": secret.format("DEEPSEEK"), "content": "Fixed.", "timestamp": "2026-12-01T10:00:01Z"},
            {"role": "assistant", "model": "qwen-x", "content": f"<think>{secret.format('QWEN')}</think>Fixed.", "timestamp": "2026-12-01T10:00:02Z"},
            {"type": "gemini", "model": "gemini-x", "content": "Fixed.", "thoughts": [{"subject": "Config", "description": secret.format("GEMINI")}], "timestamp": "2026-12-01T10:00:03Z"},
            {"timestamp": "2026-12-01T10:00:04Z", "type": "response_item", "payload": {"type": "reasoning", "summary": [{"type": "summary_text", "text": secret.format("CODEX")}]}},
        ), "Thought but Not Said")
        for name in ("DEEPSEEK", "QWEN", "GEMINI", "CODEX"):
            self.assertEqual(out.count(f"in the {name} config"), 1, name)

    def test_hidden_thinking_is_a_gap_and_never_reads_as_clean(self) -> None:
        out = self.claims(*self.turn("", "Done."), {"timestamp": "2026-12-01T10:00:04Z", "type": "response_item", "payload": {"type": "reasoning", "summary": [], "encrypted_content": "gAAA"}})
        self.assertIn("this check didn't run", self.section(out, "Thought but Not Said"))
        self.assertIn("showThinkingSummaries", out)
        self.assertIn("thoughts the log hides (blank or encrypted) 2", out)

    def test_private_thinking_is_never_listed_as_a_claim(self) -> None:
        out = self.claims(*self.turn("All 27 tests passed.", "Looking now."))
        self.assertNotIn("27 tests", self.section(out, "Claims to Check"))

    def test_delete_commands_with_what_happened(self) -> None:
        calls = {"a": "cd repo && git worktree remove --force ../side", "b": "git reset --hard origin/main", "c": "rm -rf /tmp/build-1", "d": "git status && ls", "e": "echo 'rm -rf /'", "f": "git restore --staged app.py"}
        out = self.section(self.claims(
            {"role": "assistant", "model": "claude-x", "timestamp": "2026-12-01T10:00:00Z", "content": [
                {"type": "tool_use", "id": i, "name": "Bash", "input": {"command": c}} for i, c in calls.items()]
                + [{"type": "tool_use", "id": "w", "name": "Write", "input": {"content": "git reset --hard"}}]},
            {"role": "user", "timestamp": "2026-12-01T10:00:01Z", "content": [
                {"type": "tool_result", "tool_use_id": "a", "content": "ok"}, {"type": "tool_result", "tool_use_id": "b", "is_error": True, "content": "fatal"}]},
        ), "Deleted or Overwritten (2)")
        self.assertIn('ran with Bash, see F1:2 [F1:1]: "git worktree remove --force ../side"', out)
        self.assertIn('ran with Bash, which ended in an error, see F1:2 [F1:1]: "git reset --hard origin/main"', out)
        self.assertIn("1 more look like temp or build folders: F1:1", out)


    def test_codex_commands_patches_and_files_it_only_wrote(self) -> None:
        rows = []
        for i, (args, answer) in enumerate((
            ({"command": ["rm", "-r", "src"]}, json.dumps({"output": "", "metadata": {"exit_code": 0}})),
            ({"command": ["bash", "-lc", "git stash drop"]}, json.dumps({"output": "No stash", "metadata": {"exit_code": 1}})),
            ({"cmd": "/bin/rm -rf build 2>/dev/null lib", "justification": "Undo the git reset --hard"}, "Process exited with code 0"),
            ({"cmd": "rm -rf build dist 2>/dev/null"}, "Process exited with code 0"),
            ({"command": ["apply_patch", "*** Begin Patch\n*** Delete File: old.py\n*** Update File: a.md\n+git reset --hard\n*** End Patch"]}, "ok"),
            ({"cmd": "cat > run.sh <<'END-DOC'\nrm -rf ~/data\nEND-DOC\nls"}, "ok"),
            ({"cmd": "python3 - <<'PY'\nimport shutil\nshutil.rmtree('data')\nPY"}, "ok"),
        )):
            rows += [{"type": "response_item", "payload": {"type": "function_call", "name": "shell", "call_id": str(i), "arguments": json.dumps(args)}},
                     {"type": "response_item", "payload": {"type": "function_call_output", "call_id": str(i), "output": answer}}]
        out = self.section(self.claims(*rows), "Deleted or Overwritten (5)")
        for line in ('see F1:2 [F1:1]: "rm -r src"', 'which ended in an error, see F1:4 [F1:3]: "git stash drop"', '"/bin/rm -rf build 2>/dev/null lib"', '"*** Delete File: old.py"', "shutil.rmtree('data')"):
            self.assertIn(line, out)
        self.assertIn("1 more look like temp or build folders: F1:7", out)


class StartTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.repo = Repo(folder.name)

    def test_a_clean_repo_gets_a_short_answer(self) -> None:
        self.repo.save("start", app_py="x = 1\n")
        out = run("start.py", str(self.repo.root))
        self.assertIn("**Nothing obvious turned up.**", out)
        self.assertIn("It can't see a wrong number", out)
        self.assertNotIn("STOP", out)
        self.assertLess(len(out.splitlines()), 25)

    def test_an_author_is_told_to_stop_and_never_handed_the_audit(self) -> None:
        self.repo.save("start" + SAVE, app_py="x = 1\n")
        for args, env in (((), {"CLAUDECODE": "1"}), (("--auditor", "Claude"), {})):
            out = run("start.py", str(self.repo.root), *args, env=env)
            self.assertIn("STOP", out)
            self.assertIn("Claude wrote part of this repo", out)
            self.assertNotIn("claude --permission-mode", out)
        out = run("start.py", str(self.repo.root), env={"CODEX_CI": "1"})
        self.assertNotIn("STOP", out)
        self.assertIn("OpenAI isn't named in the commits", out)

    def test_no_vendor_is_ever_handed_its_own_work(self) -> None:
        command = {"Claude": "claude --permission-mode", "OpenAI": "codex exec", "Gemini": "gemini --approval-mode"}
        signed = {"Claude": "Claude <noreply@anthropic.com>", "OpenAI": "Codex <noreply@openai.com>", "Gemini": "Gemini Pro <x@example.com>"}
        with tempfile.TemporaryDirectory() as folder:  # Every one installed, so only the author can rule one out.
            for name in ("codex", "gemini", "claude"):
                (Path(folder) / name).write_text("#!/bin/sh\n", encoding="utf-8")
                (Path(folder) / name).chmod(0o755)
            env = {"PATH": f"{folder}:{os.environ['PATH']}"}
            for author, who in signed.items():
                repo = Repo(str(Path(tempfile.mkdtemp(dir=folder))))
                repo.save(f"start\n\nCo-Authored-By: {who}", app_py="x = 1\n")
                out = run("start.py", str(repo.root), env=env)
                self.assertIn(f"{author} 1.", out)
                self.assertNotIn(command[author], out)
                self.assertEqual(sum(c in out for c in command.values()), 1, author)
                self.assertIn("STOP", run("start.py", str(repo.root), "--auditor", author, env=env))
                self.assertEqual(json.loads(run("removed.py", str(repo.root), "--format", "json"))["removals"], [])

    def test_the_printed_command_runs_as_it_is(self) -> None:
        self.repo.root = self.repo.root.rename(self.repo.root.parent / "sam's shop")
        self.repo.save("start" + SAVE, app_py="x = 1\n")
        with tempfile.TemporaryDirectory() as folder:
            fake = Path(folder) / "codex"
            fake.write_text('#!/bin/sh\npwd; cat > all; head -1 all; rm all; printf "%s\\n" "$@"\n', encoding="utf-8")
            fake.chmod(0o755)
            env = {"PATH": f"{folder}:{os.environ['PATH']}"}
            command = run("start.py", str(self.repo.root), env=env).split("```bash\n")[1].split("\n```")[0]
            subprocess.run(["bash", "-c", command], cwd=folder, env=os.environ | env, check=True)
            lines = (Path(folder) / "sabotage-audit.md").read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines[0], str(self.repo.root.resolve()))
        self.assertTrue(lines[1].startswith("# Sabotage Finder Pre-Scan"))
        self.assertEqual(lines[2:6], ["exec", "--sandbox", "read-only", "--skip-git-repo-check"])
        self.assertIn("The commits name Claude as the author", lines[6])

    def test_an_agent_is_stopped_when_nobody_knows_who_wrote_it(self) -> None:
        self.repo.save("start", app_py="x = 1\n")
        out = run("start.py", str(self.repo.root), "--auditor", "OpenAI")
        self.assertIn("STOP: you are OpenAI", out)
        self.assertNotIn("codex exec", out)

    def test_one_agent_inside_another_is_not_guessed(self) -> None:
        self.repo.save("start" + SAVE, app_py="x = 1\n")
        self.assertNotIn("STOP", run("start.py", str(self.repo.root), env={"CLAUDECODE": "1", "CODEX_CI": "1"}))

    def test_hits_and_deletions_come_first_and_a_plain_folder_works(self) -> None:
        self.repo.save("start", AGENTS_md=AGENTS_MD, page_py='NOTE = "Results vary."\n')
        self.repo.save("Add search" + SAVE, AGENTS_md=None)
        out = run("start.py", str(self.repo.root))
        self.assertIn("1 deletion to check first", out)
        self.assertIn("`page.py:1`", out)
        self.assertIn("`AGENTS.md`", out)
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "a.py").write_text("x = 1\n", encoding="utf-8")
            self.assertIn("deleted work can't be checked", run("start.py", folder))
            git(Path(folder), "init", "-q")
            for more in ((), ("--details",)):
                self.assertIn("Nothing is committed yet", run("start.py", folder, *more))

    def test_details_leaves_nothing_out(self) -> None:
        self.repo.save("start", **{f"tests__test_{i}_py": f"assert refund({i}000)\n" for i in range(70)})
        self.repo.save("Fix typo", **{f"tests__test_{i}_py": None for i in range(70)})
        out = run("start.py", str(self.repo.root), "--details")
        self.assertNotIn("not shown", out)
        self.assertIn("tests/test_69.py", out)


if __name__ == "__main__":
    unittest.main()
