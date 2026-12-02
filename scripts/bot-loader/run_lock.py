import os
import sys
import json
import fcntl
import time
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo
from dataclasses import dataclass

ZONE = ZoneInfo("America/New_York")
STALE_GRACE = timedelta(minutes=15)
MIN_REMAINING = timedelta(hours=2, minutes=30)
GUARD_TIMEOUT_S = 30.0


def stop_instant(start: datetime) -> datetime:
    if start.tzinfo is None:
        raise ValueError("start must be timezone-aware")
    
    s = start.astimezone(ZONE)
    day = s.date()
    
    for extra in (0, 1, 2):
        d = day + timedelta(days=extra)
        wall = datetime(d.year, d.month, d.day, 2, 45, tzinfo=ZONE)
        
        # Handle fold for DST transitions
        back = wall.astimezone(timezone.utc).astimezone(ZONE)
        if back.replace(tzinfo=None) != wall.replace(tzinfo=None):
            wall = datetime(d.year, d.month, d.day, 1, 45, tzinfo=timezone(timedelta(hours=-5)))
        
        if wall > start:
            return wall.astimezone(timezone.utc)
    
    raise RuntimeError("No stop instant found")


def catchup_refusal(start: datetime, stop: datetime) -> str | None:
    local = start.astimezone(ZONE)
    t = local.time()
    
    # Check for window (00:00 to 03:45)
    if timedelta(hours=0) <= timedelta(hours=t.hour, minutes=t.minute) <= timedelta(hours=3, minutes=45):
        return "window"
    
    # Check for short duration
    if stop - start < MIN_REMAINING:
        return "short"
    
    return None


def process_start_ticks(pid: int) -> int | None:
    try:
        with open(f"/proc/{pid}/stat", "r") as f:
            stat = f.read()
        rest = stat[stat.rindex(")") + 2:].split()
        return int(rest[19])  # field 22 (starttime); rest starts at field 3
    except (FileNotFoundError, ValueError, IndexError):
        pass
    return None


def pid_alive(pid: int, start_ticks: int | None) -> bool:
    if pid <= 0:
        return False
    
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        # Treat as existing
        pass
    
    if start_ticks is not None:
        current_ticks = process_start_ticks(pid)
        if current_ticks is not None and current_ticks != start_ticks:
            return False
    
    return True


@dataclass
class Lock:
    path: str
    pid: int
    kind: str
    start_utc: datetime
    stop_utc: datetime


def read_lock(path: str) -> dict | None:
    try:
        with open(path, "r") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError, OSError, UnicodeDecodeError):
        return None


