import re
from datetime import datetime
from zoneinfo import ZoneInfo

from line_drop import apply_line_drop
from model_usage import ModelUsageRecord


def ny_stamp_ms(ms: int) -> str:
    d = datetime.fromtimestamp(ms / 1000, tz=ZoneInfo("America/New_York"))
    z = d.strftime("%z")
    return d.strftime("%Y-%m-%dT%H:%M:%S") + z[:3] + ":" + z[3:]


def ny_date_ms(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=ZoneInfo("America/New_York")).strftime(
        "%Y-%m-%d"
    )


def repo_links(gh_owner: str, repo: str, prs: list[int]) -> str:
    if not repo or not gh_owner or not prs:
        return "- none"
    base = f"https://github.com/{gh_owner}/{repo}"
    links = [f"[#{pr}](%s/pull/{pr})" % base for pr in prs]
    return f"- [{gh_owner}/{repo}]({base}) — {', '.join(links)}"


def _summary_lines(summary: dict | None) -> list[str]:
    if summary is None:
        goal_text = "_summary unavailable_"
        decisions_text = ["- _none recorded_"]
        state_text = "_summary unavailable_"
        model = "none"
        host = ""
    else:
        goal_text = summary["goal"][1] if summary["goal"] else "_summary unavailable_"
        decisions_text = [
            f"- {text} (ids {', '.join(map(str, ids))})" for ids, text in summary["decisions"]
        ]
        if not decisions_text:
            decisions_text = ["- _none recorded_"]
        state_text = summary["state"][1] if summary["state"] else "_summary unavailable_"
        model = summary["model"] or "none"
        host = summary["host"] or ""
    
    lines = [
        f"**Model:** {model} ({host})",
        f"**Goal:** {goal_text}{' (ids ' + ', '.join(map(str, summary['goal'][0])) + ')' if summary and summary['goal'] else ''}",
        "**Decisions:**",
        *decisions_text,
        f"**Current state:** {state_text}{' (ids ' + ', '.join(map(str, summary['state'][0])) + ')' if summary and summary['state'] else ''}"
    ]
    
    return lines


def render_project(
    slug: str,
    summary: dict | None,
    meta: dict,
    usage_rows: list,
    previous_text: str | None,
) -> str:
    meta = {
        "ids": set(meta.get("ids", [])),
        "min_ts": meta.get("min_ts"),
        "max_ts": meta.get("max_ts"),
        "gh_owner": meta.get("gh_owner"),
        "repo": meta.get("repo"),
        "prs": meta.get("prs", [])
    }
    
    if summary is None and previous_text:
        if "**Stale:** true" in previous_text:
            return previous_text
        lines = previous_text.splitlines()
        lines.insert(1, "**Stale:** true")
        lines.insert(2, "")
        return "\n".join(lines) + "\n"
    elif summary is None:
        summary = {"goal": None, "decisions": [], "state": None, "model": None, "host": None}

    lines = _summary_lines(summary)
    
    gh_owner = meta["gh_owner"]
    repo = meta["repo"]
    prs = meta["prs"]
    min_ts = meta["min_ts"]
    max_ts = meta["max_ts"]

    repo_line = repo_links(gh_owner, repo, prs)
    
    usage_table = "| date | piece | model | ran_where | source |\n|---|---|---|---|---|\n"
    if not usage_rows:
        usage_table += "| none | | | | |\n"
    else:
        for row in usage_rows:
            usage_table += f"| {row.date} | {row.piece} | {row.model} | {row.ran_where} | {row.source} |\n"

    text = f"""# {slug}

{chr(10).join(lines)}
**Repos & PRs:**
{repo_line}
**Source chat range:** {ny_date_ms(min_ts) if min_ts is not None else 'none'} – {ny_date_ms(max_ts) if max_ts is not None else 'none'}
**As of:** {ny_stamp_ms(max_ts) if max_ts is not None else 'none'}
**Digest:** {len(meta['ids'])} message ids
**Model usage:**
{usage_table}"""

    return apply_line_drop(text)[0] + "\n"


