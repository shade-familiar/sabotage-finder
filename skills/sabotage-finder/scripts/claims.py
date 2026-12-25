#!/usr/bin/env python3
"""List what a person ordered and what their agents claimed, from session logs, with the model that said it.

Reads Claude Code, Codex, and Gemini CLI session logs, or any JSONL whose records carry a role and content.
Writes a checklist: which model worked when, orders to trace, claims to check, text that isn't a person's words,
messages with nothing flagged, and everything it could not read. It never decides that something is fine.
Python standard library only. Reads files, writes one report, sends nothing anywhere.
"""

from __future__ import annotations

import argparse
import collections
import dataclasses
import datetime as dt
import json
import re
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
# Text a tool wraps around a person's message. It is reported on its own, never thrown away.
WRAPPER = re.compile(
    r"<(environment_context|user_instructions|system-reminder|INSTRUCTIONS|permissions[\w -]*|command-[\w-]+|local-command-[\w-]+)\b[^>]*>.*?</\1>",
    re.DOTALL | re.IGNORECASE,
)

LIST_MARKS = re.compile(r"^(?:[ \t|]+|[*#+-]+(?=[ \t]))+")  # Only marks with a space after them. -3%, >0% and #5 stay as written.

PERSON, AGENT, OTHER = "person", "agent", "other"


@dataclasses.dataclass
class Message:
    who: str  # PERSON, AGENT, or OTHER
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
        if text.strip():
            said_by = model or (self.model if who == AGENT else "")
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
            self.coverage.gaps["private thinking"] += 1
        else:
            self.coverage.gaps[f"content part: {kind or 'unnamed'}"] += 1

    def tool(self, name: str, args: object, call_id: str, where: str, model: str) -> None:
        self.calls[call_id] = name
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

    EDIT_FIELDS = frozenset({"id", "type", "role", "model", "content", "timestamp", "lastUpdated", "messages", "toolCalls"})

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
        if "content" not in change and not change.get("toolCalls"):
            return bool(changed)
        before = len(self.out)
        if now.get("role") or now.get("type") or change.get("toolCalls"):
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
        self.coverage.messages = len(self.out)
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


def report(messages: list[Message], files: list[Coverage], skipped: collections.Counter) -> str:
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
    out += [f"## Nothing Flagged ({len(quiet):,})", "", f"Messages with none of the words above. Skim them. Another {passed_over:,} sentences with none of those words sit inside messages listed higher up.", ""]
    out += [f"- {stamp(m.at)}, {literal(m.model or m.who)} [F{m.file}:{m.where}]: {shown(' '.join(m.text.split()), 160)}" for m in quiet]

    out += ["", "## Coverage", "", "Anything listed as not read is a gap, not a clean result.", ""]
    for i, c in enumerate(files, 1):
        gaps = ", ".join(f"{literal(reason)} {n:,}" for reason, n in c.gaps.most_common())
        state = f"NOT READ, {c.error}" if c.error else ("NO MESSAGES FOUND" if not c.messages else f"{c.messages:,} messages")
        out.append(f"- F{i}: `{c.path}`: {state}" + (f". Not used as messages: {gaps}" if gaps else ""))
    out += [f"- {reason}: {n:,}" for reason, n in skipped.items()]
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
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
