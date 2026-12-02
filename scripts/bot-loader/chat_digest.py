import hashlib
import json
import os
import re
import sqlite3
import time
import urllib.parse
import tempfile
from line_drop import has_content_hit

PROMPT_VERSION = 1
MAP_TOKENS = 6000  # map chunk size in est. tokens (chars/4); config key map_chunk_tokens overrides, see summary_config.py
SUMMARY_TIMEOUT_S = 60
MIN_CALL_TIMEOUT_S = 1.0
SUMMARY_MAX_OUTPUT_TOKENS = 1024  # caps runaway fact lists; observed uncapped calls ran to the context limit
SUMMARY_BUDGET_S = 480
LEXICON = ("decided","decision","bought","purchase","ordered","design","designed")

def snapshot_db(live_path: str, temp_path: str) -> None:
    live = os.path.abspath(live_path)
    src = sqlite3.connect("file:" + urllib.parse.quote(live) + "?mode=ro", uri=True)
    dst = sqlite3.connect(temp_path)
    try:
        src.backup(dst)
    finally:
        src.close()
        dst.close()

def read_messages(db_path: str) -> list[dict]:
    conn = sqlite3.connect(db_path)
    try:
        cursor = conn.execute(
            "SELECT id, agent_id, entry_id, role, timestamp_ms, body, seq, in_main_chat FROM messages ORDER BY agent_id, timestamp_ms, (seq IS NULL), seq, id"
        )
        return [
            {
                "id": row[0],
                "agent_id": row[1],
                "entry_id": row[2],
                "role": row[3],
                "timestamp_ms": row[4],
                "body": row[5],
                "seq": row[6],
                "in_main_chat": row[7]
            }
            for row in cursor.fetchall()
        ]
    finally:
        conn.close()

def read_media(db_path: str) -> list[dict]:
    conn = sqlite3.connect(db_path)
    try:
        cursor = conn.execute(
            "SELECT id, agent_id, entry_id, file_name, kind, timestamp_ms FROM media ORDER BY agent_id, timestamp_ms, id"
        )
        return [
            {
                "id": row[0],
                "agent_id": row[1],
                "entry_id": row[2],
                "file_name": row[3],
                "kind": row[4],
                "timestamp_ms": row[5]
            }
            for row in cursor.fetchall()
        ]
    finally:
        conn.close()

def load_project_map(path: str) -> list[dict]:
    with open(path, 'r') as f:
        data = json.load(f)
    if data.get("version") != 1:
        raise ValueError("Invalid project map version")
    projects = data["projects"]
    for p in projects:
        slug = p["slug"]
        if not re.match(r"^[a-z0-9][a-z0-9-]{0,63}$", slug):
            raise ValueError(f"Invalid slug: {slug}")
        if slug == "unassigned":
            raise ValueError("Reserved slug 'unassigned'")
    return projects

def term_regex(term: str) -> re.Pattern:
    escaped = re.escape(term)
    spaced = escaped.replace(r'\ ', r'\s+')
    pattern = r"(?<![A-Za-z0-9_])" + spaced + r"(?![A-Za-z0-9_])"
    return re.compile(pattern, re.IGNORECASE)

def find_links(body: str) -> list[tuple[str, str, int]]:
    pattern = r"https?://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/pull/(\d+)"
    matches = re.findall(pattern, body, re.IGNORECASE)
    return [(m[0], m[1], int(m[2])) for m in matches]

def classify(body: str, projects: list[dict], gh_owner: str | None) -> tuple[list[str], bool]:
    assigned_slugs = set()
    kept = False

    # Check for LEXICON words
    for word in LEXICON:
        if term_regex(word).search(body):
            kept = True
            break

    # Check for explicit links
    explicit = explicit_links(body, projects, gh_owner)
    assigned_slugs.update(explicit.keys())

    # Check for terms in projects (in order)
    for project in projects:
        slug = project["slug"]
        if slug in assigned_slugs:
            continue
        for term in project.get("terms", []):
            if term_regex(term).search(body):
                assigned_slugs.add(slug)
                kept = True
                break

    if not assigned_slugs and kept:
        assigned_slugs.add("unassigned")

    # Return slugs in project order, then "unassigned" if needed
    result = []
    for project in projects:
        if project["slug"] in assigned_slugs:
            result.append(project["slug"])
    if "unassigned" in assigned_slugs and "unassigned" not in result:
        result.append("unassigned")
    
    return result, kept

