import os
import json
import time
import glob
import shutil
import sqlite3
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
from typing import Any, Callable, Dict, List, Tuple

from chat_digest import (
    snapshot_db,
    read_messages,
    read_media,
    load_project_map,
    classify,
    explicit_links,
    find_links,
    pack_chunks,
    run_map,
    run_reduce,
    SummaryCache,
    SummaryClient,
    SUMMARY_BUDGET_S,
    map_prompt,
)
from model_usage import (
    ny_date,
    chat_rows,
    image_rows,
    summary_row,
    merge_rows,
    write_csvs,
    project_rows,
)
from project_summary import (
    render_project,
    render_unassigned,
    render_bot_digest,
    render_project_map,
)
from email_digest import (
    load_inbox,
    digest_email,
    EmailStopReached,
    index_rows,
    index_csv,
    render_email_digest,
)
from vip_export import vip_senders_json
from email_collect import load_senders
from line_drop import apply_line_drop
from summary_config import map_tokens, summary_timeout


class StopReached(Exception):
    """Raised when a caller‑provided stop_check signals termination."""


MEDIA_WINDOW_MS = 300000
ZIP_CAP = 1048576
DEFAULT_MAP = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "project-map.json"
)


def load_v2_config(config_path: str) -> dict:
    """Load JSON config and fill in defaults."""
    with open(config_path, "r", encoding="utf-8") as f:
        cfg = json.load(f)

    cfg["export_home"] = os.path.expanduser(
        cfg.get("export_home", "~/gbrain-export")
    )
    cfg["search_index"] = (
        os.path.expanduser(cfg["search_index"])
        if cfg.get("search_index")
        else None
    )
    cfg["summary_hosts"] = cfg.get("summary_hosts", [])
    for host in cfg["summary_hosts"]:
        if not all(k in host for k in ("label", "url", "model")):
            raise SystemExit(
                "config: summary_hosts entries must have label, url, and model keys"
            )
    cfg["gh_owner"] = cfg.get("gh_owner")
    cfg["project_map"] = cfg.get("project_map", DEFAULT_MAP)
    cfg["email_senders"] = os.path.join(
        cfg["export_home"], "email-inbox", "email-senders.json"
    )
    cfg["media_window_ms"] = cfg.get("media_window_ms", MEDIA_WINDOW_MS)
    summary_timeout(True, cfg), summary_timeout(False, cfg), map_tokens(cfg)  # fail fast on bad values

    return cfg


def resolve_search_index(cfg: dict, bots: dict[str, str]) -> str:
    """Return absolute path to the search‑index.db file."""
    if cfg["search_index"]:
        return os.path.expanduser(cfg["search_index"])

    # Verify all bot dirs share a common <P>/agents/<id> layout
    candidate_parents = set()
    for bot_dir in bots.values():
        parent = os.path.dirname(bot_dir)          # should be <id>
        grandparent = os.path.dirname(parent)      # should be agents
        if os.path.basename(parent) != "agents":
            candidate_parents.add(None)
        candidate_parents.add(grandparent)
    if len(candidate_parents) != 1 or None in candidate_parents:
        raise SystemExit(
            "config: search_index is required when bot directories are not under one agents/ parent"
        )
    return os.path.join(list(candidate_parents)[0], "search-index.db")


def previous_state(out_dir: str, bot: str) -> dict:
    """Read manifest and previous digest for a bot."""
    manifest_path = os.path.join(out_dir, bot, "manifest.json")
    if not os.path.exists(manifest_path):
        return {"exists": False, "last_timestamp_ms": 0, "digest": None}
    with open(manifest_path, "r", encoding="utf-8") as f:
        manifest = json.load(f)
    digest_path = os.path.join(out_dir, bot, "chat_digest.md")
    digest_bytes = None
    if os.path.exists(digest_path):
        with open(digest_path, "rb") as f:
            digest_bytes = f.read()
    return {
        "exists": True,
        "last_timestamp_ms": manifest.get("last_timestamp_ms", 0),
        "digest": digest_bytes,
    }


