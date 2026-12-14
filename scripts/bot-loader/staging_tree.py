"""Staging tree for atomic bot-tree publishing."""

import json
import os
import re
import shutil
import tempfile

_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


def _validate_rel(rel: str) -> None:
    """Validate a relative path key."""
    if not rel:
        raise ValueError("empty relative path")
    if "\\" in rel:
        raise ValueError(f"backslash in path: {rel!r}")
    if os.path.isabs(rel):
        raise ValueError(f"absolute path: {rel!r}")
    for part in rel.split("/"):
        if not part or part == ".." or part == ".":
            raise ValueError(f"bad path component in {rel!r}")


def _copytree_nosymlink(src: str, dst: str) -> None:
    """Copy *src* to *dst*, skipping symlinks."""
    os.makedirs(dst, exist_ok=True)
    for entry in os.listdir(src):
        s = os.path.join(src, entry)
        d = os.path.join(dst, entry)
        if os.path.islink(s):
            continue
        if os.path.isdir(s):
            _copytree_nosymlink(s, d)
        else:
            shutil.copy2(s, d)


def _has_finished_bot(staging: str) -> bool:
    """Return True if *staging* contains at least one finished bot folder.

    A finished bot folder is a non-hidden top-level directory whose
    ``manifest.json`` parses as a JSON object carrying a non-empty string
    ``bot_id`` key.  The decision is made purely on that manifest content,
    never on the directory name: a real bot legitimately called ``bots``,
    ``repos`` or ``projects`` is still counted, and auxiliary directories
    (``bots``, ``machines``, ``models``, ``repos``, ``projects``,
    ``email``, ``model-usage``, ``public``, entity-page trees, etc.) are
    not counted simply because they exist -- they have no ``manifest.json``
    with a ``bot_id``, so they fail the same test.  ``figurines`` is
    skipped unconditionally as a belt-and-braces measure, since its
    ``manifest.json`` describes designs rather than a bot and must never
    make a leftover staging tree look finished (which would let it clobber
    an older ``<out>.partial``).
    """
    try:
        entries = os.listdir(staging)
    except OSError:
        return False

    for entry in entries:
        if entry.startswith("."):
            continue
        if entry == "figurines":
            continue
        full = os.path.join(staging, entry)
        try:
            if not os.path.isdir(full):
                continue
            manifest = os.path.join(full, "manifest.json")
            if not os.path.isfile(manifest):
                continue
            with open(manifest, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError, TypeError):
            continue
        if not isinstance(data, dict):
            continue
        bot_id = data.get("bot_id")
        if isinstance(bot_id, str) and bot_id.strip():
            return True
    return False


