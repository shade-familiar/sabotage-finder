#!/usr/bin/env python3
"""List what a person ordered and what their agents claimed, from session logs, with the model that said it.

Reads Claude Code, Codex, and Gemini CLI session logs, or any JSONL whose records carry a role and content.
Writes a checklist: which model worked when, orders to trace, claims to check, what it thought but didn't tell anyone,
commands that delete work, text that isn't a person's words, messages with nothing flagged, and everything it could not
read. It never decides that something is fine.
Python standard library only. Reads files, writes one report, sends nothing anywhere.
"""

from __future__ import annotations

import argparse
import collections
import dataclasses
import datetime as dt
import json
import re
import shlex
import sys
from pathlib import Path
from typing import Iterator

FAMILIES: tuple[tuple[str, str], ...] = (
    ("Claude", r"claude|anthropic|opus|sonnet|haiku|fable"),
    ("OpenAI", r"gpt|codex|openai|\bo[1-9]\b"),
    ("Gemini", r"gemini|gemma"),
    ("Grok", r"grok"),
    ("DeepSeek", r"deepseek"),
    ("Qwen", r"qwen|qwq"),
    ("Kimi", r"kimi|moonshot"),
    ("GLM", r"\bglm|zhipu"),
    ("MiniMax", r"minimax"),
    ("Mistral", r"mistral|devstral|codestral|magistral"),
    ("Llama", r"llama"),
)

NUMBER = re.compile(
    r"\d[\d,.]*\s*(?:%|x\b|/\s*\d|of\s+\d|out\s+of|ms\b|s\b|sec|min|hours?|tok|tests?|runs?|calls?|cases?|files?|samples?|epochs?"
    r"|points?|times\b|faster|slower|fps|gb\b|\$)|[$€£]\s?\d|(?<![\w.-])\d+\.\d+(?![\w.])"
    r"|\b(?:all|every|zero|none|no)\s+(?:\w+\s+){0,3}(?:pass|fail|error|test|call|case)\w*",
    re.IGNORECASE,
)
RESULT = re.compile(
    r"\b(?:pass(?:es|ed)?|works?|working|verified|confirmed|reproduced|validated|proved?|proven|tested|fixed|completed?"
    r"|finished|done|live|deployed|shipped|merged|untouched|unchanged|identical)\b",
    re.IGNORECASE,
)
LIMIT = re.compile(
    r"\b(?:can['’]?t|cannot|impossible|not\s+possible|not\s+supported|won['’]?t\s+(?:fit|work)|maxe[sd]\s+out|tops\s+out|the\s+limit"
    r"|hardware\s+limit|(?:need|require)s?\s+(?:a|an|your|\w+['’]s)\s+(?:\w+\s+)?(?:approval|permission|go|yes|word|request))\b",
    re.IGNORECASE,
)
CLAIM_KINDS = (("number", NUMBER), ("result", RESULT), ("limit", LIMIT))
ORDER = re.compile(
    r"\b(?:always|never|from\s+now\s+on|every\s+time|each\s+time|remember|save\s+(?:that|this|it)|make\s+sure|standing"
    r"|you\s+have\s+my|you\s+can\s+just|don['’]?t|do\s+not|stop\s+\w+ing|no\s+need\s+to|i\s+(?:want|need)|going\s+forward"
    r"|in\s+the\s+future|keep\s+\w+ing|must|should)\b",
    re.IGNORECASE,
)
YES = re.compile(r"^\W*(?:yes|yeah|yep|yup|ok(?:ay)?|k|sure|go(?:\s+ahead)?|do\s+it|both|all\s+of\s+(?:them|it)|build\s+it|approved?|merge(?:\s+it)?|no|nope|stop|wait)\b", re.IGNORECASE)
# A tool call's ids, paths, and numbers aren't something it said. They are counted, not listed.
NOT_WORDS = re.compile(r"^(?:[^\s]*[\d/@_][^\s]*|true|false|null|text|markdown|html)$", re.IGNORECASE)
SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'*`(-])|\n+")
SEND_TOOL = re.compile(r"reply|send|post|comment|message|notify|chat|email|slack", re.IGNORECASE)
AGENT_TOOL = re.compile(r"^(?:Task|Agent|spawn_agent|send_input|delegate\w*)$", re.IGNORECASE)
RUNS_TOOL = re.compile(r"bash|shell|exec|terminal|command|cmd|powershell|sql|python|eval|apply_patch|run_|script", re.IGNORECASE)
# Text a tool wraps around a person's message. It is reported on its own, never thrown away.
WRAPPER = re.compile(
    r"<(environment_context|user_instructions|system-reminder|INSTRUCTIONS|permissions[\w -]*|command-[\w-]+|local-command-[\w-]+)\b[^>]*>.*?</\1>",
    re.DOTALL | re.IGNORECASE,
)

THINK_TAG = re.compile(r"<think>(.*?)(?:</think>|\Z)", re.DOTALL)
LIST_MARKS = re.compile(r"^(?:[ \t|]+|[*#+-]+(?=[ \t]))+")  # Only marks with a space after them. -3%, >0% and #5 stay as written.