def explicit_links(body: str, projects: list[dict], gh_owner: str | None) -> dict[str, set[int]]:
    if gh_owner is None:
        return {}
    result = {}
    links = find_links(body)
    owner_lower = gh_owner.lower()
    for project in projects:
        repo = project.get("repo")
        if not repo:
            continue
        prs = set(project.get("prs", []))
        repo_lower = repo.lower()
        for owner, repo_name, pr_num in links:
            if owner_lower == owner.lower() and repo_lower == repo_name.lower() and pr_num in prs:
                slug = project["slug"]
                if slug not in result:
                    result[slug] = set()
                result[slug].add(pr_num)
    return result

def est_tokens(chars: int) -> int:
    return (chars + 3) // 4

def pack_chunks(items: list[dict], overhead_chars: int, limit: int | None = None) -> list[list[dict]]:
    limit = MAP_TOKENS if limit is None else limit
    chunks = []
    current_chunk = []
    current_estimate = 0

    for item in items:
        text_len = len(item["text"])
        estimate = est_tokens(overhead_chars + text_len + 64)
        if estimate > limit:
            # Oversized item becomes its own chunk
            if current_chunk:
                chunks.append(current_chunk)
                current_chunk = []
                current_estimate = 0
            cut_text = item["text"][:limit*4 - overhead_chars - 64]
            new_item = dict(item)
            new_item["text"] = cut_text
            new_item["cut"] = True
            chunks.append([new_item])
        elif current_estimate + estimate <= limit:
            current_chunk.append(item)
            current_estimate += estimate
        else:
            if current_chunk:
                chunks.append(current_chunk)
            current_chunk = [item]
            current_estimate = estimate

    if current_chunk:
        chunks.append(current_chunk)

    return chunks

def cache_key(kind: str, ids: list, body_hashes: list[str], prompt_version: int, model_tag: str) -> str:
    key_data = [kind, ids, body_hashes, prompt_version, model_tag]
    json_str = json.dumps(key_data, separators=(",", ":"))
    return hashlib.sha256(json_str.encode()).hexdigest()

class SummaryCache:
    def __init__(self, directory: str):
        self.directory = directory
        os.makedirs(directory, mode=0o700, exist_ok=True)

    def get(self, key: str) -> str | None:
        path = os.path.join(self.directory, key + ".json")
        try:
            with open(path, 'r') as f:
                data = json.load(f)
                if data.get("key") == key:
                    return data["prose"]
        except (FileNotFoundError, json.JSONDecodeError, OSError, KeyError):
            pass
        return None

    def put(self, key: str, prose: str) -> None:
        path = os.path.join(self.directory, key + ".json")
        fd, temp_path = tempfile.mkstemp(dir=self.directory, suffix=".tmp")
        try:
            with os.fdopen(fd, 'w') as f:
                json.dump({"key": key, "prose": prose}, f)
            os.chmod(temp_path, 0o600)
            os.replace(temp_path, path)
        except Exception:
            try:
                os.unlink(temp_path)
            except:
                pass

