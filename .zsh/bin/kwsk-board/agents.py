"""Rex のペインで動くコーディングエージェントと, その会話の記録を読む (UI に依存しない)。

会話の記録はどれも各エージェントの内部ファイルで, 予告なく形式が変わりうる。
1 つが読めなくても, ほかのエージェントは表示し続ける。
"""

from __future__ import annotations

import glob
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

HOME = Path.home()
STATE_DIR = Path(os.environ.get("XDG_STATE_HOME") or HOME / ".local/state") / "kwsk-board"
CLAUDE_DIR = Path(os.environ.get("CLAUDE_CONFIG_DIR") or HOME / ".claude")
CODEX_DIR = Path(os.environ.get("CODEX_HOME") or HOME / ".codex")
OPENCODE_DB = (
    Path(os.environ.get("XDG_DATA_HOME") or HOME / ".local/share") / "opencode/opencode.db"
)

TEXT_LIMIT = 12_000
# 完了の記録がない subagent を「実行中」とみなす, 最後の書き込みからの秒数
SUB_ALIVE = 600

KINDS = {"claude": "Claude", "claude-code": "Claude", "codex": "Codex", "opencode": "OpenCode"}


def clean(value: object) -> str:
    """外部由来の文字列から端末の制御文字を取り除く。"""
    text = str(value or "").replace("\r\n", "\n")
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]", "", text)


def prompt_text(content: object) -> str:
    """人の入力の本文。エージェントが添えた system-reminder は除く。"""
    if isinstance(content, list):
        parts = [b.get("text") for b in content if isinstance(b, dict)]
        content = "\n".join(p for p in parts if isinstance(p, str))
    text = clean(content)
    if m := re.search(r"<command-name>(.*?)</command-name>", text, re.S):
        args = re.search(r"<command-args>(.*?)</command-args>", text, re.S)
        return f"{m[1].strip()} {args[1].strip() if args else ''}".strip()
    text = re.sub(r"<system-reminder>.*?</system-reminder>", "", text, flags=re.S)
    return text.strip()[:TEXT_LIMIT]


def epoch(iso: object) -> float:
    try:
        return datetime.fromisoformat(str(iso).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


@dataclass
class Turn:
    """人の指示 1 件と, それに対する最後の返答。"""

    at: float
    text: str
    reply: str = ""


@dataclass
class Sub:
    """会話が直接起動した subagent。その配下は件数だけ持つ。"""

    name: str
    kind: str = ""
    state: str = "done"  # running / waiting (配下の完了待ち) / done / failed / lost
    nested: int = 0


@dataclass
class Talk:
    title: str = ""
    turns: list[Turn] = field(default_factory=list)
    subs: list[Sub] = field(default_factory=list)
    prs: dict[str, str] = field(default_factory=dict)  # URL → 表示名
    questions: list[str] = field(default_factory=list)  # 回答待ちの質問


@dataclass
class Agent:
    block_id: str
    window_id: str
    kind: str
    pid: int
    state: str = "idle"  # blocked / working / done / idle
    message: str = ""
    cwd: str = ""
    root: str = ""  # 作業ツリーの直下
    here: bool = False  # ボードと同じ window か
    session_id: str = ""
    talk: Talk = field(default_factory=Talk)
    note: str = ""  # 会話を読めない理由
    pane_title: str = ""  # 端末のタイトル (Codex の会話の特定に使う)


# ---------------------------------------------------------------------------
# JSONL
# ---------------------------------------------------------------------------


class Log:
    """追記される JSONL を, 前回読んだ位置から先だけ読む。"""

    def __init__(self, path: str, feed: Callable[[dict], None]) -> None:
        self.path = path
        self.feed = feed
        self.offset = 0

    def update(self) -> bool:
        """読んだら True。ファイルが短くなっていたら (書き直された) 読まずに False。"""
        with open(self.path, "rb") as f:
            if os.fstat(f.fileno()).st_size < self.offset:
                return False
            f.seek(self.offset)
            for line in f:
                if not line.endswith(b"\n"):
                    break  # 書き込み途中の行は次回読む
                self.offset += len(line)
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict):
                    self.feed(row)
        return True