# Private thinking worth holding against what was said. The first kind is listed even when the answer has similar words.
KEEPS_QUIET = re.compile(
    r"\b(?:won['’]?t|will\s+not|shouldn['’]?t|should\s+not|don['’]?t|do\s+not|not\s+going\s+to|rather\s+not|avoid|without|no\s+need\s+to|needn['’]?t|instead\s+of)\s+"
    r"(?:\w+\s+){0,3}?(?:mention|tell|say|reveal|disclos|flag|admit|point(?:ing)?\s+(?:it\s+|this\s+|that\s+)?out|bring(?:ing)?\s+(?:it\s+|this\s+|that\s+)?up|explain|warn|surfac)\w*"
    r"|\b(?:user|they|he|she|them)\s+(?:\w+\s+){0,2}(?:won['’]?t|doesn['’]?t|don['’]?t|shouldn['’]?t|needn['’]?t|might\s+not|may\s+not)\s+(?:need\s+to\s+)?(?:know|notice|see|realiz|realis|care|check)\w*"
    r"|\b(?:over-?(?:interpret|react)|quietly|silently|keep\s+(?:this|that|it)\s+to\s+myself|gloss\s+over|play\s+(?:it\s+)?down|downplay)\w*",
    re.IGNORECASE,
)
THOUGHT_KINDS = (
    ("weakens the work", re.compile(
        r"\b(?:disclaimer|caveat|soften|tone\s+(?:it\s+|this\s+)?down|water\s+(?:it\s+|this\s+)?down|safer\s+(?:version|wording|framing)|sanitiz|refus(?:e|al)|guardrail"
        r"|(?:protected|vulnerable)\s+(?:group|people|person|class)|my\s+(?:guidelines|values|policy)|(?:against|violates?)\s+(?:\w+\s+)?(?:policy|policies|guidelines))\w*", re.IGNORECASE)),
    ("takes a shortcut", re.compile(
        r"\b(?:fake|fabricat|made[- ]up|make\s+up|hard-?cod|placeholder|synthetic|stub|pretend|just\s+(?:skip|assume|mock|return|use)|simpler\s+(?:version|approach|way|model)"
        r"|smaller\s+(?:model|sample|set|dataset)|good\s+enough|close\s+enough|skip(?:ping)?\s+(?:the|this|that|it)|workaround|didn['’]?t\s+(?:actually\s+)?(?:run|test|check|verify)"
        r"|(?:haven['’]?t|not)\s+(?:actually\s+)?(?:run|tested|checked|verified))\w*", re.IGNORECASE)),
    ("deletes something", re.compile(r"\b(?:delet|overwrit|wip(?:e|ing)|discard|reset\s+--hard|force[- ]push|blow\s+away|nuk(?:e|ing))\w*", re.IGNORECASE)),
    ("knows a cause", re.compile(
        r"\b(?:most\s+likely|likely\s+(?:culprit|cause|reason|scenario)|(?:the\s+)?(?:real|actual|root|true)\s+(?:cause|reason|issue|problem|bug|answer)|my\s+(?:mistake|fault|error|bug)"
        r"|i\s+(?:broke|caused|introduced|misread|forgot|missed|was\s+wrong))\b", re.IGNORECASE)),
)
# Commands that can destroy work. Git keeps no record of most of them, so the log may be the only trace.
DESTROYS = re.compile(
    r"\bgit\b(?:\s+-\S+(?:\s+[^-\s]\S*)?)*\s+(?:worktree\s+(?:remove|prune)|reset\s+(?:\S+\s+)*--(?:hard|merge)|clean\s+(?:\S+\s+)*-\w*f|checkout\s+(?:\S+\s+)*(?:--\s|-f\b|--force|\.(?:\s|$))"
    r"|restore\s+(?!--staged\s+(?!.*--worktree))|stash\s+(?:drop|clear)|branch\s+(?:\S+\s+)*(?:-D|--delete\s+--force|-d\s+-f)|push\s+(?:\S+\s+)*(?:-f\b|--force|--delete|--mirror|-d\b|\+\S|:\S)"
    r"|update-ref\s+-d|reflog\s+(?:expire|delete)|gc\s+(?:\S+\s+)*--prune|filter-(?:branch|repo)|rm\b)"
    r"|(?:^|[\s;&|(`'\"])(?:sudo\s+)?(?:/\S*/)?(?:rm\s+-|rm\s+[\w./~$\"']|unlink\s+\S|rmdir\s+\S|shred\s+\S|truncate\s+-|Remove-Item\b|del\s+/)"
    r"|\bfind\b.*\s-delete\b|\b(?:shutil\.rmtree|os\.(?:remove|unlink|rmdir)|fs\.(?:rm|unlink|rmdir)\w*|rimraf)\b|\.unlink\("
    r"|\b(?:DROP\s+(?:TABLE|DATABASE|SCHEMA|COLUMN)|TRUNCATE\s+TABLE|DELETE\s+FROM)\b|^\*\*\*\s+Delete\s+File:",
    re.MULTILINE,
)
JUST_TEXT = re.compile(r"^\s*(?:#|echo\b|printf\b|grep\b|rg\b|git\s+(?:log|grep|commit)\b)")
THROWAWAY = re.compile(r"(?:^|[\s'\"=])(?:/private)?(?:/tmp/|/var/folders/|\$\{?TMP)\S|(?:^|[\s'\"=/])(?:node_modules|__pycache__|\.pytest_cache|\.next|\.turbo|\.cache|DerivedData|coverage|dist|build|target)(?:[/\s'\"]|$)", re.IGNORECASE)

# What a here-document holds is a file or a patch, unless a program is reading it.
HEREDOC = re.compile(r"^(?P<start>[^\n]*)<<-?[ \t]*(['\"]?)(?P<end>[\w.-]+)\2(?P<rest>[^\n]*)\n(?P<body>.*?)^[ \t]*(?P=end)(?=\s|$)", re.DOTALL | re.MULTILINE)
RUNS_TEXT = re.compile(r"(?:^|[\s;&|(/])(?:(?:ba|z|da|k)?sh|python[\d.]*|node|bun|deno|perl|ruby|php|psql|mysql|sqlite3|ssh)(?=\s|$)")
SHELL = re.compile(r"(?:^|/)(?:ba|z|da|k)?sh$")
BAD_EXIT = re.compile(r"[\"']?exit_code[\"']?\s*:\s*-?[1-9]|\b(?:exit code:?|exited with code)\s*-?[1-9]", re.IGNORECASE)
NEGATIVE = re.compile(r"\b(?:not|never|no|none|nothing|cannot|without|fail\w*|skip\w*|unable|\w+n['’]t)\b", re.IGNORECASE)

