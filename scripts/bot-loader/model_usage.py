import csv
import os
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo
import bisect
import io

COLUMNS = ["date","project","piece","model","ran_where","host_or_provider","source","evidence"]

@dataclass(frozen=True)
class ModelUsageRecord:
    date: str               # YYYY-MM-DD America/New_York
    project: str            # project slug or "unassigned"
    piece: str
    model: str              # catalogue tag | "GrokBot-unknown" | "unknown"
    ran_where: str          # "local" | "cloud" | "grokbot" | "unknown"
    host_or_provider: str
    source: str             # "chat-mention" | "proxy-log" | "llama-job" | "cloud-record" | "none"
    evidence: str

FAMILY = {"ollama","qwen","qwen3","claude","opus","sonnet","haiku","gpt","gemini","nimble","llama","flux","composer","local","cloud","grok"}
EXACT_ALLOW = {"nimble:q4","qwen3-coder:30b","qwen3.8:27b","gpt-oss:120b","grok-medium"}

def ny_date(timestamp_ms: int) -> str:
    return datetime.fromtimestamp(timestamp_ms/1000, ZoneInfo("America/New_York")).strftime("%Y-%m-%d")

def validate_model_tag(value: str | None, cited: str | None) -> bool:
    if value is None or value == "" or not isinstance(value, str):
        return False
    if value in ("GrokBot-unknown", "unknown"):
        return True
    if value.lower() in FAMILY:
        return False
    # Check for reject patterns with fullmatch
    if re.fullmatch(r'\b(?:h2d|bambu)\b', value, re.IGNORECASE):
        return False
    if re.fullmatch(r'#?\d+', value):
        return False
    if re.fullmatch(r'PR[-:#]?\d+', value, re.IGNORECASE):
        return False
    if re.fullmatch(r'\d{4}-\d{2}-\d{2}.*', value):
        return False
    if re.fullmatch(r'[0-9a-fA-F]{7,64}', value):
        return False
    if re.fullmatch(r'\d{1,2}:\d{2}', value):
        return False
    if value in EXACT_ALLOW:
        if not isinstance(cited, str):
            return False
        # Use whole token matching with lookarounds
        pattern = r"(?<![A-Za-z0-9._:-])" + re.escape(value) + r"(?![A-Za-z0-9_:-]|\.[A-Za-z0-9])"
        return re.search(pattern, cited) is not None
    # Check name:tag pattern with segment rule
    tag_pattern = r'[A-Za-z][A-Za-z0-9.-]*:(?:[0-9]+[bBkKmMgG]|q[0-9]+|latest)'
    if re.fullmatch(tag_pattern, value):
        segments = re.split(r'[.-]', value.split(':')[0])
        if all(seg and seg[0].isalpha() for seg in segments):
            if not isinstance(cited, str):
                return False
            pattern = r"(?<![A-Za-z0-9._:-])" + re.escape(value) + r"(?![A-Za-z0-9_:-]|\.[A-Za-z0-9])"
            return re.search(pattern, cited) is not None
    # Check grok-[A-Za-z0-9]+ pattern
    grok_pattern = r'grok-[A-Za-z0-9]+'
    if re.fullmatch(grok_pattern, value):
        if not isinstance(cited, str):
            return False
        pattern = r"(?<![A-Za-z0-9._:-])" + re.escape(value) + r"(?![A-Za-z0-9_:-]|\.[A-Za-z0-9])"
        return re.search(pattern, cited) is not None
    # Check claude|gpt|gemini-[A-Za-z0-9][A-Za-z0-9._-]* pattern
    family_pattern = r'(?:claude|gpt|gemini)-[A-Za-z0-9][A-Za-z0-9._-]*'
    if re.fullmatch(family_pattern, value):
        if not isinstance(cited, str):
            return False
        pattern = r"(?<![A-Za-z0-9._:-])" + re.escape(value) + r"(?![A-Za-z0-9_:-]|\.[A-Za-z0-9])"
        return re.search(pattern, cited) is not None
    return False

def extract_tags(text: str) -> list[str]:
    candidates = []
    for match in re.finditer(r"[A-Za-z][A-Za-z0-9._-]*(?::[A-Za-z0-9]+)?", text):
        tok = match.group(0).rstrip(".,")
        if validate_model_tag(tok, text) and tok not in ("GrokBot-unknown", "unknown"):
            candidates.append(tok)
    seen = set()
    result = []
    for tag in candidates:
        if tag not in seen:
            seen.add(tag)
            result.append(tag)
    return result

def ran_where_from(text: str) -> tuple[str, str]:
    text_lower = text.lower()
    if re.search(r'\b11500\b', text):
        return ("local", "local-proxy")
    elif re.search(r'\bproxy\b', text_lower):
        return ("local", "local-proxy")
    elif re.search(r'\bcursor\b', text_lower) or re.search(r'\bcloud agent\b', text_lower):
        return ("cloud", "cursor")
    elif re.search(r'\banthropic\b', text_lower):
        return ("cloud", "anthropic")
    elif re.search(r'\bopenai\b', text_lower):
        return ("cloud", "openai")
    elif re.search(r'\bgrok bot\b', text_lower) or re.search(r'\bgrokbot\b', text_lower):
        return ("grokbot", "grokbot")
    else:
        return ("unknown", "unknown")

