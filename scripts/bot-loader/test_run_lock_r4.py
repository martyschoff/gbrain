import unittest
import tempfile
import os
import subprocess
import sys
import time
from datetime import datetime, timezone, timedelta


class TestRunLock(unittest.TestCase):
    
    def test_guard_timeout_returns_none(self):
        # This test verifies that the guard timeout prevents indefinite blocking
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "test.lock")
            
            # Create a process that holds the lock
            code = """
import fcntl
import time
import sys
import os

guard_path = sys.argv[1]
fd = os.open(guard_path, os.O_CREAT | os.O_RDWR, 0o600)
fcntl.flock(fd, fcntl.LOCK_EX)
print("ready")
sys.stdout.flush()
time.sleep(20)
"""
            proc = subprocess.Popen([sys.executable, "-c", code, path + ".guard"], stdout=subprocess.PIPE)
            
            # Wait for the process to be ready
            line = proc.stdout.readline().decode().strip()
            self.assertEqual(line, "ready")
            
            # Now try to acquire with a short timeout
            import run_lock
            
            logs = []
            start_time = time.time()
            result = run_lock.acquire(path, "catch-up", datetime.now(timezone.utc) + timedelta(minutes=30), guard_timeout_s=0.5, log=logs.append)
            end_time = time.time()
            
            # Kill the child process
            proc.kill()
            proc.wait()
            
            # Verify timeout behavior
            self.assertIsNone(result)
            self.assertEqual(len(logs), 1)
            self.assertEqual(logs[0], "lock_error reason=guard_timeout")
            self.assertLess(end_time - start_time, 3.0)  # Should complete within 3 seconds
            
            # Verify no lock file was created
            self.assertFalse(os.path.exists(path))
    
    def test_guard_timeout_clears(self):
        # Test that contention clearing within timeout works
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "test.lock")
            
            # Create a process that holds the lock for 1 second then exits
            code = """
import fcntl
import time
import sys
import os

guard_path = sys.argv[1]
fd = os.open(guard_path, os.O_CREAT | os.O_RDWR, 0o600)
fcntl.flock(fd, fcntl.LOCK_EX)
print("ready")
sys.stdout.flush()
time.sleep(1)
"""
            proc = subprocess.Popen([sys.executable, "-c", code, path + ".guard"], stdout=subprocess.PIPE)
            
            # Wait for the process to be ready
            line = proc.stdout.readline().decode().strip()
            self.assertEqual(line, "ready")
            
            # Now try to acquire with a 10 second timeout
            import run_lock
            
            logs = []
            result = run_lock.acquire(path, "catch-up", datetime.now(timezone.utc) + timedelta(minutes=30), guard_timeout_s=10, log=logs.append)
            
            # Wait for process to exit
            proc.wait()
            
            # Verify acquisition succeeded
            self.assertIsNotNone(result)
            self.assertEqual(len(logs), 0)  # No error logs
            
            # Verify lock file was created
            self.assertTrue(os.path.exists(path))
    
    def test_normal_acquire(self):
        # Test that normal acquire works without contention
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "test.lock")
            
            import run_lock
            
            logs = []
            result = run_lock.acquire(path, "catch-up", datetime.now(timezone.utc) + timedelta(minutes=30), log=logs.append)
            
            # Verify acquisition succeeded
            self.assertIsNotNone(result)
            self.assertEqual(len(logs), 0)  # No error logs
            
            # Verify lock file was created
            self.assertTrue(os.path.exists(path))
    
    def test_default_guard_timeout(self):
        # Test that default guard timeout uses GUARD_TIMEOUT_S constant
        import run_lock
        
        self.assertEqual(run_lock.GUARD_TIMEOUT_S, 30.0)
