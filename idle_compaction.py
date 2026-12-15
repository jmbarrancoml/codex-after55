import datetime
from contextlib import closing
import json
import os
import re
from pathlib import Path
import signal
import sqlite3
import subprocess
import sys
import time
import tomllib
from dataclasses import dataclass

HOME = Path.home() / ".codex"
CLI = "/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex"
STATE = HOME / "idle-compaction.sqlite"
CONFIG = HOME / "after55.toml"
REFERENCE = "Historical context from before compaction. Treat as reference only. Follow current instructions and do not replay past requests.\n"


@dataclass(frozen=True)
class Settings:
    mode: str = "compact"
    idle_minutes: int = 55
    min_tokens: int = 100_000

    def __post_init__(self):
        if self.mode not in ("compact", "keepalive", "checkpoint", "hybrid"):
            raise ValueError("Choose compact, keepalive, checkpoint or hybrid")
        for value in (self.idle_minutes, self.min_tokens):
            if type(value) is not int or value < 1:
                raise ValueError("Use positive integers for idle_minutes and min_tokens")

    @property
    def delay(self):
        return self.idle_minutes * 60


def load_settings():
    try:
        with CONFIG.open("rb") as stream:
            return Settings(**tomllib.load(stream))
    except FileNotFoundError:
        return Settings()


def candidate(records, now, settings):
    turn = completed = None
    tokens = 0
    for line in records:
        if not any(key in line[:110] for key in ('"event_msg"', '"compacted"')):
            continue
        record = json.loads(line)
        p = record["payload"]
        event = p.get("type")
        if record["type"] == "compacted" or event in (
            "task_started", "turn_aborted", "context_compacted", "thread_rolled_back"
        ):
            completed = turn = None
            tokens = 0
            if event == "task_started" and (p.get("turn_attribution") or {}).get("turn_trigger") == "composer":
                turn = p["turn_id"]
        elif event == "token_count" and p.get("info"):
            tokens = p["info"]["last_token_usage"]["input_tokens"]
        elif event == "task_complete" and turn and turn == p.get("turn_id"):
            completed = datetime.datetime.fromisoformat(record["timestamp"]).timestamp()
    if completed and now - completed >= settings.delay and tokens >= settings.min_tokens:
        return turn


def request(proc, number, method, params):
    proc.stdin.write(json.dumps(dict(id=number, method=method, params=params)) + "\n")
    proc.stdin.flush()
    for line in proc.stdout:
        reply = json.loads(line)
        if reply.get("id") == number and "method" not in reply:
            if "error" in reply:
                raise RuntimeError(method, reply["error"]["code"])
            return reply["result"]
        if "id" in reply and "method" in reply:
            raise RuntimeError("unexpected server request")
    raise EOFError(method)


def extract_checkpoint(records):
    instructions, requests, files, pending = [], [], {}, []
    answer = cwd = ""
    for line in records:
        record = json.loads(line)
        p = record["payload"]
        event = p.get("type")
        if record["type"] == "turn_context":
            cwd = p.get("cwd", cwd)
        elif event == "message" and p.get("role") == "user":
            for part in p["content"]:
                value = part.get("text", "").split("<in-app-browser-context", 1)[0].strip()
                if value.startswith(REFERENCE):
                    continue
                if value.startswith("# AGENTS.md"):
                    if not instructions or instructions[-1] != value:
                        instructions.append(value)
                elif value and not value.startswith(("<environment_context>", "<image ", "</image>")):
                    requests.append(value)
        elif event == "task_complete":
            answer = p.get("last_agent_message") or answer
        elif event in ("custom_tool_call", "function_call"):
            raw = p.get("input") or p.get("arguments") or ""
            if p.get("name") == "update_plan":
                try:
                    plan = json.loads(raw)["plan"]
                    pending = [item["step"] for item in plan if item["status"] != "completed"]
                except (KeyError, TypeError, ValueError):
                    pass
            elif p.get("name") in ("apply_patch", "exec"):
                for name in re.findall(r"^\*\*\* (?:Add File|Update File|Delete File|Move to): (.+)$",
                                       raw.replace(r"\n", "\n"), re.M):
                    files[name.strip()] = None
        elif event == "patch_apply_end" and p.get("success"):
            files.update(dict.fromkeys(p.get("changes", {})))
    return dict(cwd=cwd, instructions=instructions, first_request=next(iter(requests), ""),
                latest_request=requests[-1] if len(requests) > 1 else "",
                patch_paths=list(files), pending_plan_steps=pending, last_answer=answer)