@dataclass
class V2Result:
    bot_files: dict          # bot -> {"chat_digest.md": bytes}
    bot_meta: dict           # bot -> {"last_timestamp_ms": int, "carried_forward": bool}
    account_files: dict      # relpath -> bytes (projects/*.md, project-map.json, model-usage/*.csv, email/*)
    box_files: dict          # absolute path -> bytes, written outside --out (full email index)
    calls: int
    stale: list              # project slugs whose summary is stale or unavailable


# --------------------------------------------------------------------------- #
# Helper sections
# --------------------------------------------------------------------------- #


def _scan(
    messages: List[dict],
    media: List[dict],
    gh_owner: str | None,
    projects: List[dict],
) -> Tuple[
    List[dict],               # kept_messages
    Dict[str, set],           # seen_prs per slug
    set,                      # other_links (owner,repo,pr)
    int,                      # watermark
]:
    kept_messages: List[dict] = []
    seen_prs: Dict[str, set] = {}
    other_links: set = set()
    watermark = 0

    for msg in messages:
        text = apply_line_drop(msg["body"])[0]
        slugs, kept = classify(text, projects, gh_owner)

        msg_dict = {
            "id": msg["id"],
            "agent_id": msg["agent_id"],
            "timestamp_ms": msg["timestamp_ms"],
            "role": msg["role"],
            "text": text,
            "projects": slugs if kept else [],
            "kept": kept,
            "date": ny_date(msg["timestamp_ms"]),
            "cap": len(msg["body"]) == 20000,
        }

        if kept:
            kept_messages.append(msg_dict)

        # explicit links
        explicit = explicit_links(text, projects, gh_owner)
        for slug, prs in explicit.items():
            seen_prs.setdefault(slug, set()).update(prs)

        # other links (non‑explicit) for kept messages only
        if kept:
            for owner, repo, pr in find_links(text):
                is_explicit = any(
                    slug in explicit and pr in explicit[slug] for slug in slugs
                )
                if not is_explicit:
                    other_links.add((owner, repo, pr))

        watermark = max(watermark, msg["timestamp_ms"])

    return kept_messages, seen_prs, other_links, watermark


