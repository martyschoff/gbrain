import json
import os
import re
import sys
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

ALLOWED_KEYS = {
    "start", "end", "account", "mode", "status", "added", "updated", "skipped", "reason", "writer"
}
MODES = {"catch-up", "snapshot", "email-incremental", "email-backfill", "publisher", "import"}
STATUSES = {"ok", "failed", "skipped", "refused", "stopped"}
REASON_PATTERN = r"^[a-z0-9_]{1,40}$"
WRITERS = {"exporter", "collector", "publisher", "puller"}


def now_et(dt=None):
    if dt is None:
        dt = datetime.now(timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    raw = dt.astimezone(ZoneInfo("America/New_York")).strftime("%Y-%m-%dT%H:%M:%S%z")
    return raw[:-2] + ":" + raw[-2:]


def make_record(**fields):
    record = {}
    for key in ALLOWED_KEYS:
        if key not in fields:
            continue
        value = fields[key]
        if key in {"added", "updated", "skipped"}:
            if isinstance(value, bool) or not isinstance(value, int):
                try:
                    if isinstance(value, bool):
                        raise ValueError
                    value = int(value)
                except (ValueError, TypeError):
                    raise ValueError(f"Invalid {key}: {value}")
            if value < 0:
                raise ValueError(f"{key} must be >= 0")
        elif key == "mode":
            if value not in MODES:
                raise ValueError(f"Invalid mode: {value}")
        elif key == "status":
            if value not in STATUSES:
                raise ValueError(f"Invalid status: {value}")
        elif key == "reason":
            if not value:
                continue
            if not isinstance(value, str) or not re.match(REASON_PATTERN, value):
                raise ValueError(f"Invalid reason: {value}")
        elif key == "writer":
            if value not in WRITERS:
                continue
        record[key] = value
    for count_key in ("added", "updated", "skipped"):
        record.setdefault(count_key, 0)
    return record


def default_path(export_home: str) -> str:
    env = os.environ.get("GBRAIN_BOX_EXPORT_RUNLOG")
    if env:
        return env
    return os.path.join(export_home, "logs", "runs.jsonl")


def append_run(path: str, record: dict) -> None:
    record = make_record(**record)
    for value in record.values():
        _users = "/" + "Users" + "/"
        _home = "/" + "home" + "/"
        if isinstance(value, str) and ("@" in value or value.startswith("\\\\") or _users in value or _home in value):
            return
    try:
        parent_dir = os.path.dirname(path)
        os.makedirs(parent_dir, 0o700, exist_ok=True)
        fd = os.open(path, os.O_APPEND | os.O_CREAT | os.O_WRONLY, 0o600)
        try:
            os.fchmod(fd, 0o600)
            os.write(fd, (json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n").encode())
        finally:
            os.close(fd)
    except OSError:
        print("run log write failed", file=sys.stderr)


def write_export_run(cfg, account, catch_up, status, reason, added, updated, skipped, start, end=None):
    home = (cfg or {}).get("export_home")
    if not home:
        return
    rec = {
        "start": start,
        "end": end or now_et(),
        "account": account,
        "mode": "catch-up" if catch_up else "snapshot",
        "status": status,
        "added": added,
        "updated": updated,
        "skipped": skipped,
        "writer": "exporter",
    }
    if reason:
        rec["reason"] = reason
    append_run(default_path(home), rec)