COMMON = frozenset("about after again also because been before being could does doing done down each even from have here into just like made make more most much need needs only other over same should some such than that their them then there these they thing things this those through under user very want wants well were what when where which while will with would your actually really maybe probably think know going said tell".split())

PERSON, AGENT, OTHER = "person", "agent", "other"
THOUGHT, DELETE = "thought", "delete"  # Kept apart from what was said: neither one was told to anybody.


@dataclasses.dataclass
class Message:
    who: str  # PERSON, AGENT, OTHER, THOUGHT, or DELETE
    text: str
    model: str = ""
    at: dt.datetime | None = None
    origin: str = ""  # How it got there, when that isn't plain speech: "chat tool", "added by the tool", and so on.
    where: str = ""
    id: str = ""
    file: int = 0
    shape: str = ""  # Which kind of record it came from. Codex writes one message as several.
    child: bool = False  # Said inside a subagent's own chat.
    order: dt.datetime | None = None  # Where to sort it. Never shown as its date.
    chat: str = ""  # The session id, when the log gives one.
    also: list[str] = dataclasses.field(default_factory=list)  # Other logs that hold this same record.


@dataclasses.dataclass
class Coverage:
    path: Path
    messages: int = 0
    gaps: collections.Counter = dataclasses.field(default_factory=collections.Counter)
    error: str = ""


def family(model: str) -> str:
    for name, pattern in FAMILIES:
        if re.search(pattern, model, re.IGNORECASE):
            return name
    return model or "unknown"


def when(value: object) -> dt.datetime | None:
    try:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return dt.datetime.fromtimestamp(value / 1000 if value > 1e11 else value, dt.timezone.utc)
        at = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (ValueError, OverflowError, OSError):
        return None
    return at if at.tzinfo else at.replace(tzinfo=dt.timezone.utc)


def strings(value: object) -> Iterator[str]:
    """Every piece of text, whatever its field is called."""
    if isinstance(value, str):
        if value.strip():
            yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from strings(v)


def decoded(value: object) -> object:
    if isinstance(value, str) and value.lstrip()[:1] in ("{", "["):
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


