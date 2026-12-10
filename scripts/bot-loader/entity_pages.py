"""Entity pages for the gbrain schema pack.

Reads only ``profile.json`` and ``routines.json`` (name and schedule only), the
``summary_hosts`` config and the project map.  Never reads memory, notes, skills,
prompts or urls.
"""

import json
import os
import re

from line_drop import apply_line_drop

TYPE_DIRS = {"bot": "bots", "machine": "machines", "model": "models",
             "routine": "routines", "repo": "repos"}

ALLOWED_FIELDS = {
    "bot": ["role", "routines"],
    "machine": ["kind"],
    "model": ["host"],
    "routine": ["schedule", "bot"],
    "repo": ["project"],
}

MACHINE_KINDS = frozenset({"computer", "server", "printer", "network-gear"})

SKIPPED_TYPES = {
    "trip": "no_structured_source",
    "vehicle": "no_structured_source",
    "rental": "no_structured_source",
    "game": "no_structured_source",
    "subscription": "no_structured_source",
    "storage": "no_structured_source",
    "study": "no_structured_source",
    "person-family": "no_structured_source",
}

FINANCE_RE = re.compile(
    r"\b(?:cfo|finance|financial|portfolio|brokerage|holdings?|investments?)\b", re.I)

EXTRA_PRIVACY = [
    re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])"),        # IPv4
    re.compile(r"\b(?:[0-9A-Fa-f]{1,4}:){3,7}[0-9A-Fa-f]{1,4}\b"),   # IPv6
    re.compile(r"\.ts\.net\b", re.I),                                  # tailnet
    re.compile(r"\btail[0-9a-f]{4,}\b", re.I),
    re.compile(r"\b(?:dob|d\.o\.b\.|born|birth\s*day|birthdate|date of birth)\b", re.I),
]

_NON_SLUG_RE = re.compile(r"[^a-z0-9]+")
_MODEL_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]*")
_PROJECT_SLUG_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
_REPO_RE = re.compile(r"[A-Za-z0-9._-]{1,100}")
_LABEL_BAD = frozenset(".:/@\\ ")


def entity_slug(value):
    """Return a filesystem-safe slug for *value*, or None."""
    if not isinstance(value, str):
        return None
    slug = _NON_SLUG_RE.sub("-", value.lower()).strip("-")
    slug = slug[:64].rstrip("-")
    return slug or None


def privacy_filter(text):
    """Drop sensitive lines; returns (filtered_text, dropped_line_count)."""
    kept, dropped = apply_line_drop(text)
    out = []
    extra = 0
    for line in kept.splitlines(keepends=True):
        if any(pattern.search(line) for pattern in EXTRA_PRIVACY):
            extra += 1
            continue
        out.append(line)
    return "".join(out), len(dropped) + extra


