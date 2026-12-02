import os
import json
import re
import hashlib
from datetime import datetime, timedelta

from line_drop import apply_line_drop
from chat_digest import classify, pack_chunks, run_map, run_reduce, map_prompt
from model_usage import summary_row, ny_date

EMAIL_INDEX_ZIP_DAYS = 90
INDEX_COLUMNS = ["date","direction","sender_key","thread_id","gmail_id","project","vip"]

class EmailStopReached(Exception):
    pass

class _StopClient:
    def __init__(self, inner, stop_check):
        self._inner = inner
        self._stop_check = stop_check
    
    def ask(self, prompt):
        if self._stop_check():
            raise EmailStopReached()
        return self._inner.ask(prompt)
    
    def __getattr__(self, name):
        return getattr(self._inner, name)

def load_inbox(inbox_dir: str) -> list[dict]:
    if not os.path.exists(inbox_dir):
        return []
    
    records = []
    for fname in sorted(os.listdir(inbox_dir)):
        if fname in ("watermark.json", "collect-report.json"):
            continue
        path = os.path.join(inbox_dir, fname)
        try:
            with open(path, 'r') as f:
                record = json.load(f)
        except (json.JSONDecodeError, OSError):
            continue
        
        if not isinstance(record, dict):
            continue
        if not re.match(r'^[0-9a-f]{8,32}$', record.get('gmail_id', '')):
            continue
        try:
            int(record.get('internal_date_ms', 0))
        except (ValueError, TypeError):
            continue
            
        records.append(record)
    
    # dedupe by gmail_id and sort
    seen = set()
    unique = []
    for r in records:
        gid = r['gmail_id']
        if gid not in seen:
            seen.add(gid)
            unique.append(r)
    
    unique.sort(key=lambda r: (int(r['internal_date_ms']), r['gmail_id']))
    return unique

def prompt_text(record: dict) -> str:
    subject = record.get('subject', '')
    body = record.get('body', '')
    s = "subject: " + subject + "\n\n" + body
    return apply_line_drop(s)[0]

def assign_projects(records, projects, gh_owner) -> dict[str, list[str]]:
    result = {}
    for r in records:
        gid = r['gmail_id']
        text = prompt_text(r)
        slugs, _ = classify(text, projects, gh_owner)
        if not slugs:
            slugs = ["unassigned"]
        result[gid] = slugs
    return result