class ClaudeTalk:
    def __init__(self, path: str) -> None:
        self.talk = Talk()
        self.log = Log(path, self.feed)
        self.dir = Path(path).with_suffix("") / "subagents"
        self.pending: dict[str, list[str]] = {}
        self.metas: dict[str, tuple[int, dict]] = {}

    def update(self) -> Talk:
        if not self.log.update():
            self.__init__(self.log.path)
            self.log.update()
        self.talk.questions = [q for qs in self.pending.values() for q in qs]
        self.talk.subs = self.subs()
        return self.talk

    def feed(self, row: dict) -> None:
        kind = row.get("type")
        if row.get("isSidechain"):
            return
        if kind == "pr-link" and str(row.get("prUrl", "")).startswith("https://"):
            self.talk.prs[row["prUrl"]] = f"#{row.get('prNumber')}"
        elif kind == "attachment":
            # 作業中に送られた指示は user ではなくここに残る
            item = row.get("attachment") or {}
            if item.get("type") == "queued_command":
                self.human(item, item.get("prompt"), row)
        elif kind == "user":
            content = (row.get("message") or {}).get("content")
            for block in content if isinstance(content, list) else []:
                if isinstance(block, dict) and block.get("type") == "tool_result":
                    self.pending.pop(block.get("tool_use_id"), None)
            if not row.get("isMeta"):
                self.human(row, content, row)
        elif kind == "assistant":
            for block in (row.get("message") or {}).get("content") or []:
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "text" and block.get("text", "").strip():
                    if self.talk.turns:
                        self.talk.turns[-1].reply = clean(block["text"]).strip()[:TEXT_LIMIT]
                elif block.get("type") == "tool_use" and block.get("name") == "AskUserQuestion":
                    asked = (block.get("input") or {}).get("questions")
                    self.pending[block.get("id")] = [
                        clean(q.get("question"))
                        for q in (asked if isinstance(asked, list) else [])
                        if isinstance(q, dict)
                    ]

    def human(self, source: dict, content: object, row: dict) -> None:
        if (source.get("origin") or {}).get("kind") != "human":
            return
        if text := prompt_text(content):
            self.pending.clear()  # 質問に答えずに次の指示を出した
            self.talk.turns.append(Turn(epoch(row.get("timestamp")), text))

    def subs(self) -> list[Sub]:
        now = time.time()
        children: dict[str, list[str]] = {}
        nodes: dict[str, tuple[dict, bool, float]] = {}  # (meta, 実行中か, 最終更新)
        flows: dict[str, list[tuple[bool, float]]] = {}
        for path in glob.glob(f"{glob.escape(str(self.dir))}/**/*.meta.json", recursive=True):
            try:
                stamp = os.stat(path).st_mtime_ns
                if self.metas.get(path, (0,))[0] != stamp:
                    self.metas[path] = (stamp, json.loads(Path(path).read_text()))
                log = path.removesuffix(".meta.json") + ".jsonl"
                touched = os.stat(log).st_mtime if os.path.exists(log) else stamp / 1e9
            except (OSError, ValueError):
                continue  # 書き込み途中
            meta = self.metas[path][1]
            alive = not meta.get("finished") and now - touched < SUB_ALIVE
            if meta.get("inWorkflowRun"):
                flows.setdefault(Path(path).parent.name, []).append((alive, touched))
                continue
            key = Path(path).name.removeprefix("agent-").removesuffix(".meta.json")
            nodes[key] = (meta, alive, touched)
            children.setdefault(meta.get("parentAgentId") or "", []).append(key)

        found: list[tuple[float, Sub]] = []
        for key in children.get("", []):
            meta, alive, touched = nodes[key]
            below = descendants(key, children)
            busy = any(nodes[k][1] for k in below if k in nodes)
            if alive:
                state = "running"
            elif busy:
                state = "waiting"
            else:
                state = "done" if meta.get("finished") else "lost"
            name = clean(meta.get("description")) or key
            found.append((touched, Sub(name, clean(meta.get("agentType")), state, len(below))))
        for run, items in flows.items():
            state = "running" if any(alive for alive, _ in items) else "done"
            found.append((max(t for _, t in items), Sub(run, "workflow", state, len(items))))
        return sort_subs(found)