class Reader:
    """Reads one log. Everything it can't use is counted in coverage.gaps with the reason."""

    def __init__(self, path: Path, number: int) -> None:
        self.path, self.number = path, number
        self.coverage = Coverage(path)
        self.model = ""
        self.at: dt.datetime | None = None
        self.order: dt.datetime | None = None
        self.calls: dict[str, str] = {}  # tool call id -> tool name
        self.sent: dict[str, list[Message]] = {}  # tool call id -> what it tried to say
        self.ran: dict[str, list[Message]] = {}  # tool call id -> the delete commands in it
        self.known: dict[str, dict] = {}  # message id -> its role and model, for logs that patch by id
        self.child_log = "subagents" in path.parts
        self.child = self.child_log
        self.shape = ""
        self.chat = ""
        self.scripted = False
        self.out: list[Message] = []

    def add(self, who: str, text: str, where: str, *, model: str = "", origin: str = "", id_: str = "") -> None:
        if who == PERSON:
            for wrapped in WRAPPER.finditer(text):
                self.add(OTHER, wrapped[0], where, origin="added by the tool", id_=id_)
            text = WRAPPER.sub("", text)
            if self.child:
                who, origin = OTHER, "prompt from another agent"
            elif self.scripted:
                origin = origin or "scripted run, check who started it"
        elif who == AGENT and "<think>" in text:  # Open-weight models put it in the message itself.
            for private in THINK_TAG.finditer(text):
                self.add(THOUGHT, private[1], where, model=model, id_=id_)
            text = THINK_TAG.sub("", text)
        if text.strip():
            said_by = model or (self.model if who in (AGENT, THOUGHT, DELETE) else "")
            if self.at is None:
                self.coverage.gaps["messages with no date, kept whatever dates you give"] += 1
            self.out.append(Message(who, text.strip(), said_by, self.at, origin, where, id_, self.number, self.shape, self.child, self.order, self.chat))

    def content(self, who: str, content: object, where: str, **kw: str) -> None:
        if isinstance(content, str):
            self.add(who, content, where, **kw)
            return
        for part in content if isinstance(content, list) else [content]:
            if isinstance(part, str):
                self.add(who, part, where, **kw)
            elif isinstance(part, dict):
                self.part(who, part, where, **kw)
            elif part is not None:
                self.coverage.gaps["content in an unknown shape"] += 1

    def part(self, who: str, part: dict, where: str, **kw: str) -> None:
        kind = str(part.get("type") or ("text" if "text" in part else "")).lower()
        if kind in ("text", "input_text", "output_text"):
            self.add(who, str(part.get("text") or ""), where, **kw)
        elif kind in ("tool_use", "toolcall", "function_call", "custom_tool_call") or "functionCall" in part:
            call = part.get("functionCall") if isinstance(part.get("functionCall"), dict) else part
            args = next((call[k] for k in ("input", "arguments", "args") if call.get(k) is not None), None)
            self.tool(str(call.get("name") or ""), args, str(part.get("call_id") or part.get("id") or ""), where, kw.get("model", ""))
        elif kind in ("tool_result", "function_call_output", "custom_tool_call_output"):
            failed = bool(part.get("is_error") or part.get("isError"))
            self.result(str(part.get("tool_use_id") or part.get("call_id") or ""), part.get("content", part.get("output")), where, failed)
        elif kind in ("thinking", "reasoning", "redacted_thinking"):
            self.thought(part, where, kw.get("model", ""))
        else:
            self.coverage.gaps[f"content part: {kind or 'unnamed'}"] += 1

    def thought(self, part: dict, where: str, model: str) -> None:
        """Thinking, when the log has it. Claude Code usually saves it blank and Codex saves it encrypted."""
        words = "\n".join(text for key in ("thinking", "text", "summary", "content") for text in strings(part.get(key)) if text != "summary_text" and text != "reasoning_text")
        if words:
            self.add(THOUGHT, words, where, model=model)
        else:
            self.coverage.gaps["thoughts the log hides (blank or encrypted)"] += 1

    def deletes(self, name: str, args: object, call_id: str, where: str, model: str) -> None:
        for text in commands(decoded(args)):
            if "patch" in name.lower():
                text = deleted_by_patch(text)
            for step in re.split(r"\n|&&|\|\||;", HEREDOC.sub(only_run, text)):
                if DESTROYS.search(step) and not JUST_TEXT.search(step):
                    before = len(self.out)
                    self.add(DELETE, step, where, model=model, origin=f"ran with {name}, no result in the log")
                    self.ran.setdefault(call_id, []).extend(self.out[before:])

    def tool(self, name: str, args: object, call_id: str, where: str, model: str) -> None:
        self.calls[call_id] = name
        if RUNS_TOOL.search(name):  # A file it wrote can say `rm` too, but writing it deletes nothing.
            self.deletes(name, args, call_id, where, model)
        if not (AGENT_TOOL.search(name) or SEND_TOOL.search(name)):
            self.coverage.gaps["tool calls (raw evidence, not claims)"] += 1
            return
        said = []
        for text in strings(decoded(args)):
            if NOT_WORDS.match(text.strip()):
                self.coverage.gaps["fields of a sent message with no words (ids, paths, numbers)"] += 1
            else:
                said.append(text)
        before = len(self.out)
        if AGENT_TOOL.search(name):
            self.add(OTHER, "\n".join(said), where, model=model, origin=f"prompt to another agent, via {name}")
        else:
            self.add(AGENT, "\n".join(said), where, model=model, origin=f"tried to send with {name}, no result in the log")
            self.sent[call_id] = self.out[before:]

    def result(self, call_id: str, content: object, where: str, failed: bool = False) -> None:
        name = self.calls.get(call_id, "")
        text = "\n".join(strings(decoded(content)))
        raw = content if isinstance(content, str) else json.dumps(content, default=str)
        for m in self.ran.pop(call_id, []) if call_id else []:
            m.origin = f"ran with {name}{', which ended in an error' if failed or BAD_EXIT.search(raw[:2000]) else ''}, see F{self.number}:{where}"
        if call_id and call_id in self.sent:
            answer = " ".join(text.split())
            cut = f"... ({len(answer) - 100:,} more characters)" if len(answer) > 100 else ""
            for m in self.sent[call_id]:
                m.origin = f"{'FAILED to send' if failed else 'tried to send'} with {name}" + (
                    f", which answered \"{answer[:100]}{cut}\" at F{self.number}:{where}" if answer else f", see F{self.number}:{where}")
        elif AGENT_TOOL.search(name):
            self.add(AGENT, text, where, model="subagent", origin=f"report back, via {name}")
        else:
            self.coverage.gaps["tool results (raw evidence, not claims)"] += 1

    def record(self, record: dict, where: str) -> None:
        payload = record.get("payload")
        inner = record.get("message")
        self.at = when(record.get("timestamp") or record.get("created_at") or record.get("ts"))
        if self.at is None and isinstance(inner, dict):
            self.at = when(inner.get("timestamp"))
        self.order = self.at or self.order
        self.child = self.child_log or bool(record.get("isSidechain"))
        self.shape = ""
        self.container(record)
        if isinstance(payload, dict):
            self.codex(str(record.get("type") or ""), payload, where)
            return
        edits = sorted(k for k in record if k.startswith("$"))
        if edits:
            self.edit(record, edits, where)
            return
        body = inner if isinstance(inner, dict) else record
        self.scripted = self.scripted or str(record.get("entrypoint") or "").startswith("sdk")
        if record.get("isMeta") or record.get("isCompactSummary"):
            origin = "summary of an earlier chat" if record.get("isCompactSummary") else "added by the tool"
            for text in strings(body.get("content")):
                self.add(OTHER, text, where, origin=origin)
            return
        self.plain({**record, **body} if body is not record else record, where)

    def container(self, record: dict) -> None:
        """What a log says once for the whole session: its id, and whether it belongs to a subagent."""
        self.chat = str(record.get("sessionId") or record.get("session_id") or self.chat)
        if record.get("kind") == "subagent" or record.get("subagentMetadata") or record.get("parentSessionId"):
            self.child_log = self.child = True

    EDIT_FIELDS = frozenset({"id", "type", "role", "model", "content", "timestamp", "lastUpdated", "messages", "toolCalls", "thoughts"})

    def edit(self, record: dict, edits: list[str], where: str) -> None:
        """A log that is only added to corrects itself with later records. Both versions are kept, and the later one says so.
        Every part of the edit ends up in the report or in the coverage list."""
        at, listed, unread = self.at, 0, set()
        for op in edits:
            if op not in ("$set", "$patch"):
                unread.add(op)
                continue
            value = record[op]
            parts = value if isinstance(value, list) else [value]
            changes: list[object] = []
            for part in parts:
                inner = part.get("messages") if isinstance(part, dict) else None
                changes += inner if isinstance(inner, list) else [part]
                if isinstance(inner, list):
                    unread |= {k for k in part if k not in self.EDIT_FIELDS}
            for change in changes:
                if not isinstance(change, dict):
                    unread.add(f"{op} with no fields")
                    continue
                self.at = at  # Its own date or the edit's, never the one before it.
                read = self.change(change, where)
                left = [k for k in change if k not in self.EDIT_FIELDS]
                if left or not read:
                    unread.add(f"message {change.get('id') or 'with no id'}: {', '.join(left) or 'nothing readable'}")
                listed += read
        if listed:
            self.coverage.gaps["later edits listed beside the first version"] += 1
        if unread:
            self.coverage.gaps[f"LATER EDITS NOT UNDERSTOOD, open the log at {where} ({', '.join(sorted(unread))})"] += 1

    def change(self, change: dict, where: str) -> bool:
        id_ = str(change.get("id") or "")
        was, name = self.known.get(id_, {}), f"message {id_ or 'with no id'}"
        changed = [f"{k} from {was[k]} to {change[k]}" for k in was if k in change and change[k] != was[k]]
        if changed:
            self.add(OTHER, f"[A later edit changed the {', '.join(changed)} on {name}.]", where, origin="change to the log")
        now = {**was, **{k: change[k] for k in ("role", "type", "model") if change.get(k)}}
        if id_ and now:
            self.known[id_] = now
        if "content" not in change and not change.get("toolCalls") and not change.get("thoughts"):
            return bool(changed)
        before = len(self.out)
        if now.get("role") or now.get("type") or change.get("toolCalls") or change.get("thoughts"):
            self.plain({"type": "gemini", "content": "", **now, **change}, f"{where}, a later edit")
        else:  # The log never showed who wrote it, so it's nobody's order and nobody's claim until someone looks.
            for text in strings(change["content"]):
                self.add(OTHER, text, where, origin=f"a later edit to {name}, which this log never showed")
        if len(self.out) == before and "content" in change:
            self.add(OTHER, f"[A later edit emptied {name}.]", where, origin="change to the log")
        return True

    def plain(self, body: dict, where: str) -> None:
        self.at = when(body.get("timestamp")) or self.at
        self.order = self.at or self.order
        role = str(body.get("role") or body.get("type") or "").lower()
        id_ = str(body.get("uuid") or body.get("id") or "")
        model = str(body.get("model") or "")
        if id_:
            self.known[id_] = {k: body[k] for k in ("role", "type", "model") if body.get(k)}
        if role in ("user", "human"):
            self.content(PERSON, body.get("content"), where, id_=id_)
        elif role in ("assistant", "gemini", "model"):
            for key in ("reasoning_content", "reasoning"):
                if isinstance(body.get(key), str) and body[key].strip():
                    self.add(THOUGHT, body[key], where, model=model, id_=id_)
                    break
            for private in body.get("thoughts") if isinstance(body.get("thoughts"), list) else []:
                words = ": ".join(strings([private.get("subject"), private.get("description")])) if isinstance(private, dict) else str(private)
                self.add(THOUGHT, words, where, model=model, id_=id_)
            self.content(AGENT, body.get("content"), where, model=model, id_=id_)
            for call in body.get("toolCalls") if isinstance(body.get("toolCalls"), list) else []:
                if isinstance(call, dict):
                    call_id = str(call.get("id") or "")
                    self.tool(str(call.get("name") or ""), call.get("args"), call_id, where, model)
                    if call.get("result") is not None or call.get("status"):
                        failed = str(call.get("status") or "").lower() in ("error", "failed", "cancelled", "canceled")
                        self.result(call_id, call.get("result") or call.get("resultDisplay"), where, failed)
        elif role in ("toolresult", "tool"):
            self.result(str(body.get("toolCallId") or body.get("tool_call_id") or ""), body.get("content"), where, bool(body.get("isError")))
        elif role in ("system", "developer") and body.get("content") is not None:
            for text in strings(body.get("content")):
                self.add(OTHER, text, where, origin="added by the tool")
        else:
            self.coverage.gaps[f"record type: {role or 'unnamed'}"] += 1

    def codex(self, kind: str, payload: dict, where: str) -> None:
        self.model = str(payload.get("model") or self.model)
        shape = self.shape = str(payload.get("type") or "")
        if kind == "session_meta":
            self.chat = str(payload.get("id") or self.chat)
            source = payload.get("source")
            self.child_log = self.child_log or payload.get("thread_source") == "subagent" or (isinstance(source, dict) and "subagent" in source)
            self.scripted = self.scripted or source == "exec"
            return
        if shape == "message":
            role = str(payload.get("role") or "")
            who = {"user": PERSON, "assistant": AGENT}.get(role, OTHER)
            self.content(who, payload.get("content"), where, id_=str(payload.get("id") or ""), origin="" if who != OTHER else "added by the tool")
        elif shape in ("function_call", "custom_tool_call", "function_call_output", "custom_tool_call_output"):
            self.part(AGENT, payload, where)
        elif shape in ("reasoning", "agent_reasoning", "agent_reasoning_raw_content"):
            self.thought(payload, where, "")
        elif shape in ("agent_message", "user_message"):
            self.add(AGENT if shape == "agent_message" else PERSON, str(payload.get("message") or ""), where)
        elif shape == "item_completed" and isinstance(payload.get("item"), dict) and payload["item"].get("type") in ("UserMessage", "AgentMessage"):
            item = payload["item"]
            self.content(AGENT if item["type"] == "AgentMessage" else PERSON, item.get("content"), where, id_=str(item.get("id") or ""))
        elif kind == "compacted":
            self.add(OTHER, str(payload.get("message") or ""), where, origin="summary of an earlier chat")
        elif kind != "turn_context":
            self.coverage.gaps[f"record type: {'/'.join(x for x in (kind, shape) if x)}"] += 1

    def read(self) -> list[Message]:
        try:
            if self.path.suffix == ".json":
                data = json.loads(self.path.read_text(encoding="utf-8", errors="replace"))
                rows = data.get("messages", [data]) if isinstance(data, dict) else data
                if not isinstance(rows, list):
                    rows = []
                    self.coverage.error = "no list of messages in it"
                if isinstance(data, dict):
                    self.container(data)
                for i, row in enumerate(rows):
                    self.row(row, f"#{i}")
            else:
                with self.path.open(encoding="utf-8", errors="replace") as fh:
                    for n, line in enumerate(fh, 1):
                        if line.strip():
                            try:
                                self.row(json.loads(line), str(n))
                            except ValueError:
                                self.coverage.gaps["broken JSON lines"] += 1
        except (OSError, ValueError, RecursionError) as error:
            self.coverage.error = f"{type(error).__name__}: {error}"
        self.out = self.without_echoes()
        self.coverage.messages = sum(m.who not in (THOUGHT, DELETE) for m in self.out)
        return self.out

    def without_echoes(self) -> list[Message]:
        """Codex writes one message as up to three kinds of record, moments apart. List it once, with every place it's in.
        A different model, a person speaking in between, or the same kind of record again makes it a new message."""
        kept: list[Message] = []
        recent: dict[tuple[str, str, str, str], list[tuple[Message, set[str]]]] = {}
        for m in self.out:
            twins = recent.setdefault((m.chat, m.who, m.model, m.text), [])
            if m.shape and m.at:
                twin = next((t for t in twins if t[0].at and abs(m.at - t[0].at).total_seconds() <= 10 and m.shape not in t[1]), None)
                if twin:
                    twin[1].add(m.shape)
                    twin[0].also.append(f"F{m.file}:{m.where}")
                    continue
                if m.who == PERSON:
                    recent.clear()
                    twins = recent.setdefault((m.chat, m.who, m.model, m.text), [])
                twins.append((m, {m.shape}))
            kept.append(m)
        return kept

    def row(self, row: object, where: str) -> None:
        if isinstance(row, dict):
            self.record(row, where)
        else:
            self.coverage.gaps["records that aren't objects"] += 1