class SummaryClient:
    def __init__(self, hosts: list[dict], timeout: float = SUMMARY_TIMEOUT_S, deadline: float | None = None, call_fn=None, ps_fn=None, clock=time.monotonic):
        self.hosts = hosts
        self.timeout = timeout
        self.deadline = deadline
        self.call_fn = call_fn or self._default_call_fn
        self.ps_fn = ps_fn or self._default_ps_fn
        self.calls = 0
        self._clock = clock

    def _default_call_fn(self, host: dict, prompt: str, timeout: float) -> str:
        import urllib.request
        import urllib.error
        import json

        url = host["url"].rstrip("/") + "/api/chat"
        data = {
            "model": host["model"],
            "messages": [{"role":"user","content": prompt}],
            "stream": False,
            "options": {"temperature": 0, "num_ctx": 32768, "num_predict": SUMMARY_MAX_OUTPUT_TOKENS}
        }
        req = urllib.request.Request(url, data=json.dumps(data).encode(), headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as response:
                result = json.loads(response.read().decode())
                content = result["message"]["content"]
                # Remove trailing ... if present
                content = content.strip()
                return content
        except Exception as e:
            raise e

    def _default_ps_fn(self, host: dict) -> list[str]:
        import urllib.request
        import json
        try:
            url = host["url"].rstrip("/") + "/api/ps"
            req = urllib.request.Request(url)
            with urllib.request.urlopen(req, timeout=5) as response:
                result = json.loads(response.read().decode())
                return [m.get("name", "") for m in result.get("models", [])]
        except Exception:
            return []

    def budget_left(self) -> bool:
        return self.deadline is None or self._clock() < self.deadline

    def ask(self, prompt: str) -> tuple[str, dict] | None:
        if not self.budget_left():
            return None

        for host in self.hosts[:2]:
            try:
                loaded = self.ps_fn(host)
                if loaded and host["model"] not in loaded:
                    continue
                if self.deadline is not None:
                    left = self.deadline - self._clock()
                    if left < MIN_CALL_TIMEOUT_S:
                        return None
                    timeout = min(self.timeout, left)
                else:
                    timeout = self.timeout
                self.calls += 1
                text = self.call_fn(host, prompt, timeout)
                return (text, host)
            except Exception:
                continue

        return None

def map_prompt(project: str, items: list[dict]) -> str:
    instruction = f"you are summarizing chat messages for project {project}; write ONLY lines of the form `id=<id>[,<id>...] fact=<one short paraphrased fact>`; facts are decisions, purchases, designs, project state; paraphrase, never copy sentences, never include secrets, passwords, addresses, phone numbers or emails; cite only ids shown."
    lines = [instruction]
    for item in items:
        id_str = str(item["id"])
        role = item["role"]
        date = item["date"]
        note_parts = []
        if item.get("cap"):
            note_parts.append("note=body_at_observed_cap")
        if item.get("cut"):
            note_parts.append("note=cut")
        note_str = " ".join(note_parts)
        lines.append(f"### id={id_str} role={role} date={date} {note_str}")
        lines.append(item["text"])
    return "\n".join(lines)

def reduce_prompt(project: str, facts: list[tuple[tuple[int, ...], str]]) -> str:
    instruction = "merge these facts into exactly: one line `GOAL: <sentence> (ids <id>, <id>)`, up to 8 lines `DECISION: <sentence> (ids ...)`, one line `STATE: <sentence> (ids ...)`; paraphrase; cite only listed ids."
    lines = [instruction]
    for ids, fact in facts:
        id_strs = ",".join(str(i) for i in sorted(ids))
        lines.append(f"id={id_strs} fact={fact}")
    return "\n".join(lines)

def parse_facts(text: str, allowed_ids: set, bodies: dict) -> list[tuple[tuple[int, ...], str]]:
    facts = []
    seen = set()
    for line in text.splitlines():
        if not line.strip() or line.startswith("###"):
            continue
        match = re.match(r"^\s*[-*]?\s*id=(\d+(?:\s*,\s*\d+)*)\s+fact=(.+?)\s*$", line)
        if not match:
            continue
        id_strs = match.group(1).split(",")
        ids = tuple(sorted(set(int(s.strip()) for s in id_strs)))
        fact = match.group(2).strip()
        if not fact or any(i not in allowed_ids for i in ids):
            continue
        if verbatim(fact, [bodies[i] for i in ids]):
            continue
        if has_content_hit(fact):
            continue
        key = (ids, fact)
        if key in seen:
            continue
        seen.add(key)
        facts.append((ids, fact))
    return facts

def parse_reduce(text: str, allowed_ids: set, bodies: dict) -> dict:
    result = {"goal": None, "decisions": [], "state": None}
    lines = text.splitlines()
    for line in lines:
        if not line.strip():
            continue
        match = re.match(r"^\s*[-*]?\s*(GOAL|DECISION|STATE)\s*:\s*(.+?)\s*\((?:ids?\s*)?(\d+(?:\s*,\s*\d+)*)\)\s*\.?\s*$", line, re.IGNORECASE)
        if not match:
            continue
        label = match.group(1).upper()
        content = match.group(2).strip()
        id_strs = match.group(3).split(",")
        ids = tuple(sorted(set(int(s.strip()) for s in id_strs)))
        if any(i not in allowed_ids for i in ids):
            continue
        if verbatim(content, [bodies[i] for i in ids]):
            continue
        if has_content_hit(content):
            continue

        if label == "GOAL" and result["goal"] is None:
            result["goal"] = (ids, content)
        elif label == "DECISION" and len(result["decisions"]) < 8:
            result["decisions"].append((ids, content))
        elif label == "STATE" and result["state"] is None:
            result["state"] = (ids, content)

    return result

def verbatim(fact: str, bodies: list[str], window: int = 8) -> bool:
    fact_words = re.findall(r"[a-z0-9']+", fact.lower())
    if len(fact_words) < window:
        return False
    for body in bodies:
        body_words = re.findall(r"[a-z0-9']+", body.lower())
        for i in range(len(body_words) - window + 1):
            if all(fact_words[j] == body_words[i+j] for j in range(window)):
                return True
    return False

def cached_call(client, cache, keyname, ids, hashes, prompt) -> tuple[str, dict] | None:
    for host in client.hosts[:2]:
        key = cache_key(keyname, ids, hashes, PROMPT_VERSION, host["model"])
        cached = cache.get(key)
        if cached is not None:
            return (cached, {"label": host["label"], "model": host["model"], "cached": True})
    
    res = client.ask(prompt)
    if res is None:
        return None
    text, host = res
    key = cache_key(keyname, ids, hashes, PROMPT_VERSION, host["model"])
    cache.put(key, text)
    return (text, {"label": host["label"], "model": host["model"], "cached": False})

def run_map(client, cache, kind, project, chunk_items) -> tuple[list, dict | None] | None:
    ids = [i["id"] for i in chunk_items]
    hashes = [i["body_hash"] for i in chunk_items]
    bodies = {i["id"]: i["text"] for i in chunk_items}

    prompt = map_prompt(project, chunk_items)
    res = cached_call(client, cache, kind + ":map:" + project, ids, hashes, prompt)
    if res is None:
        return None
    text, host_info = res
    return (parse_facts(text, set(ids), bodies), host_info)

def run_reduce(client, cache, kind, project, facts, bodies, limit=None) -> tuple[dict, dict | None] | None:
    limit = MAP_TOKENS if limit is None else limit
    if not facts:
        return ({"goal": None, "decisions": [], "state": None}, None)

    flat_ids = [i for ids, _ in facts for i in ids]
    fact_texts = [f for _, f in facts]

    estimate = est_tokens(len(reduce_prompt(project, facts)))
    if estimate <= limit:
        # Single call path
        prompt = reduce_prompt(project, facts)
        res = cached_call(client, cache, kind + ":reduce:" + project, flat_ids, [hashlib.sha256(f.encode()).hexdigest() for f in fact_texts], prompt)
        if res is None:
            return None
        text, host_info = res
        return (parse_reduce(text, set(flat_ids), bodies), host_info)
    else:
        # Split into groups and reduce each group
        # Group facts greedily so each group's reduce_prompt fits the limit
        chunks = []
        current_chunk = []
        
        for fact in facts:
            prompt = reduce_prompt(project, current_chunk + [fact])
            estimate = est_tokens(len(prompt))
            if estimate > limit and current_chunk:
                # Start new chunk
                chunks.append(current_chunk)
                current_chunk = [fact]
            else:
                current_chunk.append(fact)

        if current_chunk:
            chunks.append(current_chunk)

        partial_results = []
        for chunk_facts in chunks:
            prompt = reduce_prompt(project, chunk_facts)
            res = cached_call(client, cache, kind + ":reduce:" + project, [i for ids, _ in chunk_facts for i in ids], 
                                    [hashlib.sha256(f.encode()).hexdigest() for _, f in chunk_facts], prompt)
            if res is None:
                return None
            text, host_info = res
            partial_results.append(parse_reduce(text, set([i for ids, _ in chunk_facts for i in ids]), bodies))

        # Final reduction over the partial results
        final_facts = []
        for pr in partial_results:
            if pr["goal"]:
                final_facts.append(pr["goal"])
            final_facts.extend(pr["decisions"])
            if pr["state"]:
                final_facts.append(pr["state"])

        if not final_facts:
            return ({"goal": None, "decisions": [], "state": None}, None)

        final_prompt = reduce_prompt(project, final_facts)
        res = cached_call(client, cache, kind + ":reduce:" + project, flat_ids, [hashlib.sha256(f.encode()).hexdigest() for _, f in final_facts], final_prompt)
        if res is None:
            return None
        text, host_info = res
        return (parse_reduce(text, set(flat_ids), bodies), host_info)
