"""Hard infrastructure and identity rules for public export pages."""

from __future__ import annotations

import json
import os
import re
from typing import Any

_TAIL = r"""[^\s`'")\]|<>]"""

REDACT_RULES: list[dict[str, str]] = [
    {"label": "unc_path", "regex": r"""\\\\[A-Za-z0-9_.-]+\\(?:(?:(?:[^\\`'")\]|<>\n\s,;]+|[ ](?=[^\\`'")\]|<>\n\s,;]+\\))+(?:\\(?:[^\\`'")\]|<>\n\s,;]+|[ ](?=[^\\`'")\]|<>\n\s,;]+\\))+)*)*)?\\*(?<![.,;:])(?:[ ](?![(-])[^\\`'")\]|<>\n\s,;/]+(?=[,;`'")\]|<>]|\.(?:$|\s)))?""", "replacement": "<path>"},
    {"label": "drive_path", "regex": r"""(?<![A-Za-z0-9])[A-Za-z]:\\(?:(?:(?:[^\\`'")\]|<>\n\s,;]+|[ ](?=[^\\`'")\]|<>\n\s,;]+\\))+(?:\\(?:[^\\`'")\]|<>\n\s,;]+|[ ](?=[^\\`'")\]|<>\n\s,;]+\\))+)*)*)?\\*(?<![.,;:])(?:[ ](?![(-])[^\\`'")\]|<>\n\s,;/]+(?=[,;`'")\]|<>]|\.(?:$|\s)))?""", "replacement": "<path>"},
    {"label": "drive_path_fwd", "regex": r"""(?<![A-Za-z0-9:/])(?:[A-Za-z]:/(?=[A-Za-z][A-Za-z0-9_.$-]*/)|//(?=[A-Za-z][A-Za-z0-9_$-]*/))(?:(?:[^/`'")\]|<>\n\s,;]+|[ ](?=[^/`'")\]|<>\n\s,;]+/))+(?:/(?:[^/`'")\]|<>\n\s,;]+|[ ](?=[^/`'")\]|<>\n\s,;]+/))+)*)/*(?<![.,;:])(?:[ ](?![(-])[^/`'")\]|<>\n\s,;/]+(?=[,;`'")\]|<>]|\.(?:$|\s)))?""", "replacement": "<path>"},
    {"label": "box_path", "regex": r"""(?<![A-Za-z0-9_.~-])(?:/workspace(?![A-Za-z0-9_-])|/(?:home|root|mnt|srv|opt|Users|Volumes)(?=/))(?:/(?:[^/`'")\]|<>\n\s,;]+|[ ](?=[^/`'")\]|<>\n\s,;]+/))+)*/*(?<![.,;:])(?:[ ](?![(-])[^/`'")\]|<>\n\s,;/]+(?=[,;`'")\]|<>]|\.(?:$|\s)))?""", "replacement": "<path>"},
    {"label": "url_port", "regex": r"(?i)https?://[^\s/`'\")\]|<>]+:\d{2,5}(?:/[^\s`'\")\]|<>]*)?", "replacement": "<url>"},
    {"label": "fqdn_private", "regex": r"(?i)\b(?:[a-z0-9-]+\.)+(?:ts\.net|local|lan|internal|intranet|home\.arpa|localdomain|corp)\b(?!\.[A-Za-z0-9])(?::\d{2,5}\b)?", "replacement": "<host>"},
    {"label": "tailnet_id", "regex": r"(?i)\btail[0-9a-f]{6}\b", "replacement": "<tailnet>"},
    {"label": "win_hostname", "regex": r"\b(?:DESKTOP|LAPTOP)-[A-Z0-9]{5,}\b", "replacement": "<host>"},
    {"label": "host_port", "regex": r"(?<![\w/.:-])(?!(?:qwen|gpt|llama|gemma|tev|nimble|mistral|phi|deepseek|lfm|nemotron|codellama|mixtral)[a-z0-9._-]*:)(?![A-Za-z0-9_-]+\.(?:py|ts|tsx|js|jsx|mjs|cjs|md|json|txt|sh|yml|yaml|toml|css|html|go|rs|rb|java|kt|swift|c|h|cpp|ps1):)(?![A-Za-z][A-Za-z0-9-]:\d{2,3}(?![\d]))(?![A-Z]{2}:\d{2,3}(?![\d]))(?![vV]\d+:\d{2,3}(?![\d]))[A-Za-z][A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*:(?:\s?\d{4,5}|\d{2,3})(?![\w:.-]|\.\d|,\d)", "replacement": "<host:port>"},
    {"label": "port_token", "regex": r"(?<![\w:/.-])(?:(`):\d{2,5}\1|:\d{4,5}\b(?!\.\d))", "replacement": r"\1<port>\1"},
    {"label": "port_words", "regex": r"(?i)(\bports?\s+(?:number\s+)?)\d{2,5}\b(?:\s*[-\u2013]\s*\d{1,5}\b)?(?:\s*(?:,|or|and)\s*\d{2,5}\b(?:\s*[-\u2013]\s*\d{1,5}\b)?)*", "replacement": r"\1<port>"},
    {"label": "mac_addr", "regex": r"\b(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}\b", "replacement": "<mac>"},
    {"label": "token_query", "regex": r"(?i)([?&](?:token|access_token|auth|api_key|apikey|key|sig|signature|secret|password|pwd)=)(?!<redacted>)[^\s&\"'`)\]]+", "replacement": r"\1<redacted>"},
    {"label": "iban", "regex": r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,3})?\b", "replacement": "<iban>"},
    {"label": "vin", "regex": r"\b(?=[A-HJ-NPR-Z0-9]*\d)(?=[A-HJ-NPR-Z0-9]*[A-HJ-NPR-Z])[A-HJ-NPR-Z0-9]{17}\b", "replacement": "<vin>"},
]

