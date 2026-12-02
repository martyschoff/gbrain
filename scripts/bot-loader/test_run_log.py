import json
import os
import tempfile
import unittest
from datetime import datetime, timezone

import run_log

class TestRunLog(unittest.TestCase):
    def test_now_et(self):
        # UTC 2026-12-02 08:09:00 -> EST 2026-12-02T03:09:00-05:00
        dt = datetime(2026, 12, 2, 8, 9, 0, tzinfo=timezone.utc)
        result = run_log.now_et(dt)
        self.assertEqual(result, "2026-12-02T03:09:00-05:00")

        # DST transition
        dt = datetime(2026, 11, 1, 7, 17, 0, tzinfo=timezone.utc)
        result = run_log.now_et(dt)
        self.assertEqual(result, "2026-11-01T02:17:00-05:00")  # after fall-back, EST

        # Spring forward
        dt = datetime(2027, 3, 14, 7, 17, 0, tzinfo=timezone.utc)
        result = run_log.now_et(dt)
        self.assertEqual(result, "2027-03-14T03:17:00-04:00")

        # No args
        result = run_log.now_et()
        self.assertRegex(result, r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}[+-]\d{2}:\d{2}$")

    def test_append_run(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "logs", "runs.jsonl")
            record1 = run_log.make_record(
                start="2026-12-02T03:09:00-05:00",
                end="2026-12-02T03:10:00-05:00",
                account="test",
                mode="snapshot",
                status="ok",
                added=1,
                updated=2,
                skipped=3
            )
            run_log.append_run(path, record1)
            with open(path) as f:
                line = f.readline()
                self.assertEqual(line.strip(), '{"account":"test","added":1,"end":"2026-12-02T03:10:00-05:00","mode":"snapshot","skipped":3,"start":"2026-12-02T03:09:00-05:00","status":"ok","updated":2}')
            record2 = run_log.make_record(
                start="2026-12-02T03:11:00-05:00",
                end="2026-12-02T03:12:00-05:00",
                account="test2",
                mode="catch-up",
                status="failed"
            )
            run_log.append_run(path, record2)
            with open(path) as f:
                lines = f.readlines()
                self.assertEqual(len(lines), 2)
                self.assertEqual(json.loads(lines[0].strip())["account"], "test")
                self.assertEqual(json.loads(lines[1].strip())["account"], "test2")

    def test_bad_mode(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "logs", "runs.jsonl")
            with self.assertRaises(ValueError):
                run_log.append_run(path, {
                    "start": "2026-12-02T03:09:00-05:00",
                    "end": "2026-12-02T03:10:00-05:00",
                    "mode": "invalid",
                })

    def test_bad_status(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "logs", "runs.jsonl")
            with self.assertRaises(ValueError):
                run_log.append_run(path, {
                    "start": "2026-12-02T03:09:00-05:00",
                    "end": "2026-12-02T03:10:00-05:00",
                    "status": "invalid",
                })

    def test_bad_reason(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "logs", "runs.jsonl")
            with self.assertRaises(ValueError):
                run_log.append_run(path, {
                    "start": "2026-12-02T03:09:00-05:00",
                    "end": "2026-12-02T03:10:00-05:00",
                    "reason": "invalid reason",
                })

    def test_bad_path(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "logs", "runs.jsonl")
            record = run_log.make_record(
                start="2026-12-02T03:09:00-05:00",
                end="2026-12-02T03:10:00-05:00",
                account="/" + "home" + "/someone/secret"
            )
            run_log.append_run(path, record)
            self.assertFalse(os.path.exists(path))

    def test_bad_start_at(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "logs", "runs.jsonl")
            record = run_log.make_record(
                start="2026-12-02T03:09:00-05:00@example.com",
                end="2026-12-02T03:10:00-05:00"
            )
            run_log.append_run(path, record)
            self.assertFalse(os.path.exists(path))

    def test_parent_permission(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "logs", "runs.jsonl")
            os.chmod(tmpdir, 0o400)
            try:
                record = run_log.make_record(
                    start="2026-12-02T03:09:00-05:00",
                    end="2026-12-02T03:10:00-05:00"
                )
                run_log.append_run(path, record)
            finally:
                os.chmod(tmpdir, 0o700)

    def test_drop_unknown_keys(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "logs", "runs.jsonl")
            record = run_log.make_record(
                start="2026-12-02T03:09:00-05:00",
                end="2026-12-02T03:10:00-05:00",
                path="/some/path",
                email="test@example.com"
            )
            run_log.append_run(path, record)
            with open(path) as f:
                line = f.readline()
                data = json.loads(line.strip())
                self.assertNotIn("path", data)
                self.assertNotIn("email", data)

if __name__ == '__main__':
    unittest.main()