def clean_value(value, max_len=200):
    """Return *value* stripped, or None when it is not a safe single line."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or len(text) > max_len or "\r" in text or "\n" in text:
        return None
    if privacy_filter(text)[1] > 0:
        return None
    return text


def safe_label(value):
    """Return a bare short machine label, or None."""
    text = clean_value(value, 64)
    if text is None:
        return None
    if any(ch in text for ch in _LABEL_BAD):
        return None
    return text


def safe_model_id(value):
    """Return a model identifier, or None."""
    text = clean_value(value, 100)
    if text is None:
        return None
    if not _MODEL_ID_RE.fullmatch(text):
        return None
    if "/" in text or "@" in text:
        return None
    return text


def _member_path(root, name):
    if not isinstance(root, str):
        return None
    return os.path.join(root, name)


def _read_json_file(path):
    """Parse *path* as JSON, or return None on any problem."""
    try:
        if not isinstance(path, str) or not path:
            return None
        if not os.path.isfile(path):
            return None
        if os.path.islink(path) or os.path.islink(os.path.dirname(path)):
            return None
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except Exception:
        return None


def load_profile(root):
    """Return the bot profile dict, or {} when unavailable."""
    data = _read_json_file(_member_path(root, "profile.json"))
    return data if isinstance(data, dict) else {}


def load_routines(root):
    """Return [(name, schedule), ...] in file order; never reads "prompt"."""
    data = _read_json_file(_member_path(root, "routines.json"))
    if not isinstance(data, list):
        return []
    out = []
    for item in data:
        if not isinstance(item, dict):
            continue
        name = clean_value(item.get("name"))
        schedule = clean_value(item.get("schedule"))
        if name is None or schedule is None:
            continue
        out.append((name, schedule))
    return out


def is_profile_only(bot_id, profile, profile_only):
    """True when a bot must be described by its profile alone."""
    if bot_id in (profile_only or ()):
        return True
    if not isinstance(profile, dict):
        return False
    for key in ("title", "description"):
        value = profile.get(key)
        if isinstance(value, str) and FINANCE_RE.search(value):
            return True
    return False


def yaml_str(value):
    """A JSON string is a valid YAML scalar."""
    return json.dumps(value, ensure_ascii=False)


def render_page(page_type, title, fields, body):
    """Render one markdown page with YAML frontmatter."""
    fields = fields if isinstance(fields, dict) else {}
    lines = ["---", "type: %s" % page_type, "title: %s" % yaml_str(title)]
    for key in ALLOWED_FIELDS.get(page_type, []):
        value = fields.get(key)
        if isinstance(value, str):
            if value:
                lines.append("%s: %s" % (key, yaml_str(value)))
        elif isinstance(value, list) and value:
            lines.append("%s:" % key)
            for item in value:
                lines.append("  - %s" % yaml_str(item))
    lines.append("---")
    lines.append("")
    lines.append("# %s" % title)
    lines.append("")
    text = "\n".join(lines) + "\n"
    if body:
        text += body + "\n"
    return text


def _summary_hosts(cfg):
    hosts = cfg.get("summary_hosts") or []
    return hosts if isinstance(hosts, list) else []


def _project_refs(cfg):
    """Return {repo: [project ref, ...]} from the project map, or {}."""
    path = cfg.get("project_map")
    if not isinstance(path, str) or not path or not os.path.isfile(path):
        return {}
    data = _read_json_file(path)
    projects = data.get("projects") if isinstance(data, dict) else None
    if not isinstance(projects, list):
        return {}
    refs = {}
    for item in projects:
        if not isinstance(item, dict):
            continue
        slug = item.get("slug")
        repo = item.get("repo")
        if not isinstance(slug, str) or not _PROJECT_SLUG_RE.fullmatch(slug):
            continue
        if not isinstance(repo, str) or not _REPO_RE.fullmatch(repo):
            continue
        found = refs.setdefault(repo, [])
        ref = "projects/%s" % slug
        if ref not in found:
            found.append(ref)
    return refs


def build_entity_pages(bots, cfg, profile_only=()):
    """Build the entity page tree; returns (pages, report)."""
    bots = bots if isinstance(bots, dict) else {}
    cfg = cfg if isinstance(cfg, dict) else {}
    only = set(profile_only or ())
    bot_ids = set(bots)
    report = {
        "written": {page_type: 0 for page_type in TYPE_DIRS},
        "skipped": dict(SKIPPED_TYPES),
        "dropped_pages": 0,
        "collisions": 0,
    }
    entries = []
    used_routine_slugs = set()

    # 1. Bots; routine pages are filtered before the bot page is rendered.
    for bot_id in sorted(bots):
        root = bots[bot_id]
        profile = load_profile(root)
        title = clean_value(profile.get("name"), 120) or bot_id
        role = clean_value(profile.get("title"), 120)
        po = is_profile_only(bot_id, profile, only)
        routine_refs = []
        if not po:
            for name, schedule in load_routines(root):
                rslug = entity_slug(bot_id + "-" + name)
                if rslug is None or rslug in used_routine_slugs:
                    continue
                used_routine_slugs.add(rslug)
                text = render_page("routine", name,
                                   {"schedule": schedule, "bot": "bots/" + bot_id}, "")
                filtered, dropped = privacy_filter(text)
                if dropped:
                    report["dropped_pages"] += 1
                    continue
                entries.append(("routines/%s.md" % rslug, "routine", filtered))
                routine_refs.append(rslug)
        fields = {"role": role}
        if routine_refs:
            fields["routines"] = ["routines/%s" % slug for slug in routine_refs]
        if po:
            body = "_Profile-level facts only._"
        else:
            body = clean_value(profile.get("description"), 1000) or ""
        entries.append(("bots/%s.md" % bot_id, "bot",
                        render_page("bot", title, fields, body)))

    # 2. Machines and models from the summary hosts config (never "url").
    model_refs = {}
    machine_slugs = set()
    for entry in _summary_hosts(cfg):
        if not isinstance(entry, dict):
            continue
        label = safe_label(entry.get("label"))
        model = safe_model_id(entry.get("model"))
        found = model_refs.setdefault(model, []) if model is not None else []
        slug = entity_slug(label) if label is not None else None
        if slug and slug not in machine_slugs:
            machine_slugs.add(slug)
            entries.append(("machines/%s.md" % slug, "machine",
                            render_page("machine", label, {}, "")))
        if slug and "machines/%s" % slug not in found:
            found.append("machines/%s" % slug)
    for model in sorted(model_refs):
        mslug = entity_slug(model)
        if not mslug:
            continue
        refs = sorted(set(model_refs[model]))
        fields = {}
        if len(refs) == 1:
            fields["host"] = refs[0]
        elif refs:
            fields["host"] = refs
        entries.append(("models/%s.md" % mslug, "model",
                        render_page("model", model, fields, "")))

    # 3. Repos from the project map.
    repo_projects = _project_refs(cfg)
    for repo in sorted(repo_projects):
        rslug = entity_slug(repo)
        if not rslug:
            continue
        refs = sorted(set(repo_projects[repo]))
        fields = {}
        if len(refs) == 1:
            fields["project"] = refs[0]
        elif refs:
            fields["project"] = refs
        entries.append(("repos/%s.md" % rslug, "repo",
                        render_page("repo", repo, fields, "")))

    # 4. Collisions: any page whose first path segment is a bot id is dropped.
    kept = []
    for entry in entries:
        if entry[0].split("/", 1)[0] in bot_ids:
            report["collisions"] += 1
            continue
        kept.append(entry)

    # 5. Privacy pass (fail closed); routine pages are already clean, so this
    #    second pass over them drops nothing.
    pages = {}
    for path, page_type, text in kept:
        filtered, dropped = privacy_filter(text)
        if dropped:
            report["dropped_pages"] += 1
            continue
        pages[path] = filtered.encode("utf-8")
        report["written"][page_type] = report["written"].get(page_type, 0) + 1
    return pages, report


def summary_lines(report):
    """One-line summaries for the loader log."""
    report = report if isinstance(report, dict) else {}
    written = report.get("written") or {}
    skipped = report.get("skipped") or {}
    lines = []
    for page_type in TYPE_DIRS:
        lines.append("entities type=%s written=%d" % (page_type, written.get(page_type, 0)))
    for name in sorted(skipped):
        lines.append("entities type=%s skipped=%s" % (name, skipped[name]))
    lines.append("entities dropped_pages=%d collisions=%d"
                 % (report.get("dropped_pages", 0), report.get("collisions", 0)))
    return lines
