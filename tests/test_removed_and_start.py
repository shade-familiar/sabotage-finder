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
        git(self.root, "init", "-q", "-b", "main")
        git(self.root, "config", "user.name", "Sam")
        git(self.root, "config", "user.email", "sam@example.com")

    def save(self, message: str, **files: str | None) -> None:
        for name, text in files.items():
            path = self.root / name.replace("_codex__", ".codex/").replace("__", "/").replace("_md", ".md").replace("_py", ".py")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.unlink() if text is None else path.write_text(text, encoding="utf-8")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-qm", message)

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
        self.assertIn('FAILED with Bash, see F1:2 [F1:1]: "git reset --hard origin/main"', out)
        self.assertIn("1 more look like temp or build folders: F1:1", out)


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


if __name__ == "__main__":
    unittest.main()
