import datetime
import json
import os
from pathlib import Path
import signal
import sqlite3
import subprocess
import sys
import time

HOME = Path.home() / ".codex"
CLI = "/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex"
STATE = HOME / "idle-compaction.sqlite"
IDLE = 55 * 60


def candidate(records, now):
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
    if completed and now - completed >= IDLE and tokens >= 100_000:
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


def compact(thread, path, turn, db):
    proc = subprocess.Popen([CLI, "app-server", "--listen", "stdio://"],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, text=True)
    signal.alarm(240)
    try:
        request(proc, 1, "initialize", {"clientInfo": {"name": "idle_compaction", "version": "1.0"}})
        proc.stdin.write('{"method":"initialized"}\n')
        if not thread:
            return "connected"
        result = request(proc, 2, "thread/resume", {"threadId": thread})
        current = result["thread"]
        if current["id"] != thread or current["status"]["type"] != "idle":
            return "busy"
        with path.open() as records:
            if candidate(records, time.time()) != turn:
                return "changed"
        with db:
            db.execute("INSERT INTO attempts VALUES (?)", (turn,))
        request(proc, 3, "thread/compact/start", {"threadId": thread})
        for line in proc.stdout:
            message = json.loads(line)
            params = message.get("params", {})
            if params.get("threadId") == thread and message.get("method") == "turn/completed":
                return params["turn"]["status"]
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


def main():
    signal.signal(signal.SIGALRM, timeout)
    if "--probe" in sys.argv:
        print(compact(None, None, None, None))
        return
    now = time.time()
    with sqlite3.connect(STATE) as db:
        db.execute("CREATE TABLE IF NOT EXISTS attempts(turn TEXT PRIMARY KEY)")
        db.execute("CREATE TABLE IF NOT EXISTS settings(since REAL)")
        if not db.execute("SELECT 1 FROM settings").fetchone():
            db.execute("INSERT INTO settings VALUES (?)", (now - IDLE,))
        since = db.execute("SELECT since FROM settings").fetchone()[0]
        with sqlite3.connect(f"file:{HOME}/state_5.sqlite?mode=ro", uri=True) as catalog:
            rows = catalog.execute("SELECT id, rollout_path FROM threads WHERE archived=0 AND source='vscode' AND updated_at>=?", (since,)).fetchall()
        for thread, filename in rows:
            path = Path(filename)
            try:
                if not path.resolve().is_relative_to(HOME / "sessions"):
                    continue
                if (HOME / "thread-writer-locks" / (thread + ".lock")).exists():
                    continue
                if now - path.stat().st_mtime < IDLE:
                    continue
                with path.open() as records:
                    turn = candidate(records, now)
                if not turn or db.execute("SELECT 1 FROM attempts WHERE turn=?", (turn,)).fetchone():
                    continue
                status = compact(thread, path, turn, db) if "--run" in sys.argv else "eligible"
                print(int(now), thread, status, flush=True)
            except (OSError, ValueError, KeyError, TypeError, RuntimeError, EOFError) as error:
                print(int(now), thread, type(error).__name__, flush=True)


if __name__ == "__main__":
    os.umask(0o077)
    main()