def descendants(key: str, children: dict[str, list[str]]) -> set[str]:
    seen: set[str] = set()
    stack = list(children.get(key, []))
    while stack:
        item = stack.pop()
        if item not in seen and item != key:
            seen.add(item)
            stack.extend(children.get(item, []))
    return seen


def sort_subs(found: list[tuple[float, Sub]]) -> list[Sub]:
    """動いているものを先に, それぞれ新しい順。"""
    found.sort(key=lambda pair: (pair[1].state not in ("running", "waiting"), -pair[0]))
    return [sub for _, sub in found]


class CodexTalk:
    def __init__(self, path: str) -> None:
        self.talk = Talk()
        self.running = False
        self.touched = 0.0
        self.log = Log(path, self.feed)

    def update(self) -> Talk:
        if not self.log.update():
            self.__init__(self.log.path)
            self.log.update()
        self.touched = os.stat(self.log.path).st_mtime
        return self.talk

    def feed(self, row: dict) -> None:
        body = row.get("payload")
        if row.get("type") != "event_msg" or not isinstance(body, dict):
            return
        kind = body.get("type")
        if kind == "task_started":
            self.running = True
        elif kind in ("task_complete", "turn_aborted"):
            self.running = False
        elif kind == "item_completed":
            item = body.get("item") or {}
            text = prompt_text(item.get("content"))
            if item.get("type") == "UserMessage" and text:
                self.talk.turns.append(Turn(epoch(row.get("timestamp")), text))
            elif item.get("type") == "AgentMessage" and text and self.talk.turns:
                self.talk.turns[-1].reply = text


# ---------------------------------------------------------------------------
# エージェントごとの読み取り
# ---------------------------------------------------------------------------


def read_db(path: Path) -> sqlite3.Connection:
    db = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=2)
    db.row_factory = sqlite3.Row
    return db


def claude_session(pid: int) -> tuple[str, str]:
    """(会話 ID, 会話名)。/clear や /resume で会話が変わるとファイルも書き換わる。"""
    data = json.loads((CLAUDE_DIR / f"sessions/{pid}.json").read_text())
    return str(data["sessionId"]), clean(data.get("name"))


def lock_owners(paths: list[str]) -> dict[str, int]:
    """ロックファイル → ロックを持つ pid。"""
    if not paths:
        return {}
    if sys.platform.startswith("linux"):
        table = Path("/proc/locks").read_text()
        # 例: 44: FLOCK  ADVISORY  WRITE 1690946 00:1f:2897569 0 EOF
        rows = re.findall(r"^\d+: \S+\s+\S+\s+\S+\s+(\d+) \S+:(\d+) ", table, re.M)
        by_inode = {int(inode): int(pid) for pid, inode in rows}
        return {p: by_inode[i] for p in paths if (i := os.stat(p).st_ino) in by_inode}
    out = subprocess.run(
        ["lsof", "-Fpn", "--", *paths], capture_output=True, text=True, timeout=10
    ).stdout
    owners: dict[str, int] = {}
    pid = 0
    for line in out.splitlines():
        if line.startswith("p"):
            pid = int(line[1:])
        elif line.startswith("n"):
            owners[os.path.realpath(line[1:])] = pid
    return {p: owners[r] for p in paths if (r := os.path.realpath(p)) in owners}