DENY_LINE_RULES: list[dict[str, str]] = [
    {"label": "smb_share", "regex": r"(?i)\b(?:smbclient|cifs|samba)\b|\bport 445\b|(?<![\d.])445\b(?=\W*(?:smb|share|tcp))|\bsmb\b[^.\n]{0,80}\b(?:port|445|login|mount|anonymous|tcp_services|credentials?)\b|\b(?:port|445|login|mount|anonymous|tcp_services|credentials?)\b[^.\n]{0,40}\bsmb\b"},
    {"label": "share_note", "regex": r"(?i)\b(?:file share|network share|smb share|mapped drive|share name)\b"},
    {"label": "port_inventory_words", "regex": r"(?i)\bports?\b(?=(?:[^0-9\n]*\b[0-9]{3,5}\b){3,})"},
    {"label": "port_inventory_bold", "regex": r"(?:\*\*[0-9]{3,5}\*\*[^*\n]*){2,}"},
]

BASELINE_DENY_PATHS = ["*finance-feeds*", "*finance_feeds*", "*cfo*"]

BASELINE_DENY_PAGE: list[dict[str, str]] = [
    {"label": "topic_finance_feeds", "regex": r"(?i)\b(?:cfo|finance|financial)[ _-]?(?:bot[ _-]?)?feeds?\b"},
]

BASELINE_DENY_ROLES = ["cfo", "finance", "financial"]

# Precompiled redact rules at import time.
_COMPILED_REDACT: list[tuple[str, re.Pattern[str], str]] = [
    (r["label"], re.compile(r["regex"]), r["replacement"])
    for r in REDACT_RULES
]

# Precompiled deny-line rules at import time.
_COMPILED_DENY: list[tuple[str, re.Pattern[str]]] = [
    (r["label"], re.compile(r["regex"]))
    for r in DENY_LINE_RULES
]


def redact_text(text: str) -> tuple[str, dict[str, int]]:
    """Apply every REDACT rule to each line and return the result plus match counts."""
    lines = text.splitlines(keepends=True)
    counts: dict[str, int] = {}
    out_parts: list[str] = []
    for line in lines:
        for label, compiled, replacement in _COMPILED_REDACT:
            new_line, n = compiled.subn(replacement, line)
            if n > 0:
                counts[label] = counts.get(label, 0) + n
            line = new_line
        out_parts.append(line)
    return "".join(out_parts), counts


