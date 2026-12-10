"""Public project sources for the gbrain box export (export v2).

Builds plain-markdown pages with YAML frontmatter from configured source
directories, applying deny rules, privacy filtering, and size caps.
"""
from __future__ import annotations

import fnmatch
import glob
import json
import os
import re
import sys
from dataclasses import dataclass
from typing import Any

DEFAULT_CONFIG: str = os.path.join(os.path.dirname(os.path.abspath(__file__)), "public-sources.json")
TEXT_EXTS: tuple[str, ...] = (".md", ".txt")
_GROUP_ORDER: tuple[str, ...] = ("kidbooks", "games", "dev", "travel", "fleet")
_SOURCE_ID_RE: re.Pattern[str] = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")


# ---------------------------------------------------------------------------
# Data class
# ---------------------------------------------------------------------------

@dataclass
class Processed:
    """Result of processing a single source file."""
    text: str | None
    rule: str | None
    lines_dropped: int
    truncated: bool
    redacted: int = 0


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _env_alias(alias: str) -> str:
    """Return the env-var suffix for *alias* (upper-cased, non-alnum -> '_')."""
    return re.sub(r"[^A-Za-z0-9]", "_", alias).upper()


def _rel_path(abs_path: str, base: str) -> str:
    """Return the '/'-separated relative path of *abs_path* under *base*."""
    return os.path.relpath(abs_path, base).replace(os.sep, "/")


def _has_symlink_component(path: str, base: str) -> bool:
    """Return True if any component of *path* under *base* is a symlink."""
    rel = os.path.relpath(path, base)
    if rel == ".":
        return False
    parts = rel.split(os.sep)
    for i in range(1, len(parts)):
        if os.path.islink(os.path.join(base, *parts[:i])):
            return True
    return False


def _fnmatch_ci(rel_path: str, patterns: list[str]) -> bool:
    """Return True if the lower-cased *rel_path* matches any lower-cased *patterns*."""
    lower = rel_path.lower()
    return any(fnmatch.fnmatchcase(lower, p.lower()) for p in patterns)


def _truncate_at_line_boundary(text: str, max_bytes: int) -> tuple[str, bool]:
    """Truncate *text* to at most *max_bytes* UTF-8 bytes at a line boundary."""
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text, False
    truncated = encoded[:max_bytes].decode("utf-8", errors="ignore")
    last_nl = truncated.rfind("\n")
    if last_nl >= 0:
        truncated = truncated[:last_nl + 1]
    else:
        truncated = ""
    return truncated, True


def _doc_title(text: str, file_stem: str, doc_slug: str) -> str:
    """Derive a page title from the first heading, file stem, or slug."""
    import entity_pages
    heading_re = re.compile(r"^#{1,6}\s+(.+)", re.MULTILINE)
    m = heading_re.search(text)
    if m:
        cleaned = entity_pages.clean_value(m.group(1).strip(), max_len=120)
        if cleaned is not None:
            return cleaned
    cleaned = entity_pages.clean_value(file_stem, max_len=120)
    if cleaned is not None:
        return cleaned
    return doc_slug


def _make_doc_slug(rel_path: str) -> str:
    """Derive a doc slug from a relative path (no extension, '/' -> '-')."""
    import entity_pages
    stem = rel_path
    for ext in TEXT_EXTS:
        if stem.endswith(ext):
            stem = stem[: -len(ext)]
            break
    stem = stem.replace("/", "-")
    slug = entity_pages.entity_slug(stem)
    return slug if slug else "doc"


def _dedup_slug(slug: str, seen: dict[str, int]) -> str:
    """Ensure uniqueness within a source by appending -2, -3, ..."""
    if slug not in seen:
        seen[slug] = 1
        return slug
    seen[slug] += 1
    new_slug = f"{slug}-{seen[slug]}"
    while new_slug in seen:
        seen[slug] += 1
        new_slug = f"{slug}-{seen[slug]}"
    seen[new_slug] = 1
    return new_slug


def _render_frontmatter(fields: list[tuple[str, str]]) -> str:
    """Render YAML frontmatter lines."""
    import entity_pages
    lines: list[str] = ["---"]
    for key, value in fields:
        lines.append(f"{key}: {entity_pages.yaml_str(value)}")
    lines.append("---")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Config loading and validation
# ---------------------------------------------------------------------------