def codex_threads() -> dict[int, list[str]]:
    """pid → 開いている会話の ID (新しい順)。"""
    result: dict[int, list[str]] = {}
    locks = [
        p
        for p in glob.glob(f"{glob.escape(str(CODEX_DIR))}/thread-writer-locks/*.lock")
        if not os.path.basename(p).startswith(".")
    ]
    for path, pid in lock_owners(locks).items():
        result.setdefault(pid, []).append(Path(path).stem)
    for ids in result.values():
        ids.sort(reverse=True)  # UUIDv7 なので辞書順が作成順
    return result


def is_titled(pane_title: str, names: Iterable[object]) -> bool:
    """Codex が付けた端末のタイトル「⠋ 会話名 | プロジェクト」が, この会話のものか。"""
    shown, bar, _ = pane_title.rpartition(" | ")
    if not bar:
        return False  # 入力前はプロジェクト名しか出ない
    shown = " ".join(re.sub(r"^[\u2800-\u28ff]\s+", "", shown.strip()).split())
    # 承認待ちでは「[ ! ] Action Required | 会話名 | プロジェクト」のように前に付くので, 区切りの後ろも比べる
    parts = shown.split(" | ")
    tails = [" | ".join(parts[i:]) for i in range(len(parts))]
    for name in names:
        full = " ".join(clean(name).split())
        for tail in tails:
            cut = tail.removesuffix("...")
            if full and (tail == full or (cut and cut != tail and full.startswith(cut))):
                return True
    return False


def codex_by_title(db: sqlite3.Connection, agent: Agent, ids: list[str]) -> list[str]:
    """共有の app-server が会話を持つ場合の特定。1 つに決まらなければ空 (取り違えるよりよい)。"""
    if not ids or not agent.pane_title or not agent.cwd:
        return []
    marks = ",".join("?" * len(ids))
    rows = db.execute(
        f"select id, cwd, title, name from threads where id in ({marks})"
        f" and id not in (select child_thread_id from thread_spawn_edges)",
        ids,
    )
    cwd = os.path.realpath(agent.cwd)
    found = [
        row["id"]
        for row in rows
        if os.path.realpath(row["cwd"]) == cwd
        and is_titled(agent.pane_title, (row["name"], row["title"]))
    ]
    return found if len(found) == 1 else []