def render_unassigned(
    summary: dict | None,
    meta: dict,
    other_links: list[tuple[str, str, int]],
    image_count: int,
    usage_rows: list,
    previous_text: str | None,
) -> str:
    meta = {
        "ids": set(meta.get("ids", [])),
        "min_ts": meta.get("min_ts"),
        "max_ts": meta.get("max_ts"),
        "gh_owner": meta.get("gh_owner"),
        "repo": meta.get("repo"),
        "prs": meta.get("prs", [])
    }
    
    if summary is None and previous_text:
        if "**Stale:** true" in previous_text:
            return previous_text
        lines = previous_text.splitlines()
        lines.insert(1, "**Stale:** true")
        lines.insert(2, "")
        return "\n".join(lines) + "\n"
    elif summary is None:
        summary = {"goal": None, "decisions": [], "state": None, "model": None, "host": None}

    lines = _summary_lines(summary)
    
    gh_owner = meta["gh_owner"]
    repo = meta["repo"]
    prs = meta["prs"]
    min_ts = meta["min_ts"]
    max_ts = meta["max_ts"]

    repo_line = repo_links(gh_owner, repo, prs)
    
    usage_table = "| date | piece | model | ran_where | source |\n|---|---|---|---|---|\n"
    if not usage_rows:
        usage_table += "| none | | | | |\n"
    else:
        for row in usage_rows:
            usage_table += f"| {row.date} | {row.piece} | {row.model} | {row.ran_where} | {row.source} |\n"

    other_links_str = [
        f"- [{owner}/{repo}#{pr}](https://github.com/{owner}/{repo}/pull/{pr})"
        for owner, repo, pr in sorted(other_links)
    ]
    if not other_links_str:
        other_links_str = ["- none"]

    text = f"""# unassigned

{chr(10).join(lines)}
**Repos & PRs:**
{repo_line}
**Other repos & PRs:**
{chr(10).join(other_links_str)}

**Images not mapped to a project:** {image_count}
**Source chat range:** {ny_date_ms(min_ts) if min_ts is not None else 'none'} – {ny_date_ms(max_ts) if max_ts is not None else 'none'}
**As of:** {ny_stamp_ms(max_ts) if max_ts is not None else 'none'}
**Digest:** {len(meta['ids'])} message ids
**Model usage:**
{usage_table}"""

    return apply_line_drop(text)[0] + "\n"


def render_bot_digest(
    bot: str, facts: list[tuple[str, tuple, str]], meta: dict | None, reason: str | None
) -> str:
    if reason is not None:
        return f"# Chat digest: {bot}\n\n_No digest: {reason}._\n"

    if not facts:
        reason = "no kept messages"
        return f"# Chat digest: {bot}\n\n_No digest: {reason}._\n"

    min_ts = meta.get("min_ts") if meta else None
    max_ts = meta.get("max_ts") if meta else None

    # Deduplicate facts
    seen = set()
    unique_facts = []
    for project, ids, fact in facts:
        key = (project, ids, fact)
        if key not in seen:
            seen.add(key)
            unique_facts.append((project, ids, fact))

    grouped_facts = {}
    for project, ids, fact in unique_facts:
        if project not in grouped_facts:
            grouped_facts[project] = []
        grouped_facts[project].append((ids, fact))

    lines = [
        f"# Chat digest: {bot}",
        "",
        "Paraphrased facts from this bot's chats. Each fact cites messages.id values. Not merged into memory.md.",
        "",
        f"**Source chat range:** {ny_date_ms(min_ts) if min_ts is not None else 'none'} – {ny_date_ms(max_ts) if max_ts is not None else 'none'}",
        f"**As of:** {ny_stamp_ms(max_ts) if max_ts is not None else 'none'}",
        ""
    ]

    for project, facts_list in grouped_facts.items():
        lines.append(f"## {project}")
        for ids, fact in facts_list:
            lines.append(f"- id={','.join(map(str, ids))} fact={fact}")
        lines.append("")

    text = "\n".join(lines)
    return apply_line_drop(text)[0] + "\n"


def render_project_map(projects: list[dict], gh_owner: str | None) -> bytes:
    import json

    data = {
        "version": 1,
        "gh_owner": gh_owner,
        "projects": projects,
        "unassigned": {"slug": "unassigned", "rule": "kept messages and links that match no project"},
    }
    return json.dumps(data, indent=2, sort_keys=True).encode("utf-8") + b"\n"