def load_config(path: str | None = None) -> dict[str, Any]:
    """Load and validate the public-sources config file."""
    if path is None:
        path = DEFAULT_CONFIG
    with open(path, encoding="utf-8") as fh:
        cfg: dict[str, Any] = json.load(fh)

    if cfg.get("version") != 1:
        raise ValueError("version must be 1")
    if cfg.get("visibility") != "world":
        raise ValueError("visibility must be 'world'")

    # Type-check deny lists before merge_baseline
    for key in ("deny_paths", "deny_page_content", "deny_line_content"):
        val = cfg.get(key, [])
        if not isinstance(val, list):
            raise ValueError(f"{key} must be a list")

    if "deny_groups" in cfg:
        if not isinstance(cfg["deny_groups"], list):
            raise ValueError("deny_groups must be a list")

    if "deny_roles" in cfg:
        if not isinstance(cfg["deny_roles"], list) or not all(isinstance(r, str) for r in cfg["deny_roles"]):
            raise ValueError("deny_roles must be a list of strings")

    import public_infra
    public_infra.merge_baseline(cfg)

    allow_groups: list[str] = cfg.get("allow_groups", [])
    deny_groups: list[str] = cfg.get("deny_groups", [])

    sources: list[dict[str, Any]] = cfg.get("sources", [])
    seen_ids: set[str] = set()
    for src in sources:
        sid: str = src.get("id", "")
        if not _SOURCE_ID_RE.match(sid):
            raise ValueError(f"invalid source id: {sid!r}")
        if sid in seen_ids:
            raise ValueError(f"duplicate source id: {sid!r}")
        seen_ids.add(sid)
        group: str = src.get("group", "")
        if group not in allow_groups:
            raise ValueError(f"source {sid!r} group {group!r} not in allow_groups")
        if group in deny_groups:
            raise ValueError(f"source {sid!r} group {group!r} is in deny_groups")
        include: list[str] = src.get("include", [])
        if not isinstance(include, list) or not all(isinstance(p, str) and p for p in include):
            raise ValueError(f"source {sid!r} include must be a list of strings")
        if "max_dropped_lines" in src:
            md = src["max_dropped_lines"]
            if not isinstance(md, int) or md < 1 or md > 60:
                raise ValueError(f"source {sid!r} max_dropped_lines must be an int between 1 and 60")
        for pat in include:
            if pat.startswith("/"):
                raise ValueError(f"source {sid!r} include pattern {pat!r} has leading /")
            if ".." in pat:
                raise ValueError(f"source {sid!r} include pattern {pat!r} contains ..")

    limits: dict[str, Any] = cfg.get("limits", {})
    for key in ("max_file_bytes", "max_total_bytes", "max_dropped_lines"):
        val = limits.get(key)
        if not isinstance(val, int) or val <= 0:
            raise ValueError(f"limits.{key} must be a positive integer")

    if not isinstance(cfg.get("roots"), dict):
        raise ValueError("roots must be a dict")

    for key in ("deny_page_content", "deny_line_content"):
        for rule in cfg.get(key, []):
            if not isinstance(rule, dict) or not isinstance(rule.get("label"), str) or not isinstance(rule.get("regex"), str):
                raise ValueError(f"bad rule in {key}: must be a dict with string keys 'label' and 'regex'")
            if not re.match(r"^[a-z0-9_]+$", rule["label"]):
                raise ValueError(f"bad regex in rule {rule['label']}")
            try:
                re.compile(rule["regex"])
            except re.error:
                raise ValueError(f"bad regex in rule {rule['label']}")

    deny_paths = cfg.get("deny_paths", [])
    if not isinstance(deny_paths, list) or not all(isinstance(p, str) for p in deny_paths):
        raise ValueError("deny_paths must be a list of strings")

    # Validate roots values: string or null (null/empty -> env-only)
    raw_roots = cfg.get("roots", {})
    for alias, path in raw_roots.items():
        if path is None or path == "":
            continue  # null/empty means env-only; no abspath needed
        if not isinstance(path, str):
            raise ValueError(f"roots.{alias} must be a string or null")

    # Validate fleet
    if "fleet" in cfg:
        if not isinstance(cfg["fleet"], dict):
            raise ValueError("fleet must be a dict")
        for key in ("models_file", "plan_basis", "root", "always_on"):
            if key not in cfg["fleet"]:
                raise ValueError(f"fleet.{key} is missing")
        mf = cfg["fleet"]["models_file"]
        if not isinstance(mf, str) or not mf:
            raise ValueError("fleet.models_file must be a non-empty string")
        pb = cfg["fleet"]["plan_basis"]
        if not isinstance(pb, str) or not pb:
            raise ValueError("fleet.plan_basis must be a non-empty string")
        fr = cfg["fleet"]["root"]
        if not isinstance(fr, str) or fr not in raw_roots:
            raise ValueError("fleet.root must be a string that is a key of roots")
        ao = cfg["fleet"]["always_on"]
        if not isinstance(ao, list) or not all(isinstance(s, str) and s for s in ao):
            raise ValueError("fleet.always_on must be a list of non-empty strings")
        if "aliases" in cfg["fleet"]:
            al = cfg["fleet"]["aliases"]
            if not isinstance(al, dict):
                raise ValueError("fleet.aliases must be a dict")
            for k, v in al.items():
                if not isinstance(k, str) or not isinstance(v, list) or not all(isinstance(s, str) and s for s in v):
                    raise ValueError(f"fleet.aliases.{k} must map str to list of non-empty strings")

    # Resolve roots (string -> abspath; null/empty -> skip, env-only)
    resolved_roots: dict[str, str] = {}
    for alias, path in raw_roots.items():
        if path is None or path == "":
            continue  # leave out; resolve_roots handles env-only
        resolved_roots[alias] = os.path.abspath(path)

    for src in sources:
        sid: str = src["id"]
        for field in ("id", "group", "title", "root", "base"):
            if not isinstance(src.get(field), str):
                raise ValueError(f"source {sid!r} missing or non-string field {field!r}")
        base: str = src["base"]
        if os.path.isabs(base):
            raise ValueError(f"source {sid!r} base must be relative")
        if ".." in base:
            raise ValueError(f"source {sid!r} base must not contain ..")
        if src["root"] not in raw_roots:
            raise ValueError(f"source {sid!r} root alias {src['root']!r} not in roots")
        if "exclude" in src and not isinstance(src["exclude"], list):
            raise ValueError(f"source {sid!r} exclude must be a list")

    return cfg