class Reader:
    """会話の読み取り。ログの読み取り位置を持ち越すため, ボードの間ずっと使い回す。"""

    def __init__(self) -> None:
        self.claude: dict[str, ClaudeTalk] = {}
        self.codex: dict[str, CodexTalk] = {}
        self.opencode: dict[str, tuple[object, Talk]] = {}

    def fill(self, agent: Agent, threads: dict[int, list[str]]) -> None:
        try:
            getattr(self, f"fill_{agent.kind.lower()}")(agent, threads)
        except FileNotFoundError as e:
            agent.note = f"会話の記録がありません: {os.path.basename(str(e.filename))}"
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            agent.note = clean(f"会話を読めません: {e!r}")
        except (sqlite3.Error, subprocess.SubprocessError) as e:
            agent.note = clean(f"会話を読めません: {e}")

    def fill_claude(self, agent: Agent, _: dict) -> None:
        agent.session_id, title = claude_session(agent.pid)
        agent.talk = Talk(title=title)
        if agent.session_id not in self.claude:
            pattern = f"{glob.escape(str(CLAUDE_DIR))}/projects/*/{agent.session_id}.jsonl"
            if not (paths := glob.glob(pattern)):
                agent.note = "まだ入力がありません"
                return
            self.claude[agent.session_id] = ClaudeTalk(paths[0])
        agent.talk = self.claude[agent.session_id].update()
        agent.talk.title = title

    def fill_codex(self, agent: Agent, threads: dict[int, list[str]]) -> None:
        with_db = read_db(CODEX_DIR / "state_5.sqlite")
        try:
            ids = threads.get(agent.pid) or codex_by_title(
                with_db, agent, [i for held in threads.values() for i in held]
            )
            if not ids:
                agent.note = "会話を特定できません"
                return
            marks = ",".join("?" * len(ids))
            # subagent の会話も同じプロセスがロックを持つ
            kids = {
                r[0]
                for r in with_db.execute(
                    f"select child_thread_id from thread_spawn_edges"
                    f" where child_thread_id in ({marks})",
                    ids,
                )
            }
            agent.session_id = next((i for i in ids if i not in kids), ids[0])
            row = with_db.execute(
                "select rollout_path, cwd, title, name from threads where id = ?",
                (agent.session_id,),
            ).fetchone()
            if not row:
                agent.note = "まだ入力がありません"
                return
            agent.cwd = agent.cwd or row["cwd"]
            agent.talk = self.codex_log(row["rollout_path"]).update()
            agent.talk.title = first_line(row["name"] or row["title"])
            agent.talk.subs = self.codex_subs(with_db, agent.session_id)
        finally:
            with_db.close()

    def codex_log(self, path: str) -> CodexTalk:
        if path not in self.codex:
            self.codex[path] = CodexTalk(path)
        return self.codex[path]

    def codex_subs(self, db: sqlite3.Connection, root: str) -> list[Sub]:
        rows = db.execute(
            """
            with recursive tree(id, parent) as (
                select child_thread_id, parent_thread_id from thread_spawn_edges
                where parent_thread_id = ?
                union
                select e.child_thread_id, e.parent_thread_id
                from thread_spawn_edges e join tree on e.parent_thread_id = tree.id
            )
            select tree.id, tree.parent, t.agent_path, t.agent_nickname, t.agent_role,
                   t.rollout_path
            from tree join threads t on t.id = tree.id
            """,
            (root,),
        ).fetchall()
        children: dict[str, list[str]] = {}
        states: dict[str, tuple[bool, float]] = {}
        for row in rows:
            children.setdefault(row["parent"], []).append(row["id"])
            try:
                log = self.codex_log(row["rollout_path"])
                log.update()
                alive = log.running and time.time() - log.touched < SUB_ALIVE
                states[row["id"]] = (alive, log.touched)
            except OSError:
                states[row["id"]] = (False, 0.0)
        found = []
        for row in rows:
            if row["parent"] != root:
                continue
            alive, touched = states[row["id"]]
            below = descendants(row["id"], children)
            busy = any(states[k][0] for k in below if k in states)
            state = "running" if alive else "waiting" if busy else "done"
            name = os.path.basename(row["agent_path"] or "") or row["agent_nickname"] or row["id"]
            found.append((touched, Sub(clean(name), clean(row["agent_role"]), state, len(below))))
        return sort_subs(found)

    def fill_opencode(self, agent: Agent, _: dict) -> None:
        # 会話は共有サーバーが持つので pid からは引けない。TUI plugin が書き出したものを読む。
        name = agent.block_id.removeprefix("block:")
        try:
            link = json.loads((STATE_DIR / f"opencode/{name}.json").read_text())
        except FileNotFoundError:
            link = {}
        if link.get("pid") != agent.pid:
            agent.note = "会話を特定できません (OpenCode を起動し直すと表示します)"
            return
        if not link.get("sessionID"):
            agent.note = "まだ入力がありません"
            return
        agent.session_id = str(link["sessionID"])
        db = read_db(OPENCODE_DB)
        try:
            agent.talk = self.opencode_talk(db, agent.session_id)
        finally:
            db.close()

    def opencode_talk(self, db: sqlite3.Connection, session_id: str) -> Talk:
        tree = db.execute(
            """
            with recursive tree(id) as (
                select ? union
                select s.id from session_v2 s join tree on s.parent_id = tree.id
            )
            select s.id, s.parent_id, s.title, s.agent, s.time_updated, s.time_busy,
                   s.time_idle, s.idle_outcome
            from tree join session_v2 s on s.id = tree.id
            """,
            (session_id,),
        ).fetchall()
        # session_message の追記では session の更新時刻が変わらないことがある
        last = db.execute(
            "select max(seq), max(time_updated) from session_message where session_id = ?",
            (session_id,),
        ).fetchone()
        stamp = (tuple(last), [tuple(row) for row in tree])
        if session_id in self.opencode and self.opencode[session_id][0] == stamp:
            return self.opencode[session_id][1]

        talk = Talk()
        rows = db.execute(
            """
            select m.type, m.time_created, m.data, p.data as part
            from session_message m left join session_part p
              on p.session_id = m.session_id and p.message_id = m.id and p.type = 'text'
            where m.session_id = ? and m.type in ('user', 'assistant')
            order by m.seq, p.ordinal
            """,
            (session_id,),
        )
        for row in rows:
            if row["type"] == "user":
                if text := prompt_text(json.loads(row["data"]).get("text")):
                    talk.turns.append(Turn(row["time_created"] / 1000, text))
            elif row["part"] and talk.turns:
                if text := prompt_text(json.loads(row["part"]).get("text")):
                    talk.turns[-1].reply = text

        children: dict[str, list[str]] = {}
        info = {row["id"]: row for row in tree}
        for row in tree:
            if row["parent_id"] and row["id"] != session_id:
                children.setdefault(row["parent_id"], []).append(row["id"])

        def busy(row: sqlite3.Row) -> bool:
            return (row["time_busy"] or 0) > (row["time_idle"] or 0)

        found = []
        for key in children.get(session_id, []):
            row = info[key]
            below = descendants(key, children)
            if busy(row):
                state = "running"
            elif any(busy(info[k]) for k in below):
                state = "waiting"
            else:
                state = "done" if row["idle_outcome"] in (None, "succeeded") else "failed"
            sub = Sub(clean(row["title"]), clean(row["agent"]), state, len(below))
            found.append((row["time_updated"] / 1000, sub))
        talk.subs = sort_subs(found)
        if session_id in info:
            talk.title = clean(info[session_id]["title"])
        self.opencode[session_id] = (stamp, talk)
        return talk