def _map_reduce(
    kept_messages: List[dict],
    projects: List[dict],
    gh_owner: str | None,
    client: SummaryClient,
    cache: SummaryCache,
    agent_to_bot: Dict[str, str],
    stop_check: Callable[[], bool] | None,
    limit: int | None = None,
    on_bot_done: Callable[[str, list, list], None] | None = None,
) -> Tuple[
    Dict[str, List[Tuple[Any, Any]]],   # project_facts
    Dict[str, List[Tuple[str, Any, Any]]],  # bot_facts keyed by bot name
    List[Any],                           # usage rows from map/reduce
    Dict[str, dict | None],                # slug -> summary (or None)
    List[str],                             # stale slugs
]:
    order = [p["slug"] for p in projects] + ["unassigned"]
    bot_facts: Dict[str, List[Tuple[str, Any, Any]]] = {bot: [] for bot in agent_to_bot.values()}
    slug_summaries: Dict[str, dict | None] = {}
    stale: List[str] = []

    # ---------- MAP (agent-major) ----------
    # Agent order: agent ids in agent_to_bot insertion order first, then any
    # other agent ids in order of first appearance in kept_messages.
    agents_order: List[str] = list(agent_to_bot.keys())
    seen_agents = set(agents_order)
    for m in kept_messages:
        aid = m["agent_id"]
        if aid not in seen_agents:
            seen_agents.add(aid)
            agents_order.append(aid)

    bot_agent_total: Dict[str, int] = {}
    for aid, bot in agent_to_bot.items():
        bot_agent_total[bot] = bot_agent_total.get(bot, 0) + 1
    bot_agent_done: Dict[str, int] = {}

    # Map results per (slug, agent_id); project_facts/usage_rows are rebuilt
    # afterwards in the original slug-major order.
    side: Dict[Tuple[str, str], List[Tuple[List[Any], Any]]] = {}

    for agent_id in agents_order:
        for slug in order:
            group = [
                m for m in kept_messages
                if m["agent_id"] == agent_id and slug in m["projects"]
            ]
            if not group:
                continue
            group.sort(key=lambda x: (x["timestamp_ms"], x["id"]))
            items = [
                {
                    "id": m["id"],
                    "text": m["text"],
                    "body_hash": sha256(m["text"].encode()).hexdigest(),
                    "role": m["role"],
                    "date": m["date"],
                    "cap": m["cap"],
                }
                for m in group
            ]
            overhead = len(map_prompt(slug, []))
            chunks = pack_chunks(items, overhead, limit)

            for chunk in chunks:
                if stop_check and stop_check():
                    raise StopReached
                res = run_map(client, cache, "chat", slug, chunk)
                if res is None:
                    stale.append(slug)
                    continue
                facts, host_info = res
                side.setdefault((slug, agent_id), []).append(
                    (
                        facts,
                        summary_row(
                            max(item["date"] for item in chunk),
                            slug,
                            "project-summary",
                            host_info["model"],
                            host_info["label"],
                        ),
                    )
                )

                if agent_id in agent_to_bot:
                    bot = agent_to_bot[agent_id]
                    for fact in facts:
                        bot_facts[bot].append((slug, fact[0], fact[1]))

        # An agent that belongs to a bot is done once all its slugs are mapped.
        if on_bot_done is not None and agent_id in agent_to_bot:
            bot = agent_to_bot[agent_id]
            bot_agent_done[bot] = bot_agent_done.get(bot, 0) + 1
            if bot_agent_done[bot] == bot_agent_total[bot]:
                on_bot_done(bot, list(bot_facts[bot]), sorted(set(stale)))

    # ---------- rebuild project_facts / usage_rows in the original order ----------
    project_facts: Dict[str, List[Tuple[Any, Any]]] = {slug: [] for slug in order}
    usage_rows: List[Any] = []
    for slug in order:
        groups_order: List[str] = []
        for m in kept_messages:
            if slug in m["projects"] and m["agent_id"] not in groups_order:
                groups_order.append(m["agent_id"])
        for agent_id in groups_order:
            for facts, row in side.get((slug, agent_id), []):
                project_facts[slug].extend(facts)
                usage_rows.append(row)

    # ---------- REDUCE ----------
    for slug in order:
        if not any(m for m in kept_messages if slug in m["projects"]):
            continue
        if slug in stale:
            slug_summaries[slug] = None
            continue

        bodies = {
            m["id"]: m["text"]
            for m in kept_messages
            if slug in m["projects"]
        }
        if stop_check and stop_check():
            raise StopReached
        res = run_reduce(client, cache, "chat", slug, project_facts[slug], bodies, limit)
        if res is None:
            stale.append(slug)
            slug_summaries[slug] = None
            continue
        summary, host_info = res
        if host_info is not None:
            summary = dict(summary, model=host_info["model"], host=host_info["label"])
            max_date = max(
                ny_date(m["timestamp_ms"])
                for m in kept_messages
                if slug in m["projects"]
            )
            usage_rows.append(
                summary_row(
                    max_date,
                    slug,
                    "project-summary",
                    host_info["model"],
                    host_info["label"],
                )
            )
        else:
            summary = None
        slug_summaries[slug] = summary

    # Remove duplicates from stale (may have been added twice)
    stale = sorted(set(stale) - {"unassigned"})
    return project_facts, bot_facts, usage_rows, slug_summaries, stale


