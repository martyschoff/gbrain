import os
import json
import re
import tempfile
import sys
import datetime
from email.utils import parseaddr
from collections import defaultdict

from line_drop import apply_line_drop
from run_lock import ZONE, stop_instant, catchup_refusal, acquire, release, fail_reason
import run_log

EMAIL_BATCH = 100
GMAIL_ID = re.compile(r"^[0-9a-f]{8,32}$")

def normalize_address(value: str | None) -> str | None:
    if not value:
        return None
    addr = parseaddr(value)[1]
    if not addr or addr.count('@') != 1:
        return None
    local, domain = addr.split('@')
    if not local or not domain:
        return None
    local = local.lower()
    domain = domain.lower()
    if domain == "gmail.com":
        local = local.replace('.', '')
    return f"{local}@{domain}"

def load_senders(path: str) -> dict:
    with open(path, 'r') as f:
        data = json.load(f)
    senders = data.get("senders", {})
    if not isinstance(senders, dict):
        raise ValueError("senders must be a dict")
    for key in senders:
        if key == "owner":
            raise ValueError("key 'owner' is reserved")
        if not re.match(r"^[a-z0-9][a-z0-9_-]{0,63}$", key):
            raise ValueError(f"invalid key: {key}")
    return data

def build_matcher(senders: dict) -> tuple[dict[str, str], list[str], set[str]]:
    address_map = {}
    unconfirmed_keys = []
    vip_keys = set()
    
    for key, info in senders.get("senders", {}).items():
        confirmed = info.get("confirmed", True)
        addresses = info.get("addresses", [])
        if not isinstance(addresses, list):
            raise ValueError(f"addresses must be a list for key {key}")
            
        # Check if any address is valid
        valid_addresses = []
        for addr in addresses:
            norm_addr = normalize_address(addr)
            if norm_addr:
                valid_addresses.append(norm_addr)
                
        if not confirmed or not valid_addresses:
            unconfirmed_keys.append(key)
            continue
            
        vip = info.get("vip", False)
        if vip:
            vip_keys.add(key)
            
        for addr in valid_addresses:
            if addr in address_map:
                raise ValueError(f"address {addr} appears under multiple keys")
            address_map[addr] = key
            
    return (address_map, sorted(unconfirmed_keys), vip_keys)

def classify_message(msg: dict, address_map: dict[str, str], vip_keys: set[str]) -> tuple[dict | None, str | None]:
    if not isinstance(msg.get("gmail_id"), str) or not GMAIL_ID.match(msg["gmail_id"]):
        return (None, "invalid")
    if not isinstance(msg.get("internal_date_ms"), int):
        return (None, "invalid")
        
    labels = [label.upper() for label in msg.get("labels", [])]
    if "SPAM" in labels or "TRASH" in labels:
        return (None, "spam_trash")
        
    if "DRAFT" in labels and "SENT" not in labels:
        return (None, "unsent_draft")
        
    direction = None
    sender_key = None
    vip = False
    
    if "SENT" in labels:
        direction = "sent"
        sender_key = "owner"
        vip = False
    else:
        from_addr = normalize_address(msg.get("from"))
        if not from_addr:
            return (None, "not_allowed")
        sender_key = address_map.get(from_addr)
        if not sender_key:
            return (None, "not_allowed")
        direction = "received"
        vip = sender_key in vip_keys
        
    return (
        {
            "direction": direction,
            "sender_key": sender_key,
            "vip": vip
        },
        None
    )

def normalize_record(msg: dict, cls: dict) -> dict:
    subject, _ = apply_line_drop(msg.get("subject", ""))
    body, _ = apply_line_drop(msg.get("body", ""))
    
    return {
        "gmail_id": msg["gmail_id"],
        "thread_id": msg.get("thread_id", ""),
        "internal_date_ms": msg["internal_date_ms"],
        "from": msg.get("from", ""),
        "to": msg.get("to", []),
        "cc": msg.get("cc", []),
        "subject": subject.strip(),
        "body": body,
        "labels": [label.upper() for label in msg.get("labels", [])],
        "attachment_names": [name for name in msg.get("attachment_names", []) if isinstance(name, str)],
        "direction": cls["direction"],
        "sender_key": cls["sender_key"],
        "vip": cls["vip"]
    }

