import io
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
    def simulate(self, mode, response, popen):
        proc = popen.return_value
        proc.stdin = Mock()
        proc.stdout = io.StringIO('\n'.join(map(json.dumps, [
            dict(id=1, result={}), dict(id=2, result=dict(thread=dict(id="t",status=dict(type="idle")))),
            dict(id=3, **response), dict(method="turn/completed",params=dict(threadId="t",turn=dict(status="completed")))])))
        path = Mock()
        path.open.return_value = io.StringIO('\n'.join(events()))
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE attempts(turn TEXT PRIMARY KEY)")
            try:
                status = idle.run_action("t", path, "a", db, idle.Settings(mode))
            finally:
                self.assertEqual(db.execute("SELECT turn FROM attempts").fetchall(), [("a",)])
                self.assertEqual(proc.stdin.write.call_count, 4)
            return status, json.loads(proc.stdin.write.call_args.args[0])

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
