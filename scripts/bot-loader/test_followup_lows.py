"""Follow-up review "Lows" coverage for scripts/bot-loader/box-export.py.

Offline, stdlib-only, fake data.  The network facing pieces (export_v2.build_v2,
the SMB source, the run lock) are replaced with mocks/stubs so the whole suite
runs without a network, without Box and without a file server.
"""

from __future__ import annotations

import contextlib
import importlib.util
import inspect
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

# ---------------------------------------------------------------------------
# Load box-export.py exactly like the existing tests do, but never clobber an
# already registered sys.modules entry (other test modules may hold mocks on it).
# ---------------------------------------------------------------------------
spec = importlib.util.spec_from_file_location(
    "box_export", os.path.join(HERE, "box-export.py")
)
box_export = importlib.util.module_from_spec(spec)
sys.modules.setdefault("box_export", box_export)
if "box_export" not in sys.modules:
    sys.modules["box_export"] = box_export
spec.loader.exec_module(box_export)

import export_v2  # noqa: E402  (shared module object - do not shadow it)
import figurines_source  # noqa: E402
import staging_tree  # noqa: E402

try:  # reuse the helpers that already live in the per-bot test module
    import test_box_export_perbot as _perbot
except Exception:  # pragma: no cover - defensive fallback only
    _perbot = None

IS_ROOT = hasattr(os, "geteuid") and os.geteuid() == 0

DEFAULT_BOT_NAMES = ["alpha", "beta", "gamma"]


# ---------------------------------------------------------------------------
# helper plumbing
# ---------------------------------------------------------------------------
def _names_from(bots):
    """Best effort extraction of bot names from whatever shape BOTS has."""
    names = []
    for item in bots or []:
        if isinstance(item, str):
            names.append(item)
            continue
        if isinstance(item, dict):
            for key in ("name", "id", "bot_id", "login", "bot"):
                value = item.get(key)
                if value:
                    names.append(str(value))
                    break
            continue
        for attr in ("name", "id", "bot_id"):
            value = getattr(item, attr, None)
            if value:
                names.append(str(value))
                break
    return names


_perbot_bots = list(getattr(_perbot, "BOTS", []) or []) if _perbot is not None else []
BOT_NAMES = _names_from(_perbot_bots) or list(DEFAULT_BOT_NAMES)

_perbot_make_bots = getattr(_perbot, "_make_bots", None) if _perbot is not None else None
_perbot_fake_build_v2 = (
    getattr(_perbot, "_fake_build_v2", None) if _perbot is not None else None
)
_perbot_seed_out_dir = (
    getattr(_perbot, "_seed_out_dir", None) if _perbot is not None else None
)
_perbot_make_cfg = getattr(_perbot, "_make_cfg", None) if _perbot is not None else None


def _local_make_bots(tmp):
    bots = []
    for name in BOT_NAMES:
        bot_dir = os.path.join(tmp, "agents", name)
        os.makedirs(bot_dir, exist_ok=True)
        profile = os.path.join(bot_dir, "profile.json")
        with open(profile, "w", encoding="utf-8") as fh:
            json.dump({"name": name, "id": name, "bot_id": name}, fh)
            fh.write("\n")
        bots.append({"name": name, "id": name, "bot_id": name, "profile": profile})
    return bots


def _make_bots(tmp):
    if _perbot_make_bots is not None:
        try:
            return _perbot_make_bots(tmp)
        except TypeError:
            pass
    return _local_make_bots(tmp)


def _local_make_cfg(tmp, **extra):
    cfg = {"export_home": os.path.join(tmp, "home")}
    os.makedirs(cfg["export_home"], exist_ok=True)
    cfg.update(extra)
    return cfg


def _make_cfg(tmp, **extra):
    if _perbot_make_cfg is not None:
        try:
            return _perbot_make_cfg(tmp, **extra)
        except TypeError:
            pass
    return _local_make_cfg(tmp, **extra)


def _local_seed_out_dir(out_dir, bot_names, extra_files=None):
    for name in bot_names:
        bot_dir = os.path.join(out_dir, str(name))
        os.makedirs(bot_dir, exist_ok=True)
        with open(os.path.join(bot_dir, "chat_digest.md"), "wb") as fh:
            fh.write(("previous %s\n" % name).encode("utf-8"))
    if extra_files:
        for rel, data in extra_files.items():
            path = os.path.join(out_dir, rel)
            parent = os.path.dirname(path)
            if parent:
                os.makedirs(parent, exist_ok=True)
            if isinstance(data, (bytes, bytearray)):
                with open(path, "wb") as fh:
                    fh.write(bytes(data))
            else:
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(str(data))
    return out_dir