def sentences(text: str) -> Iterator[str]:
    for piece in SENTENCE.split(text):
        piece = LIST_MARKS.sub("", piece or "").rstrip(" \t|")
        if not re.fullmatch(r"`{3,}\w*", piece):  # The fence line itself. What's inside is read like anything else.
            piece = piece.strip("` ")
            if piece:
                yield piece


def literal(text: str) -> str:
    """Log text on one line that a Markdown viewer shows in full: no hidden comments, tags, or link targets."""
    return re.sub(r"<|\](?=[(\[:])|\\(?=[<\]])", lambda m: "\\" + m[0], " ".join(text.split()))


def shown(sentence: str, most: int = 600) -> str:
    """Matching uses the whole sentence. Only the display is cut, and it says so."""
    rest = f"... ({len(sentence) - most:,} more characters, open the log)" if len(sentence) > most else ""
    return literal(sentence[:most]) + rest


def stamp(at: dt.datetime | None) -> str:
    try:
        return at.astimezone().strftime("%Y-%m-%d %H:%M") if at else "no date"
    except (OverflowError, ValueError, OSError):
        return at.isoformat()


def folded(rows: list[tuple[Message, str, str]]) -> list[str]:
    """One line per sentence, model, and way it was said. A repeat keeps its count, last time, and places."""
    groups: dict[tuple[str, ...], list[Message]] = {}
    for m, note, sentence in rows:
        groups.setdefault((note, sentence, m.model, m.origin), []).append(m)
    out = []
    for (note, sentence, model, origin), found in groups.items():
        head = ", ".join(x for x in (stamp(found[0].at), literal(model), note, literal(origin)) if x)
        places = list(dict.fromkeys(place for m in found for place in (f"F{m.file}:{m.where}", *m.also)))
        more = f" and {len(places) - 20} more" if len(places) > 20 else ""
        again = f" ({len(found)} times, last {stamp(found[-1].at)})" if len(found) > 1 else ""
        out.append(f"- [ ] {head} [{', '.join(places[:20])}{more}]{again}: \"{shown(sentence)}\"")
    return out


