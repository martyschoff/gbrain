import os
import sys
import json
import time
import errno
import fcntl
import subprocess
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo
from dataclasses import dataclass
from typing import Optional, List

ZONE = ZoneInfo("America/New_York")
STALE_GRACE = timedelta(minutes=15)
MIN_REMAINING = timedelta(hours=2, minutes=30)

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
    except (FileNotFoundError, json.JSONDecodeError):
        return None

def acquire(path: str, kind: str, stop_utc: datetime, *, pid: int | None = None, now: datetime | None = None, log=None) -> Lock | None:
    if log is None:
        def log(msg):
            print(msg, file=sys.stderr)
    
    if now is None:
        now = datetime.now(timezone.utc)
    if pid is None:
        pid = os.getpid()
    
    os.makedirs(os.path.dirname(path) or ".", mode=0o700, exist_ok=True)
    for attempt in range(3):
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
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
        except FileExistsError:
            data = read_lock(path)
            if not isinstance(data, dict) or "stop_utc" not in data:
                # Unreadable/corrupt lock
                try:
                    mtime = os.path.getmtime(path)
                    if now.timestamp() - mtime > 60:
                        log("lock: cleared unreadable lock")
                        os.unlink(path)
                        continue
                    else:
                        log(f"lock: held (unreadable, recent); skipping {kind}")
                        return None
                except OSError:
                    log(f"lock: held (unreadable, recent); skipping {kind}")
                    return None
            
            holder_pid = data.get("pid")
            holder_start_ticks = data.get("pid_start")
            
            if not pid_alive(holder_pid, holder_start_ticks):
                log(f"lock: cleared stale lock from dead {data['kind']}")
                try:
                    os.unlink(path)
                except OSError:
                    pass
                continue
            
            holder_stop_utc = datetime.fromisoformat(data["stop_utc"].replace("Z", "+00:00"))
            
            if now > holder_stop_utc + STALE_GRACE:
                log(f"lock: {data['kind']} pid alive past stop+15m (hung); not killed; skipping {kind} tonight")
                return None
            
            log(f"lock: held by {data['kind']}; skipping {kind}")
            return None
    
    raise RuntimeError("Failed to acquire lock after 3 attempts")

def release(lock: Lock) -> bool:
    data = read_lock(lock.path)
    if data is None or data.get("pid") != lock.pid:
        return False
    
    try:
        os.unlink(lock.path)
        return True
    except OSError:
        return False

def main(argv: List[str]) -> int:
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