# ---------------------------------------------------------------------------
# Root resolution
# ---------------------------------------------------------------------------

def resolve_roots(cfg: dict[str, Any], env: dict[str, str] | None = None) -> dict[str, str]:
    """Resolve root directories, honouring env overrides."""
    if env is None:
        env = os.environ
    roots: dict[str, str] = {}
    for alias, path in cfg.get("roots", {}).items():
        env_key = f"GBRAIN_PUBLIC_ROOT_{_env_alias(alias)}"
        if env_key in env:
            roots[alias] = os.path.abspath(env[env_key])
        elif path is None or path == "":
            # null/empty configured value with no env var -> leave alias out
            pass
        else:
            roots[alias] = os.path.abspath(os.path.expanduser(path))
    return roots


# ---------------------------------------------------------------------------
# File listing
# ---------------------------------------------------------------------------

def _deny_path_match(rel: str, base: str, patterns: list[str]) -> bool:
    """Return True if any deny pattern matches the relative path."""
    full = base + "/" + rel
    last_segment = rel.split("/")[-1]
    for p in patterns:
        if fnmatch.fnmatchcase(rel.lower(), p.lower()):
            return True
        if fnmatch.fnmatchcase(full.lower(), p.lower()):
            return True
        if fnmatch.fnmatchcase(last_segment.lower(), p.lower()):
            return True
    return False