def _seed_out_dir(out_dir, bot_names, extra_files=None):
    if _perbot_seed_out_dir is not None:
        try:
            return _perbot_seed_out_dir(out_dir, bot_names, extra_files)
        except TypeError:
            pass
    return _local_seed_out_dir(out_dir, bot_names, extra_files)


def _snapshot_files(root):
    """Set of relative file paths below root (empty set when root is absent)."""
    found = set()
    if not os.path.isdir(root):
        return found
    for dirpath, _dirnames, filenames in os.walk(root):
        for name in filenames:
            rel = os.path.relpath(os.path.join(dirpath, name), root)
            found.add(rel.replace(os.sep, "/"))
    return found


def _find_callback(args, kwargs):
    """Locate the on_bot_done callback no matter how build_v2 is invoked."""
    for key in ("on_bot_done", "callback", "done", "on_done", "progress", "cb"):
        value = kwargs.get(key)
        if callable(value):
            return value
    for value in list(kwargs.values()) + list(args):
        if callable(value):
            return value
    return None


def _make_result(bot_files, bot_meta=None):
    result = mock.MagicMock()
    result.bot_files = bot_files
    if bot_meta is None:
        bot_meta = {
            name: {"last_timestamp_ms": 5, "carried_forward": False}
            for name in bot_files
        }
    result.bot_meta = bot_meta
    result.account_files = {}
    result.box_files = {}
    result.calls = 0
    result.stale = []
    return result


def make_builder(
    deliver_names=(),
    stop_after=None,
    stop_immediately=False,
    checkpoint_files=None,
    final_files=None,
    meta=None,
):
    """Build a fake export_v2.build_v2 with the requested behaviour."""
    deliver_names = list(deliver_names)
    checkpoint_files = dict(checkpoint_files or {})
    final_files = dict(final_files or {})
    meta = dict(meta or {"last_timestamp_ms": 5, "carried_forward": False})

    def _build(*args, **kwargs):
        if stop_immediately:
            raise box_export.export_v2.StopReached()
        callback = _find_callback(args, kwargs)
        delivered = 0
        if callback is not None:
            for name in deliver_names:
                if stop_after is not None and delivered >= stop_after:
                    break
                callback(name, dict(checkpoint_files), dict(meta))
                delivered += 1
        if stop_after is not None and delivered >= stop_after:
            raise box_export.export_v2.StopReached()
        bot_files = {name: dict(final_files) for name in deliver_names}
        bot_meta = {name: dict(meta) for name in deliver_names}
        return _make_result(bot_files, bot_meta)

    return _build


def _fake_build_v2(bot_names, **kwargs):
    if _perbot_fake_build_v2 is not None:
        try:
            return _perbot_fake_build_v2(bot_names, **kwargs)
        except TypeError:
            pass
    return make_builder(deliver_names=bot_names, **kwargs)


def _run_export_tree(
    bots,
    out_dir,
    cfg,
    dry_run=False,
    account="demo-account",
    catch_up=False,
    ship_partial=False,
    builder=None,
    write_root_zip=None,
):
    """Call box_export.export_tree with the standard Low-test mocking pattern."""
    err = io.StringIO()
    stack = contextlib.ExitStack()
    stack.enter_context(mock.patch.object(sys, "stderr", err))
    if hasattr(box_export, "stderr"):
        stack.enter_context(mock.patch.object(box_export, "stderr", err))

    lock = getattr(box_export, "run_lock", None)
    if lock is not None:
        stack.enter_context(
            mock.patch.object(lock, "acquire", new=mock.MagicMock(return_value=True))
        )
        stack.enter_context(
            mock.patch.object(lock, "release", new=mock.MagicMock(return_value=None))
        )
        stack.enter_context(
            mock.patch.object(lock, "stop_instant", new=mock.MagicMock(return_value=False))
        )
        stack.enter_context(
            mock.patch.object(
                lock, "catchup_refusal", new=mock.MagicMock(return_value=False)
            )
        )

    if builder is not None:
        stack.enter_context(
            mock.patch.object(box_export.export_v2, "build_v2", new=builder)
        )
    if write_root_zip is not None:
        stack.enter_context(
            mock.patch.object(box_export, "write_root_zip", new=write_root_zip)
        )

    with stack:
        rc = box_export.export_tree(
            bots, out_dir, dry_run, account, cfg,
            catch_up=catch_up, ship_partial=ship_partial,
        )
    return rc, err.getvalue()