def chat_rows(messages: list[dict]) -> list[ModelUsageRecord]:
    records = []
    sorted_messages = sorted(messages, key=lambda m: (m['timestamp_ms'], m['id']))
    grouped = defaultdict(list)
    for msg in sorted_messages:
        ts = msg['timestamp_ms']
        body = msg['body']
        projects = msg.get('projects', []) or ["unassigned"]
        tags = extract_tags(body)
        if not tags:
            family_words = {"qwen","claude","gpt","gemini","llama","ollama","nimble","flux","opus","sonnet","haiku"}
            found_family = any(re.search(r'\b' + re.escape(word) + r'\b', body, re.IGNORECASE) for word in family_words)
            if found_family:
                tags = ["unknown"]
        for tag in tags:
            for project in projects:
                key = (ny_date(ts), project, "unspecified", tag)
                grouped[key].append(msg)
    for (date, project, piece, model), msgs in grouped.items():
        n = len(msgs)
        d1 = ny_date(min(m['timestamp_ms'] for m in msgs))
        d2 = ny_date(max(m['timestamp_ms'] for m in msgs))
        first_msg = msgs[0]
        ran_where, host = ran_where_from(first_msg['body'])
        if model == "unknown":
            evidence = f"no exact tag, {n} msgs, {d1}..{d2}"
        else:
            evidence = f"{n} msgs, {d1}..{d2}"
        records.append(ModelUsageRecord(
            date=date,
            project=project,
            piece=piece,
            model=model,
            ran_where=ran_where,
            host_or_provider=host,
            source="chat-mention",
            evidence=evidence
        ))
    return records

def image_rows(media: list[dict], messages: list[dict], window_ms: int = 300000) -> list[ModelUsageRecord]:
    records = []
    message_by_agent = defaultdict(list)
    for msg in messages:
        message_by_agent[msg['agent_id']].append(msg)
    for agent_id, agent_msgs in message_by_agent.items():
        agent_msgs.sort(key=lambda m: (m['timestamp_ms'], m['id']))
    media_images = [m for m in media if m.get('kind') == 'image']
    for img in media_images:
        agent_id = img['agent_id']
        ts = img['timestamp_ms']
        agent_msgs = message_by_agent[agent_id]
        nearest = None
        min_diff = float('inf')
        for msg in agent_msgs:
            diff = abs(ts - msg['timestamp_ms'])
            if diff <= window_ms and diff < min_diff:
                min_diff = diff
                nearest = msg
        projects = (nearest.get('projects') or ["unassigned"]) if nearest else ["unassigned"]
        piece = os.path.splitext(img['file_name'])[0]
        sanitized = re.sub(r'[^A-Za-z0-9._-]', '', piece)
        if not sanitized:
            sanitized = "image"
        sanitized = sanitized[:64]
        file_sanitized = re.sub(r'[^A-Za-z0-9._-]', '', img['file_name'])[:96]
        ran_where = "grokbot"
        host = "grokbot"
        if nearest and (ran_where, host) == ("unknown", "unknown"):
            ran_where, host = ran_where_from(nearest['body'])
        for project in projects:
            records.append(ModelUsageRecord(
                date=ny_date(ts),
                project=project,
                piece=sanitized,
                model="GrokBot-unknown",
                ran_where=ran_where,
                host_or_provider=host,
                source="none",
                evidence=f"file:{file_sanitized}"
            ))
    return records

def summary_row(date: str, project: str, piece: str, model: str, host_label: str) -> ModelUsageRecord:
    return ModelUsageRecord(
        date=date,
        project=project,
        piece=piece,
        model=model,
        ran_where="local",
        host_or_provider=host_label,
        source="proxy-log",
        evidence="file:summary-call"
    )

def merge_rows(records: list[ModelUsageRecord]) -> list[ModelUsageRecord]:
    seen = set()
    result = []
    for r in records:
        key = (r.date, r.project, r.piece, r.model)
        if key not in seen:
            seen.add(key)
            result.append(r)
    return sorted(result, key=lambda r: tuple(getattr(r, c) for c in COLUMNS))

def write_csvs(records: list[ModelUsageRecord]) -> dict[str, bytes]:
    csv_data = defaultdict(list)
    for record in records:
        date = record.date
        csv_data[date].append(record)
    output = {}
    for date, rows in csv_data.items():
        buffer = io.StringIO()
        writer = csv.writer(buffer, lineterminator="\n")
        writer.writerow(COLUMNS)
        for row in rows:
            writer.writerow([getattr(row, col) for col in COLUMNS])
        output[f"model-usage/{date}.csv"] = buffer.getvalue().encode("utf-8")
    return output

def project_rows(records: list[ModelUsageRecord], project: str) -> list[ModelUsageRecord]:
    return [r for r in records if r.project == project]
