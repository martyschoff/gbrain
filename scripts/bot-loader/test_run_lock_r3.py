import unittest
import tempfile
import os
from datetime import datetime, timezone
import run_lock


class TestRunLock(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.temp_dir.name, "test.lock")

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_classify_unreadable_cases(self):
        now = datetime.now(timezone.utc)
        pid_alive_fn = lambda pid, start: False

        # Test cases that should return "unreadable"
        unreadable_cases = [
            {"pid": 1},  # no stop_utc
            {"stop_utc": "2026-12-02T00:00:00+00:00"},  # no pid
            "garbage",  # str, not dict
            {"pid":"x","stop_utc":"2026-12-02T00:00:00+00:00"},  # non-int pid
            {"pid":1,"stop_utc":"not-a-date"},  # invalid date
            None,  # not a dict
        ]

        for case in unreadable_cases:
            with self.subTest(case=case):
                result = run_lock.classify(case, now.timestamp(), now, pid_alive_fn)
                self.assertEqual(result, "unreadable")

    def test_classify_readable_cases(self):
        now = datetime.now(timezone.utc)
        # Test that readable locks still work
        data = {
            "pid": 1234,
            "stop_utc": "2026-12-02T00:00:00+00:00",
            "kind": "test"
        }

        # dead case
        result = run_lock.classify(data, now.timestamp(), now, lambda pid, start: False)
        self.assertEqual(result, "dead")

        # held case
        future_stop = now + run_lock.STALE_GRACE - run_lock.timedelta(minutes=1)
        data["stop_utc"] = future_stop.isoformat()
        result = run_lock.classify(data, now.timestamp(), now, lambda pid, start: True)
        self.assertEqual(result, "held")

        # hung case
        past_stop = now - run_lock.STALE_GRACE - run_lock.timedelta(minutes=1)
        data["stop_utc"] = past_stop.isoformat()
        result = run_lock.classify(data, now.timestamp(), now, lambda pid, start: True)
        self.assertEqual(result, "hung")

    def test_acquire_unreadable_json(self):
        # Write invalid JSON to the lock file
        with open(self.path, 'w') as f:
            f.write("invalid json")

        log_entries = []
        result = run_lock.acquire(self.path, "test", datetime.now(timezone.utc), now=datetime.now(timezone.utc), log=log_entries.append)
        self.assertIsNotNone(result)
        self.assertIn("lock_clear reason=unreadable", log_entries)

    def test_acquire_missing_pid(self):
        # Write JSON without pid
        with open(self.path, 'w') as f:
            f.write('{"stop_utc": "2026-12-02T00:00:00+00:00"}')

        log_entries = []
        result = run_lock.acquire(self.path, "test", datetime.now(timezone.utc), now=datetime.now(timezone.utc), log=log_entries.append)
        self.assertIsNotNone(result)
        self.assertIn("lock_clear reason=unreadable", log_entries)

    def test_acquire_live_holder(self):
        # Write a valid lock file with a future stop time and live pid
        with open(self.path, 'w') as f:
            f.write('{"pid": 1234, "stop_utc": "2026-12-02T00:00:00+00:00", "kind": "test"}')

        # Patch pid_alive to return True
        original_pid_alive = run_lock.pid_alive
        run_lock.pid_alive = lambda pid, start: True

        try:
            log_entries = []
            result = run_lock.acquire(self.path, "test", datetime.now(timezone.utc), now=datetime.now(timezone.utc), log=log_entries.append)
            self.assertIsNone(result)  # Should return None for held
            self.assertNotIn("lock_clear reason=unreadable", log_entries)  # Should not clear
        finally:
            run_lock.pid_alive = original_pid_alive

    def test_no_unreadable_max_age_s(self):
        self.assertFalse(hasattr(run_lock, "UNREADABLE_MAX_AGE_S"))


if __name__ == '__main__':
    unittest.main()