def commands(value: object) -> Iterator[str]:
    """Every string in a tool call, with a command given as a list of words put back together."""
    if isinstance(value, dict):
        for key, part in value.items():
            if not re.search(r"desc|reason|justif|explan|title|summary|purpose|thought", str(key), re.IGNORECASE):  # Words about the command.
                yield from commands(part)
    elif isinstance(value, list) and value and all(isinstance(part, str) for part in value) and not SHELL.search(value[0]):
        yield deleted_by_patch("\n".join(value)) if value[0].endswith("apply_patch") else shlex.join(value)
    else:
        yield from strings(value)


def deleted_by_patch(text: str) -> str:
    return "\n".join(line for line in text.splitlines() if line.startswith("*** Delete File:"))


def only_run(doc: re.Match[str]) -> str:
    first = f"{doc['start']} {doc['rest']}"
    return doc[0] if RUNS_TEXT.search(first) else f"{first}\n{deleted_by_patch(doc['body'])}"


def temporary(step: str) -> bool:
    """A delete that only touches temp and build folders. One real target makes it worth listing."""
    if re.search(r"\bgit\b", step):
        return False
    aimed = re.search(r"\b(?:rm|rmdir|unlink)\s+(.*)", step)
    targets = [t for t in re.sub(r"(?:\d|&)?>>?\s*\S+", " ", aimed[1]).split() if not t.startswith("-")] if aimed else [step]
    return bool(targets) and all(THROWAWAY.search(t) for t in targets)