def _email(
    cfg: dict,
    account: str,
    client: SummaryClient,
    cache: SummaryCache,
    projects: List[dict],
    gh_owner: str | None,
    stop_check: Callable[[], bool] | None = None,
    map_limit: int | None = None,
) -> Tuple[
    List[Any],                     # email usage rows
    dict,                          # result dict from digest_email
    bytes,                         # index csv bytes
    bytes,                         # vip json bytes
    dict,                          # box_files entry (path->bytes) or {}
]:
    inbox = os.path.join(cfg["export_home"], "email-inbox", account)
    records = load_inbox(inbox)
    senders = {}
    if os.path.exists(cfg["email_senders"]):
        senders = load_senders(cfg["email_senders"]).get("senders", {})
    senders_meta = {
        k: {"label": v.get("label", k), "vip": bool(v.get("vip"))}
        for k, v in senders.items()
    }

    if records:
        try:  # the catch-up's hard stop (§11) also bounds the email model calls
            result = digest_email(records, projects, gh_owner, client, cache, stop_check=stop_check, map_tokens=map_limit)
        except EmailStopReached:
            raise StopReached
    else:
        result = {"by_project": {}, "usage": [], "assignment": {}, "calls_failed": 0}

    email_usage = result["usage"]
    index_bytes = index_csv(index_rows(records, result["assignment"]))
    box_entry = {}
    if records:
        box_entry[inbox + "/email-index.csv"] = index_bytes

    vip_bytes = vip_senders_json(senders)

    digest_bytes = render_email_digest(result, records, senders_meta).encode("utf-8")
    return email_usage, result, index_bytes, vip_bytes, box_entry, digest_bytes


def _usage_and_projects(
    usage_rows: List[Any],
    email_usage: List[Any],
    kept_messages: List[dict],
    media: List[dict],
    cfg: dict,
    projects: List[dict],
    gh_owner: str | None,
    seen_prs: Dict[str, set],
    other_links: set,
    slug_summaries: Dict[str, dict | None],
    out_dir: str,
    account_files: dict,
) -> Tuple[List[Any], List[str]]:
    """Combine usage rows, write CSVs, render project files."""
    # combine usage rows
    with_body = [dict(m, body=m["text"]) for m in kept_messages]
    usage = usage_rows + email_usage + chat_rows(
        [m for m in with_body if m["kept"]]
    ) + image_rows(media, with_body, cfg["media_window_ms"])

    records = merge_rows(usage)
    account_files.update(write_csvs(records))

    # Render project files (including unassigned)
    stale_slugs: List[str] = []

    # Helper to read previous content if any
    def _prev(path: str) -> str | None:
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                return f.read()
        return None

    # Build meta per slug
    for proj in projects:
        slug = proj["slug"]
        ids = {m["id"] for m in kept_messages if slug in m["projects"]}
        ts_vals = [m["timestamp_ms"] for m in kept_messages if slug in m["projects"]]
        meta = {
            "ids": ids,
            "min_ts": min(ts_vals) if ts_vals else None,
            "max_ts": max(ts_vals) if ts_vals else None,
            "gh_owner": gh_owner,
            "repo": proj["repo"],
            "prs": sorted(seen_prs.get(slug, set())),
        }
        prev = _prev(os.path.join(out_dir, "projects", f"{slug}.md"))
        account_files[f"projects/{slug}.md"] = render_project(
            slug,
            slug_summaries.get(slug),
            meta,
            project_rows(records, slug),
            prev,
        ).encode()

    # Unassigned
    unassigned_ids = {m["id"] for m in kept_messages if not m["projects"]}
    unassigned_ts = [m["timestamp_ms"] for m in kept_messages if not m["projects"]]
    unassigned_meta = {
        "ids": unassigned_ids,
        "min_ts": min(unassigned_ts) if unassigned_ts else None,
        "max_ts": max(unassigned_ts) if unassigned_ts else None,
        "gh_owner": gh_owner,
        "repo": None,
        "prs": sorted(other_links),
    }
    # image count for unassigned (model == "GrokBot-unknown")
    image_count = sum(
        1
        for r in records
        if getattr(r, "project", None) == "unassigned"
        and getattr(r, "model", None) == "GrokBot-unknown"
    )
    prev_unassigned = _prev(os.path.join(out_dir, "projects", "unassigned.md"))
    account_files["projects/unassigned.md"] = render_unassigned(
        slug_summaries.get("unassigned"),
        unassigned_meta,
        sorted(other_links),
        image_count,
        project_rows(records, "unassigned"),
        prev_unassigned,
    ).encode()

    # Project map
    account_files["project-map.json"] = render_project_map(projects, gh_owner)

    return usage, stale_slugs