def hard_hits(text: str) -> list[str]:
    """Return sorted labels of all REDACT and DENY_LINE rules that fire on any line."""
    hits: set[str] = set()
    for line in text.splitlines():
        for label, compiled, _rep in _COMPILED_REDACT:
            if compiled.search(line):
                hits.add(label)
        for label, compiled in _COMPILED_DENY:
            if compiled.search(line):
                hits.add(label)
    return sorted(hits)


def deny_lines(text: str) -> tuple[str, int]:
    """Remove every line matching any DENY_LINE rule; return kept text and count removed."""
    lines = text.splitlines(keepends=True)
    kept: list[str] = []
    removed = 0
    for line in lines:
        matched = False
        for _label, compiled in _COMPILED_DENY:
            if compiled.search(line):
                matched = True
                break
        if matched:
            removed += 1
        else:
            kept.append(line)
    return "".join(kept), removed


def merge_baseline(cfg: dict[str, Any]) -> None:
    """Mutate cfg in place to add baseline deny paths, page content, line content, and roles."""
    # deny_paths
    existing_paths = cfg.get("deny_paths", [])
    if "deny_paths" not in cfg:
        cfg["deny_paths"] = []
    for item in BASELINE_DENY_PATHS:
        if item not in cfg["deny_paths"]:
            cfg["deny_paths"].append(item)

    # deny_page_content
    existing_page = cfg.get("deny_page_content", [])
    if "deny_page_content" not in cfg:
        cfg["deny_page_content"] = []
    existing_labels = {r["label"] for r in existing_page}
    for rule in BASELINE_DENY_PAGE:
        if rule["label"] not in existing_labels:
            cfg["deny_page_content"].append(rule)

    # deny_line_content
    existing_line = cfg.get("deny_line_content", [])
    if "deny_line_content" not in cfg:
        cfg["deny_line_content"] = []
    existing_line_labels = {r["label"] for r in existing_line}
    for rule in DENY_LINE_RULES:
        if rule["label"] not in existing_line_labels:
            cfg["deny_line_content"].append(rule)

    # deny_roles
    existing_roles = cfg.get("deny_roles", [])
    if "deny_roles" not in cfg:
        cfg["deny_roles"] = []
    existing_lower = {r.lower() for r in existing_roles}
    for item in BASELINE_DENY_ROLES:
        if item.lower() not in existing_lower:
            cfg["deny_roles"].append(item)


def role_denied(dirpath: str, roles: list[str]) -> bool:
    """Check profile.json or manifest.json for a string value matching any role."""
    try:
        for filename in ("profile.json", "manifest.json"):
            full = os.path.join(dirpath, filename)
            if not os.path.exists(full):
                continue
            with open(full, encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                continue
            for key in ("title", "role", "category", "kind"):
                value = data.get(key)
                if not isinstance(value, str):
                    continue
                for role in roles:
                    pattern = re.compile(r"(?i)\b" + re.escape(role.lower()) + r"\b")
                    if pattern.search(value):
                        return True
        return False
    except Exception:
        return False


def path_role_denied(file_path: str, base: str, roles: list[str]) -> bool:
    """True if role_denied(dir, roles) is True for any directory from dirname(file_path) up to and including base. Directories above base are never checked. If file_path is not located under base, return False."""
    file_dir = os.path.dirname(os.path.abspath(file_path))
    base_dir = os.path.abspath(base)
    if file_dir != base_dir and not file_dir.startswith(base_dir + os.sep):
        return False
    current = file_dir
    while True:
        if role_denied(current, roles):
            return True
        if current == base_dir:
            return False
        parent = os.path.dirname(current)
        if parent == current:
            return False
        current = parent


def scan_tree(root: str) -> list[tuple[str, str]]:
    """Walk root, read .md files, and return sorted (relative_path, label) tuples."""
    results: list[tuple[str, str]] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        filenames.sort()
        for filename in filenames:
            if not filename.endswith(".md"):
                continue
            full_path = os.path.join(dirpath, filename)
            try:
                with open(full_path, encoding="utf-8", errors="replace") as f:
                    text = f.read()
            except Exception:
                continue
            rel = os.path.relpath(full_path, root).replace(os.sep, "/")
            for label in hard_hits(text):
                results.append((rel, label))
            import entity_pages
            if entity_pages.privacy_filter(text)[1] > 0:
                results.append((rel, "privacy_filter"))
    return sorted(results)