def digest_email(records, projects, gh_owner, client, cache, stop_check=None) -> dict:
    assignment = assign_projects(records, projects, gh_owner)
    
    # group records by project
    project_records = {}
    for r in records:
        gid = r['gmail_id']
        slugs = assignment[gid]
        for slug in slugs:
            if slug not in project_records:
                project_records[slug] = []
            project_records[slug].append(r)
    
    # process each project
    by_project = {}
    usage = []
    calls_failed = 0
    
    project_order = [p['slug'] for p in projects]
    if 'unassigned' not in project_order:
        project_order.append('unassigned')
    
    if stop_check is not None:
        client = _StopClient(client, stop_check)
    
    for slug in project_order:
        if slug not in project_records:
            continue
            
        recs = project_records[slug]
        items = []
        gid_to_int = {}
        for r in recs:
            gid = r['gmail_id']
            text = prompt_text(r)
            ms = int(r['internal_date_ms'])
            int_gid = int(gid, 16)
            gid_to_int[int_gid] = gid
            items.append({
                "id": int_gid,
                "text": text,
                "body_hash": hashlib.sha256(text.encode('utf-8')).hexdigest(),
                "role": r['direction'],
                "date": ny_date(ms),
                "ms": ms
            })
        
        # sort by internal_date_ms and then gmail_id
        items.sort(key=lambda x: (x['ms'], gid_to_int[x['id']]))
        
        facts = []
        int_facts = []
        project_failed = False
        
        if stop_check is not None and stop_check():
            raise EmailStopReached()
            
        for chunk in pack_chunks(items, len(map_prompt(slug, []))):
            if stop_check is not None and stop_check():
                raise EmailStopReached()
            result = run_map(client, cache, "email", slug, chunk)
            if result is None:
                calls_failed += 1
                project_failed = True
                continue
                
            map_facts, host_info = result
            
            # convert back to hex ids
            for fact in map_facts:
                ids = fact[0]  # tuple of int ids
                hex_ids = tuple(gid_to_int[gid] for gid in ids)
                facts.append((hex_ids, fact[1]))
                int_facts.append((tuple(ids), fact[1]))
            usage.append(summary_row(max(item['date'] for item in chunk), slug, "email-digest", host_info["model"], host_info["label"]))
        
        if stop_check is not None and stop_check():
            raise EmailStopReached()
            
        # reduce step
        summary = None
        host_info = None
        if int_facts:
            bodies = {item['id']: item['text'] for item in items}
            reduce_result = run_reduce(client, cache, "email", slug, int_facts, bodies)
            if reduce_result is None:
                calls_failed += 1
                project_failed = True
            else:
                summary, host_info = reduce_result
                
                # convert back to hex ids
                if summary.get('goal'):
                    goal_ids = tuple(gid_to_int[gid] for gid in summary['goal'][0])
                    summary['goal'] = (goal_ids, summary['goal'][1])
                    
                if summary.get('decisions'):
                    new_decisions = []
                    for dec in summary['decisions']:
                        ids = tuple(gid_to_int[gid] for gid in dec[0])
                        new_decisions.append((ids, dec[1]))
                    summary['decisions'] = new_decisions
                    
                if summary.get('state'):
                    state_ids = tuple(gid_to_int[gid] for gid in summary['state'][0])
                    summary['state'] = (state_ids, summary['state'][1])
                
                # add usage row
                max_date = max(item['date'] for item in items)
                if host_info is not None:
                    usage.append(summary_row(max_date, slug, "email-digest", host_info["model"], host_info["label"]))
        
        by_project[slug] = {
            "facts": facts,
            "summary": summary,
            "host": host_info,
            "failed": project_failed
        }
    
    return {
        "by_project": by_project,
        "usage": usage,
        "assignment": assignment,
        "calls_failed": calls_failed
    }

def index_rows(records, assignment) -> list[dict]:
    rows = []
    for r in records:
        gid = r['gmail_id']
        slugs = assignment[gid]
        row = {
            "date": ny_date(int(r['internal_date_ms'])),
            "direction": r['direction'],
            "sender_key": r['sender_key'],
            "thread_id": r['thread_id'],
            "gmail_id": gid,
            "project": ";".join(slugs),
            "vip": "true" if r.get('vip') else "false"
        }
        rows.append(row)
    return rows

def index_csv(rows) -> bytes:
    import csv
    from io import StringIO
    
    output = StringIO()
    writer = csv.DictWriter(output, fieldnames=INDEX_COLUMNS, lineterminator='\n')
    writer.writeheader()
    for row in rows:
        writer.writerow(row)
    
    return output.getvalue().encode('utf-8')

def trim_rows(rows, today: str, days: int = EMAIL_INDEX_ZIP_DAYS) -> list[dict]:
    today_dt = datetime.strptime(today, "%Y-%m-%d").date()
    cutoff = today_dt - timedelta(days=days)
    
    result = []
    for row in rows:
        date = datetime.strptime(row['date'], "%Y-%m-%d").date()
        if date >= cutoff:
            result.append(row)
    
    return result