def bot_digest_one(
    bot_name: str,
    facts: List[Tuple[str, Any, Any]],
    failed: List[str],
    db_ok: bool,
    prev: dict,
    watermark: int,
) -> Tuple[dict, dict]:
    """Render the chat digest for ONE bot.

    Returns ({"chat_digest.md": bytes}, {"last_timestamp_ms": int,
    "carried_forward": bool}).  Pure: no carry-forward side effects.
    """
    if not db_ok:
        if prev["exists"] and prev["digest"] is not None:
            digest = prev["digest"]
            carried = True
            last_ts = prev["last_timestamp_ms"]
        else:
            digest = render_bot_digest(bot_name, [], None, "chat index unreadable").encode()
            carried = False
            last_ts = prev["last_timestamp_ms"]
    else:
        reason = None
        if not facts:
            reason = "no kept messages"
        elif any(slug in failed for slug, _, _ in facts):
            reason = "summary calls did not finish"

        if reason == "summary calls did not finish" and prev["digest"] is not None:
            digest = prev["digest"]
        else:
            # summary argument is None here; render_bot_digest will handle it
            digest = render_bot_digest(bot_name, facts, None, reason).encode()
        carried = False
        last_ts = watermark

    return {"chat_digest.md": digest}, {"last_timestamp_ms": last_ts, "carried_forward": carried}


def _bot_digests(
    bots: dict[str, str],
    out_dir: str,
    db_ok: bool,
    bot_facts: Dict[str, List[Tuple[str, Any, Any]]],
    failed: List[str],
    watermark: int,
    previous_state_fn: Callable[[str, str], dict],
    account_files: dict,
) -> Tuple[dict, dict]:
    """Create per‑bot digest files and meta, handling carry‑forward."""
    bot_files: dict = {}
    bot_meta: dict = {}

    # Helper to copy existing files when carrying forward
    def _carry_forward():
        patterns = [
            os.path.join(out_dir, "projects", "*.md"),
            os.path.join(out_dir, "project-map.json"),
            os.path.join(out_dir, "model-usage", "*.csv"),
        ]
        for pat in patterns:
            for src in glob.glob(pat):
                rel = os.path.relpath(src, out_dir)
                with open(src, "rb") as f:
                    account_files[rel] = f.read()

    for bot_name, bot_dir in bots.items():
        prev = previous_state_fn(out_dir, bot_name)
        files, meta = bot_digest_one(
            bot_name, bot_facts.get(bot_name, []), failed, db_ok, prev, watermark
        )
        if not db_ok and prev["exists"] and prev["digest"] is not None:
            _carry_forward()
        bot_files[bot_name] = files
        bot_meta[bot_name] = meta

    return bot_files, bot_meta


def zip_size(files: dict[str, bytes]) -> int:
    """Return size of an in‑memory zip of the supplied files."""
    import zipfile
    from io import BytesIO

    buf = BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for rel, data in files.items():
            zf.writestr(rel, data)
    return len(buf.getvalue())