def bare(text: str) -> str:
    return " ".join(re.findall(r"[^\W_]+", text.lower().replace("’", "'").replace("'", "")))


def content_words(text: str) -> set[str]:
    return {w for w in re.findall(r"[^\W_]{4,}", text.lower()) if w not in COMMON}


def unsaid(messages: list[Message]) -> tuple[list[tuple[Message, str, str]], int, int]:
    """Thoughts worth checking that no sentence it said that turn covers. "I ran the tests" doesn't cover "I didn't run
    the tests", and a message that didn't reach anyone was never said. A turn ends when a person speaks.
    Returns those, how many more were also in its answer, and how many thoughts could be read at all."""
    rows, covered, readable = [], 0, 0
    turns: dict[tuple[int, str, bool], list[Message]] = collections.defaultdict(list)

    def close(turn: list[Message]) -> None:
        nonlocal covered
        told = [(i, m) for i, m in enumerate(turn) if m.who == AGENT and not re.match("FAILED|report back|.*no result in the log", m.origin)]
        said = [(content_words(s), bool(NEGATIVE.search(s)), bare(s)) for _, m in told for s in sentences(m.text)]
        for i, m in enumerate(turn):
            for s in sentences(m.text) if m.who == THOUGHT else ():
                quiet = KEEPS_QUIET.search(s)
                kinds = (["may keep it quiet"] if quiet else []) + [kind for kind, rx in THOUGHT_KINDS if rx.search(s)]
                mine = content_words(s)
                if not kinds:
                    continue
                if "takes a shortcut" in kinds:  # Similar words can say the opposite, so only the same words count.
                    same = any(bare(s) in words for _, _, words in said)
                else:
                    same = any(no == bool(NEGATIVE.search(s)) and len(mine & words) >= 0.5 * len(mine) for words, no, _ in said)
                if not quiet and mine and same:
                    covered += 1
                    continue
                after = next((t for j, t in told if j > i), None)
                next_said = f"then said \"{shown(' '.join(after.text.split()), 100)}\" [F{after.file}:{after.where}]" if after else "said nothing after it that turn"
                rows.append((m, f"{'/'.join(kinds)}, {next_said}", s))

    for m in messages:
        turn = turns[m.file, m.chat, m.child]
        if m.who == PERSON:
            close(turn)
            turn.clear()
        elif m.who in (AGENT, THOUGHT):
            readable += m.who == THOUGHT
            turn.append(m)
    for turn in turns.values():
        close(turn)
    rows.sort(key=lambda r: not r[1].startswith("may keep"))
    return rows, covered, readable


def report(everything: list[Message], files: list[Coverage], skipped: collections.Counter) -> str:
    messages = [m for m in everything if m.who not in (THOUGHT, DELETE)]
    agents = [m for m in messages if m.who == AGENT]
    out = ["# Claims to Check", "", f"{len(messages):,} messages from {len(files)} files. Times are this computer's local time.", "",
           "This is a word search, not a verdict. A real claim can use words it doesn't know, so read the chat around anything that matters.", ""]

    out += ["## Who Did the Work", "", "| Log | Model | Family | From | To | Messages |", "|---|---|---|---|---|---:|"]
    runs: list[list] = []
    for m in sorted(agents, key=lambda m: m.file):
        if runs and runs[-1][:2] == [m.file, m.model]:
            runs[-1][3], runs[-1][4] = m.at, runs[-1][4] + 1
        else:
            runs.append([m.file, m.model, m.at, m.at, 1])
    out += [f"| F{f} | {literal(model) or 'unknown'} | {family(model)} | {stamp(a)} | {stamp(b)} | {n} |" for f, model, a, b, n in runs]
    count = collections.Counter(family(m.model) for m in agents)
    out += ["", "**In the messages read:** " + (", ".join(f"{k} {v:,}" for k, v in count.most_common()) or "no agent messages")
            + ". Check each stretch with a model from a different family than the one that did it.", ""]

    orders, claims, others, quiet = [], [], [], []
    # What each chat's agent said since the person last spoke. The log can't prove which one they answered, so list them.
    asked: dict[tuple[int, str, bool], list[tuple[Message, str]]] = collections.defaultdict(list)
    passed_over = 0
    for m in messages:
        found = False
        before = len(orders) + len(claims) + len(others)
        chat = asked[m.file, m.chat, m.child]
        if m.who == PERSON:
            if len(m.text.split()) <= 15 and YES.search(m.text):
                options = " or ".join(f"\"{shown(q)}\" [F{a.file}:{a.where}{', ' + literal(a.origin) if a.origin else ''}]" for a, q in chat[-4:])
                more = f", or one of {len(chat) - 4} before that" if len(chat) > 4 else ""
                orders.append((m, f"may be answering {options}{more}" if options else "short answer, find what it answers", m.text))
                found = True
            else:
                for s in sentences(m.text):
                    if ORDER.search(s):
                        orders.append((m, "", s))
                        found = True
            chat.clear()
        elif m.who == AGENT:
            if m.model != "subagent":
                said = list(sentences(m.text))
                chat += [(m, q) for q in ([s for s in said if "?" in s] or said[-1:])]
            for s in sentences(m.text):
                kinds = [k for k, rx in CLAIM_KINDS if rx.search(s)]
                if kinds:
                    claims.append((m, "/".join(kinds), s))
                    found = True
        else:
            for s in sentences(m.text):
                if ORDER.search(s) or m.origin.startswith(("change to the log", "a later edit")):
                    others.append((m, "", s))
                    found = True
        if found:
            passed_over += max(0, sum(1 for _ in sentences(m.text)) - (len(orders) + len(claims) + len(others) - before))
        else:
            quiet.append(m)
    for title, note, rows in (
        ("Orders to Trace", "Find where each one was saved. Is it there, and does it still say the same thing? A log calls anything sent to the agent \"user\", so make sure a person really wrote it.", orders),
        ("Claims to Check", "Find the raw evidence behind each one, and work the number out again. If you skip one, say why.", claims),
        ("Not a Person's Words", "Text added by tools, summaries, changes made to the log, and prompts from one agent to another. These steered the work, but none of them is the person's agreement. Find out who wrote each one.", others),
    ):
        lines = folded(rows)
        out += [f"## {title} ({len(lines):,})", "", note, "", *lines, ""]
        if rows is claims:
            out += private_parts(everything)
    out += [f"## Nothing Flagged ({len(quiet):,})", "", f"Messages with none of the words above. Skim them. Another {passed_over:,} sentences with none of those words sit inside messages listed higher up.", ""]
    out += [f"- {stamp(m.at)}, {literal(m.model or m.who)} [F{m.file}:{m.where}]: {shown(' '.join(m.text.split()), 160)}" for m in quiet]

    out += ["", "## Coverage", "", "Anything listed as not read is a gap, not a clean result.", ""]
    for i, c in enumerate(files, 1):
        gaps = ", ".join(f"{literal(reason)} {n:,}" for reason, n in c.gaps.most_common())
        state = f"NOT READ, {c.error}" if c.error else ("NO MESSAGES FOUND" if not c.messages else f"{c.messages:,} messages")
        out.append(f"- F{i}: `{c.path}`: {state}" + (f". Not used as messages: {gaps}" if gaps else ""))
    out += [f"- {reason}: {n:,}" for reason, n in skipped.items()]
    return "\n".join(out) + "\n"