def list_source_files(
    cfg: dict[str, Any],
    source: dict[str, Any],
    roots: dict[str, str],
) -> tuple[list[tuple[str, str]], dict[str, int]]:
    """Return (sorted [(rel_path, abs_path)], report_counts) for a source."""
    import public_infra

    root_alias: str = source.get("root", "")
    report: dict[str, int] = {"missing_root": 0, "denied_path": 0, "not_text": 0}

    if root_alias not in roots:
        report["missing_root"] = 1
        return [], report

    real_root = os.path.realpath(roots[root_alias])
    base = os.path.join(roots[root_alias], source["base"])
    if not os.path.isdir(base):
        report["missing_root"] = 1
        return [], report

    real_base = os.path.realpath(base)
    if not real_base.startswith(real_root + os.sep) and real_base != real_root:
        report["missing_root"] = 1
        return [], report
    deny_paths: list[str] = cfg.get("deny_paths", [])
    exclude: list[str] = source.get("exclude", [])
    include_patterns: list[str] = source.get("include", [])

    files: list[tuple[str, str]] = []
    seen_real: set[str] = set()
    for inc_pat in include_patterns:
        full_pattern = os.path.join(base, inc_pat)
        for hit in glob.glob(full_pattern, recursive=True):
            if not os.path.isfile(hit):
                continue
            if os.path.islink(hit):
                continue
            real_hit = os.path.realpath(hit)
            if not real_hit.startswith(real_base + os.sep) and real_hit != real_base:
                continue
            if _has_symlink_component(hit, base):
                continue
            ext = os.path.splitext(hit)[1].lower()
            if ext not in TEXT_EXTS:
                report["not_text"] += 1
                continue
            rel = _rel_path(hit, base)
            if _deny_path_match(rel, source["base"], deny_paths):
                report["denied_path"] += 1
                continue
            if exclude and _fnmatch_ci(rel, exclude):
                continue
            if public_infra.path_role_denied(hit, base, cfg.get("deny_roles", [])):
                report["denied_path"] += 1
                continue
            if real_hit in seen_real:
                continue
            seen_real.add(real_hit)
            if os.path.getsize(hit) == 0:
                continue
            files.append((rel, hit))

    files.sort(key=lambda t: t[0])
    return files, report


# ---------------------------------------------------------------------------
# Text processing
# ---------------------------------------------------------------------------

def process_text(cfg: dict[str, Any], raw_text: str, max_dropped: int | None = None) -> Processed:
    """Apply deny rules, privacy filtering, and truncation to *raw_text*."""
    import entity_pages
    import line_drop
    import public_infra

    # 1. NUL byte check
    if "\x00" in raw_text:
        return Processed(text=None, rule="binary", lines_dropped=0, truncated=False, redacted=0)

    # 2. deny_page_content on RAW text
    for rule_def in cfg.get("deny_page_content", []):
        if re.search(rule_def["regex"], raw_text):
            return Processed(text=None, rule=f"deny.page.{rule_def['label']}", lines_dropped=0, truncated=False, redacted=0)

    # 3. Redact raw text
    text0, counts = public_infra.redact_text(raw_text)
    redacted: int = sum(counts.values())

    # 4. deny_line_content on text0 (not raw_text)
    deny_line_rules: list[re.Pattern[str]] = [
        re.compile(r["regex"]) for r in cfg.get("deny_line_content", [])
    ]
    lines_dropped: int = 0
    if deny_line_rules:
        kept_lines: list[str] = []
        for line in text0.splitlines(keepends=True):
            stripped = line.rstrip("\n").rstrip("\r")
            if any(rx.search(stripped) for rx in deny_line_rules):
                lines_dropped += 1
            else:
                kept_lines.append(line)
        text = "".join(kept_lines)
    else:
        text = text0

    # 5. entity_pages.privacy_filter
    filtered, pf_dropped = entity_pages.privacy_filter(text)
    lines_dropped += pf_dropped

    # 6. max_dropped_lines check
    effective_max: int = max_dropped if max_dropped is not None else cfg["limits"]["max_dropped_lines"]
    if lines_dropped > effective_max:
        return Processed(text=None, rule="too_many_dropped_lines", lines_dropped=lines_dropped, truncated=False, redacted=redacted)

    # 7. fail-closed recheck
    recheck_filtered, recheck_dropped = entity_pages.privacy_filter(filtered)
    if recheck_dropped > 0 or line_drop.has_content_hit(recheck_filtered):
        return Processed(text=None, rule="fail_closed_recheck", lines_dropped=lines_dropped, truncated=False, redacted=redacted)

    # 8. hard_hits final check
    hits = public_infra.hard_hits(recheck_filtered)
    if hits:
        return Processed(text=None, rule="fail_closed_infra", lines_dropped=lines_dropped, truncated=False, redacted=redacted)

    # 9. truncation
    max_bytes: int = cfg["limits"]["max_file_bytes"]
    truncated_text, was_truncated = _truncate_at_line_boundary(recheck_filtered, max_bytes)
    if was_truncated:
        truncated_text += "\n_[truncated for export]_\n"

    return Processed(text=truncated_text, rule=None, lines_dropped=lines_dropped, truncated=was_truncated, redacted=redacted)