def classify(data, mtime, now, pid_alive_fn=None) -> str:
    if not isinstance(data, dict) or not isinstance(data.get("pid"), int) or "stop_utc" not in data:
        # Unreadable
        return "unreadable"

    try:
        holder_stop_utc = datetime.fromisoformat(data["stop_utc"].replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return "unreadable"

    holder_pid = data.get("pid")
    holder_start_ticks = data.get("pid_start")

    pid_alive_fn = pid_alive_fn or pid_alive
    if not pid_alive_fn(holder_pid, holder_start_ticks):
        return "dead"
    
    if now > holder_stop_utc + STALE_GRACE:
        return "hung"
    
    return "held"


_last_fail_reason = ""


def fail_reason() -> str:
    return _last_fail_reason


def acquire(path: str, kind: str, stop_utc: datetime, *, pid: int | None = None, now: datetime | None = None, log=None, guard_timeout_s: float | None = None) -> Lock | None:
    if log is None:
        def log(msg):
            print(msg, file=sys.stderr)
    
    if now is None:
        now = datetime.now(timezone.utc)
    if pid is None:
        pid = os.getpid()
    
    global _last_fail_reason
    _last_fail_reason = ""

    os.makedirs(os.path.dirname(path) or ".", mode=0o700, exist_ok=True)
    
    guard_fd = os.open(path + ".guard", os.O_CREAT | os.O_RDWR, 0o600)
    try:
        if guard_timeout_s is None:
            guard_timeout_s = GUARD_TIMEOUT_S
        
        deadline = time.monotonic() + guard_timeout_s
        while True:
            try:
                fcntl.flock(guard_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    log("lock_error reason=guard_timeout")  # the finally below closes guard_fd
                    _last_fail_reason = "guard_timeout"
                    return None
                time.sleep(0.1)
        
        for attempt in range(3):
            try:
                fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            except FileExistsError:
                data = read_lock(path)
                try:
                    mtime = os.path.getmtime(path)
                except OSError:
                    continue          # vanished between create and stat: retry
                c = classify(data, mtime, now)
                if c == "unreadable":
                    log("lock_clear reason=unreadable")
                    try: os.unlink(path)
                    except FileNotFoundError: pass
                    continue
                if c == "dead":
                    log(f"lock: cleared stale lock ({c}); proceeding with {kind}")
                    try: os.unlink(path)
                    except FileNotFoundError: pass
                    continue
                if c == "hung":
                    log(f"lock: {data.get('kind')} pid alive past stop+15m (hung); not killed; skipping {kind} tonight")
                    _last_fail_reason = "lock_hung"
                    return None
                holder = data.get("kind") if isinstance(data, dict) else "unreadable lock"
                log(f"lock: held by {holder}; skipping {kind}")
                _last_fail_reason = "lock_held"
                return None
            # write lock JSON {pid, pid_start: process_start_ticks(pid), kind, start_utc, stop_utc} to fd, fsync, close
            lock_data = {
                "pid": pid,
                "pid_start": process_start_ticks(pid),
                "kind": kind,
                "start_utc": now.isoformat(),
                "stop_utc": stop_utc.isoformat()
            }
            os.write(fd, json.dumps(lock_data).encode())
            os.fsync(fd)
            os.close(fd)
            return Lock(path=path, pid=pid, kind=kind, start_utc=now, stop_utc=stop_utc)
        raise RuntimeError("Failed to acquire lock after 3 attempts")
    finally:
        os.close(guard_fd)   # never unlink the guard file


def release(lock: Lock) -> bool:
    data = read_lock(lock.path)
    if data is None or data.get("pid") != lock.pid:
        return False
    
    try:
        os.unlink(lock.path)
        return True
    except OSError:
        return False

def main(argv: list[str]) -> int:
    if len(argv) < 1:
        print("Usage: run_lock.py acquire|release|stop-instant [args]", file=sys.stderr)
        return 2
    
    action = argv[0]
    
    if action == "acquire":
        import argparse
        parser = argparse.ArgumentParser()
        parser.add_argument("--lock", required=True)
        parser.add_argument("--kind", required=True)
        parser.add_argument("--pid", type=int)
        parser.add_argument("--stop-in", type=int, required=True)
        
        args = parser.parse_args(argv[1:])
        
        now = datetime.now(timezone.utc)
        stop_utc = now + timedelta(seconds=args.stop_in)
        
        lock = acquire(args.lock, args.kind, stop_utc, pid=args.pid, now=now)
        if lock is None:
            return 3
        return 0
    
    elif action == "release":
        import argparse
        parser = argparse.ArgumentParser()
        parser.add_argument("--lock", required=True)
        parser.add_argument("--pid", type=int, required=True)
        
        args = parser.parse_args(argv[1:])
        
        lock = Lock(path=args.lock, pid=args.pid, kind="", start_utc=datetime.now(timezone.utc), stop_utc=datetime.now(timezone.utc))
        if release(lock):
            return 0
        return 0
    
    elif action == "stop-instant":
        now = datetime.now(timezone.utc)
        print(stop_instant(now).isoformat())
        return 0
    
    else:
        print("Unknown action", file=sys.stderr)
        return 2

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
