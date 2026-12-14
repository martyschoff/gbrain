"""Text-only export source for figurine design folders."""

import hashlib
import json
import os
import re
import stat
import subprocess
import tempfile

from secret_rules import secret_name
from export_deny import denied_name
from line_drop import apply_line_drop

# ---------------------------------------------------------------------------
# Hard ceilings
# ---------------------------------------------------------------------------
_CEILINGS = {
    "max_file_bytes": 262144,
    "max_total_bytes": 393216,
    "max_files": 500,
    "max_depth": 6,
    "timeout_s": 300,
}

_DEFAULTS = {
    "extensions": [".md", ".txt", ".json"],
    "max_depth": 4,
    "max_file_bytes": 65536,
    "max_total_bytes": 196608,
    "max_files": 200,
    "timeout_s": 60,
    "protocol": "SMB3",
    "smbclient": "smbclient",
}

_ALLOWED_EXTENSIONS = frozenset({".md", ".txt", ".json"})

# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class SourceError(Exception):
    """Raised when a source cannot provide data."""


# ---------------------------------------------------------------------------
# Config loader
# ---------------------------------------------------------------------------


def load_config(cfg: dict) -> dict | None:
    """Extract and validate the 'figurines' section from *cfg*.

    Returns *None* when the section is absent or disabled.
    Raises *ValueError* on invalid configuration.
    """
    fcfg = cfg.get("figurines")
    if fcfg is None:
        return None
    if not isinstance(fcfg, dict):
        raise ValueError("figurines config must be a dict")
    if not fcfg.get("enabled", False):
        return None

    result = dict(_DEFAULTS)
    result.update(fcfg)

    # --- required fields ---------------------------------------------------
    source = result.get("source")
    if source not in ("smb", "local"):
        raise ValueError("source must be 'smb' or 'local'")
    result["source"] = source

    if source == "smb":
        for key in ("host", "share", "path", "username", "password_env"):
            val = result.get(key)
            if not isinstance(val, str) or not val:
                raise ValueError(f"missing or invalid {key}")
    else:
        root = result.get("root")
        if not isinstance(root, str) or not root:
            raise ValueError("missing or invalid root")

    # --- extensions (narrow only) ------------------------------------------
    exts = result.get("extensions")
    if not isinstance(exts, list) or not exts:
        raise ValueError("extensions must be a non-empty list")
    for e in exts:
        if not isinstance(e, str) or e.lower() not in _ALLOWED_EXTENSIONS:
            raise ValueError("extensions may only contain .md, .txt, .json")
    result["extensions"] = [e.lower() for e in exts]

    # --- numeric limits with clamping --------------------------------------
    for key, ceiling in _CEILINGS.items():
        val = result.get(key)
        if not isinstance(val, (int, float)) or val < 0:
            raise ValueError(f"invalid {key}")
        result[key] = min(int(val), ceiling)

    # --- optional strings --------------------------------------------------
    for key in ("smbclient", "protocol"):
        val = result.get(key)
        if not isinstance(val, str) or not val:
            raise ValueError(f"invalid {key}")

    return result


# ---------------------------------------------------------------------------
# Path validation
# ---------------------------------------------------------------------------

_BAD_CHARS = re.compile(r'[\\";\n\r\x00]')
_COMPONENT_RE = re.compile(r"^[A-Za-z0-9._ -]{1,100}$")
_DESIGN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def _validate_rel(rel: str) -> None:
    """Raise *SourceError* if *rel* contains unsafe characters or components."""
    if _BAD_CHARS.search(rel):
        raise SourceError("invalid path")
    for part in rel.split("/"):
        if part in (".", ".."):
            raise SourceError("invalid path")


# ---------------------------------------------------------------------------
# LocalSource
# ---------------------------------------------------------------------------


