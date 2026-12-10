import os, sys, json, re, shutil, tempfile, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import public_sources
import entity_pages

# Sensitive strings built by concatenation so this file never contains a literal match
EMAIL = "pat" + "@" + "example.org"
PHONE = "555" + "-010-" + "4477"
IP = "192.0.2" + ".17"
TAILNET = "box.tail" + "0000a.ts" + ".net"
DOB = "bo" + "rn 1990-01-02"
POSTAL = "Springfield, " + "IL " + "62704"


def build_tree(tmp):
    """Create the full fixture directory tree under *tmp*."""
    kb = os.path.join(tmp, "kb")

    def _w(rel, content):
        p = os.path.join(kb, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        if isinstance(content, bytes):
            with open(p, "wb") as f:
                f.write(content)
        else:
            with open(p, "w", encoding="utf-8") as f:
                f.write(content)

    _w("story/one.md", "# The Lost Ball\n\nGoldie runs.\nSienna laughs.\n")
    _w("nested/deep/RESULTS-a.md", "# Results A\nall good\n")
    _w("notes/clean.txt", "plain note\n")
    _w("notes/email.txt", "intro line\nWrite to " + EMAIL + " for more\nouttro line\n")
    _w("notes/ip.txt", "keep one\nHost is " + IP + " today\nkeep two\n")
    _w("notes/tailnet.txt", "keep one\nHost " + TAILNET + " here\nkeep two\n")
    _w("notes/postal.txt", "keep one\nVisit " + POSTAL + " soon\nkeep two\n")
    _w("notes/secrets.txt",
       "mail a1@example.org\nmail a2@example.org\nmail a3@example.org\nkeep one\n")
    _w("notes/cctv-log.txt", "front yard CCTV log\n")
    _w("notes/long.txt",
       "".join("line %02d of the long note\n" % i for i in range(60)))
    _w("notes/binary.txt", b"ab\x00cd")
    _w("notes/latin1.txt", b"caf\xe9\n")
    _w("notes/empty.txt", "")
    _w("extras/pic.png", b"\x89PNG")
    _w("extras/family-photos-private/x.md", "hidden\n")
    _w("extras/camera-notes.md", "hidden\n")
    _w("extras/skip/z.md", "skipped\n")
    _w("extras/keep.md", "# Extra\nextra text\n")
    _w("other/unlisted.md", "unlisted\n")

    # Symlink pointing outside the kb tree
    outside = os.path.join(tmp, "outside.md")
    with open(outside, "w", encoding="utf-8") as f:
        f.write("outside\n")
    link_path = os.path.join(kb, "extras", "link.md")
    os.makedirs(os.path.dirname(link_path), exist_ok=True)
    os.symlink(outside, link_path)


def make_cfg(tmp):
    """Return the test configuration dict rooted at *tmp*."""
    return {
        "version": 1,
        "visibility": "world",
        "allow_groups": ["kidbooks", "games", "dev", "travel", "fleet"],
        "deny_groups": [
            "finance-data", "finance-feeds", "home-cameras",
            "data-broker-opt-out", "family", "health",
        ],
        "roots": {"work": tmp, "gone": os.path.join(tmp, "missing-dir")},
        "limits": {
            "max_file_bytes": 400,
            "max_total_bytes": 100000,
            "max_dropped_lines": 2,
        },
        "deny_paths": ["*family-photos*", "*camera*"],
        "deny_page_content": [
            {"label": "topic_camera", "regex": r"(?i)\bcctv\b"},
        ],
        "deny_line_content": [
            {"label": "postal_us", "regex": r"\b[A-Z]{2}\s+\d{5}\b"},
        ],
        "sources": [
            {
                "id": "books",
                "group": "kidbooks",
                "title": "Kid Books",
                "root": "work",
                "base": "kb",
                "repo": "https://github.com/example-owner/example-repo",
                "include": ["story/*.md", "**/RESULTS*.md", "notes/*.txt", "extras/**"],
                "exclude": ["**/skip/**"],
            },
            {
                "id": "ghost",
                "group": "games",
                "title": "Ghost",
                "root": "gone",
                "base": "x",
                "repo": None,
                "include": ["*.md"],
                "exclude": [],
            },
            {
                "id": "nomatch",
                "group": "dev",
                "title": "No Match",
                "root": "work",
                "base": "kb",
                "repo": None,
                "include": ["nothing-here/*.md"],
                "exclude": [],
            },
        ],
    }


# ---------------------------------------------------------------------------
# 1. ConfigTests
# ---------------------------------------------------------------------------

class ConfigTests(unittest.TestCase):

    def _base_cfg(self):
        return {
            "version": 1,
            "visibility": "world",
            "allow_groups": ["kidbooks"],
            "deny_groups": [],
            "roots": {"work": "/tmp"},
            "limits": {"max_file_bytes": 400, "max_total_bytes": 100000,
                        "max_dropped_lines": 2},
            "deny_paths": [],
            "deny_page_content": [],
            "deny_line_content": [],
            "sources": [
                {"id": "test-src", "group": "kidbooks", "title": "T",
                 "root": "work", "base": "kb", "repo": None,
                 "include": ["*.md"], "exclude": []},
            ],
        }

    def test_valid_config_loads(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        cfg = self._base_cfg()
        path = os.path.join(tmp, "cfg.json")
        with open(path, "w") as f:
            json.dump(cfg, f)
        loaded = public_sources.load_config(path)
        self.assertEqual(loaded["version"], 1)
        self.assertEqual(len(loaded["sources"]), 1)

    def test_wrong_version_raises(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        cfg = self._base_cfg()
        cfg["version"] = 2
        path = os.path.join(tmp, "cfg.json")
        with open(path, "w") as f:
            json.dump(cfg, f)
        with self.assertRaises(ValueError):
            public_sources.load_config(path)

    def test_private_visibility_raises(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        cfg = self._base_cfg()
        cfg["visibility"] = "private"
        path = os.path.join(tmp, "cfg.json")
        with open(path, "w") as f:
            json.dump(cfg, f)
        with self.assertRaises(ValueError):
            public_sources.load_config(path)

    def test_source_group_in_deny_groups_raises(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        cfg = self._base_cfg()
        cfg["deny_groups"] = ["kidbooks"]
        path = os.path.join(tmp, "cfg.json")
        with open(path, "w") as f:
            json.dump(cfg, f)
        with self.assertRaises(ValueError):
            public_sources.load_config(path)

    def test_source_group_not_in_allow_groups_raises(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        cfg = self._base_cfg()
        cfg["sources"][0]["group"] = "unknown-group"
        path = os.path.join(tmp, "cfg.json")
        with open(path, "w") as f:
            json.dump(cfg, f)
        with self.assertRaises(ValueError):
            public_sources.load_config(path)

    def test_duplicate_source_ids_raises(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        cfg = self._base_cfg()
        cfg["sources"].append(dict(cfg["sources"][0]))
        path = os.path.join(tmp, "cfg.json")
        with open(path, "w") as f:
            json.dump(cfg, f)
        with self.assertRaises(ValueError):
            public_sources.load_config(path)

    def test_bad_regex_raises(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        cfg = self._base_cfg()
        cfg["deny_page_content"] = [{"label": "bad", "regex": "[invalid"}]
        path = os.path.join(tmp, "cfg.json")
        with open(path, "w") as f:
            json.dump(cfg, f)
        with self.assertRaises(ValueError):
            public_sources.load_config(path)

    def test_include_with_dotdot_raises(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        cfg = self._base_cfg()
        cfg["sources"][0]["include"] = ["../escape/*.md"]
        path = os.path.join(tmp, "cfg.json")
        with open(path, "w") as f:
            json.dump(cfg, f)
        with self.assertRaises(ValueError):
            public_sources.load_config(path)

    def test_include_with_leading_slash_raises(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        cfg = self._base_cfg()
        cfg["sources"][0]["include"] = ["/absolute/*.md"]
        path = os.path.join(tmp, "cfg.json")
        with open(path, "w") as f:
            json.dump(cfg, f)
        with self.assertRaises(ValueError):
            public_sources.load_config(path)


# ---------------------------------------------------------------------------
# 2. ScopeTests
# ---------------------------------------------------------------------------

class ScopeTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        build_tree(self.tmp)
        self.cfg = make_cfg(self.tmp)
        self.roots = public_sources.resolve_roots(self.cfg)
        self.pages, self.report = public_sources.build_public_pages(
            self.cfg, self.roots, fleet=False)

    def test_story_and_nested_results_included(self):
        keys = set(self.pages.keys())
        self.assertIn("public/kidbooks/books/story-one.md", keys)
        self.assertIn("public/kidbooks/books/nested-deep-results-a.md", keys)

    def test_png_family_photos_symlink_excluded_empty_unlisted_absent(self):
        keys = set(self.pages.keys())
        for forbidden in ("pic.png", "family-photos", "camera-notes",
                          "skip", "link", "unlisted", "empty"):
            for k in keys:
                self.assertNotIn(forbidden, k.lower(),
                                 msg="unexpected page: " + k)

    def test_no_page_path_contains_family_photos(self):
        for k in self.pages:
            self.assertNotIn("family-photos", k.lower())

    def test_every_written_page_has_required_frontmatter(self):
        for path, data in self.pages.items():
            text = data.decode("utf-8")
            self.assertTrue(text.startswith("---\ntype: "),
                            msg="bad frontmatter start in " + path)
            self.assertIn('visibility: "world"', text, msg=path)
            self.assertIn('project: "books"', text, msg=path)
            self.assertIn(
                'repo: "https://github.com/example-owner/example-repo"',
                text, msg=path)

    def test_index_page_lists_docs(self):
        idx_path = "public/kidbooks/books/index.md"
        self.assertIn(idx_path, self.pages)
        text = self.pages[idx_path].decode("utf-8")
        self.assertIn("story-one.md", text)
        self.assertIn("nested-deep-results-a.md", text)

    def test_page_paths_all_start_with_public_kidbooks_books(self):
        for k in self.pages:
            self.assertTrue(k.startswith("public/kidbooks/books/"),
                            msg="unexpected path: " + k)

    def test_env_override_changes_resolved_root(self):
        alt = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, alt)
        env = {"GBRAIN_PUBLIC_ROOT_WORK": alt}
        roots = public_sources.resolve_roots(self.cfg, env=env)
        self.assertEqual(roots["work"], alt)

    def test_doc_named_index_does_not_overwrite_source_index(self):
        with open(os.path.join(self.tmp, "kb", "INDEX.md"), "w") as f:
            f.write("# Story index\n\nA page named INDEX.\n")
        self.cfg["sources"][0]["include"].append("INDEX.md")
        pages, report = public_sources.build_public_pages(
            self.cfg, self.roots, fleet=False)
        self.assertIn("Story index", pages["public/kidbooks/books/index-2.md"].decode("utf-8"))
        self.assertIn("type: \"project\"", pages["public/kidbooks/books/index.md"].decode("utf-8"))
        self.assertEqual(report["written"]["kidbooks"], len(pages))

    def test_missing_root_reported_in_skipped(self):
        self.assertEqual(self.report["skipped"]["missing_root"], 1)

    def test_no_files_reported_for_ghost_and_nomatch(self):
        no_files = self.report["skipped"]["no_files"]
        self.assertIn("ghost", no_files)
        self.assertIn("nomatch", no_files)


# ---------------------------------------------------------------------------
# 3. PrivacyTests
# ---------------------------------------------------------------------------

class PrivacyTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        build_tree(self.tmp)
        self.cfg = make_cfg(self.tmp)
        self.roots = public_sources.resolve_roots(self.cfg)
        self.pages, self.report = public_sources.build_public_pages(
            self.cfg, self.roots, fleet=False)

    # -- helpers ----------------------------------------------------------

    def _page_text(self, slug):
        path = "public/kidbooks/books/" + slug + ".md"
        self.assertIn(path, self.pages, msg="page not written: " + slug)
        return self.pages[path].decode("utf-8")

    def _dropped_rules(self):
        return {d["rule"] for d in self.report["dropped"]}

    # -- tests ----------------------------------------------------------------

    def test_email_line_removed_but_clean_lines_remain(self):
        text = self._page_text("notes-email")
        self.assertNotIn(EMAIL, text)
        self.assertIn("intro line", text)
        self.assertIn("outtro line", text)

    def test_ip_line_removed_but_clean_lines_remain(self):
        text = self._page_text("notes-ip")
        self.assertNotIn(IP, text)
        self.assertIn("keep one", text)
        self.assertIn("keep two", text)

    def test_tailnet_line_removed_but_clean_lines_remain(self):
        text = self._page_text("notes-tailnet")
        self.assertNotIn(TAILNET, text)
        self.assertIn("keep one", text)
        self.assertIn("keep two", text)

    def test_postal_line_removed_but_clean_lines_remain(self):
        text = self._page_text("notes-postal")
        self.assertNotIn(POSTAL, text)
        self.assertIn("keep one", text)
        self.assertIn("keep two", text)

    def test_cctv_page_not_written_and_dropped(self):
        self.assertNotIn("public/kidbooks/books/notes-cctv-log.md", self.pages)
        rules = self._dropped_rules()
        self.assertIn("deny.page.topic_camera", rules)

    def test_three_secret_lines_dropped_too_many(self):
        self.assertNotIn("public/kidbooks/books/notes-secrets.md", self.pages)
        rules = self._dropped_rules()
        self.assertIn("too_many_dropped_lines", rules)

    def test_long_note_truncated_at_line_boundary(self):
        text = self._page_text("notes-long")
        self.assertTrue(text.rstrip().endswith("_[truncated for export]_"),
                        msg="long page not properly truncated")
        self.assertEqual(self.report["truncated"], 1)

    def test_fail_closed_page_when_privacy_filter_hits_rendered(self):
        import copy
        cfg2 = copy.deepcopy(self.cfg)
        original_filter = entity_pages.privacy_filter

        def side_effect(text, *a, **kw):
            if isinstance(text, str) and text.startswith("---"):
                return (text, 1)
            return original_filter(text, *a, **kw)

        with mock.patch("entity_pages.privacy_filter", side_effect=side_effect):
            pages2, report2 = public_sources.build_public_pages(
                cfg2, self.roots, fleet=False)

        dropped_rules = {d["rule"] for d in report2["dropped"]}
        self.assertIn("fail_closed_page", dropped_rules)

    def test_binary_file_dropped(self):
        self.assertNotIn("public/kidbooks/books/notes-binary.md", self.pages)
        rules = self._dropped_rules()
        self.assertIn("binary", rules)

    def test_non_utf8_file_dropped(self):
        self.assertNotIn("public/kidbooks/books/notes-latin1.md", self.pages)
        rules = self._dropped_rules()
        self.assertIn("unreadable", rules)

    def test_total_cap_drops_later_pages(self):
        import copy
        cfg2 = copy.deepcopy(self.cfg)
        cfg2["limits"]["max_total_bytes"] = 300
        pages2, report2 = public_sources.build_public_pages(
            cfg2, self.roots, fleet=False)
        self.assertLessEqual(report2["bytes"], 300)
        dropped_rules = {d["rule"] for d in report2["dropped"]}
        self.assertIn("total_cap", dropped_rules)


# ---------------------------------------------------------------------------
# 4. LogTests
# ---------------------------------------------------------------------------

class LogTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        build_tree(self.tmp)
        self.cfg = make_cfg(self.tmp)
        self.roots = public_sources.resolve_roots(self.cfg)
        self.pages, self.report = public_sources.build_public_pages(
            self.cfg, self.roots, fleet=False)
        self.lines = public_sources.summary_lines(self.report)

    def test_summary_line_formats(self):
        patterns = [
            r"public group=\w+ written=\d+",
            r"public dropped \S+ rule=\S+",
            r"public source=\S+ files=\d+ written=\d+ dropped=\d+ lines_dropped=\d+ redacted=\d+",
            r"public no_files source=\S+",
            r"public missing_root sources=\d+",
            r"public total written=\d+ dropped=\d+ truncated=\d+ lines_dropped=\d+ bytes=\d+ redacted=\d+",
        ]
        combined = re.compile("|".join("(?:" + p + ")" for p in patterns))
        for line in self.lines:
            self.assertTrue(
                combined.fullmatch(line),
                msg="unexpected log line: " + line)

    def test_no_sensitive_strings_in_log_lines(self):
        for line in self.lines:
            self.assertNotIn(EMAIL, line)
            self.assertNotIn(IP, line)
            self.assertNotIn(TAILNET, line)
            self.assertNotIn(POSTAL, line)

    def test_dropped_path_with_email_fragment_redacted(self):
        # Build a synthetic report where a dropped path contains an email-like fragment
        fake_report = {
            "written": {"kidbooks": 0},
            "sources": {},
            "dropped": [{"path": "public/kidbooks/books/" + EMAIL + ".md",
                          "rule": "test_rule"}],
            "truncated": 0,
            "lines_dropped": 0,
            "bytes": 0,
            "skipped": {"denied_path": 0, "not_text": 0,
                         "missing_root": 0, "no_files": []},
        }
        lines = public_sources.summary_lines(fake_report)
        dropped_lines = [l for l in lines if l.startswith("public dropped ")]
        self.assertTrue(len(dropped_lines) >= 1)
        # The path should be redacted
        found_redacted = any("<redacted-path>" in l for l in dropped_lines)
        self.assertTrue(found_redacted,
                        msg="expected <redacted-path> in dropped log lines")


# ---------------------------------------------------------------------------
# 5. ShippedConfigTests
# ---------------------------------------------------------------------------

class ShippedConfigTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.cfg = public_sources.load_config(public_sources.DEFAULT_CONFIG)

    def test_load_config_validates(self):
        self.assertEqual(self.cfg["version"], 1)

    def test_source_groups_inside_allowed_set(self):
        allowed = {"kidbooks", "games", "dev", "travel"}
        for src in self.cfg["sources"]:
            self.assertIn(src["group"], allowed,
                          msg="unexpected group: " + src["group"])

    def test_ids_unique(self):
        ids = [s["id"] for s in self.cfg["sources"]]
        self.assertEqual(len(ids), len(set(ids)))

    def test_required_project_ids_present(self):
        required = {
            "goldie-lost-ball", "zen-picture-books", "mycartoons",
            "tareborn", "gbrain", "seerscore", "bd-delphi",
            "testperformance", "agent-relay", "familysystemsapp",
            "llm-wiki", "home-ops", "personal-bot-monitor",
            "triplog", "roadtrip-agents",
        }
        actual = {s["id"] for s in self.cfg["sources"]}
        self.assertTrue(required.issubset(actual),
                        msg="missing ids: " + str(required - actual))

    def test_repo_values_valid(self):
        for src in self.cfg["sources"]:
            repo = src.get("repo")
            if repo is not None:
                self.assertTrue(
                    repo.startswith("https://github.com/martyschoff/"),
                    msg="bad repo for " + src["id"] + ": " + repo)

    def test_config_text_no_sensitive_strings(self):
        with open(public_sources.DEFAULT_CONFIG, "r") as f:
            text = f.read()
        self.assertNotIn(".ts.net", text)
        self.assertNotIn("@", text)
        self.assertNotIn("/Users/", text)
        self.assertNotIn("C:\\", text)

    def test_no_include_glob_contains_denied_word(self):
        denied_words = [
            "finance", "feeds", "camera", "broker",
            "medical", "health", "family-photos", "email", "inbox",
        ]
        for src in self.cfg["sources"]:
            for glob in src.get("include", []):
                low = glob.lower()
                for word in denied_words:
                    self.assertNotIn(word, low,
                                     msg="include glob '%s' in source '%s' "
                                         "contains denied word '%s'"
                                         % (glob, src["id"], word))

    def test_no_literal_include_path_matches_deny_paths_glob(self):
        import fnmatch
        deny_patterns = self.cfg.get("deny_paths", [])
        for src in self.cfg["sources"]:
            for glob in src.get("include", []):
                if "*" in glob or "?" in glob:
                    continue  # skip non-literal globs
                low = glob.lower()
                for dp in deny_patterns:
                    self.assertFalse(
                        fnmatch.fnmatch(low, dp.lower()),
                        msg="literal include '%s' matches deny_paths glob '%s'"
                            % (glob, dp))

    def test_deny_groups_equals_six_names(self):
        expected = {
            "finance-data", "finance-feeds", "home-cameras",
            "data-broker-opt-out", "family", "health",
        }
        self.assertEqual(set(self.cfg["deny_groups"]), expected)

    def test_limits_max_total_bytes_at_most_one_million(self):
        self.assertLessEqual(self.cfg["limits"]["max_total_bytes"], 1000000)


# ---------------------------------------------------------------------------
# 6. AuditTests
# ---------------------------------------------------------------------------

class AuditTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        build_tree(self.tmp)
        self.cfg = make_cfg(self.tmp)
        self.roots = public_sources.resolve_roots(self.cfg)

    def test_audit_lines_format(self):
        lines = public_sources.audit_lines(self.cfg, self.roots)
        source_re = re.compile(
            r"source=\S+ group=\S+ repo=(\S+|-) files=\d+")
        source_lines = [l for l in lines if source_re.fullmatch(l)]
        self.assertEqual(len(source_lines), len(self.cfg["sources"]))
        # There should be at least one deny-rule line
        deny_lines = [l for l in lines if "deny" in l.lower()]
        self.assertTrue(len(deny_lines) >= 1)

    def test_main_audit_prints_and_returns_zero(self):
        cfg_path = os.path.join(self.tmp, "cfg.json")
        with open(cfg_path, "w") as f:
            json.dump(self.cfg, f)
        import io
        captured = io.StringIO()
        with mock.patch("sys.stdout", captured):
            rc = public_sources.main(
                ["--config", cfg_path, "--audit"])
        self.assertEqual(rc, 0)
        output = captured.getvalue()
        self.assertIn("source=books", output)
        self.assertIn("source=ghost", output)
        self.assertIn("source=nomatch", output)

    def test_main_dry_run_prints_summary_writes_nothing(self):
        cfg_path = os.path.join(self.tmp, "cfg.json")
        with open(cfg_path, "w") as f:
            json.dump(self.cfg, f)
        import io
        captured = io.StringIO()
        with mock.patch("sys.stdout", captured):
            rc = public_sources.main(
                ["--config", cfg_path, "--dry-run"])
        self.assertEqual(rc, 0)
        output = captured.getvalue()
        self.assertIn("public ", output)
        # No public directory should have been created
        public_dir = os.path.join(self.tmp, "public")
        self.assertFalse(os.path.exists(public_dir))

    def test_main_out_dir_writes_pages_and_returns_zero(self):
        cfg_path = os.path.join(self.tmp, "cfg.json")
        with open(cfg_path, "w") as f:
            json.dump(self.cfg, f)
        out_dir = os.path.join(self.tmp, "output")
        import io
        captured = io.StringIO()
        with mock.patch("sys.stdout", captured):
            rc = public_sources.main(
                ["--config", cfg_path, "--out", out_dir])
        self.assertEqual(rc, 0)
        # Verify some expected files exist
        expected_index = os.path.join(out_dir, "public", "kidbooks",
                                       "books", "index.md")
        self.assertTrue(os.path.isfile(expected_index),
                        msg="index page not written to --out dir")
        expected_doc = os.path.join(out_dir, "public", "kidbooks",
                                     "books", "story-one.md")
        self.assertTrue(os.path.isfile(expected_doc),
                        msg="story-one page not written to --out dir")


if __name__ == "__main__":
    unittest.main()
