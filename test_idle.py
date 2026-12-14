import io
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
    def test_limits(self):
        self.assertEqual(idle.candidate(events(), 3301), "a")
        self.assertIsNone(idle.candidate(events(), 3300))
        self.assertIsNone(idle.candidate(events(99999), 3301))

    def test_activity(self):
        for extra in [events()[0], '{"type":"compacted","payload":{}}',
                      '{"type":"event_msg","payload":{"type":"turn_aborted"}}']:
            self.assertIsNone(idle.candidate(events()+[extra], 5000))

    @patch("idle_compaction.subprocess.Popen")
    def test_rpc(self, popen):
        proc = popen.return_value
        proc.stdin = Mock()
        proc.stdout = io.StringIO('\n'.join(map(json.dumps, [
            dict(id=1, result={}), dict(id=2, result=dict(thread=dict(id="t",status=dict(type="idle")))),
            dict(id=3, result={}), dict(method="turn/completed",params=dict(threadId="t",turn=dict(status="completed")))])))
        path = Mock()
        path.open.return_value = io.StringIO('\n'.join(events()))
        with sqlite3.connect(":memory:") as db:
            db.execute("CREATE TABLE attempts(turn TEXT PRIMARY KEY)")
            self.assertEqual(idle.compact("t", path, "a", db), "completed")
            self.assertEqual(db.execute("SELECT turn FROM attempts").fetchall(), [("a",)])
            self.assertIn("thread/compact/start", proc.stdin.write.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