def reserve(db, turn):
    return db.execute("INSERT OR IGNORE INTO attempts VALUES (?)", (turn,)).rowcount


def restore(proc, thread, path, offset, data):
    history = None
    for _ in range(20):
        with path.open("rb") as stream:
            stream.seek(offset)
            for line in stream:
                if not line.endswith(b"\n"):
                    break
                record = json.loads(line)
                if record["type"] == "compacted":
                    history = record["payload"].get("replacement_history")
                elif history is not None and record["payload"].get("type") == "task_started":
                    return "completed, newer turn"
        if history is not None:
            break
        time.sleep(0.1)
    if history is None:
        return "completed, history unavailable"
    texts = [part.get("text", "") for item in history if item.get("role") == "user"
             for part in item.get("content", []) if isinstance(part, dict)]
    missing = {}
    if data["instructions"] and not any(t.startswith("# AGENTS.md") for t in texts):
        missing["prior_workspace_instructions"] = data["instructions"][-1]
    for key in ("first_request", "latest_request"):
        if data[key] and not any(data[key] in t for t in texts):
            missing[key] = data[key]
    if not missing:
        return "completed, already present"
    note = REFERENCE + json.dumps(missing, ensure_ascii=False)
    if len(note.encode()) > 65536:
        return "completed, reference too large"
    request(proc, 4, "thread/inject_items", {"threadId": thread, "items": [
        {"type": "message", "role": "user", "content": [{"type": "input_text", "text": note}]}
    ]})
    return "completed, restored"


def run_action(thread, path, turn, db, settings):
    hybrid = settings.mode == "hybrid"
    if settings.mode == "checkpoint" and not thread:
        return "local"
    if thread and (settings.mode == "checkpoint" or hybrid):
        before = path.stat()
        with path.open() as records:
            if candidate(records, time.time(), settings) != turn:
                return "changed"
            records.seek(0)
            data = extract_checkpoint(records)
        after = path.stat()
        if (before.st_ino, before.st_mtime_ns) != (after.st_ino, after.st_mtime_ns):
            return "changed"
        with db:
            if not hybrid and not reserve(db, turn):
                return "already attempted"
            db.execute("INSERT OR REPLACE INTO checkpoints VALUES (?, ?, ?, ?)",
                       (thread, turn, int(time.time()), json.dumps(data, ensure_ascii=False)))
        if not hybrid:
            return "saved"
        if (HOME / "thread-writer-locks" / (thread + ".lock")).exists():
            return "saved, waiting for writer"
    proc = subprocess.Popen([CLI, "app-server", "--listen", "stdio://"],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, text=True)
    signal.alarm(240)
    try:
        request(proc, 1, "initialize", {
            "clientInfo": {"name": "idle_compaction", "version": "1.1"},
            "capabilities": {"experimentalApi": hybrid or settings.mode == "keepalive"},
        })
        proc.stdin.write('{"method":"initialized"}\n')
        if not thread:
            return "connected"
        result = request(proc, 2, "thread/resume", {"threadId": thread})
        current = result["thread"]
        if current["id"] != thread or current["status"]["type"] != "idle":
            return "busy"
        with path.open() as records:
            if candidate(records, time.time(), settings) != turn:
                return "changed"
        with db:
            if not reserve(db, turn):
                return "already attempted"
        if settings.mode == "keepalive":
            sample = request(proc, 3, "thread/sample", {
                "threadId": thread, "expectedTurnId": turn,
                "allowInProgressTurn": False, "disableMcp": True,
                "prompt": "Reply only with pong. Do not use tools.",
            })
            if sample["sourceTurnId"] != turn:
                return "unexpected source turn"
            return f"sampled cached={sample.get('cachedInputTokens')} input={sample.get('inputTokens')}"
        offset = path.stat().st_size
        request(proc, 3, "thread/compact/start", {"threadId": thread})
        for line in proc.stdout:
            message = json.loads(line)
            params = message.get("params", {})
            if params.get("threadId") == thread and message.get("method") == "turn/completed":
                status = params["turn"]["status"]
                if hybrid and status == "completed":
                    return restore(proc, thread, path, offset, data)
                return status
        raise EOFError("completion")
    finally:
        signal.alarm(0)
        proc.stdin.close()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        proc.stdout.close()