def build_v2(
    bots: dict[str, str],
    cfg: dict,
    out_dir: str,
    account: str,
    *,
    catch_up: bool,
    stop_check: Callable[[], bool] | None = None,
    deadline: float | None = None,
    client: SummaryClient | None = None,
    now: datetime | None = None,
    log: Callable[[str], None] | None = None,
    on_bot_done: Callable[[str, dict, dict], None] | None = None,
) -> V2Result:
    """Main entry point – orchestrates the export pipeline."""
    if log is None:
        import sys

        log = lambda msg: print(msg, file=sys.stderr)

    now = now or datetime.now(timezone.utc)
    projects = load_project_map(cfg["project_map"])
    gh_owner = cfg["gh_owner"]

    # Initialise client & cache
    map_limit = map_tokens(cfg)
    if deadline is None and not catch_up:
        deadline = time.monotonic() + SUMMARY_BUDGET_S
    client = client or SummaryClient(
        cfg["summary_hosts"],
        timeout=summary_timeout(catch_up, cfg),
        deadline=deadline,
    )
    cache = SummaryCache(os.path.join(cfg["export_home"], "summary-cache"))

    # ------------------------------------------------------------------- #
    # Snapshot DB
    # ------------------------------------------------------------------- #
    tmpdir = tempfile.mkdtemp(prefix="box-export-db.")
    copy_path = os.path.join(tmpdir, "index.db")
    db_ok = False
    try:
        # resolve_search_index may raise SystemExit – let it propagate
        index_path = resolve_search_index(cfg, bots)
        snapshot_db(index_path, copy_path)
        messages = read_messages(copy_path)
        media = read_media(copy_path)
        db_ok = True
    except (sqlite3.Error, OSError, SystemExit) as e:
        # SystemExit is re‑raised automatically; other errors mean unreadable DB
        if isinstance(e, SystemExit):
            raise
        messages = []
        media = []
        db_ok = False
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)

    # Mapping from agent id (basename of bot dir) to bot name
    agent_to_bot = {
        os.path.basename(os.path.normpath(d)): name for name, d in bots.items()
    }

    # ------------------------------------------------------------------- #
    # Scan messages
    # ------------------------------------------------------------------- #
    kept_messages, seen_prs, other_links, watermark = _scan(messages, media, gh_owner, projects)

    # ------------------------------------------------------------------- #
    # Map / Reduce
    # ------------------------------------------------------------------- #
    def _emit_bot(bot_name: str, facts: list, stale_now: list) -> None:
        prev = previous_state(out_dir, bot_name)
        files, meta = bot_digest_one(bot_name, facts, stale_now, True, prev, watermark)
        on_bot_done(bot_name, files, meta)

    project_facts, bot_facts, map_usage, slug_summaries, stale = _map_reduce(
        kept_messages,
        projects,
        gh_owner,
        client,
        cache,
        agent_to_bot,
        stop_check,
        map_limit,
        _emit_bot if (on_bot_done is not None and db_ok) else None,
    )

    # ------------------------------------------------------------------- #
    # Email processing (must happen before usage CSVs)
    # ------------------------------------------------------------------- #
    email_usage, email_result, email_index_bytes, vip_bytes, email_box_entry, email_digest_bytes = _email(
        cfg, account, client, cache, projects, gh_owner, stop_check, map_limit
    )

    # ------------------------------------------------------------------- #
    # Usage rows + project files
    # ------------------------------------------------------------------- #
    account_files: dict = {}
    usage_rows, _ = _usage_and_projects(
        map_usage,
        email_usage,
        kept_messages,
        media,
        cfg,
        projects,
        gh_owner,
        seen_prs,
        other_links,
        slug_summaries,
        out_dir,
        account_files,
    )
    # Add email specific files
    account_files["email/email-index.csv"] = email_index_bytes
    account_files["email/email-digest.md"] = email_digest_bytes
    account_files["email/vip-senders.json"] = vip_bytes

    # ------------------------------------------------------------------- #
    # Bot digests
    # ------------------------------------------------------------------- #
    bot_files, bot_meta = _bot_digests(
        bots,
        out_dir,
        db_ok,
        bot_facts,
        stale,
        watermark,
        previous_state,
        account_files,
    )

    # ------------------------------------------------------------------- #
    # Assemble result
    # ------------------------------------------------------------------- #
    box_files = {}
    if email_box_entry:
        box_files.update(email_box_entry)

    return V2Result(
        bot_files=bot_files,
        bot_meta=bot_meta,
        account_files=account_files,
        box_files=box_files,
        calls=client.calls,
        stale=stale,
    )