class LocalSource:
    """Read files from a local directory tree."""

    def __init__(self, root: str):
        self._root = os.path.realpath(root)

    def walk(self):
        """Yield ``(rel_path, size)`` for every regular, non-symlink file."""
        if not os.path.isdir(self._root):
            raise SourceError("source root unavailable")
        try:
            walker = os.walk(self._root, followlinks=False)
            for dirpath, dirnames, filenames in walker:
                dirnames[:] = [
                    d for d in dirnames
                    if not os.path.islink(os.path.join(dirpath, d))
                ]
                for fname in filenames:
                    fpath = os.path.join(dirpath, fname)
                    try:
                        st = os.lstat(fpath)
                    except OSError:
                        continue
                    if not stat.S_ISREG(st.st_mode):
                        continue
                    rel = os.path.relpath(fpath, self._root).replace(os.sep, "/")
                    yield rel, st.st_size
        except OSError:
            raise SourceError("source root unreadable") from None

    def read(self, rel: str) -> bytes:
        """Return the bytes of *rel* inside the root directory."""
        _validate_rel(rel)
        fpath = os.path.realpath(os.path.join(self._root, rel))
        if not fpath.startswith(self._root + os.sep) and fpath != self._root:
            raise SourceError("path escapes root")
        try:
            with open(fpath, "rb") as fh:
                return fh.read()
        except OSError:
            raise SourceError("source file unreadable") from None


# ---------------------------------------------------------------------------
# SmbSource
# ---------------------------------------------------------------------------

_VERB_RE = re.compile(
    r"^(cd|ls|recurse\s+ON|get)\b", re.IGNORECASE
)


def _assert_readonly(cmd: str) -> None:
    """Ensure every semicolon-separated verb is in the allowed set."""
    for part in cmd.split(";"):
        part = part.strip()
        if not part:
            continue
        if not _VERB_RE.match(part):
            raise SourceError("non-read-only command")


