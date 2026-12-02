import unittest
import tempfile
import os
import json
from datetime import datetime, timezone, timedelta
from unittest.mock import patch
import run_lock

class TestRunLock(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.lock_path = os.path.join(self.temp_dir.name, "test.lock")

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_classify_dead_pid(self):
        data = {"pid": 12345, "stop_utc": (datetime.now(timezone.utc) - timedelta(minutes=30)).isoformat()}
        mtime = datetime.now(timezone.utc).timestamp() - 100
        result = run_lock.classify(data, mtime, datetime.now(timezone.utc), lambda pid, start_ticks: False)
        self.assertEqual(result, "dead")

    def test_classify_hung_pid(self):
        data = {"pid": 12345, "stop_utc": (datetime.now(timezone.utc) - timedelta(minutes=30)).isoformat()}
        mtime = datetime.now(timezone.utc).timestamp() - 100
        result = run_lock.classify(data, mtime, datetime.now(timezone.utc), lambda pid, start_ticks: True)
        self.assertEqual(result, "hung")

    def test_classify_held_pid(self):
        data = {"pid": 12345, "stop_utc": (datetime.now(timezone.utc) + timedelta(minutes=30)).isoformat()}
        mtime = datetime.now(timezone.utc).timestamp() - 100
        result = run_lock.classify(data, mtime, datetime.now(timezone.utc), lambda pid, start_ticks: True)
        self.assertEqual(result, "held")

    def test_race_condition(self):
        # Create a lock with a dead pid
        data = {"pid": 999999999, "stop_utc": (datetime.now(timezone.utc) - timedelta(minutes=30)).isoformat()}
        with open(self.lock_path, "w") as f:
            json.dump(data, f)

        # Mock pid_alive to return False for the first call and True for the second
        calls = [False, True]
        def mock_pid_alive(pid, start_ticks):
            return calls.pop(0)

        with patch("run_lock.pid_alive", side_effect=mock_pid_alive):
            # First acquire should succeed
            result1 = run_lock.acquire(self.lock_path, "test1", datetime.now(timezone.utc) + timedelta(minutes=10))
            self.assertIsNotNone(result1)
            
            # Second acquire should fail (held by first)
            result2 = run_lock.acquire(self.lock_path, "test2", datetime.now(timezone.utc) + timedelta(minutes=10))
            self.assertIsNone(result2)

    def test_guard_file_exists(self):
        # Acquire a lock
        result = run_lock.acquire(self.lock_path, "test", datetime.now(timezone.utc) + timedelta(minutes=10))
        self.assertIsNotNone(result)
        
        # Check that guard file exists with correct permissions
        guard_path = self.lock_path + ".guard"
        self.assertTrue(os.path.exists(guard_path))
        stat = os.stat(guard_path)
        self.assertEqual(stat.st_mode & 0o777, 0o600)

if __name__ == '__main__':
    unittest.main()