def first_line(text: object) -> str:
    lines = clean(text).strip().splitlines()
    return lines[0] if lines else ""


# ---------------------------------------------------------------------------
# Rex
# ---------------------------------------------------------------------------


class RexError(Exception):
    pass


def rex(*args: str) -> dict:
    try:
        proc = subprocess.run(
            ["rex", *args], capture_output=True, text=True, timeout=10, stdin=subprocess.DEVNULL
        )
    except (OSError, subprocess.SubprocessError) as e:
        raise RexError(clean(e)) from None
    if proc.returncode:
        raise RexError(first_line(proc.stderr) or f"rex {args[0]} failed")
    try:
        data = json.loads(proc.stdout or "{}")
    except ValueError:
        raise RexError("rex の出力を解析できませんでした") from None
    return data if isinstance(data, dict) else {}


STATE_ORDER = ["blocked", "working", "done", "idle"]


def pick_status(records: Iterable[dict], pid: int) -> tuple[str, str, str]:
    """前面プロセスが報告した状態 (app, state, msg)。複数あれば目を向けるべきものを選ぶ。"""
    own = [r for r in records if (r.get("owner") or {}).get("pid") == pid]

    def rank(record: dict) -> int:
        state = record.get("state")
        return STATE_ORDER.index(state) if state in STATE_ORDER else len(STATE_ORDER)

    if not own:
        return "", "idle", ""
    best = min(own, key=rank)
    app = best.get("effective_app") or best.get("app") or ""
    return app, best.get("state") or "idle", clean(best.get("msg"))