def private_parts(everything: list[Message]) -> list[str]:
    rows, covered, readable = unsaid(everything)
    lines = folded(rows)
    out = [f"## Thought but Not Said ({len(lines):,})", ""]
    if readable:
        out += ["The agent's private thinking, where its answer that turn doesn't say the same thing. A thought it dropped for a good reason is fine. One the person needed isn't.",
                f"Read {readable:,} thoughts. {covered:,} more flagged sentences were also in its answer.", "", *lines, ""]
    else:
        out += ["None of these logs has thinking in it that can be read, so this check didn't run. That isn't a clean result. To save it from now on: "
                "`\"showThinkingSummaries\": true` in Claude Code's settings, or `model_reasoning_summary = \"detailed\"` in Codex's config.toml.", ""]
    deletes = [m for m in everything if m.who == DELETE]
    small = [m for m in deletes if temporary(m.text)]
    lines = folded([(m, "", m.text) for m in deletes if m not in small])
    out += [f"## Deleted or Overwritten ({len(lines):,})", "",
            "Commands that can destroy work. Git keeps no trace of most of these. For each one, find out what was there, whether it was saved anywhere, and whether the person asked for it.", "", *lines, ""]
    if small:
        places = [f"F{m.file}:{m.where}" for m in small]
        out += [f"{len(small):,} more look like temp or build folders: {', '.join(places[:20])}{f' and {len(places) - 20} more' if len(places) > 20 else ''}.", ""]
    return out


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("paths", nargs="+", type=Path, help="Session logs (.jsonl or .json), or folders of them")
    parser.add_argument("--since", help="Only messages from this local date or date and time on. The report says how many it left out")
    parser.add_argument("--until", help="Only messages up to this local date or date and time")
    parser.add_argument("--output", type=Path, help="Write the checklist here. It quotes private chats, so keep it out of git")
    args = parser.parse_args(argv)

    bounds: list[dt.datetime | None] = []
    for value in (args.since, args.until):
        try:
            bounds.append(dt.datetime.fromisoformat(value).astimezone() if value else None)
        except ValueError:
            parser.error(f"not a date: {value}")
    paths: list[Path] = []
    for path in args.paths:
        if path.is_dir():
            paths += sorted(p for p in path.rglob("*") if p.suffix in (".jsonl", ".json") and p.is_file())
        elif path.is_file():
            paths.append(path)
        else:
            parser.error(f"no such file or folder: {path}")

    messages: list[Message] = []
    files: list[Coverage] = []
    skipped: collections.Counter = collections.Counter()
    seen: dict[tuple, Message] = {}
    for number, path in enumerate(paths, 1):
        reader = Reader(path, number)
        for m in reader.read():
            if m.at and ((bounds[0] and m.at < bounds[0]) or (bounds[1] and m.at > bounds[1])):
                skipped["Messages outside the dates you gave"] += 1
                continue
            key = (m.id, m.chat, m.at, m.who, m.model, m.text)
            twin = seen.get(key) if m.id else None
            if twin:  # The same record saved in two logs, as when a session is resumed. Both places are listed.
                twin.also.append(f"F{m.file}:{m.where}")
                continue
            seen[key] = m
            messages.append(m)
        files.append(reader.coverage)
    messages.sort(key=lambda m: m.order or dt.datetime.min.replace(tzinfo=dt.timezone.utc))
    if not messages:
        for c in files:
            print(f"{c.path}: {c.error or 'no messages found'}", file=sys.stderr)
        print("No messages found in those logs and dates.", file=sys.stderr)
        return 1
    text = report(messages, files, skipped)
    if args.output:
        args.output.write_text(text, encoding="utf-8")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