def render_email_digest(result: dict, records: list[dict], senders_meta: dict) -> str:
    # apply line drop to final output
    text = "# Email digest\n\n"
    
    # VIP senders section
    text += "## VIP senders\n"
    vip_keys = [k for k, v in senders_meta.items() if v.get('vip')]
    if not vip_keys:
        text += "- none\n"
    else:
        # Count messages per VIP sender
        sender_counts = {}
        for r in records:
            key = r['sender_key']
            if key in vip_keys:
                sender_counts[key] = sender_counts.get(key, 0) + 1
        
        for key in sorted(vip_keys):
            count = sender_counts.get(key, 0)
            label = senders_meta[key]['label']
            text += f"- {key} ({label}): {count} messages\n"
    
    # project sections
    by_project = result["by_project"]
    for slug in sorted(by_project.keys()):
        proj_result = by_project[slug]
        text += f"\n## Project: {slug}\n"
        
        summary = proj_result["summary"]
        if not summary:
            text += "_summary unavailable_\n\n"
        else:
            goal = summary.get("goal")
            if goal:
                ids_str = ", ".join(goal[0])
                text += f"**Goal:** {goal[1]} (gmail {ids_str})\n\n"
            else:
                text += "**Goal:** _none_\n\n"
                
            decisions = summary.get("decisions", [])
            if decisions:
                text += "**Decisions:**\n"
                for dec in decisions:
                    ids_str = ", ".join(dec[0])
                    text += f"- {dec[1]} (gmail {ids_str})\n"
                text += "\n"
                
            state = summary.get("state")
            if state:
                ids_str = ", ".join(state[0])
                text += f"**Current state:** {state[1]} (gmail {ids_str})\n\n"
            else:
                text += "**Current state:** _none_\n\n"
        
        facts = proj_result["facts"]
        if facts:
            text += "**Facts:**\n"
            for fact in facts:
                ids_str = ", ".join(fact[0])
                text += f"- gmail={ids_str} fact={fact[1]}\n"
            text += "\n"
    
    # sender sections
    gid_to_sender = {r["gmail_id"]: r["sender_key"] for r in records}
    
    # Build facts per sender
    sender_facts = {}
    for slug in sorted(by_project.keys()):
        proj = by_project[slug]
        facts = proj["facts"]
        for ids, ftext in facts:
            for gid in ids:
                sender_key = gid_to_sender.get(gid)
                if sender_key is not None:
                    if sender_key not in sender_facts:
                        sender_facts[sender_key] = []
                    sender_facts[sender_key].append((slug, ids, ftext))
    
    # Emit sections for sender "owner" first, then others
    text += "## Sender: owner\n"
    if "owner" in sender_facts and sender_facts["owner"]:
        seen = set()
        for slug, ids, ftext in sender_facts["owner"]:
            fkey = (slug, ids, ftext)
            if fkey not in seen:
                seen.add(fkey)
                ids_str = ", ".join(ids)
                text += f"- [{slug}] gmail={ids_str} fact={ftext}\n"
    else:
        text += "- no facts\n"
    text += "\n"
    
    sender_keys = set()
    for r in records:
        sender_keys.add(r['sender_key'])
    
    for key in sorted(sender_keys):
        if key == "owner":
            continue
        text += f"## Sender: {key}\n"
        if key in sender_facts and sender_facts[key]:
            seen = set()
            for slug, ids, ftext in sender_facts[key]:
                fkey = (slug, ids, ftext)
                if fkey not in seen:
                    seen.add(fkey)
                    ids_str = ", ".join(ids)
                    text += f"- [{slug}] gmail={ids_str} fact={ftext}\n"
        else:
            text += "- no facts\n"
        text += "\n"
    
    # apply line drop
    return apply_line_drop(text)[0]

def vip_senders_json(senders: dict) -> bytes:
    import json
    
    result = {
        "version": 1,
        "note": "VIP senders. Addresses are kept on the box only; mail from these senders is flagged vip=true in email/email-index.csv.",
        "vip_senders": []
    }
    
    for key, meta in sorted(senders.items()):
        if meta.get("vip"):
            result["vip_senders"].append({
                "key": key,
                "label": meta["label"],
                "address_count": len(meta.get("addresses", []))
            })
    
    return json.dumps(result, indent=2, sort_keys=True).encode('utf-8') + b'\n'