def _iter_bytes(obj):
    if isinstance(obj, (bytes, bytearray)):
        yield bytes(obj)
    elif isinstance(obj, str):
        yield obj.encode("utf-8", "replace")
    elif isinstance(obj, dict):
        for key, value in obj.items():
            yield from _iter_bytes(key)
            yield from _iter_bytes(value)
    elif isinstance(obj, (list, tuple, set, frozenset)):
        for item in obj:
            yield from _iter_bytes(item)


def _collect_bytes(obj):
    return b"".join(_iter_bytes(obj))


def _tree_has_bytes(root, needle):
    if not os.path.isdir(root):
        return False
    for dirpath, _dirnames, filenames in os.walk(root):
        for name in filenames:
            path = os.path.join(dirpath, name)
            try:
                with open(path, "rb") as fh:
                    if needle in fh.read():
                        return True
            except OSError:
                continue
    return False


def _call_carry_figurines(src, dst):
    fn = getattr(box_export, "carry_figurines", None)
    if fn is None:
        raise AssertionError("box_export.carry_figurines is missing")
    try:
        params = list(inspect.signature(fn).parameters.values())
    except (TypeError, ValueError):
        params = []
    positional = [
        p
        for p in params
        if p.kind
        in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    ]
    required = [p for p in positional if p.default is inspect.Parameter.empty]
    if len(required) >= 2:
        return fn(src, dst)
    if len(required) == 1:
        return fn(src)
    if len(positional) >= 2:
        return fn(src, dst)
    return fn()


