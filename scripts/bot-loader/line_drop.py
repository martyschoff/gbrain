import os
import re
from bisect import bisect_right
from dataclasses import dataclass
from typing import List, Tuple

import export_deny
import secret_rules


@dataclass(frozen=True)
class Hit:
    rule: str   # label like "secrets.content[26]", "secrets.key_assignment", "deny.content[0]", "deny.key_assignment", "deny.mail_headers"
    line: int   # 1-based line number


def content_spans(text: str) -> List[Tuple[int, int, str]]:
    spans = []
    content_counter = 0

    # Process secret content rules (without allow_placeholders)
    for index, row in enumerate(secret_rules._FILE["content"]):
        if not row.get("allow_placeholders"):
            for match in secret_rules._CONTENT[content_counter].finditer(text):
                spans.append((match.start(), match.end(), f"secrets.content[{index}]"))
            content_counter += 1

    # Process key assignments from secret_rules._KEY_RES
    for pattern in secret_rules._KEY_RES:
        for match in pattern.finditer(text):
            value = match.group(1)
            if value and not export_deny.placeholder_secret(value):
                spans.append((match.start(), match.end(), "secrets.key_assignment"))

    # Process deny content rules
    for i, regex in enumerate(export_deny._CONTENT):
        for match in regex.finditer(text):
            spans.append((match.start(), match.end(), f"deny.content[{i}]"))

    # Process key assignment from export_deny._KEY_RE if not None
    if export_deny._KEY_RE:
        for match in export_deny._KEY_RE.finditer(text):
            value = match.group(1)
            unquoted = export_deny._unquote(value)
            if len(unquoted) >= export_deny._KEY_MIN and not export_deny.placeholder_secret(unquoted):
                spans.append((match.start(), match.end(), "deny.key_assignment"))

    return sorted(spans)


def apply_line_drop(text: str) -> Tuple[str, List[int]]:
    lines = text.splitlines(keepends=True)
    if not lines:
        return ("", [])

    # Get all content spans
    spans = content_spans(text)

    # Precompute line start positions
    line_starts = [0]
    for line in lines:
        line_starts.append(line_starts[-1] + len(line))

    # Mark lines to drop
    dropped_lines = set()
    
    # Process each span
    for start, end, label in spans:
        if start >= end:
            continue

        # Advance start past leading whitespace
        while start < end and text[start] in ' \t\r\n\f\v':
            start += 1
        if start >= end:
            continue

        # Find lines that contain this span using bisect
        start_line = bisect_right(line_starts, start) - 1
        end_line = bisect_right(line_starts, end - 1) - 1

        # Special handling for private key blocks
        if label.startswith("secrets.content[") and label in ("secrets.content[0]", "secrets.content[1]", "secrets.content[2]"):
            # Find the END line
            end_pattern = re.compile(r"-----END [A-Z0-9 ]*PRIVATE KEY-----")
            end_line_found = None
            for i in range(end_line, len(lines)):
                if end_pattern.search(lines[i]):
                    end_line_found = i
                    break
            if end_line_found is None:
                end_line_found = len(lines) - 1

            # Mark all lines from start to end_line_found inclusive
            for i in range(start_line, end_line_found + 1):
                dropped_lines.add(i)
        else:
            # For mail headers
            if label == "deny.mail_headers":
                # This is handled separately below
                pass
            else:
                # Mark all lines that contain any character in [start, end)
                for i in range(start_line, end_line + 1):
                    dropped_lines.add(i)

    # Handle mail header drops separately
    mail_lines = export_deny._mail_drop_lines(text)
    for lineno, _ in mail_lines:
        dropped_lines.add(lineno - 1)  # Convert to 0-based index

    # Apply drops
    result_lines = []
    for i, line in enumerate(lines):
        if i not in dropped_lines:
            result_lines.append(line)

    return ("".join(result_lines), sorted(i + 1 for i in dropped_lines))


def line_hits(text: str) -> List[Hit]:
    spans = content_spans(text)
    hits = set()
    
    lines = text.splitlines(keepends=True)
    line_starts = [0]
    for line in lines:
        line_starts.append(line_starts[-1] + len(line))

    for start, end, label in spans:
        if start >= end:
            continue

        # Advance start past leading whitespace
        while start < end and text[start] in ' \t\r\n\f\v':
            start += 1
        if start >= end:
            continue

        # Find lines that contain this span using bisect
        start_line = bisect_right(line_starts, start) - 1

        hits.add(Hit(rule=label, line=start_line + 1))

    # Add mail header hits
    mail_lines = export_deny._mail_drop_lines(text)
    for lineno, _ in mail_lines:
        hits.add(Hit(rule="deny.mail_headers", line=lineno))

    return sorted(list(hits), key=lambda h: (h.line, h.rule))


def has_content_hit(text: str) -> bool:
    return bool(apply_line_drop(text)[1])


def scan_tree(root: str, allow_content_paths=frozenset()) -> List[Tuple[str, str]]:
    """
    Walk ``root`` and report files that violate name or content rules.

    ``allow_content_paths`` is a set of relative paths (using '/' separators)
    that are exempt from content checks. Name checks are still applied.
    """
    results = []
    for dirpath, _, filenames in os.walk(root, followlinks=False):
        for filename in filenames:
            rel_path = os.path.relpath(os.path.join(dirpath, filename), root).replace(os.sep, "/")
            basename = os.path.basename(rel_path)

            # Name rule check
            if secret_rules.secret_name_rule(basename) or export_deny.denied_name_rule(basename):
                results.append((rel_path, "name"))
                continue

            # Content rule check (skip if path is explicitly allowed)
            if rel_path in allow_content_paths:
                continue

            # Read file content
            try:
                with open(os.path.join(dirpath, filename), 'rb') as f:
                    data = f.read()
                    if b'\x00' in data:
                        continue  # Skip binary files
                    text = data.decode('utf-8')
                    if has_content_hit(text):
                        results.append((rel_path, "content"))
            except (UnicodeDecodeError, ValueError, OSError):
                pass  # Skip non‑UTF‑8 files and other errors
    return sorted(results)
