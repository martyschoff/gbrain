#!/usr/bin/env python3
"""Write a per-bot nightly drop. Does not modify sources.

--out is the account root (<EXPORT-ROOT>/_box-export or
<EXPORT-ROOT>/_box-export-<ACCOUNT>). Each bot folder is replaced wholesale.
There is no dated subfolder and no tree-level MANIFEST.json.

Each bot folder contains manifest.json, profile.json, memory.md, routines.md,
optional skills/<skill>.md, and optional notes/. manifest.json records the bot
name, bot id, account, an America/New_York export time, and the size and sha256
of every other file. The account-level files are chat_digest.md, email/email-digest.md,
email/email-index.csv, email/vip-senders.json, model-usage/<YYYY-MM-DD>.csv,
projects/<slug>.md, projects/unassigned.md, project-map.json, and summary-cache/*.
Entity pages (entity_pages.py) go in bots/, machines/, models/, routines/ and repos/.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import signal
import sys
import threading
import tempfile
import time
import zipfile
from datetime import datetime, timezone, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from export_deny import denied_content, denied_name
from secret_rules import secret_content, secret_name
from line_drop import apply_line_drop, has_content_hit, scan_tree
from vip_export import VIP_EXPORT_PATH
import run_lock
import run_log
import export_v2
import entity_pages
import chat_digest
import figurines_source
import staging_tree
import public_sources
import public_infra
import email_digest
import csv, io
from zoneinfo import ZoneInfo

DEFAULT_OUT = os.path.expanduser("~/.gbrain/box-export")
BOT_SLUG = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
SKILL_FILE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}\.md$")
NOTE_FILE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}\.(?:md|txt|json)$")
DATE_STEM = re.compile(r"^\d{4}-\d{2}-\d{2}$")
DATE_LINE = re.compile(r"^(\d{4}-\d{2}-\d{2})\b")


def ny_stamp():
    try:
        now = datetime.now(ZoneInfo("America/New_York"))
    except Exception as error:
        raise SystemExit("config: America/New_York timezone data is missing") from error
    offset = now.strftime("%z")
    if len(offset) != 5:
        raise SystemExit("config: America/New_York offset is unavailable")
    return now.strftime("%Y-%m-%dT%H:%M:%S") + offset[:3] + ":" + offset[3:]


def load_bots(path):
    with open(path, "r", encoding="utf-8") as handle:
        data = json.load(handle)
    bots = data.get("bots")
    if not isinstance(bots, dict) or not bots:
        raise SystemExit("config: bots must be an object of name to directory")
    mapping = {}
    for name, directory in bots.items():
        if not isinstance(name, str) or not isinstance(directory, str) or not BOT_SLUG.match(name) or not directory:
            raise SystemExit("config: each bot maps a lowercase name with no spaces to a directory")
        mapping[name] = os.path.expanduser(directory)
    return mapping


def confined(root, rel):
    """Regular file under root, or None. Symlinks and paths that escape are ignored."""
    if rel.startswith("/") or "\\" in rel:
        return None
    parts = rel.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return None
    current = os.path.abspath(root)
    root_abs = current
    for part in parts:
        current = os.path.join(current, part)
        if os.path.islink(current):
            return None
    try:
        if os.path.commonpath([root_abs, current]) != root_abs:
            return None
    except ValueError:
        return None
    if not os.path.isfile(current):
        return None
    return current


def sensitive_name(rel):
    return secret_name(rel) or denied_name(rel)


def sensitive_text(text):
    return secret_content(text) or denied_content(text)


def read_copy(path, secrets, dropped=None):
    """Return bytes to copy, or None when the file must be left out."""
    try:
        with open(path, "rb") as handle:
            payload = handle.read()
    except OSError:
        secrets[0] += 1
        return None
    if b"\x00" in payload:
        secrets[0] += 1
        return None
    try:
        text = payload.decode("utf-8")
    except UnicodeError:
        secrets[0] += 1
        return None
    text, lines = apply_line_drop(text)
    if dropped is not None:
        dropped[0] += len(lines)
    return text.encode("utf-8")


def count_sensitive_names(root, secrets):
    if not os.path.isdir(root) or os.path.islink(root):
        return
    stack = [root]
    while stack:
        directory = stack.pop()
        if os.path.islink(directory):
            continue
        try:
            names = os.listdir(directory)
        except OSError:
            continue
        for name in names:
            path = os.path.join(directory, name)
            if sensitive_name(name):
                secrets[0] += 1
                continue
            if os.path.islink(path):
                continue
            if os.path.isdir(path):
                stack.append(path)


def fact_date(name, text):
    stem = name[:-3] if name.endswith(".md") else name
    if DATE_STEM.match(stem):
        return stem
    first = text.strip().splitlines()[0] if text.strip() else ""
    match = DATE_LINE.match(first.strip())
    if match:
        return match.group(1)
    return "undated"


def compile_memory(root, secrets, dropped):
    # sources in this order: memory/profile.md, then memory/log/*.md (sorted, name rules skip as today); ONLY if none of those produced a section, fall back to memory.md
    sections = []
    mtime = 0
    profile = confined(root, "memory/profile.md")
    if profile is not None:
        copied = read_copy(profile, secrets, dropped)
        if copied is not None:
            text = copied.decode("utf-8").strip()
            sections.append("## %s\n\n%s\n" % (fact_date("profile.md", text), text))
            mtime = max(mtime, os.path.getmtime(profile))
    log_dir = os.path.join(root, "memory", "log")
    if os.path.isdir(log_dir) and not os.path.islink(log_dir):
        try:
            names = sorted(os.listdir(log_dir))
        except OSError:
            names = []
        for name in names:
            if not name.endswith(".md") or sensitive_name(name):
                continue
            path = confined(root, "memory/log/" + name)
            if path is None:
                continue
            copied = read_copy(path, secrets, dropped)
            if copied is None:
                continue
            text = copied.decode("utf-8").strip()
            sections.append("## %s\n\n%s\n" % (fact_date(name, text), text))
            mtime = max(mtime, os.path.getmtime(path))
    # fallback to memory.md if no sections were added
    direct = confined(root, "memory.md")
    if not sections and direct is not None:
        copied = read_copy(direct, secrets, dropped)
        if copied is not None:
            sections.append("## memory\n\n" + copied.decode("utf-8").strip() + "\n")
            mtime = max(mtime, os.path.getmtime(direct))
    if not sections:
        body = "# Memory\n\n_No facts were exported._\n"
    else:
        ny_stamp_str = datetime.fromtimestamp(mtime, ZoneInfo("America/New_York")).strftime("%Y-%m-%d %H:%M %Z")
        body = "# Memory\n\n_Snapshot of the on-box memory files (newest file changed %s). The full memory is kept only on the Grok Bot server._\n\n" % ny_stamp_str + "\n".join(sections)
    # line-drop again
    body, lines = apply_line_drop(body)
    if dropped is not None:
        dropped[0] += len(lines)
    # check for empty sections after line drop
    has_content = any(line.strip() for section in sections for line in section.splitlines())
    if not has_content:
        return b"# Memory\n\n_No facts were exported._\n"
    return body.encode("utf-8")


def compile_routines(root, secrets, dropped):
    direct = confined(root, "routines.md")
    if direct is not None:
        copied = read_copy(direct, secrets, dropped)
        if copied is not None:
            return copied
    raw_path = confined(root, "routines.json")
    items = []
    if raw_path is not None:
        copied = read_copy(raw_path, secrets, dropped)
        if copied is not None:
            try:
                parsed = json.loads(copied.decode("utf-8"))
            except (UnicodeError, json.JSONDecodeError):
                parsed = None
            if isinstance(parsed, list):
                items = parsed
    lines = ["# Routines", ""]
    kept = 0
    for item in items:
        if not isinstance(item, dict):
            continue
        name = item.get("name")
        schedule = item.get("schedule")
        prompt = item.get("prompt")
        if not all(isinstance(value, str) and value.strip() for value in (name, schedule, prompt)):
            continue
        block = name + "\n" + schedule + "\n" + prompt
        # line-drop the block first
        block, lines_dropped = apply_line_drop(block)
        if dropped is not None:
            dropped[0] += len(lines_dropped)
        if sensitive_name(name):
            secrets[0] += 1
            continue
        if not name.strip() or not schedule.strip() or not prompt.strip():
            secrets[0] += 1
            continue
        lines.extend(["## " + name.strip(), "", "- schedule: " + schedule.strip(), "- prompt: " + prompt.strip(), ""])
        kept += 1
    if kept == 0:
        lines.append("_No routines were exported._")
        lines.append("")
    final_text = "\n".join(lines)
    # line-drop the final text again
    final_text, lines_dropped = apply_line_drop(final_text)
    if dropped is not None:
        dropped[0] += len(lines_dropped)
    return final_text.encode("utf-8")


def copy_skills(root, secrets, dropped):
    found = {}
    directory = os.path.join(root, "skills")
    if not os.path.isdir(directory) or os.path.islink(directory):
        return found
    try:
        names = sorted(os.listdir(directory))
    except OSError:
        return found
    for name in names:
        if not SKILL_FILE.match(name) or sensitive_name(name):
            continue
        path = confined(root, "skills/" + name)
        if path is None:
            continue
        copied = read_copy(path, secrets, dropped)
        if copied is None:
            continue
        found["skills/" + name] = copied
    return found


def copy_notes(root, secrets, dropped):
    found = {}
    directory = os.path.join(root, "notes")
    if not os.path.isdir(directory) or os.path.islink(directory):
        return found
    try:
        names = sorted(os.listdir(directory))
    except OSError:
        return found
    for name in names:
        if not NOTE_FILE.match(name) or sensitive_name(name):
            continue
        path = confined(root, "notes/" + name)
        if path is None:
            continue
        copied = read_copy(path, secrets, dropped)
        if copied is None:
            continue
        found["notes/" + name] = copied
    return found


def bot_display_name(profile, bot_id, secrets):
    try:
        parsed = json.loads(profile.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError):
        return bot_id
    if not isinstance(parsed, dict):
        return bot_id
    name = parsed.get("name")
    if not isinstance(name, str) or not name.strip():
        return bot_id
    if sensitive_text(name) or any(char in name for char in "\r\n"):
        secrets[0] += 1
        return bot_id
    return name.strip()


def build_bot(bot_id, root, account, stamp, extra_files=None, extra_meta=None):
    secrets = [0]
    dropped = [0]
    if os.path.islink(root) or not os.path.isdir(root):
        return None, secrets[0], dropped[0], True
    count_sensitive_names(root, secrets)
    profile_path = confined(root, "profile.json")
    if profile_path is None:
        profile = ('{"id":"%s","name":"%s"}\n' % (bot_id, bot_id)).encode("utf-8")
    else:
        copied = read_copy(profile_path, secrets, dropped)
        if copied is None:
            profile = ('{"id":"%s","name":"%s"}\n' % (bot_id, bot_id)).encode("utf-8")
        else:
            # check if the original has content hit
            with open(profile_path, "rb") as handle:
                orig = handle.read()
            if has_content_hit(orig.decode("utf-8")):
                profile = ('{"id":"%s","name":"%s"}\n' % (bot_id, bot_id)).encode("utf-8")
                secrets[0] += 1
            else:
                profile = copied
    files = {
        "profile.json": profile,
        "memory.md": compile_memory(root, secrets, dropped),
        "routines.md": compile_routines(root, secrets, dropped),
    }
    files.update(copy_skills(root, secrets, dropped))
    files.update(copy_notes(root, secrets, dropped))
    if extra_files:
        files.update(extra_files)
    listed = {}
    for rel in sorted(files):
        payload = files[rel]
        listed[rel] = {"size": len(payload), "sha256": hashlib.sha256(payload).hexdigest()}
    manifest = {
        "version": 1,
        "bot_name": bot_display_name(profile, bot_id, secrets),
        "bot_id": bot_id,
        "account": account,
        "exported_at": stamp,
        "files": listed,
    }
    if extra_meta:
        manifest["last_timestamp_ms"] = extra_meta.get("last_timestamp_ms", 0)
        manifest["carried_forward"] = extra_meta.get("carried_forward", False)
    files["manifest.json"] = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode("utf-8")
    return files, secrets[0], dropped[0], False


def write_root_zip(out_dir: str, zip_path: str) -> tuple[int, int]:
    # Create temporary file
    tmp_fd, tmp_path = tempfile.mkstemp(prefix=".gbrain-box-export.zip.", dir=os.path.dirname(zip_path))
    os.close(tmp_fd)
    
    try:
        with zipfile.ZipFile(tmp_path, 'w', zipfile.ZIP_DEFLATED) as zipf:
            total_entries = 0
            
            # Walk the directory tree
            for root, dirs, files in os.walk(out_dir):
                # Sort directories and files for deterministic order
                dirs.sort()
                files = sorted(files)
                
                # Directory entries for sub-directories (never out/ itself); skip symlink dirs
                dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(root, d))]
                rel_root = os.path.relpath(root, out_dir)
                if rel_root != ".":
                    arcdir = rel_root.replace(os.sep, "/") + "/"
                    info = zipfile.ZipInfo.from_file(root, arcdir)
                    zipf.writestr(info, b"", compress_type=zipfile.ZIP_DEFLATED)
                    total_entries += 1
                
                # Add file entries
                for file in files:
                    file_path = os.path.join(root, file)
                    rel_path = os.path.relpath(file_path, out_dir).replace(os.sep, "/")
                    
                    # Skip symlinks
                    if os.path.islink(file_path):
                        continue
                    
                    zipf.write(file_path, rel_path, compress_type=zipfile.ZIP_DEFLATED)
                    total_entries += 1
            
            # Set permissions
            os.chmod(tmp_path, 0o644)
            

        # Sync to disk after the zip is finalized
        fd = os.open(tmp_path, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        
        # Atomic replace
        os.replace(tmp_path, zip_path)
        
        # Set mtime to EXPORTED_AT if exists
        exported_at_path = os.path.join(out_dir, "EXPORTED_AT")
        if os.path.exists(exported_at_path):
            mtime = os.path.getmtime(exported_at_path)
            os.utime(zip_path, (mtime, mtime))
        
        return total_entries, os.path.getsize(zip_path)
    
    except Exception:
        # Clean up temp file on error
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def build_public(cfg):
    """Public project pages; opt-in through the export config key public_projects."""
    setting = cfg.get("public_projects")
    if not setting:
        return {}, None
    path = None if setting is True else os.path.expanduser(str(setting))
    try:
        return public_sources.build_public_pages(public_sources.load_config(path))
    except (ValueError, OSError) as error:
        raise SystemExit("config: public_projects: %s" % error)



def carry_figurines(out_dir):
    """Carry previous figurines forward, dropping unreadable ones.

    Returns a dict mapping paths relative to *out_dir* to file contents.
    Unreadable files are skipped and the fact that the carried tree is
    incomplete is reported on stderr.  The carried
    ``figurines/manifest.json`` is rewritten so that it lists only the
    files that were actually kept; if it cannot be read or is not valid
    JSON it is dropped from the result.  Never raises.
    """
    result = {}
    fig_dir = os.path.join(out_dir, "figurines")
    if not os.path.isdir(fig_dir):
        return result

    skipped = 0
    walk_failed = False

    def _onerror(_exc):
        nonlocal walk_failed
        walk_failed = True

    for dirpath, _dirnames, filenames in os.walk(fig_dir, onerror=_onerror):
        for fname in filenames:
            full = os.path.join(dirpath, fname)
            try:
                if os.path.islink(full):
                    continue
                with open(full, "rb") as fh:
                    blob = fh.read()
            except OSError:
                skipped += 1
                continue
            result[os.path.relpath(full, out_dir)] = blob

    manifest_key = "figurines/manifest.json"
    if (skipped or walk_failed) and manifest_key in result:
        try:
            manifest = json.loads(result[manifest_key].decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            manifest = None
        if not isinstance(manifest, dict):
            del result[manifest_key]
        else:
            designs = manifest.get("designs")
            if isinstance(designs, dict):
                kept_designs = {}
                file_count = 0
                byte_count = 0
                for design, entry in designs.items():
                    files = entry.get("files") if isinstance(entry, dict) else None
                    if not isinstance(files, dict):
                        continue
                    kept_files = {}
                    for rel, meta in files.items():
                        key = "figurines/" + design + "/" + rel
                        if key not in result:
                            key = "figurines/" + rel
                        if key not in result:
                            continue
                        size = len(result[key])
                        kept_files[rel] = (
                            meta if isinstance(meta, dict) else {"size": size}
                        )
                        file_count += 1
                        byte_count += size
                    if kept_files:
                        kept_designs[design] = {"files": kept_files}
                new_manifest = dict(manifest)
                new_manifest["designs"] = kept_designs
                new_manifest["file_count"] = file_count
                new_manifest["byte_count"] = byte_count
                try:
                    result[manifest_key] = (
                        json.dumps(new_manifest, indent=2, sort_keys=True)
                        + "\n"
                    ).encode("utf-8")
                except (TypeError, ValueError):
                    del result[manifest_key]

    if walk_failed and not result:
        sys.stderr.write(
            "figurines: previous figurines directory unreadable; "
            "nothing carried (unavailable)\n"
        )
    elif walk_failed and result:
        sys.stderr.write(
            "figurines: carried %d file(s) but some directories were "
            "unreadable\n" % len(result)
        )
    elif skipped:
        sys.stderr.write(
            "figurines: previous figurines incomplete; skipped unreadable: %d\n"
            % skipped
        )
    return result

def export_tree(bots, out_dir, dry_run, account, cfg, catch_up=False, ship_partial=False):
    stamp = ny_stamp()
    _start = run_log.now_et()
    def _rl(status, reason="", added=0, updated=0, skipped=0):
        run_log.write_export_run(cfg, account, catch_up, status, reason, added, updated, skipped, _start)
    try:
        if dry_run:
            for name in bots:
                files, secrets, dropped, missing = build_bot(name, bots[name], account, stamp)
                missing_note = " missing=1" if missing else ""
                sys.stdout.write("dry-run bot %s files=%s secrets_skipped=%s lines_dropped=%s%s\n" % (name, len(files) - 1 if files is not None and "manifest.json" in files else 0, secrets, dropped, missing_note))
            entity_files, entity_report = entity_pages.build_entity_pages(bots, cfg, cfg.get("entity_profile_only_bots") or ())
            for line in entity_pages.summary_lines(entity_report):
                sys.stdout.write("dry-run " + line + "\n")
            public_files, public_report = build_public(cfg)
            if public_report is not None:
                for line in public_sources.summary_lines(public_report):
                    sys.stdout.write("dry-run " + line + "\n")
            fcfg = figurines_source.load_config(cfg)
            if fcfg is not None:
                if fcfg.get("source") != "local":
                    sys.stdout.write("dry-run figurines: skipped (smb source is read only in a real run)\n")
                else:
                    try:
                        _files, _report = figurines_source.build_figurines(fcfg)
                    except ValueError as error:
                        raise SystemExit("config: figurines: " + str(error))
                    for line in figurines_source.summary_lines(_report):
                        sys.stdout.write("dry-run " + line + "\n")
                    if _report.get("error"):
                        sys.stderr.write("figurines: source unavailable; previous figurines kept\n")
            _rl("ok")
            return 0
        now = datetime.now(timezone.utc)
        lock_path = os.path.join(cfg["export_home"], "locks", account + ".lock")
        catch_up = catch_up or False
        if catch_up:
            stop = run_lock.stop_instant(now)
            refusal = run_lock.catchup_refusal(now, stop)
            if refusal:
                sys.stderr.write("catch-up refused: %s\n" % refusal)
                _rl("refused", "catchup_window")
                return 4
        else:
            stop = now + timedelta(seconds=chat_digest.SUMMARY_BUDGET_S + 900)
        lock = run_lock.acquire(lock_path, "catch-up" if catch_up else "snapshot", stop)
        if lock is None:
            reason = run_lock.fail_reason() or "lock_held"
            if not re.match(r"^[a-z0-9_]{1,40}$", reason):
                reason = "lock_held"
            sys.stderr.write("skipped: account lock held\n" if reason == "lock_held" else "skipped: %s\n" % reason)
            _rl("skipped", reason)
            return 5
        tree = staging_tree.StagingTree(out_dir)
        prev_handler = None
        building = [True]
        fcfg = None
        figurine_count = 0
        fig_report = None
        try:
            if tree.begin():
                sys.stderr.write("kept leftover staging from an interrupted run at %s.partial\n" % out_dir)
            guard = lambda path: scan_tree(path, allow_content_paths=frozenset({VIP_EXPORT_PATH}))
            if threading.current_thread() is threading.main_thread():
                prev_handler = signal.getsignal(signal.SIGTERM)
                def _term_handler(signum, frame):
                    if building[0]:
                        raise export_v2.StopReached()
                    else:
                        if callable(prev_handler):
                            prev_handler(signum, frame)
                        else:
                            signal.signal(signal.SIGTERM, signal.SIG_DFL)
                            os.kill(os.getpid(), signum)
                signal.signal(signal.SIGTERM, _term_handler)
            try:
                fcfg = figurines_source.load_config(cfg)
                if fcfg is not None:
                    try:
                        fig_files, fig_report = figurines_source.build_figurines(fcfg)
                    except ValueError as error:
                        raise SystemExit("config: figurines: " + str(error))
                    if fig_report.get("error"):
                        sys.stderr.write("figurines: source unavailable; carrying previous figurines\n")
                        fig_files = carry_figurines(out_dir)
                    figurine_count = len(fig_files)
                    if fig_files:
                        tree.write_files(fig_files)
                cb_cache = {}
                def cb(name, bot_files, meta):
                    files, secrets, dropped, missing = build_bot(name, bots[name], account, stamp, extra_files=bot_files, extra_meta=meta)
                    cb_cache[name] = (files, secrets, dropped, missing, bot_files, meta)
                    if files is not None and not missing:
                        tree.write_bot(name, files)
                def _ship(reason):
                    try:
                        summary = tree.ship_partial(reason, stamp, account, guard=guard, expected_bots=list(bots))
                    except Exception as error:
                        sys.stderr.write("partial publish failed (%s)\n" % type(error).__name__)
                        _rl("failed", "partial_ship_failed")
                        return "failed"
                    if summary is None:
                        return "refused"
                    zip_path = os.path.join(os.path.dirname(os.path.abspath(out_dir)), "gbrain-box-export.zip")
                    try:
                        n, size = write_root_zip(out_dir, zip_path)
                        sys.stdout.write("zip entries=%d bytes=%d\n" % (n, size))
                    except Exception as error:
                        sys.stderr.write("zip: failed to write gbrain-box-export.zip (%s)\n" % type(error).__name__)
                        sys.stderr.write("partial publish failed (%s)\n" % type(error).__name__)
                        partial_path = out_dir + ".partial"
                        bak_path = out_dir + ".bak"
                        try:
                            if os.path.exists(partial_path):
                                shutil.rmtree(partial_path)
                            os.rename(out_dir, partial_path)
                            if os.path.exists(bak_path):
                                os.rename(bak_path, out_dir)
                        except Exception as exc:
                            sys.stderr.write(
                                "partial publish rollback failed (%s)\n"
                                % type(exc).__name__
                            )
                        _rl("failed", "partial_ship_failed")
                        return "failed"
                    return "shipped"
                stop_check = (lambda: datetime.now(timezone.utc) >= stop) if catch_up else None
                deadline = None
                if catch_up:
                    deadline = time.monotonic() + max(0.0, (stop - datetime.now(timezone.utc)).total_seconds())
                v2 = export_v2.build_v2(bots, cfg, out_dir, account, catch_up=catch_up, stop_check=stop_check, deadline=deadline, on_bot_done=cb)
            except export_v2.StopReached:
                building[0] = False
                if ship_partial and tree.completed:
                    result = _ship("stop_reached")
                    if result == "shipped":
                        sys.stderr.write("stopped: hard stop reached; partial tree published (%d of %d bots)\n" % (len(tree.completed), len(bots)))
                        _rl("stopped", "partial_shipped")
                        return 6
                    elif result == "failed":
                        if os.path.isdir(tree.path):
                            tree.keep_unshipped()
                        return 8
                kept = tree.keep_unshipped()
                completed_count = len(tree.completed)
                msg = "stopped: hard stop reached; previous tree kept; publish skipped"
                if kept is not None:
                    if ship_partial:
                        if not tree.completed:
                            msg += " (%d finished bots kept unpublished; partial publish refused: no finished bot)" % completed_count
                        else:
                            msg += " (%d finished bots kept unpublished; partial publish refused: secret rule hit or nothing published)" % completed_count
                    else:
                        msg += " (%d finished bots kept unpublished; rerun with --ship-partial to publish them)" % completed_count
                elif ship_partial and not tree.completed:
                    msg += " (partial publish refused: no finished bot)"
                sys.stderr.write(msg + "\n")
                _rl("stopped", "stop_reached")
                return 6
            except Exception as exc:
                building[0] = False
                if ship_partial and tree.completed:
                    result = _ship("exception")
                    if result == "shipped":
                        sys.stderr.write("stopped: exception (%s); partial tree published (%d of %d bots)\n" % (type(exc).__name__, len(tree.completed), len(bots)))
                        _rl("stopped", "partial_shipped")
                        return 6
                    elif result == "failed":
                        if os.path.isdir(tree.path):
                            tree.keep_unshipped()
                        return 8
                elif tree.completed:
                    tree.keep_unshipped()
                raise
            building[0] = False
            built = []
            for name in bots:
                cached = cb_cache.get(name)
                if cached is not None:
                    files, secrets, dropped, missing, cached_bot_files, cached_bot_meta = cached
                    if (v2.bot_files.get(name) == cached_bot_files
                            and v2.bot_meta.get(name) == cached_bot_meta):
                        content_count = 0 if files is None else len(files) - (1 if "manifest.json" in files else 0)
                        built.append((name, files, content_count, secrets, dropped, missing))
                        continue
                files, secrets, dropped, missing = build_bot(name, bots[name], account, stamp, extra_files=v2.bot_files.get(name), extra_meta=v2.bot_meta.get(name))
                content_count = 0 if files is None else len(files) - (1 if "manifest.json" in files else 0)
                built.append((name, files, content_count, secrets, dropped, missing))
            entity_files, entity_report = entity_pages.build_entity_pages(bots, cfg, cfg.get("entity_profile_only_bots") or ())
            public_files, public_report = build_public(cfg)
            parent = os.path.dirname(os.path.abspath(out_dir)) or "."
            os.makedirs(parent, exist_ok=True)
            for name, files, _copied, _secrets, _dropped, missing in built:
                if missing or files is None:
                    continue
                tree.write_bot(name, files)
            account_files = []
            for rel, payload in v2.account_files.items():
                if not rel.endswith((".md", ".csv")):
                    account_files.append(rel)
                    continue
                text, lines = apply_line_drop(payload.decode("utf-8"))
                if len(lines) > 0:
                    v2.account_files[rel] = text.encode("utf-8")
                account_files.append(rel)
            all_files = {}
            for name, files, _copied, _secrets, _dropped, missing in built:
                if missing or files is None:
                    continue
                for rel, payload in files.items():
                    all_files[name + "/" + rel] = payload
            for rel, payload in v2.account_files.items():
                all_files[rel] = payload
            for rel, payload in entity_files.items():
                all_files[rel] = payload
            for rel, payload in public_files.items():
                all_files[rel] = payload
            zip_size = export_v2.zip_size(all_files)
            if zip_size > export_v2.ZIP_CAP and "email/email-index.csv" in all_files:
                try:
                    text = all_files["email/email-index.csv"].decode("utf-8")
                    rows = list(csv.DictReader(io.StringIO(text)))
                    today_yyyy_mm_dd = datetime.now(ZoneInfo("America/New_York")).strftime("%Y-%m-%d")
                    trimmed_rows = email_digest.trim_rows(rows, today_yyyy_mm_dd)
                    csv_bytes = email_digest.index_csv(trimmed_rows)
                    all_files["email/email-index.csv"] = csv_bytes
                    v2.account_files["email/email-index.csv"] = csv_bytes
                    zip_size = export_v2.zip_size(all_files)
                except Exception:
                    pass
            if zip_size > export_v2.ZIP_CAP:
                sys.stderr.write("oversize: export zip would exceed %d bytes; publisher will refuse\n" % export_v2.ZIP_CAP)
            stage_files = {}
            for rel, payload in v2.account_files.items():
                stage_files[rel] = payload
            for rel, payload in entity_files.items():
                stage_files[rel] = payload
            for rel, payload in public_files.items():
                stage_files[rel] = payload
            stage_files["EXPORTED_AT"] = (stamp + "\n").encode("utf-8")
            tree.write_files(stage_files)
            hits = scan_tree(tree.path, allow_content_paths=frozenset({VIP_EXPORT_PATH}))
            if hits:
                sys.stderr.write("refusing: secret rule hit in staged output (%d files)\n" % len(hits))
                tree.discard()
                _rl("failed", "secret_guard")
                return 7
            public_hits = public_infra.scan_tree(os.path.join(tree.path, "public")) if public_files else []
            if public_hits:
                sys.stderr.write("refusing: infra rule hit in staged public pages (%d files)\n" % len({h[0] for h in public_hits}))
                tree.discard()
                _rl("failed", "public_infra_guard")
                return 7
            tree.finalize_full()
            tree.clear_partial()
            for path, payload in v2.box_files.items():
                dir_path = os.path.dirname(path)
                os.makedirs(dir_path, mode=0o700, exist_ok=True)
                with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as handle:
                    handle.write(payload)
            zip_path = os.path.join(os.path.dirname(os.path.abspath(out_dir)), "gbrain-box-export.zip")
            try:
                n, size = write_root_zip(out_dir, zip_path)
                sys.stdout.write("zip entries=%d bytes=%d\n" % (n, size))
            except Exception as error:
                sys.stderr.write("zip: failed to write gbrain-box-export.zip (%s)\n" % type(error).__name__)
            for name, _files, copied, secrets, dropped, missing in built:
                missing_note = " missing=1" if missing else ""
                carried_note = " carried=1" if _files is not None and "manifest.json" in _files and json.loads(_files["manifest.json"].decode("utf-8")).get("carried_forward") else ""
                sys.stdout.write("bot %s files=%s secrets_skipped=%s lines_dropped=%s%s%s\n" % (name, copied, secrets, dropped, missing_note, carried_note))
            sys.stdout.write("account files=%d calls=%d stale=%d\n" % (len(account_files), v2.calls, len(v2.stale)))
            for line in entity_pages.summary_lines(entity_report):
                sys.stdout.write(line + "\n")
            if public_report is not None:
                for line in public_sources.summary_lines(public_report):
                    sys.stdout.write(line + "\n")
            if fcfg is not None:
                for line in figurines_source.summary_lines(fig_report):
                    sys.stdout.write(line + "\n")
            carried = sum(1 for _n, _f, *_rest in built if _f is not None and "manifest.json" in _f and json.loads(_f["manifest.json"].decode()).get("carried_forward"))
            secrets = sum(s for _n, _f, _c, s, *r in built)
            missing = sum(1 for _n, _f, _c, _s, _d, m in built if m)
            added = len(account_files) + sum((len(_f) if _f else 0) for _n, _f, *_r in built)
            added += len(public_files)
            added += figurine_count
            dropped_public = len(public_report["dropped"]) if public_report is not None else 0
            _rl("ok", added=added, updated=carried, skipped=secrets + missing + len(v2.stale) + dropped_public)
            return 0
        finally:
            if prev_handler is not None:
                signal.signal(signal.SIGTERM, prev_handler)
            tree.discard()
            run_lock.release(lock)
    except Exception:
        _rl("failed", "exception")
        raise


def allowlisted_feed(root):
    """Relative paths for a fail-closed signed tree. One directory level only."""
    found = []
    for rel in ("profile.json", "memory/profile.md"):
        path = os.path.join(root, *rel.split("/"))
        if os.path.isfile(path) and not os.path.islink(path):
            found.append(rel)
    for folder, suffix in (("memory/log", ".md"), ("attachments", ".md"), ("attachments", ".txt")):
        directory = os.path.join(root, *folder.split("/"))
        if not os.path.isdir(directory) or os.path.islink(directory):
            continue
        try:
            names = sorted(os.listdir(directory))
        except OSError:
            continue
        for name in names:
            if not name.endswith(suffix):
                continue
            path = os.path.join(directory, name)
            if os.path.isfile(path) and not os.path.islink(path):
                found.append(folder + "/" + name)
    return found


def export_fail_closed(bots, out_dir, dry_run, account, source):
    """Write EXPORTED_AT and a tree-level MANIFEST.json. Not the per-bot drop."""
    counts = {}
    files = []
    missing = []
    for name in bots:
        copied = 0
        secrets = 0
        root = bots[name]
        if os.path.islink(root) or not os.path.isdir(root):
            counts[name] = (0, 0)
            missing.append(name)
            continue
        for rel in allowlisted_feed(root):
            if sensitive_name(rel):
                secrets += 1
                continue
            src_path = os.path.join(root, *rel.split("/"))
            try:
                with open(src_path, "r", encoding="utf-8") as handle:
                    text = handle.read()
            except (OSError, UnicodeError):
                secrets += 1
                continue
            files.append((name, rel, text))
            copied += 1
        counts[name] = (copied, secrets)
    if dry_run:
        for name, (copied, secrets) in counts.items():
            missing_note = " missing=1" if name in missing else ""
            sys.stdout.write("dry-run bot %s files=%s secrets_skipped=%s%s\n" % (name, copied, secrets, missing_note))
        return 0
    parent = os.path.dirname(os.path.abspath(out_dir)) or "."
    os.makedirs(parent, exist_ok=True)
    staging = tempfile.mkdtemp(prefix=".box-export.", dir=parent)
    try:
        for name, rel, text in files:
            dest = os.path.join(staging, name, *rel.split("/"))
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with open(dest, "w", encoding="utf-8") as handle:
                handle.write(text)
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        lines = [stamp]
        for name, (copied, _secrets) in counts.items():
            lines.append("%s %s" % (name, copied))
        with open(os.path.join(staging, "EXPORTED_AT"), "w", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")
        listed = {}
        total = 0
        for name, rel, text in files:
            payload = text.encode("utf-8")
            listed[name + "/" + rel] = hashlib.sha256(payload).hexdigest()
            total += len(payload)
        manifest = {
            "version": 1,
            "account": account,
            "source": source,
            "exported_at": stamp,
            "files": dict(sorted(listed.items())),
            "file_count": len(listed),
            "byte_count": total,
        }
        with open(os.path.join(staging, "MANIFEST.json"), "w", encoding="utf-8") as handle:
            handle.write(json.dumps(manifest, indent=2) + "\n")
        backup = out_dir + ".bak"
        if os.path.isdir(backup):
            shutil.rmtree(backup)
        if os.path.isdir(out_dir):
            os.rename(out_dir, backup)
        os.rename(staging, out_dir)
        staging = None
        if os.path.isdir(backup):
            shutil.rmtree(backup)
    finally:
        if staging and os.path.isdir(staging):
            shutil.rmtree(staging)
    for name, (copied, secrets) in counts.items():
        sys.stdout.write("bot %s files=%s secrets_skipped=%s\n" % (name, copied, secrets))
    return 0


def main(argv):
    parser = argparse.ArgumentParser(description="Write per-bot export folders. Does not modify sources.")
    parser.add_argument("config", help="JSON file mapping bot name to an agent-data directory")
    parser.add_argument("--out", default=DEFAULT_OUT, help="account root to replace (default: %s)" % DEFAULT_OUT)
    parser.add_argument("--dry-run", action="store_true", help="print counts only; write nothing")
    parser.add_argument("--account", help="account tag written into each manifest")
    parser.add_argument("--source", help="feed source id; required with --fail-closed")
    parser.add_argument("--fail-closed", action="store_true", help="write EXPORTED_AT and a tree-level MANIFEST.json instead of per-bot folders")
    parser.add_argument("--ship-partial", action="store_true", help="if the run stops early (hard stop, SIGTERM, error), publish the finished bots plus carried-forward previous content with a PARTIAL.json marker; without it finished bots are kept unpublished in <out>.partial")
    parser.add_argument("--catch-up", action="store_true", help="one-time catch-up: no 480 s budget; allowed only outside 00:00-03:45 America/New_York with 2.5 h before the 02:45 stop")
    args = parser.parse_args(argv)
    if args.account is None or args.account.strip() == "" or not BOT_SLUG.match(args.account.strip()):
        raise SystemExit("config: --account must be a lowercase slug with no spaces")
    if args.ship_partial and args.fail_closed:
        raise SystemExit("config: --ship-partial is not valid with --fail-closed")
    if args.catch_up and args.fail_closed:
        raise SystemExit("config: --catch-up is not valid with --fail-closed")
    bots = load_bots(args.config)
    _cfg_start = run_log.now_et()
    try:
        cfg = export_v2.load_v2_config(args.config)
    except Exception:
        home = ""
        try:
            with open(args.config, encoding="utf-8") as handle:
                raw = json.load(handle)
            home = os.path.expanduser(raw.get("export_home") or "~/gbrain-export")
        except Exception:
            home = ""
        if home:
            run_log.write_export_run(
                {"export_home": home},
                (args.account or "").strip(),
                bool(args.catch_up),
                "failed",
                "exception",
                0, 0, 0,
                _cfg_start,
            )
        raise
    if args.fail_closed:
        if args.source is None or args.source.strip() == "" or not BOT_SLUG.match(args.source.strip()):
            raise SystemExit("config: --fail-closed requires --source as a lowercase slug")
        return export_fail_closed(bots, os.path.expanduser(args.out), args.dry_run, args.account.strip(), args.source.strip())
    if args.source is not None:
        raise SystemExit("config: --source is only valid with --fail-closed")
    return export_tree(bots, os.path.expanduser(args.out), args.dry_run, args.account.strip(), cfg, catch_up=args.catch_up, ship_partial=args.ship_partial)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