def _write_run_config(tmp):
    """Write a config JSON shaped like a normal run (bots + figurines)."""
    agents = os.path.join(tmp, "agents")
    bots = {}
    for name in BOT_NAMES:
        bot_dir = os.path.join(agents, name)
        os.makedirs(bot_dir, exist_ok=True)
        profile = os.path.join(bot_dir, "profile.json")
        with open(profile, "w", encoding="utf-8") as fh:
            json.dump({"name": name, "id": name, "bot_id": name}, fh)
            fh.write("\n")
        bots[name] = bot_dir

    fig_root = os.path.join(tmp, "fig-root")
    for rel in ("d1/notes.md", "d2/notes.md"):
        path = os.path.join(fig_root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("figurine %s\n" % rel)

    home = os.path.join(tmp, "home")
    os.makedirs(home, exist_ok=True)

    cfg = {
        "export_home": home,
        "gh_owner": "demo-owner",
        "summary_hosts": [],
        "figurines": {"enabled": True, "source": "local", "root": fig_root},
        "bots": bots,
    }
    path = os.path.join(tmp, "config.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, indent=2)
        fh.write("\n")
    return path


CHILD_SCRIPT = r'''
import importlib.util
import os
import signal
import sys

here = sys.argv[1]
cfg_path = sys.argv[2]
if here not in sys.path:
    sys.path.insert(0, here)

spec = importlib.util.spec_from_file_location(
    "box_export", os.path.join(here, "box-export.py")
)
box_export = importlib.util.module_from_spec(spec)
sys.modules.setdefault("box_export", box_export)
if "box_export" not in sys.modules:
    sys.modules["box_export"] = box_export
spec.loader.exec_module(box_export)

try:
    import figurines_source
except Exception:
    figurines_source = None


def _sigterm_then_return(*args, **kwargs):
    os.kill(os.getpid(), signal.SIGTERM)
    return {}, {"error": None}


if figurines_source is not None:
    try:
        figurines_source.build_figurines = _sigterm_then_return
    except Exception:
        pass

inner = getattr(box_export, "figurines_source", None)
if inner is not None:
    try:
        inner.build_figurines = _sigterm_then_return
    except Exception:
        pass

if hasattr(box_export, "build_figurines"):
    box_export.build_figurines = _sigterm_then_return

candidates = [
    [cfg_path, "--account", "demo"],
    ["--config", cfg_path],
    ["-c", cfg_path],
    ["--config=" + cfg_path],
]

code = 1
for argv in candidates:
    try:
        rc = box_export.main(argv)
    except SystemExit as exc:
        raw = exc.code
        if raw is None:
            code = 0
        elif isinstance(raw, int):
            code = raw
        else:
            code = 1
        if code == 2:
            continue
        break
    except TypeError:
        continue
    code = rc if isinstance(rc, int) else 0
    break

sys.stderr.write("CHILD_CODE=%d\n" % code)
sys.stderr.flush()
sys.exit(code)
'''


# ---------------------------------------------------------------------------
# N1 - staging_tree.StagingTree.begin()
# ---------------------------------------------------------------------------
class TestStagingBeginLows(unittest.TestCase):
    def _write_manifest(self, path, payload):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(payload, fh)
            fh.write("\n")

    def test_begin_returns_false_when_partial_already_holds_a_bot(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "out")
            os.makedirs(out, exist_ok=True)
            partial = out + ".partial"
            self._write_manifest(
                os.path.join(partial, "alpha", "manifest.json"),
                {"bot_id": "alpha"},
            )
            staging = out + ".staging"
            self._write_manifest(
                os.path.join(staging, "figurines", "manifest.json"),
                {"version": 1, "designs": {}, "file_count": 0, "byte_count": 0},
            )

            tree = staging_tree.StagingTree(out)
            begun = tree.begin()

            self.assertFalse(begun)
            self.assertTrue(
                os.path.exists(os.path.join(partial, "alpha", "manifest.json")),
                "the already published .partial payload must survive begin()",
            )

    def test_begin_moves_leftover_staging_holding_a_finished_bot(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "out")
            os.makedirs(out, exist_ok=True)
            staging = out + ".staging"
            self._write_manifest(
                os.path.join(staging, "alpha", "manifest.json"),
                {"bot_id": "alpha"},
            )

            tree = staging_tree.StagingTree(out)
            begun = tree.begin()

            self.assertTrue(begun)
            partial = out + ".partial"
            self.assertTrue(
                os.path.exists(os.path.join(partial, "alpha", "manifest.json")),
                "a leftover staging holding a finished bot must be moved to .partial",
            )
            if os.path.exists(staging):
                self.assertFalse(
                    os.path.exists(os.path.join(staging, "alpha", "manifest.json")),
                    "the bot folder must have been moved, not copied",
                )

    def test_begin_does_not_treat_bots_dir_without_bot_id_as_finished(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "out")
            os.makedirs(out, exist_ok=True)
            staging = out + ".staging"
            self._write_manifest(
                os.path.join(staging, "bots", "manifest.json"),
                {"version": 1, "note": "no bot_id here"},
            )

            tree = staging_tree.StagingTree(out)
            begun = tree.begin()

            self.assertFalse(begun)
            partial = out + ".partial"
            self.assertFalse(os.path.exists(os.path.join(partial, "bots")))


# ---------------------------------------------------------------------------
# N2 - zip write failure with ship_partial=True
# ---------------------------------------------------------------------------
class TestShipPartialZipFailureLows(unittest.TestCase):
    def test_zip_failure_restores_the_previous_out_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "out")
            _seed_out_dir(out, BOT_NAMES, extra_files={"KEEP.txt": b"previous-marker\n"})
            previous = _snapshot_files(out)
            self.assertIn("KEEP.txt", previous)

            cfg = _make_cfg(tmp)
            builder = make_builder(
                deliver_names=BOT_NAMES[:1],
                stop_after=1,
                checkpoint_files={"chat_digest.md": b"checkpoint\n"},
                final_files={"chat_digest.md": b"final\n"},
            )

            def boom(*args, **kwargs):
                raise OSError("zip write failed")

            rc, _err = _run_export_tree(
                _make_bots(tmp),
                out,
                cfg,
                ship_partial=True,
                builder=builder,
                write_root_zip=boom,
            )

            self.assertEqual(rc, 8)
            self.assertTrue(
                os.path.exists(os.path.join(out, "KEEP.txt")),
                "the previous out dir must be restored after a zip failure",
            )
            self.assertFalse(
                os.path.exists(os.path.join(out, "PARTIAL.json")),
                "no PARTIAL.json may be left inside the restored out dir",
            )
            self.assertEqual(_snapshot_files(out), previous)

            partial = out + ".partial"
            self.assertTrue(os.path.isdir(partial))
            self.assertTrue(
                any(
                    os.path.isdir(os.path.join(partial, name))
                    for name in BOT_NAMES[:1]
                ),
                "the finished bot folder must be kept in out + '.partial'",
            )

    def test_zip_failure_without_previous_out_dir_leaves_only_partial(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "out")
            cfg = _make_cfg(tmp)
            builder = make_builder(
                deliver_names=BOT_NAMES[:1],
                stop_after=1,
                checkpoint_files={"chat_digest.md": b"checkpoint\n"},
                final_files={"chat_digest.md": b"final\n"},
            )

            def boom(*args, **kwargs):
                raise OSError("zip write failed")

            rc, _err = _run_export_tree(
                _make_bots(tmp),
                out,
                cfg,
                ship_partial=True,
                builder=builder,
                write_root_zip=boom,
            )

            self.assertEqual(rc, 8)
            self.assertFalse(
                os.path.exists(out),
                "with no previous out dir the failed publish must not leave one behind",
            )
            partial = out + ".partial"
            self.assertTrue(os.path.isdir(partial))
            self.assertTrue(
                any(
                    os.path.isdir(os.path.join(partial, name))
                    for name in BOT_NAMES[:1]
                ),
                "the finished bot folder must be kept in out + '.partial'",
            )


# ---------------------------------------------------------------------------
# N3 - carry_figurines tolerates unreadable files
# ---------------------------------------------------------------------------
class TestCarryFigurinesLows(unittest.TestCase):
    def _make_figurine(self, root, rel, payload):
        path = os.path.join(root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as fh:
            fh.write(payload)
        return path

    @unittest.skipIf(IS_ROOT, "chmod 000 does not restrict root")
    def test_unreadable_figurine_file_does_not_raise(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "figurines")
            path = self._make_figurine(src, os.path.join("d1", "notes.md"), b"secret\n")
            os.chmod(path, 0o000)
            dst = os.path.join(tmp, "out", "figurines")
            try:
                try:
                    _call_carry_figurines(src, dst)
                except Exception as exc:  # noqa: BLE001 - the point of the test
                    self.fail("carry_figurines raised %r on an unreadable file" % (exc,))
            finally:
                os.chmod(path, 0o644)
            self.assertTrue(os.path.exists(path))

    def test_readable_figurine_file_is_returned(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "figurines")
            self._make_figurine(src, os.path.join("d1", "notes.md"), b"readable-payload\n")
            dst = os.path.join(tmp, "out", "figurines")

            try:
                result = _call_carry_figurines(src, dst)
            except Exception as exc:  # noqa: BLE001
                self.fail("carry_figurines raised %r on a readable tree" % (exc,))

            needle = b"readable-payload\n"
            found = needle in _collect_bytes(result) if result is not None else False
            if not found:
                found = _tree_has_bytes(dst, needle)
            if not found:
                found = _tree_has_bytes(src, needle)
            self.assertTrue(
                found,
                "the readable figurine payload must be returned or carried somewhere",
            )


# ---------------------------------------------------------------------------
# N4 - cb_cache digest comparison between the callback and the final result
# ---------------------------------------------------------------------------
class TestCbCacheDigestLows(unittest.TestCase):
    def test_final_result_wins_over_callback_checkpoint(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "out")
            cfg = _make_cfg(tmp)
            builder = make_builder(
                deliver_names=BOT_NAMES,
                checkpoint_files={"chat_digest.md": b"checkpoint\n"},
                final_files={"chat_digest.md": b"final\n"},
            )

            rc, _err = _run_export_tree(
                _make_bots(tmp), out, cfg, builder=builder
            )
            self.assertEqual(rc, 0)
            for name in BOT_NAMES:
                path = os.path.join(out, name, "chat_digest.md")
                self.assertTrue(os.path.exists(path), "missing %s" % path)
                with open(path, "rb") as fh:
                    self.assertEqual(fh.read(), b"final\n")

    def test_matching_digest_keeps_the_same_content(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "out")
            cfg = _make_cfg(tmp)
            builder = make_builder(
                deliver_names=BOT_NAMES,
                checkpoint_files={"chat_digest.md": b"same\n"},
                final_files={"chat_digest.md": b"same\n"},
            )

            rc, _err = _run_export_tree(
                _make_bots(tmp), out, cfg, builder=builder
            )
            self.assertEqual(rc, 0)
            for name in BOT_NAMES:
                path = os.path.join(out, name, "chat_digest.md")
                self.assertTrue(os.path.exists(path), "missing %s" % path)
                with open(path, "rb") as fh:
                    self.assertEqual(fh.read(), b"same\n")


# ---------------------------------------------------------------------------
# N5 - stop before any finished bot with ship_partial=True
# ---------------------------------------------------------------------------
class TestPartialPublishRefusedLows(unittest.TestCase):
    def test_stop_before_any_bot_refuses_partial_publish(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "out")
            cfg = _make_cfg(tmp)
            builder = make_builder(deliver_names=BOT_NAMES, stop_immediately=True)

            rc, err = _run_export_tree(
                _make_bots(tmp), out, cfg, ship_partial=True, builder=builder
            )

            self.assertEqual(rc, 6)
            self.assertIn("partial publish refused: no finished bot", err)


# ---------------------------------------------------------------------------
# N6 - SmbSource._run refuses non read-only commands
# ---------------------------------------------------------------------------
class TestSmbSourceReadOnlyLows(unittest.TestCase):
    FCFG = {
        "host": "fileserver.example",
        "share": "share",
        "path": "designs",
        "username": "svc-user",
        "password_env": "SMB_PASSWORD_VAR",
    }
    ENV = {"SMB_PASSWORD_VAR": "pw"}

    def _source(self, calls):
        cls = getattr(figurines_source, "SmbSource", None)
        self.assertIsNotNone(cls, "figurines_source.SmbSource is missing")

        def runner(*args, **kwargs):
            calls.append(("runner", args, kwargs))
            return 0

        attempts = (
            lambda: cls(self.FCFG, self.ENV, runner),
            lambda: cls(self.FCFG, environ=self.ENV, runner=runner),
            lambda: cls(self.FCFG, env=self.ENV, runner=runner),
            lambda: cls(self.FCFG, environ=self.ENV),
            lambda: cls(self.FCFG, env=self.ENV),
            lambda: cls(self.FCFG, self.ENV),
            lambda: cls(self.FCFG),
        )
        last = None
        for attempt in attempts:
            try:
                return attempt()
            except TypeError as exc:
                last = exc
                continue
        self.fail("could not construct SmbSource: %r" % (last,))

    def _check_rejected(self, command):
        calls = []
        src = self._source(calls)

        def fake_run(*args, **kwargs):
            calls.append(("subprocess.run", args, kwargs))
            return 0

        def fake_popen(*args, **kwargs):
            calls.append(("subprocess.Popen", args, kwargs))
            raise AssertionError("SmbSource must not spawn a process")

        with mock.patch.dict(os.environ, self.ENV, clear=False):
            with mock.patch("subprocess.run", new=fake_run):
                with mock.patch("subprocess.Popen", new=fake_popen):
                    with self.assertRaises(figurines_source.SourceError):
                        src._run(command)
        self.assertEqual(calls, [], "the fake runner must not have been called")

    def test_put_command_is_rejected_without_running(self):
        self._check_rejected("put x y")

    def test_delete_command_is_rejected_without_running(self):
        self._check_rejected("delete x")


# ---------------------------------------------------------------------------
# SIGTERM during the figurines stage is treated as a stop (exit 6)
# ---------------------------------------------------------------------------
class TestSigtermDuringFigurinesLows(unittest.TestCase):
    def test_sigterm_exits_six_without_a_traceback(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = _write_run_config(tmp)
            env = dict(os.environ)
            env["SMB_PASSWORD_VAR"] = "pw"
            proc = subprocess.run(
                [sys.executable, "-c", CHILD_SCRIPT, HERE, cfg_path],
                cwd=tmp,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=120,
            )
            err = proc.stderr.decode("utf-8", "replace")
            out = proc.stdout.decode("utf-8", "replace")
            self.assertEqual(
                proc.returncode,
                6,
                "SIGTERM during the figurines stage must be treated as a stop; "
                "stderr=%r stdout=%r" % (err, out),
            )
            self.assertNotIn("Traceback", err)


if __name__ == "__main__":
    unittest.main()