class SmbSource:
    """Read files from an SMB share via the *smbclient* CLI."""

    def __init__(self, fcfg: dict, runner=subprocess.run,
                 environ=None):
        self._host = fcfg["host"]
        self._share = fcfg["share"]
        self._path = fcfg["path"]
        self._username = fcfg["username"]
        self._password_env = fcfg["password_env"]
        self._smbclient = fcfg.get("smbclient", "smbclient")
        self._protocol = fcfg.get("protocol", "SMB3")
        self._timeout = fcfg.get("timeout_s", 60)
        self._runner = runner if runner is not None else subprocess.run
        self._environ = environ if environ is not None else os.environ

    # -- helpers ------------------------------------------------------------

    def _password(self) -> str:
        pw = self._environ.get(self._password_env, "")
        if not pw:
            raise SourceError("credentials unavailable")
        return pw

    def _scrub(self, text: str) -> str:
        """Remove password and host from *text*."""
        pw = self._environ.get(self._password_env, "")
        if pw:
            text = text.replace(pw, "***")
        text = text.replace(self._host, "***")
        return text

    def _run(self, commands: str) -> str:
        """Execute *commands* via smbclient; return stdout."""
        _assert_readonly(commands)
        pw = self._password()
        fd, authfile = tempfile.mkstemp()
        try:
            with os.fdopen(fd, "w") as af:
                af.write(f"username={self._username}\n")
                af.write(f"password={pw}\n")
                af.write("domain=.\n")
            os.chmod(authfile, 0o600)
            argv = [
                self._smbclient,
                f"//{self._host}/{self._share}",
                "-A", authfile,
                "-m", self._protocol,
                "-c", commands,
            ]
            try:
                proc = self._runner(
                    argv, capture_output=True, text=True,
                    timeout=self._timeout,
                )
            except subprocess.TimeoutExpired:
                raise SourceError("smbclient timed out") from None
            except (OSError, subprocess.SubprocessError):
                raise SourceError("smbclient unavailable") from None
            output = proc.stdout or ""
            if proc.returncode != 0 or "NT_STATUS" in output:
                stderr = self._scrub(proc.stderr or "")
                raise SourceError(
                    f"smbclient failed: {stderr}" if stderr
                    else "smbclient failed"
                )
            return output
        finally:
            try:
                os.unlink(authfile)
            except OSError:
                pass

    # -- public API ---------------------------------------------------------

    def walk(self):
        """Yield ``(rel_path, size)`` parsed from ``recurse ON; ls``."""
        commands = f'cd "{self._path}"; recurse ON; ls'
        output = self._run(commands)
        yield from self._parse_ls(output)

    def read(self, rel: str) -> bytes:
        """Download *rel* via ``get`` and return its bytes."""
        _validate_rel(rel)
        parts = rel.rsplit("/", 1)
        if len(parts) == 2:
            dir_part, base = parts
            cd_path = f"{self._path}/{dir_part}"
        else:
            base = parts[0]
            cd_path = self._path
        tmpdir = tempfile.mkdtemp()
        try:
            local_path = os.path.join(tmpdir, base)
            commands = f'cd "{cd_path}"; get "{base}" "{local_path}"'
            self._run(commands)
            try:
                with open(local_path, "rb") as fh:
                    return fh.read()
            except OSError:
                raise SourceError("downloaded file unreadable") from None
        finally:
            _rmtree(tmpdir)

    # -- ls parser ----------------------------------------------------------

    def _parse_ls(self, output: str):
        """Parse ``recurse ON; ls`` output into ``(rel, size)`` pairs."""
        current_dir = ""
        for line in output.splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            # Folder header: starts with '\'
            if stripped.startswith("\\"):
                raw = stripped[1:].replace("\\", "/").strip("/")
                norm_path = self._path.replace("\\", "/").strip("/")
                if norm_path and raw.startswith(norm_path):
                    remainder = raw[len(norm_path):]
                    if remainder == "" or remainder.startswith("/"):
                        raw = remainder
                current_dir = raw.strip("/")
                continue
            # Totals line
            if "blocks of size" in stripped:
                continue
            # Entry line (indented)
            if line.startswith("  "):
                m = re.match(
                    r"^  (.+?)\s{2,}([ADHSRN]+)\s+(\d+)\s+"
                    r"[A-Z][a-z]{2}\s+[A-Z][a-z]{2}\s+\d{1,2}\s+"
                    r"\d{2}:\d{2}:\d{2}\s+\d{4}\s*$",
                    line,
                )
                if not m:
                    continue
                name, attrs, size_str = m.group(1), m.group(2), m.group(3)
                if "D" in attrs:
                    continue
                if name in (".", ".."):
                    continue
                rel = (
                    f"{current_dir}/{name}" if current_dir else name
                ).replace("\\", "/")
                yield rel, int(size_str)


def _rmtree(path: str) -> None:
    """Remove a directory tree, ignoring errors."""
    import shutil
    shutil.rmtree(path, ignore_errors=True)


# ---------------------------------------------------------------------------
# build_figurines
# ---------------------------------------------------------------------------