# ---------------------------------------------------------------------------
# Page building
# ---------------------------------------------------------------------------

def build_public_pages(
    cfg: dict[str, Any] | None = None,
    roots: dict[str, str] | None = None,
    fleet: bool = True,
) -> tuple[dict[str, bytes], dict[str, Any]]:
    """Build all public pages and return (pages_dict, report)."""
    import entity_pages
    import public_infra

    if cfg is None:
        cfg = load_config()
    if roots is None:
        roots = resolve_roots(cfg)

    visibility: str = cfg["visibility"]
    deny_paths: list[str] = cfg.get("deny_paths", [])

    written: dict[str, int] = {}
    sources_report: dict[str, dict[str, int]] = {}
    dropped: list[dict[str, str]] = []
    truncated_count: int = 0
    total_lines_dropped: int = 0
    total_bytes: int = 0
    pages: dict[str, bytes] = {}
    no_files: list[str] = []
    skipped_denied: int = 0
    skipped_not_text: int = 0
    skipped_missing: int = 0
    total_redacted: int = 0

    for source in cfg.get("sources", []):
        sid: str = source["id"]
        group: str = source["group"]
        source_title: str = source.get("title", sid)
        repo: str | None = source.get("repo")

        files, file_report = list_source_files(cfg, source, roots)
        skipped_denied += file_report["denied_path"]
        skipped_not_text += file_report["not_text"]
        skipped_missing += file_report["missing_root"]

        src_written: int = 0
        src_dropped: int = 0
        src_lines_dropped: int = 0
        src_redacted: int = 0
        slug_seen: dict[str, int] = {"index": 1}  # reserve index.md for the source index page

        if not files:
            no_files.append(sid)
            sources_report[sid] = {
                "files": 0, "written": 0, "dropped": 0, "lines_dropped": 0, "redacted": 0,
            }
            continue

        for rel_path, abs_path in files:
            # Read file
            try:
                with open(abs_path, encoding="utf-8") as fh:
                    raw_text = fh.read()
            except (UnicodeDecodeError, OSError):
                page_path = f"public/{group}/{sid}/{_make_doc_slug(rel_path)}.md"
                dropped.append({"path": page_path, "rule": "unreadable"})
                src_dropped += 1
                continue

            result = process_text(cfg, raw_text, source.get("max_dropped_lines"))
            src_lines_dropped += result.lines_dropped
            src_redacted += result.redacted

            if result.text is None:
                page_path = f"public/{group}/{sid}/{_make_doc_slug(rel_path)}.md"
                dropped.append({"path": page_path, "rule": result.rule or "unknown"})
                src_dropped += 1
                continue

            if result.truncated:
                truncated_count += 1

            # Derive doc slug
            doc_slug = _make_doc_slug(rel_path)
            doc_slug = _dedup_slug(doc_slug, slug_seen)

            # Title
            file_stem = os.path.splitext(rel_path)[0].replace("/", "-")
            title = _doc_title(result.text, file_stem, doc_slug)

            # Build frontmatter fields
            fields: list[tuple[str, str]] = [
                ("type", "doc"),
                ("title", title),
                ("visibility", visibility),
                ("group", group),
                ("project", sid),
            ]
            if repo:
                fields.append(("repo", repo))
            fields.append(("source_path", rel_path))

            page_body = result.text
            page_text = _render_frontmatter(fields) + "\n\n" + page_body

            # Fail-closed page-level privacy filter
            filtered_page, pf_page_dropped = entity_pages.privacy_filter(page_text)
            if pf_page_dropped > 0:
                page_path = f"public/{group}/{sid}/{doc_slug}.md"
                dropped.append({"path": page_path, "rule": "fail_closed_page"})
                src_dropped += 1
                continue

            # hard_hits on decoded text before adding
            hits = public_infra.hard_hits(filtered_page)
            if hits:
                page_path = f"public/{group}/{sid}/{doc_slug}.md"
                dropped.append({"path": page_path, "rule": "fail_closed_infra"})
                src_dropped += 1
                continue

            page_bytes = filtered_page.encode("utf-8")

            # Total size cap
            max_total: int = cfg["limits"]["max_total_bytes"]
            if total_bytes + len(page_bytes) > max_total:
                page_path = f"public/{group}/{sid}/{doc_slug}.md"
                dropped.append({"path": page_path, "rule": "total_cap"})
                src_dropped += 1
                continue

            page_path = f"public/{group}/{sid}/{doc_slug}.md"
            pages[page_path] = page_bytes
            total_bytes += len(page_bytes)
            src_written += 1
            written[group] = written.get(group, 0) + 1

        sources_report[sid] = {
            "files": len(files),
            "written": src_written,
            "dropped": src_dropped,
            "lines_dropped": src_lines_dropped,
            "redacted": src_redacted,
        }
        total_lines_dropped += src_lines_dropped
        total_redacted += src_redacted

    # Build index pages for sources that wrote at least one doc
    for source in cfg.get("sources", []):
        sid = source["id"]
        group = source["group"]
        sr = sources_report.get(sid, {})
        if sr.get("written", 0) == 0:
            continue

        source_title = source.get("title", sid)
        repo = source.get("repo")

        # Collect doc entries for this source
        doc_entries: list[tuple[str, str]] = []  # (slug, title)
        prefix = f"public/{group}/{sid}/"
        for ppath in sorted(pages.keys()):
            if ppath.startswith(prefix) and ppath != f"{prefix}index.md":
                # Extract slug from path
                slug = ppath[len(prefix):]
                if slug.endswith(".md"):
                    slug = slug[:-3]
                # Extract title from page frontmatter
                page_content = pages[ppath].decode("utf-8")
                title = _extract_title_from_page(page_content, slug)
                doc_entries.append((slug, title))

        fields = [
            ("type", "project"),
            ("title", source_title),
            ("visibility", visibility),
            ("group", group),
            ("project", sid),
        ]
        if repo:
            fields.append(("repo", repo))

        index_text = _render_frontmatter(fields) + "\n\n"
        for slug, title in doc_entries:
            index_text += f"- [{title}]({slug}.md)\n"

        filtered_index, pf_index_dropped = entity_pages.privacy_filter(index_text)
        if pf_index_dropped > 0:
            dropped.append({"path": f"{prefix}index.md", "rule": "fail_closed_page"})
            continue

        # hard_hits on decoded index text
        hits = public_infra.hard_hits(filtered_index)
        if hits:
            dropped.append({"path": f"{prefix}index.md", "rule": "fail_closed_infra"})
            continue

        index_bytes = filtered_index.encode("utf-8")
        max_total = cfg["limits"]["max_total_bytes"]
        if total_bytes + len(index_bytes) > max_total:
            dropped.append({"path": f"{prefix}index.md", "rule": "total_cap"})
            continue

        pages[f"{prefix}index.md"] = index_bytes
        total_bytes += len(index_bytes)
        written[group] = written.get(group, 0) + 1

    # Fleet pages
    fleet_report: dict[str, Any] = {}
    if fleet and "fleet" in cfg:
        import public_fleet
        raw_fleet_pages, fleet_report = public_fleet.build_fleet_pages(cfg, roots)
        if fleet_report.get("fleet_source") == "missing_root":
            skipped_missing += 1
        max_total = cfg["limits"]["max_total_bytes"]
        for ppath in sorted(raw_fleet_pages.keys()):
            pbytes = raw_fleet_pages[ppath]
            decoded = pbytes.decode("utf-8")
            hits = public_infra.hard_hits(decoded)
            if hits:
                dropped.append({"path": ppath, "rule": "fail_closed_infra"})
                continue
            if total_bytes + len(pbytes) > max_total:
                dropped.append({"path": ppath, "rule": "total_cap"})
                continue
            pages[ppath] = pbytes
            total_bytes += len(pbytes)
            written["fleet"] = written.get("fleet", 0) + 1
        if fleet_report.get("dropped"):
            dropped.extend(fleet_report["dropped"])

    report: dict[str, Any] = {
        "written": written,
        "sources": sources_report,
        "dropped": dropped,
        "truncated": truncated_count,
        "lines_dropped": total_lines_dropped,
        "bytes": total_bytes,
        "redacted": total_redacted,
        "skipped": {
            "denied_path": skipped_denied,
            "not_text": skipped_not_text,
            "missing_root": skipped_missing,
            "no_files": no_files,
        },
    }
    if fleet_report:
        report["fleet"] = fleet_report

    return pages, report


