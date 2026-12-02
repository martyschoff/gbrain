import json
import unittest
import tempfile
import os
import time
import subprocess
import sys
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo

# Import the module to test
sys.path.insert(0, os.path.dirname(__file__))
import run_lock

class TestRunLock(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.lock_path = os.path.join(self.temp_dir.name, "test.lock")
    
    def tearDown(self):
        self.temp_dir.cleanup()

    def test_stop_instant(self):
        # Test ordinary date
        start = datetime(2027, 3, 10, 3, 46, tzinfo=ZoneInfo("America/New_York"))
        result = run_lock.stop_instant(start)
        expected = datetime(2027, 3, 11, 2, 45, tzinfo=ZoneInfo("America/New_York")).astimezone(timezone.utc)
        self.assertEqual(result, expected)

        # Test 23:00 local
        start = datetime(2027, 3, 10, 23, 0, tzinfo=ZoneInfo("America/New_York"))
        result = run_lock.stop_instant(start)
        expected = datetime(2027, 3, 11, 2, 45, tzinfo=ZoneInfo("America/New_York")).astimezone(timezone.utc)
        self.assertEqual(result, expected)

        # Test spring-forward
        start = datetime(2027, 3, 13, 23, 0, tzinfo=ZoneInfo("America/New_York"))
        result = run_lock.stop_instant(start)
        expected = datetime(2027, 3, 14, 6, 45, tzinfo=timezone.utc)
        self.assertEqual(result, expected)

        # Test fall-back
        start = datetime(2026, 10, 31, 23, 0, tzinfo=ZoneInfo("America/New_York"))
        result = run_lock.stop_instant(start)
        expected = datetime(2026, 11, 1, 7, 45, tzinfo=timezone.utc)
        self.assertEqual(result, expected)

        # Test fold=1 case
        start = datetime(2026, 11, 1, 1, 30, tzinfo=ZoneInfo("America/New_York"))
        result = run_lock.stop_instant(start)
        expected = datetime(2026, 11, 1, 7, 45, tzinfo=timezone.utc)
        self.assertEqual(result, expected)

        # Test naive datetime raises ValueError
        start_naive = datetime(2027, 3, 10, 3, 46)
        with self.assertRaises(ValueError):
            run_lock.stop_instant(start_naive)

    def test_catchup_refusal(self):
        # Test window times
        for hour in [0, 1, 2]:
            for minute in [0, 20, 59]:
                start = datetime(2027, 3, 10, hour, minute, tzinfo=ZoneInfo("America/New_York"))
                stop = run_lock.stop_instant(start)
                self.assertEqual(run_lock.catchup_refusal(start, stop), "window")
        t345 = datetime(2027, 3, 10, 3, 45, tzinfo=ZoneInfo("America/New_York"))
        self.assertEqual(run_lock.catchup_refusal(t345, run_lock.stop_instant(t345)), "window")

        # Test after 03:45
        start = datetime(2027, 3, 10, 3, 46, tzinfo=ZoneInfo("America/New_York"))
        stop = run_lock.stop_instant(start)
        self.assertIsNone(run_lock.catchup_refusal(start, stop))

        # Test short duration
        start = datetime(2027, 3, 10, 22, 0, tzinfo=ZoneInfo("America/New_York"))
        stop = start + timedelta(hours=2)
        self.assertEqual(run_lock.catchup_refusal(start, stop), "short")

    def test_acquire_release(self):
        # Fresh acquire works
        now = datetime.now(timezone.utc)
        stop_utc = now + timedelta(hours=1)
        lock = run_lock.acquire(self.lock_path, "test", stop_utc)
        self.assertIsNotNone(lock)
        self.assertTrue(os.path.exists(self.lock_path))
        
        # Check file mode
        stat = os.stat(self.lock_path)
        self.assertEqual(stat.st_mode & 0o777, 0o600)
        
        # Second acquire with same pid returns None
        lock2 = run_lock.acquire(self.lock_path, "test2", stop_utc)
        self.assertIsNone(lock2)
        
        # Release works
        result = run_lock.release(lock)
        self.assertTrue(result)
        self.assertFalse(os.path.exists(self.lock_path))

    def test_crash_left_lock(self):
        # Create a lock with dead pid
        now = datetime.now(timezone.utc)
        stop_utc = now + timedelta(hours=1)
        
        # Spawn a process and immediately kill it
        proc = subprocess.Popen([sys.executable, "-c", "pass"])
        proc.wait()
        dead_pid = proc.pid
        
        # Write lock file manually with dead pid
        lock_data = {
            "pid": dead_pid,
            "pid_start": None,
            "kind": "test",
            "start_utc": now.isoformat(),
            "stop_utc": stop_utc.isoformat()
        }
        with open(self.lock_path, "w") as f:
            json.dump(lock_data, f)
        
        # Acquire should clear it and succeed
        lock = run_lock.acquire(self.lock_path, "test", stop_utc)
        self.assertIsNotNone(lock)
        self.assertTrue(os.path.exists(self.lock_path))
        run_lock.release(lock)

    def test_hung_process(self):
        # Create a lock with live pid (sleeping process)
        now = datetime.now(timezone.utc)
        stop_utc = now - timedelta(minutes=30)  # Already past stop time
        
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        hung_pid = proc.pid
        
        # Write lock file manually with live pid
        lock_data = {
            "pid": hung_pid,
            "pid_start": run_lock.process_start_ticks(hung_pid),
            "kind": "test",
            "start_utc": now.isoformat(),
            "stop_utc": stop_utc.isoformat()
        }
        with open(self.lock_path, "w") as f:
            json.dump(lock_data, f)
        
        # Acquire should return None and not remove lock
        lock = run_lock.acquire(self.lock_path, "test", stop_utc)
        self.assertIsNone(lock)
        
        # Check that lock still exists
        self.assertTrue(os.path.exists(self.lock_path))
        
        # Cleanup
        proc.terminate()
        proc.wait()

    def test_live_holder_before_stop_plus_grace(self):
        now = datetime.now(timezone.utc)
        stop_utc = now + timedelta(minutes=10)  # Within grace period
        
        lock = run_lock.acquire(self.lock_path, "test", stop_utc)
        self.assertIsNotNone(lock)
        
        # Try to acquire again with same pid
        lock2 = run_lock.acquire(self.lock_path, "test2", stop_utc)
        self.assertIsNone(lock2)
        
        run_lock.release(lock)

    def test_pid_reuse(self):
        now = datetime.now(timezone.utc)
        stop_utc = now + timedelta(hours=1)
        
        # Create a lock with current pid but fake start ticks
        lock = run_lock.acquire(self.lock_path, "test", stop_utc)
        self.assertIsNotNone(lock)
        
        # Modify the lock file to have wrong start ticks
        with open(self.lock_path, "r") as f:
            data = json.load(f)
        data["pid_start"] = 999999  # Fake start ticks
        with open(self.lock_path, "w") as f:
            json.dump(data, f)
        
        # Acquire should clear it and succeed
        lock2 = run_lock.acquire(self.lock_path, "test2", stop_utc)
        self.assertIsNotNone(lock2)
        run_lock.release(lock2)

    def test_corrupt_lock(self):
        now = datetime.now(timezone.utc)
        stop_utc = now + timedelta(hours=1)
        
        # Write corrupt JSON
        with open(self.lock_path, "w") as f:
            f.write("invalid json")
        
        # 70 s old: still treated as held (no 60 s file-age rule)
        os.utime(self.lock_path, (time.time() - 70, time.time() - 70))
        self.assertIsNone(run_lock.acquire(self.lock_path, "test", stop_utc))
        # Older than UNREADABLE_MAX_AGE_S: cleared and acquired
        old_time = time.time() - run_lock.UNREADABLE_MAX_AGE_S - 70
        os.utime(self.lock_path, (old_time, old_time))
        lock = run_lock.acquire(self.lock_path, "test", stop_utc)
        self.assertIsNotNone(lock)
        run_lock.release(lock)

    def test_fall_back_night_lock(self):
        # Simulate a fall-back night scenario
        # Create a lock with dead pid at 01:30 EST (fold=1) on Nov 1, 2026
        now = datetime(2026, 11, 1, 6, 30, tzinfo=ZoneInfo("America/New_York"))  # 01:30 EST second pass
        stop_utc = datetime(2026, 11, 1, 7, 45, tzinfo=timezone.utc)
        
        # Spawn a dead process
        proc = subprocess.Popen([sys.executable, "-c", "pass"])
        proc.wait()
        dead_pid = proc.pid
        
        # Write lock file manually with dead pid
        lock_data = {
            "pid": dead_pid,
            "pid_start": None,
            "kind": "test",
            "start_utc": now.isoformat(),
            "stop_utc": stop_utc.isoformat()
        }
        with open(self.lock_path, "w") as f:
            json.dump(lock_data, f)
        
        # Acquire should succeed
        lock = run_lock.acquire(self.lock_path, "test", stop_utc)
        self.assertIsNotNone(lock)
        run_lock.release(lock)

    def test_cli(self):
        # Test acquire returns 0
        
        result = run_lock.main([
            "acquire",
            "--lock", self.lock_path,
            "--kind", "test",
            "--stop-in", "10"
        ])
        self.assertEqual(result, 0)
        
        # Test second acquire returns 3
        result = run_lock.main([
            "acquire",
            "--lock", self.lock_path,
            "--kind", "test2",
            "--stop-in", "10"
        ])
        self.assertEqual(result, 3)
        
        # Test release returns 0
        result = run_lock.main([
            "release",
            "--lock", self.lock_path,
            "--pid", str(os.getpid())
        ])
        self.assertEqual(result, 0)

if __name__ == "__main__":
    unittest.main()