def build_figurines(
    fcfg: dict,
    *,
    source=None,
    environ=None,
    runner=None,
) -> tuple[dict[str, bytes], dict]:
    """Walk *source* and return ``(files, report)``.

    *files* maps ``"figurines/<design>/<rel>"`` to UTF-8 bytes.
    *report* is a dict of counters (see module docstring / spec).
    """
    report: dict = {
        "designs": 0,
        "written": 0,
        "skipped_name": 0,
        "skipped_depth": 0,
        "skipped_ext": 0,
        "skipped_size": 0,
        "skipped_secret": 0,
        "skipped_decode": 0,
        "skipped_cap": 0,
        "lines_dropped": 0,
        "error": None,
    }

    if source is None:
        if fcfg.get("source") == "local":
            source = LocalSource(fcfg["root"])
        else:
            source = SmbSource(fcfg, runner=runner, environ=environ)

    max_depth = fcfg.get("max_depth", 4)
    max_file_bytes = fcfg.get("max_file_bytes", 65536)
    max_total_bytes = fcfg.get("max_total_bytes", 196608)
    max_files = fcfg.get("max_files", 200)
    extensions = frozenset(
        e.lower() for e in fcfg.get("extensions", [".md", ".txt", ".json"])
    )

    # Collect and sort candidates for deterministic processing
    try:
        candidates = sorted(source.walk(), key=lambda t: t[0])
    except (SourceError, OSError, subprocess.TimeoutExpired,
            subprocess.SubprocessError):
        report["error"] = "source_unavailable"
        return {}, report

    files: dict[str, bytes] = {}
    designs: dict[str, dict] = {}
    total_bytes = 0
    file_count = 0

    for rel, listed_size in candidates:
        # --- name validation ------------------------------------------------
        if _BAD_CHARS.search(rel):
            report["skipped_name"] += 1
            continue
        parts = rel.split("/")
        if any(p in (".", "..") for p in parts):
            report["skipped_name"] += 1
            continue
        design = parts[0]
        if not _DESIGN_RE.match(design):
            report["skipped_name"] += 1
            continue
        if not all(_COMPONENT_RE.match(p) for p in parts):
            report["skipped_name"] += 1
            continue

        # --- depth ----------------------------------------------------------
        if len(parts) - 1 > max_depth:
            report["skipped_depth"] += 1
            continue

        # --- extension ------------------------------------------------------
        _, ext = os.path.splitext(rel)
        if ext.lower() not in extensions:
            report["skipped_ext"] += 1
            continue

        # --- size -----------------------------------------------------------
        if listed_size > max_file_bytes:
            report["skipped_size"] += 1
            continue

        # --- secret name ----------------------------------------------------
        if secret_name(rel) or denied_name(rel):
            report["skipped_secret"] += 1
            continue

        # --- read -----------------------------------------------------------
        try:
            raw = source.read(rel)
        except (SourceError, OSError, subprocess.TimeoutExpired,
                subprocess.SubprocessError):
            report["error"] = "source_unavailable"
            return {}, report

        if len(raw) > max_file_bytes:
            report["skipped_size"] += 1
            continue

        # --- decode ---------------------------------------------------------
        if b"\x00" in raw:
            report["skipped_decode"] += 1
            continue
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            report["skipped_decode"] += 1
            continue

        # --- secret content -------------------------------------------------
        text, dropped = apply_line_drop(text)
        report["lines_dropped"] += len(dropped)
        if dropped and not text.strip():
            report["skipped_secret"] += 1
            continue

        # --- cap check ------------------------------------------------------
        encoded = text.encode("utf-8").replace(b"\r\n", b"\n")
        if file_count >= max_files or total_bytes + len(encoded) > max_total_bytes:
            report["skipped_cap"] += 1
            continue

        # --- store ----------------------------------------------------------
        key = f"figurines/{rel}"
        files[key] = encoded
        file_count += 1
        total_bytes += len(encoded)
        report["written"] += 1

        rel_under_design = "/".join(parts[1:]) if len(parts) > 1 else ""
        if design not in designs:
            designs[design] = {"files": {}}
            report["designs"] += 1
        if rel_under_design:
            designs[design]["files"][rel_under_design] = {
                "size": len(encoded),
                "sha256": hashlib.sha256(encoded).hexdigest(),
            }

    # --- manifest -----------------------------------------------------------
    manifest = {
        "version": 1,
        "designs": designs,
        "file_count": file_count,
        "byte_count": total_bytes,
    }
    files["figurines/manifest.json"] = (
        json.dumps(manifest, sort_keys=True, indent=2) + "\n"
    ).encode("utf-8")

    return files, report


# ---------------------------------------------------------------------------
# summary_lines
# ---------------------------------------------------------------------------


def summary_lines(report: dict) -> list[str]:
    """Return human-readable summary lines for *report*."""
    skipped = sum(
        report.get(k, 0)
        for k in (
            "skipped_name", "skipped_depth", "skipped_ext",
            "skipped_size", "skipped_secret", "skipped_decode",
            "skipped_cap",
        )
    )
    line = (
        f"figurines designs={report.get('designs', 0)} "
        f"written={report.get('written', 0)} "
        f"skipped={skipped} "
        f"lines_dropped={report.get('lines_dropped', 0)}"
    )
    if report.get("error"):
        line += f" error={report['error']}"
    return [line]