def write_message(inbox_dir: str, record: dict) -> bool:
    path = os.path.join(inbox_dir, f"{record['gmail_id']}.json")
    if os.path.exists(path):
        return False
        
    with tempfile.NamedTemporaryFile(mode='w', delete=False, dir=inbox_dir, suffix='.tmp') as tmp_f:
        json.dump(record, tmp_f, sort_keys=True, ensure_ascii=False)
        tmp_path = tmp_f.name
        
    try:
        os.link(tmp_path, path)
        os.unlink(tmp_path)
        return True
    except FileExistsError:
        os.unlink(tmp_path)
        return False

def read_watermark(inbox_dir: str) -> dict | None:
    watermark_path = os.path.join(inbox_dir, "watermark.json")
    try:
        with open(watermark_path, 'r') as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return None

def incremental_queries(watermark: dict | None, address_map: dict[str, str]) -> dict:
    filters = "-in:spam -in:trash"
    
    after_s = None
    if watermark:
        newest_ms = watermark["newest"][0]
        after_s = int(newest_ms // 1000) - 86400  # 1-day overlap
        
    queries = []
    
    if address_map:
        from_query = "from:(" + " OR ".join(sorted(address_map)) + ") " + filters
        if after_s is not None:
            from_query += f" after:{after_s}"
        queries.append(from_query)
        
    sent_query = "in:sent " + filters
    if after_s is not None:
        sent_query += f" after:{after_s}"
    queries.append(sent_query)
    
    return {"after_epoch_s": after_s, "queries": queries}

def collect(inbox_dir: str, messages: list[dict], senders: dict, mode: str, lock_path: str, *, now_fn=None, log=None, run_log_path: str | None = None, account: str = "") -> dict:
    if now_fn is None:
        now_fn = lambda: datetime.datetime.now(datetime.timezone.utc)
    if log is None:
        log = lambda msg: print(msg, file=sys.stderr)
        
    now = now_fn()
    _rl_start = run_log.now_et(now)

    def _rl(report):
        if not run_log_path:
            return
        if "refused" in report:
            status, reason, added, skipped = "refused", "catchup_window", 0, 0
        elif report.get("skipped"):
            reason = fail_reason() or "lock_held"
            if not isinstance(reason, str) or not re.match(r"^[a-z0-9_]{1,40}$", reason):
                reason = "lock_held"
            status, added, skipped = "skipped", 0, 0
        elif report.get("stopped"):
            status, reason = "stopped", "stop_reached"
            added = int(report.get("written") or 0)
            skipped = int(report.get("duplicates") or 0) + sum((report.get("excluded") or {}).values())
        else:
            status, reason = "ok", ""
            added = int(report.get("written") or 0)
            skipped = int(report.get("duplicates") or 0) + sum((report.get("excluded") or {}).values())
        rec = {"start": _rl_start, "end": run_log.now_et(), "account": account,
               "mode": "email-incremental" if mode == "incremental" else "email-backfill",
               "status": status, "added": added, "updated": 0, "skipped": skipped, "writer": "collector"}
        if reason:
            rec["reason"] = reason
        run_log.append_run(run_log_path, rec)

    if mode == "incremental":
        local = now.astimezone(ZONE)
        cand = datetime.datetime(local.year, local.month, local.day, 1, 0, tzinfo=ZONE)
        if cand <= now:
            nxt = local.date() + datetime.timedelta(days=1)
            cand = datetime.datetime(nxt.year, nxt.month, nxt.day, 1, 0, tzinfo=ZONE)
        stop = cand.astimezone(datetime.timezone.utc)
    elif mode == "backfill":
        stop = stop_instant(now)
        refusal = catchup_refusal(now, stop)
        if refusal:
            log(f"email: backfill refused ({refusal})")
            _rep = {"mode": mode, "refused": refusal}
            _rl(_rep)
            return _rep
    else:
        raise ValueError("mode must be 'incremental' or 'backfill'")
        
    lock = acquire(lock_path, f"email-{mode}", stop, now=now)
    if not lock:
        log("email: lock held; skipping")
        _rep = {"mode": mode, "skipped": "lock"}
        _rl(_rep)
        return _rep
        
    try:
        os.makedirs(inbox_dir, 0o700, exist_ok=True)
        
        # Sort messages newest first (make a copy to avoid mutating caller's list)
        sorted_messages = sorted(messages, key=lambda m: (-m["internal_date_ms"], m["gmail_id"]))
        
        watermark = read_watermark(inbox_dir)
        if watermark:
            old_newest = list(watermark["newest"])
            old_oldest = list(watermark["oldest"])
        else:
            old_newest = None
            old_oldest = None
            
        address_map, unconfirmed_keys, vip_keys = build_matcher(senders)
        
        excluded = defaultdict(int)
        per_key = defaultdict(int)
        written = 0
        duplicates = 0
        stopped = False
        
        newest = None  # [ms, gmail_id] pairs, so the stored id always matches its timestamp
        oldest = None
        
        for i in range(0, len(sorted_messages), EMAIL_BATCH):
            batch = sorted_messages[i:i + EMAIL_BATCH]
            
            if now_fn() >= stop:
                stopped = True
                break
                
            for msg in batch:
                cls, reason = classify_message(msg, address_map, vip_keys)
                if not cls:
                    excluded[reason] += 1
                    continue
                    
                record = normalize_record(msg, cls)
                
                if write_message(inbox_dir, record):
                    written += 1
                    key = record["sender_key"]
                    per_key[key] += 1
                    
                    # Update newest/oldest tracking
                    ms = record["internal_date_ms"]
                    pair = [ms, record["gmail_id"]]
                    newest = max(newest or pair, pair)
                    oldest = min(oldest or pair, pair)
                else:
                    duplicates += 1
                    
        if written > 0:
            # Merge with existing watermark
            newest = max(newest, old_newest) if old_newest else newest
            oldest = min(oldest, old_oldest) if old_oldest else oldest
                
            watermark_data = {
                "newest": newest,
                "oldest": oldest
            }
            
            # Write watermark
            watermark_path = os.path.join(inbox_dir, "watermark.json")
            with tempfile.NamedTemporaryFile(mode='w', delete=False, dir=inbox_dir, suffix='.tmp') as tmp_f:
                json.dump(watermark_data, tmp_f)
                tmp_path = tmp_f.name
                
            try:
                os.replace(tmp_path, watermark_path)
                os.chmod(watermark_path, 0o600)
            except Exception:
                os.unlink(tmp_path)
                raise
                
        report = {
            "mode": mode,
            "written": written,
            "duplicates": duplicates,
            "excluded": dict(excluded),
            "per_key": dict(per_key),
            "unconfirmed": unconfirmed_keys,
            "stopped": stopped
        }
        
        # Write collect-report.json
        report_path = os.path.join(inbox_dir, "collect-report.json")
        with tempfile.NamedTemporaryFile(mode='w', delete=False, dir=inbox_dir, suffix='.tmp') as tmp_f:
            json.dump(report, tmp_f)
            tmp_path = tmp_f.name
            
        try:
            os.replace(tmp_path, report_path)
            os.chmod(report_path, 0o600)
        except Exception:
            os.unlink(tmp_path)
            raise
            
        _rl(report)
        return report
    finally:
        release(lock)

def main(argv: list[str]) -> int:
    import argparse

    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(dest='command')

    query_parser = subparsers.add_parser('query')
    query_parser.add_argument('--senders', required=True)
    query_parser.add_argument('--inbox', required=True)

    collect_parser = subparsers.add_parser('collect')
    collect_parser.add_argument('--senders', required=True)
    collect_parser.add_argument('--inbox', required=True)
    collect_parser.add_argument('--lock', required=True)
    collect_parser.add_argument('--mode', choices=['incremental', 'backfill'], required=True)
    collect_parser.add_argument('--input', required=True)
    collect_parser.add_argument('--account', default="")
    collect_parser.add_argument('--run-log', default="")

    args = parser.parse_args(argv)

    if args.command == "query":
        watermark = read_watermark(args.inbox)
        senders = load_senders(args.senders)
        address_map, _, _ = build_matcher(senders)
        result = incremental_queries(watermark, address_map)
        print(json.dumps(result))

    elif args.command == "collect":
        with open(args.input, 'r') as f:
            messages = []
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                    messages.append(msg)
                except json.JSONDecodeError:
                    continue

        senders = load_senders(args.senders)

        if args.run_log:
            run_log_path = args.run_log
        elif os.environ.get("GBRAIN_BOX_EXPORT_RUNLOG"):
            run_log_path = os.environ["GBRAIN_BOX_EXPORT_RUNLOG"]
        else:
            inbox_dir = os.path.abspath(args.inbox)
            parent = os.path.dirname(inbox_dir)
            if os.path.basename(inbox_dir) == "email-inbox":
                export_home = parent
            elif os.path.basename(parent) == "email-inbox":
                export_home = os.path.dirname(parent)
            else:
                export_home = parent
            run_log_path = run_log.default_path(export_home)

        report = collect(
            args.inbox,
            messages,
            senders,
            args.mode,
            args.lock,
            run_log_path=run_log_path,
            account=args.account,
        )
        print(json.dumps(report))

        if "skipped" in report or "refused" in report:
            return 3
        return 0

    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
