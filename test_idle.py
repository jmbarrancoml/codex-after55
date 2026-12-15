import io
import contextlib
import tempfile
from contextlib import closing
import json
import sqlite3
import unittest
from unittest.mock import Mock, patch
import idle_compaction as idle


def events(tokens=100000):
    return [json.dumps(dict(type="event_msg", timestamp="1970-01-01T00:00:01Z", payload=p))
            for p in (dict(type="task_started", turn_id="a", turn_attribution=dict(turn_trigger="composer")),
                      dict(type="token_count", info=dict(last_token_usage=dict(input_tokens=tokens))),
                      dict(type="task_complete", turn_id="a"))]


class TestIdle(unittest.TestCase):
    settings = idle.Settings()

    @patch("idle_compaction.subprocess.Popen", side_effect=AssertionError)
    def test_local_checkpoint(self, popen):
        records = events()
        records[1:1] = [json.dumps(dict(type="response_item", payload=p)) for p in [
            dict(type="message", role="user", content=[dict(text="# AGENTS.md instructions"), dict(text="First")]),
            dict(type="message", role="user", content=[dict(text="Next")]),
            dict(type="custom_tool_call", name="exec", input="*** Update File: src/a.py\n"),
            dict(type="function_call", name="update_plan", arguments=json.dumps(dict(plan=[
                dict(step="edit", status="completed"), dict(step="test", status="pending")])))]]
        with tempfile.TemporaryDirectory() as tmp, patch.object(idle, "STATE", idle.Path(tmp)/"db"), \
                patch.object(idle.sys, "argv", ["test", "--checkpoint"]), \
                patch.object(idle, "load_settings", return_value=idle.Settings("checkpoint")):
            path = Mock()
            path.open.side_effect = lambda: io.StringIO("\n".join(records))
            idle.main()
            with closing(sqlite3.connect(idle.STATE)) as db:
                db.execute("CREATE TABLE attempts(turn TEXT PRIMARY KEY)")
                args = ("t", path, "a", db, idle.load_settings())
                self.assertEqual(idle.run_action(*args), "saved")
                self.assertEqual(idle.run_action(*args), "already attempted")
                db.execute("DELETE FROM attempts")
                with patch.object(idle, "HOME") as home:
                    home.__truediv__.return_value.__truediv__.return_value.exists.return_value = True
                    self.assertEqual(idle.run_action(*args[:-1], idle.Settings("hybrid")), "saved, waiting for writer")
                    self.assertIsNone(db.execute("SELECT turn FROM attempts").fetchone())
                records.append(events()[0])
                self.assertEqual(idle.run_action(*args), "changed")
            idle.sys.argv.append("t")
            with contextlib.redirect_stdout(io.StringIO()) as output:
                idle.main()
            data = json.loads(output.getvalue())
            self.assertEqual(data["instructions"], ["# AGENTS.md instructions"])
            self.assertEqual(data["first_request"], "First")
            self.assertEqual(data["latest_request"], "Next")
            self.assertEqual(data["patch_paths"], ["src/a.py"])
            self.assertEqual(data["pending_plan_steps"], ["test"])
            popen.assert_not_called()

    def test_limits(self):
        self.assertEqual(idle.candidate(events(), 3301, self.settings), "a")
        self.assertIsNone(idle.candidate(events(), 3300, self.settings))
        self.assertIsNone(idle.candidate(events(99999), 3301, self.settings))

    @patch("idle_compaction.CONFIG")
    def test_config(self, config):
        config.open.side_effect = FileNotFoundError
        self.assertEqual(idle.load_settings(), self.settings)
        config.open.side_effect = None
        config.open.return_value = io.BytesIO(b'mode="keepalive"\nidle_minutes=2\nmin_tokens=25')
        settings = idle.load_settings()
        self.assertEqual(settings.mode, "keepalive")
        self.assertEqual(idle.candidate(events(25), 121, settings), "a")
        self.assertIsNone(idle.candidate(events(25), 120, settings))
        self.assertIsNone(idle.candidate(events(24), 121, settings))

    def test_invalid_config(self):
        for args in [dict(mode="ping"), dict(min_tokens=True), dict(idle_minutes=0)]:
            with self.assertRaises(ValueError):
                idle.Settings(**args)

    def test_activity(self):
        for extra in [events()[0], '{"type":"compacted","payload":{}}',
                      '{"type":"event_msg","payload":{"type":"turn_aborted"}}']:
            self.assertIsNone(idle.candidate(events()+[extra], 5000, self.settings))

    @patch("idle_compaction.subprocess.Popen")
    def simulate(self, mode, response, popen, history=None, status="completed"):
        proc = popen.return_value
        proc.stdin = Mock()
        proc.stdout = io.StringIO('\n'.join(map(json.dumps, [
            dict(id=1, result={}), dict(id=2, result=dict(thread=dict(id="t",status=dict(type="idle")))),
            dict(id=3, **response), dict(method="turn/completed",params=dict(threadId="t",turn=dict(status=status))),
            dict(id=4, result={})])))
        path = Mock()
        path.stat.return_value.st_size = 0
        records = events()
        records.insert(1, json.dumps(dict(type="response_item", payload=dict(type="message", role="user",
            content=[dict(text="# AGENTS.md example"), dict(text="Original task")]))))
        def stream(mode="r"):
            if mode == "rb":
                return io.BytesIO((json.dumps(dict(type="compacted", payload=dict(replacement_history=history)))+"\n").encode())
            return io.StringIO("\n".join(records))
        path.open.side_effect = stream
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE attempts(turn TEXT PRIMARY KEY)")
            db.execute("CREATE TABLE checkpoints(thread TEXT PRIMARY KEY, turn TEXT, saved INTEGER, data TEXT)")
            try:
                status = idle.run_action("t", path, "a", db, idle.Settings(mode))
            finally:
                self.assertEqual(db.execute("SELECT turn FROM attempts").fetchall(), [("a",)])
                if mode == "hybrid":
                    self.assertEqual(db.execute("SELECT turn FROM checkpoints").fetchone(), ("a",))
                else:
                    self.assertEqual(proc.stdin.write.call_count, 4)
            return status, json.loads(proc.stdin.write.call_args.args[0])

    def test_hybrid(self):
        status, rpc = self.simulate("hybrid", dict(result={}), history=[])
        self.assertEqual(status, "completed, restored")
        self.assertEqual(rpc["method"], "thread/inject_items")
        text = rpc["params"]["items"][0]["content"][0]["text"]
        self.assertIn("Original task", text)
        self.assertIn("# AGENTS.md example", text)
        record = dict(type="response_item", payload=dict(type="message", role="user", content=[dict(text=text)]))
        self.assertFalse(idle.extract_checkpoint([json.dumps(record)])["first_request"])

    def test_hybrid_existing_history(self):
        history = [dict(role="user", content=[dict(text="# AGENTS.md current"), dict(text="Original task")])]
        status, rpc = self.simulate("hybrid", dict(result={}), history=history)
        self.assertEqual(status, "completed, already present")
        self.assertEqual(rpc["method"], "thread/compact/start")

    def test_hybrid_failure_keeps_checkpoint(self):
        status, rpc = self.simulate("hybrid", dict(result={}), status="failed")
        self.assertEqual(status, "failed")
        self.assertEqual(rpc["method"], "thread/compact/start")

    def test_compact(self):
        status, rpc = self.simulate("compact", dict(result={}))
        self.assertEqual(status, "completed")
        self.assertEqual(rpc["method"], "thread/compact/start")

    def test_keepalive(self):
        status, rpc = self.simulate("keepalive", dict(result=dict(sourceTurnId="a", cachedInputTokens=90, inputTokens=100)))
        self.assertEqual(status, "sampled cached=90 input=100")
        self.assertEqual(rpc["method"], "thread/sample")
        self.assertEqual(rpc["params"]["expectedTurnId"], "a")
        self.assertFalse(rpc["params"]["allowInProgressTurn"])

    def test_unsupported_sample(self):
        with self.assertRaisesRegex(RuntimeError, "thread/sample"):
            self.simulate("keepalive", dict(error=dict(code=-32601)))


if __name__ == "__main__":
    unittest.main()