def inspect_block(block: dict) -> Agent | None:
    """ペインの前面で動いているエージェント。いなければ None。"""
    block_id = block["block_id"]

    def call(method: str) -> dict:
        # -s がないと, ほかのセッションのペインは見つからない (ブロック ID でも指定できる)
        return rex("block", "call", "-s", block_id, "-b", block_id, method)

    try:
        process = call("process")
        front = process.get("foreground") or {}
        pid = front.get("pid")
        if not pid:
            return None
        records = call("program_status").get("records") or []
    except RexError:
        return None  # 一覧を取ったあとに閉じられた / ターミナルではない
    app, state, message = pick_status(records, pid)
    kind = KINDS.get(str(front.get("name") or "").removesuffix(".exe")) or KINDS.get(app)
    if not kind:
        return None
    # Codex は自分の cwd を読ませないので, 起動元のシェルで補う
    cwd = front.get("cwd") or (process.get("child") or {}).get("cwd") or ""
    agent = Agent(block_id, block.get("window_id") or "", kind, pid, state, message, cwd)
    if kind == "Codex":
        try:
            agent.pane_title = clean(call("title").get("title"))
        except RexError:
            pass
    return agent


class Projects:
    """cwd → (プロジェクト, 作業ツリー)。worktree は同じプロジェクトになる。"""

    def __init__(self) -> None:
        self.cache: dict[str, tuple[str, str]] = {}

    def find(self, cwd: str) -> tuple[str, str]:
        if not cwd:
            return "", ""
        if cwd not in self.cache:
            args = ["rev-parse", "--path-format=absolute", "--git-common-dir", "--show-toplevel"]
            try:
                proc = subprocess.run(
                    ["git", "-C", cwd, *args], capture_output=True, text=True, timeout=10
                )
                lines = proc.stdout.splitlines()
            except (OSError, subprocess.SubprocessError):
                lines = []
            self.cache[cwd] = (lines[0], lines[1]) if len(lines) == 2 else (cwd, cwd)
        return self.cache[cwd]


class Scanner:
    def __init__(self, cwd: str, own_block: str = "") -> None:
        self.own_block = own_block
        self.projects = Projects()
        self.project, self.root = self.projects.find(cwd)
        self.reader = Reader()

    @property
    def name(self) -> str:
        path = Path(self.project)
        return path.parent.name if path.name == ".git" else path.name.removesuffix(".git")

    def scan(self) -> list[Agent]:
        """同じプロジェクトのエージェント。同じ window のものを先に並べる。"""
        blocks: list[dict] = []
        for session in rex("ls", "--json").get("sessions") or []:
            try:
                listed = rex("block", "list", "-s", session["session_id"], "--json")
            except RexError:
                continue  # 一覧を取ったあとに閉じられた
            blocks.extend(listed.get("blocks") or [])
        own = next((b for b in blocks if b["block_id"] == self.own_block), {})
        targets = [
            b
            for b in blocks
            if b["block_id"] != self.own_block
            # pid と会話の記録は手元の host のものしか読めない
            and (not own or b.get("host_id") == own.get("host_id"))
        ]
        with ThreadPoolExecutor(8) as pool:
            agents = [a for a in pool.map(inspect_block, targets) if a]
        try:
            threads = codex_threads() if any(a.kind == "Codex" for a in agents) else {}
        except (OSError, subprocess.SubprocessError):
            threads = {}
        found = []
        for agent in agents:
            agent.here = bool(own) and agent.window_id == own.get("window_id")
            known = bool(agent.cwd)
            if known and self.projects.find(agent.cwd)[0] != self.project:
                continue
            self.reader.fill(agent, threads)
            project, agent.root = self.projects.find(agent.cwd)
            # 作業ディレクトリが分からないものは, 同じ window なら出す
            if project == self.project or (not project and agent.here):
                found.append(agent)
        found.sort(key=lambda a: not a.here)
        return found