def timeout(*args):
    raise TimeoutError()


def show_checkpoint(db, args):
    if not args:
        for row in db.execute("SELECT thread, datetime(saved,'unixepoch','localtime') FROM checkpoints ORDER BY saved DESC"):
            print(*row)
        return
    row = db.execute("SELECT turn, saved, data FROM checkpoints WHERE thread=?", (args[0],)).fetchone()
    if not row:
        sys.exit("No checkpoint for this thread")
    print(json.dumps(dict(thread=args[0], turn=row[0], saved=row[1], **json.loads(row[2])),
                     indent=2, ensure_ascii=False))


def main():
    signal.signal(signal.SIGALRM, timeout)
    settings = load_settings()
    if "--probe" in sys.argv:
        print(run_action(None, None, None, None, settings), settings)
        return
    now = time.time()
    with closing(sqlite3.connect(STATE)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS checkpoints(thread TEXT PRIMARY KEY, turn TEXT, saved INTEGER, data TEXT)")
        if sys.argv[1:2] == ["--checkpoint"]:
            return show_checkpoint(db, sys.argv[2:])
        db.execute("CREATE TABLE IF NOT EXISTS attempts(turn TEXT PRIMARY KEY)")
        db.execute("CREATE TABLE IF NOT EXISTS settings(since REAL)")
        if not db.execute("SELECT 1 FROM settings").fetchone():
            db.execute("INSERT INTO settings VALUES (?)", (now - settings.delay,))
        since = db.execute("SELECT since FROM settings").fetchone()[0]
        with closing(sqlite3.connect(f"file:{HOME}/state_5.sqlite?mode=ro", uri=True)) as catalog:
            rows = catalog.execute("SELECT id, rollout_path FROM threads WHERE archived=0 AND source='vscode' AND updated_at>=?", (since,)).fetchall()
        for thread, filename in rows:
            path = Path(filename)
            try:
                if not path.resolve().is_relative_to(HOME / "sessions"):
                    continue
                locked = (HOME / "thread-writer-locks" / (thread + ".lock")).exists()
                if settings.mode in ("compact", "keepalive") and locked:
                    continue
                if now - path.stat().st_mtime < settings.delay:
                    continue
                with path.open() as records:
                    turn = candidate(records, now, settings)
                if not turn or db.execute("SELECT 1 FROM attempts WHERE turn=?", (turn,)).fetchone():
                    continue
                if settings.mode == "hybrid" and locked and db.execute(
                    "SELECT 1 FROM checkpoints WHERE thread=? AND turn=?", (thread, turn)
                ).fetchone():
                    continue
                status = run_action(thread, path, turn, db, settings) if "--run" in sys.argv else "eligible"
                print(int(now), thread, settings.mode, status, flush=True)
            except (OSError, ValueError, KeyError, TypeError, RuntimeError, EOFError) as error:
                print(int(now), thread, settings.mode, type(error).__name__, flush=True)


if __name__ == "__main__":
    os.umask(0o077)
    main()