def _extract_title_from_page(page_content: str, fallback: str) -> str:
    """Extract the title from a rendered page's frontmatter."""
    import entity_pages
    title_re = re.compile(r'^title:\s*"((?:[^"\\]|\\.)*)"', re.MULTILINE)
    m = title_re.search(page_content)
    if m:
        raw_title = m.group(1)
        unescaped = raw_title.replace("\\\"", "\"").replace("\\\\", "\\")
        cleaned = entity_pages.clean_value(unescaped, max_len=120)
        if cleaned is not None:
            return cleaned
    return fallback


# ---------------------------------------------------------------------------
# Summary and audit
# ---------------------------------------------------------------------------

def summary_lines(report: dict[str, Any]) -> list[str]:
    """Return human-readable summary lines matching the exact spec format."""
    import entity_pages
    lines: list[str] = []

    written: dict[str, int] = report.get("written", {})
    for group in _GROUP_ORDER:
        n = written.get(group, 0)
        lines.append(f"public group={group} written={n}")

    for entry in report.get("dropped", []):
        path = entry["path"]
        filtered_path, pf_dropped = entity_pages.privacy_filter(path)
        if pf_dropped > 0:
            path = "<redacted-path>"
        lines.append(f"public dropped {path} rule={entry['rule']}")

    for sid, sr in report.get("sources", {}).items():
        n = sr.get("redacted", 0)
        lines.append(
            f"public source={sid} files={sr['files']} "
            f"written={sr['written']} dropped={sr['dropped']} "
            f"lines_dropped={sr['lines_dropped']} redacted={n}"
        )

    for sid in report.get("skipped", {}).get("no_files", []):
        lines.append(f"public no_files source={sid}")

    missing_root = report.get("skipped", {}).get("missing_root", 0)
    if missing_root > 0:
        lines.append(f"public missing_root sources={missing_root}")

    n = report.get("redacted", 0)
    lines.append(
        f"public total written={sum(report.get('written', {}).values())} "
        f"dropped={len(report.get('dropped', []))} "
        f"truncated={report.get('truncated', 0)} "
        f"lines_dropped={report.get('lines_dropped', 0)} "
        f"bytes={report.get('bytes', 0)} redacted={n}"
    )
    return lines