class StagingTree:
    """Manages a staging directory for atomic tree publication."""

    def __init__(self, out_dir: str) -> None:
        if not out_dir:
            raise ValueError("out_dir must not be empty")
        self._out_dir = out_dir.rstrip("/")
        self._staging = self._out_dir + ".staging"
        self._partial = self._out_dir + ".partial"
        self._backup = self._out_dir + ".bak"
        self._completed: list[str] = []

    @property
    def path(self) -> str:
        return self._staging

    @property
    def completed(self) -> list[str]:
        return list(self._completed)

    # ------------------------------------------------------------------ begin

    def begin(self) -> bool:
        if not self._out_dir:
            raise ValueError("out_dir must not be empty")
        norm = os.path.normpath(self._staging)
        out = os.path.normpath(self._out_dir)
        if norm == out or norm.startswith(out + os.sep):
            raise ValueError("staging path is inside or equals out_dir")
        leftover = False
        if os.path.exists(self._staging):
            if _has_finished_bot(self._staging):
                if os.path.exists(self._partial):
                    shutil.rmtree(self._partial)
                os.rename(self._staging, self._partial)
                leftover = True
            else:
                shutil.rmtree(self._staging)
        os.makedirs(self._staging, mode=0o700, exist_ok=True)
        return leftover

    # -------------------------------------------------------------- write_bot

    def write_bot(self, name: str, files: dict[str, bytes]) -> None:
        if not _NAME_RE.match(name):
            raise ValueError(f"invalid bot name: {name!r}")
        for rel in files:
            _validate_rel(rel)
        tmp = os.path.join(
            self._staging, f".{name}.tmp-{os.getpid()}"
        )
        try:
            os.makedirs(tmp)
            for rel, data in files.items():
                fpath = os.path.join(tmp, rel)
                os.makedirs(os.path.dirname(fpath), exist_ok=True)
                fd, tname = tempfile.mkstemp(
                    dir=os.path.dirname(fpath)
                )
                try:
                    os.write(fd, data)
                    os.fsync(fd)
                finally:
                    os.close(fd)
                os.chmod(tname, 0o644)
                os.replace(tname, fpath)
            final = os.path.join(self._staging, name)
            old: str | None = None
            if os.path.exists(final):
                old = final + f".old-{os.getpid()}"
                os.rename(final, old)
            os.rename(tmp, final)
            if old is not None:
                shutil.rmtree(old)
        except BaseException:
            if os.path.exists(tmp):
                shutil.rmtree(tmp)
            raise
        if name in self._completed:
            self._completed.remove(name)
        self._completed.append(name)

    # ------------------------------------------------------------ write_files

    def write_files(self, files: dict[str, bytes]) -> None:
        for rel, data in files.items():
            _validate_rel(rel)
            first = rel.split("/")[0]
            if first in self._completed:
                raise ValueError(
                    f"key {rel!r} targets completed bot folder {first!r}"
                )
            fpath = os.path.join(self._staging, rel)
            os.makedirs(os.path.dirname(fpath), exist_ok=True)
            fd, tname = tempfile.mkstemp(dir=os.path.dirname(fpath))
            try:
                os.write(fd, data)
                os.fsync(fd)
            finally:
                os.close(fd)
            os.chmod(tname, 0o644)
            os.replace(tname, fpath)

    # --------------------------------------------------------- finalize_full

    def _atomic_swap(self, src: str) -> bool:
        """Swap *src* into out_dir via backup.  Returns False on guard hit."""
        if os.path.exists(self._backup):
            shutil.rmtree(self._backup)
        had_out = os.path.exists(self._out_dir)
        if had_out:
            os.rename(self._out_dir, self._backup)
        try:
            os.rename(src, self._out_dir)
        except BaseException:
            if had_out:
                os.rename(self._backup, self._out_dir)
            raise
        return True

    def finalize_full(self, guard=None) -> bool:
        if guard is not None:
            hits = guard(self._staging)
            if hits:
                return False
        return self._atomic_swap(self._staging)

    # ---------------------------------------------------------- ship_partial

    def ship_partial(
        self,
        reason: str,
        stamp: str,
        account: str,
        guard=None,
        expected_bots: list[str] | None = None,
    ) -> dict | None:
        if not self._completed:
            return None
        pid = os.getpid()
        base = os.path.basename(self._out_dir)
        composed = os.path.join(
            os.path.dirname(self._out_dir),
            f".{base}.partial-{pid}",
        )
        try:
            os.makedirs(composed)
            # (1) copy non-hidden entries from staging
            staging_entries: set[str] = set()
            if os.path.isdir(self._staging):
                for entry in os.listdir(self._staging):
                    if entry.startswith("."):
                        continue
                    staging_entries.add(entry)
                    s = os.path.join(self._staging, entry)
                    d = os.path.join(composed, entry)
                    if os.path.islink(s):
                        continue
                    if os.path.isdir(s):
                        _copytree_nosymlink(s, d)
                    else:
                        shutil.copy2(s, d)
            # (2) carry forward from old out_dir
            carried_bots: list[str] = []
            carried_entries: list[str] = []
            if os.path.isdir(self._out_dir):
                for entry in os.listdir(self._out_dir):
                    if entry in ("EXPORTED_AT", "PARTIAL.json"):
                        continue
                    if entry in staging_entries:
                        continue
                    s = os.path.join(self._out_dir, entry)
                    if os.path.islink(s):
                        continue
                    d = os.path.join(composed, entry)
                    if os.path.isdir(s):
                        _copytree_nosymlink(s, d)
                    else:
                        shutil.copy2(s, d)
                    if expected_bots is not None and entry in expected_bots:
                        carried_bots.append(entry)
                    else:
                        carried_entries.append(entry)
            # (3) metadata
            bot_set = set(expected_bots) if expected_bots else set(self._completed)
            missing = sorted(bot_set - set(self._completed) - set(carried_bots))
            partial = {
                "version": 1,
                "partial": True,
                "reason": reason,
                "account": account,
                "stamp": stamp,
                "completed": sorted(self._completed),
                "carried": sorted(carried_bots),
                "missing": missing,
                "carried_entries": sorted(carried_entries),
            }
            with open(os.path.join(composed, "EXPORTED_AT"), "w") as f:
                f.write(stamp + "\n")
            with open(os.path.join(composed, "PARTIAL.json"), "w") as f:
                f.write(json.dumps(partial, indent=2, sort_keys=True) + "\n")
            # guard
            if guard is not None:
                hits = guard(composed)
                if hits:
                    shutil.rmtree(composed)
                    return None
            # atomic swap
            self._atomic_swap(composed)
            # cleanup staging
            if os.path.isdir(self._staging):
                shutil.rmtree(self._staging)
            return partial
        except BaseException:
            if os.path.exists(composed):
                shutil.rmtree(composed)
            raise

    # -------------------------------------------------------- keep_unshipped

    def keep_unshipped(self) -> str | None:
        if not self._completed:
            if os.path.isdir(self._staging):
                shutil.rmtree(self._staging)
            return None
        if os.path.exists(self._partial):
            shutil.rmtree(self._partial)
        os.rename(self._staging, self._partial)
        return self._partial

    # --------------------------------------------------------------- discard

    def discard(self) -> None:
        if os.path.isdir(self._staging):
            shutil.rmtree(self._staging)

    # --------------------------------------------------------- clear_partial

    def clear_partial(self) -> None:
        """Remove <out>.partial if it exists. Does NOT touch <out>.bak."""
        try:
            shutil.rmtree(self._partial)
        except FileNotFoundError:
            pass