def audit_lines(cfg: dict[str, Any], roots: dict[str, str] | None = None) -> list[str]:
    """Return human-readable scope listing for --audit."""
    import public_infra

    if roots is None:
        roots = resolve_roots(cfg)
    lines: list[str] = []
    for source in cfg.get("sources", []):
        sid = source["id"]
        group = source["group"]
        repo = source.get("repo") or "-"
        files, _ = list_source_files(cfg, source, roots)
        lines.append(f"source={sid} group={group} repo={repo} files={len(files)}")
    for rule in cfg.get("deny_page_content", []):
        lines.append(f"deny_page rule={rule['label']}")
    for rule in cfg.get("deny_line_content", []):
        lines.append(f"deny_line rule={rule['label']}")

    # deny_path pattern count
    lines.append(f"deny_path pattern_count={len(cfg.get('deny_paths', []))}")

    # deny_role entries
    for r in cfg.get("deny_roles", []):
        lines.append(f"deny_role role={r}")

    # redact rule labels (never regexes)
    for entry in public_infra.REDACT_RULES:
        lines.append(f"redact rule={entry['label']}")

    return lines


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main(argv: list[str]) -> int:
    """CLI entry point."""
    config_path: str | None = None
    audit: bool = False
    dry_run: bool = False
    out_dir: str | None = None

    i = 0
    while i < len(argv):
        if argv[i] == "--config" and i + 1 < len(argv):
            config_path = argv[i + 1]
            i += 2
        elif argv[i] == "--audit":
            audit = True
            i += 1
        elif argv[i] == "--dry-run":
            dry_run = True
            i += 1
        elif argv[i] == "--out" and i + 1 < len(argv):
            out_dir = argv[i + 1]
            i += 2
        else:
            i += 1

    cfg = load_config(config_path)
    roots = resolve_roots(cfg)

    if audit:
        for line in audit_lines(cfg, roots):
            print(line)
        return 0

    pages, report = build_public_pages(cfg, roots)

    if dry_run:
        for line in summary_lines(report):
            print(line)
        return 0

    if out_dir:
        for rel_path, content in pages.items():
            full_path = os.path.join(out_dir, rel_path)
            os.makedirs(os.path.dirname(full_path), exist_ok=True)
            with open(full_path, "wb") as fh:
                fh.write(content)

    for line in summary_lines(report):
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
