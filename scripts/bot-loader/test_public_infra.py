import unittest
import sys
import os
import json
import tempfile
import shutil

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import public_infra


REDACT_ROWS = [
    {
        "in": "mlsfs `I:\\GrokBot\\content\\artmanager\\` was not mounted",
        "out": "mlsfs `<path>` was not mounted",
        "hits_before": ["drive_path"],
        "hits_after": [],
    },
    {
        "in": "under C:\\ may require UAC",
        "out": "under <path> may require UAC",
        "hits_before": ["drive_path"],
        "hits_after": [],
    },
    {
        "in": "-Vanilla C:\\Games\\War1gus -Target C:\\Games\\War1gus-Scourge",
        "out": "-Vanilla <path> -Target <path>",
        "hits_before": ["drive_path"],
        "hits_after": [],
    },
    {
        "in": "share \\\\fileserver\\media\\books and \\\\192.0.2.5\\x",
        "out": "share <path> and <path>",
        "hits_before": ["unc_path"],
        "hits_after": [],
    },
    {
        "in": "see `/workspace/kidbooks/goldie/a.jpg`, and /workspace/linglebear-refs) done. also /workspace.",
        "out": "see `<path>`, and <path>) done. also <path>.",
        "hits_before": ["box_path"],
        "hits_after": [],
    },
    {
        "in": "route GET /home and /homepage ok; /home/alice/x.txt is bad; /opt/homebrew/bin",
        "out": "route GET /home and /homepage ok; <path> is bad; <path>",
        "hits_before": ["box_path"],
        "hits_after": [],
    },
    {
        "in": "Proposed URL: `http://mlsfs:8126/`. curl http://tower2:1919/v1/models now; https://example.com/a fine",
        "out": "Proposed URL: `<url>`. curl <url> now; https://example.com/a fine",
        "hits_before": ["url_port"],
        "hits_after": [],
    },
    {
        "in": "had `sidecar:11500` and tower1:11500 plus localhost:8080 and nimo129.tail0000ab.ts.net:11500 and box.local",
        "out": "had `<host:port>` and <host:port> plus <host:port> and <host> and <host>",
        "hits_before": ["fqdn_private", "host_port", "tailnet_id"],
        "hits_after": [],
    },
    {
        "in": "tower3 `:11434` and :11500 here; ratio 3:2:1 ok 12:30:45 ok; qwen3-coder:30b gpt-oss:120b nimble:q4",
        "out": "tower3 `<port>` and <port> here; ratio 3:2:1 ok 12:30:45 ok; qwen3-coder:30b gpt-oss:120b nimble:q4",
        "hits_before": ["port_token"],
        "hits_after": [],
    },
    {
        "in": "3080a (DESKTOP-TJ1RMNK) GPU 0, `:11435`",
        "out": "3080a (<host>) GPU 0, `<port>`",
        "hits_before": ["port_token", "win_hostname"],
        "hits_after": [],
    },
    {
        "in": "mac 00:1A:2B:3C:4D:5E and https://x.example/a?token=abc123&b=2",
        "out": "mac <mac> and https://x.example/a?token=<redacted>&b=2",
        "hits_before": ["mac_addr", "token_query"],
        "hits_after": [],
    },
    {
        "in": "IBAN GB82WEST12345698765432 and VIN 1HGCM82633A004352",
        "out": "IBAN <iban> and VIN <vin>",
        "hits_before": ["iban", "vin"],
        "hits_after": [],
    },
    {
        "in": "In outstatecast.local.toml and notes.md for grow5080.md and Next.js",
        "out": "In outstatecast.local.toml and notes.md for grow5080.md and Next.js",
        "hits_before": [],
        "hits_after": [],
    },
    {
        "in": "https://github.com/example-owner/example-repo/tree/main/docs",
        "out": "https://github.com/example-owner/example-repo/tree/main/docs",
        "hits_before": [],
        "hits_after": [],
    },
]

DENY_ROWS = [
    {
        "in": "smbclient to the mlsfs tailnet name reaches port 445 but anonymous",
        "hits": ["port_words", "smb_share"],
    },
    {
        "in": "Ports treated as taken on mlsfs: **445, 8124, 8125, 8131, 8765, 11434, 11500**.",
        "hits": ["port_inventory_words"],
    },
    {
        "in": "| Ollama **11434**, proxy **11500**, hub **8124**, Marty Card **8125** |",
        "hits": ["port_inventory_bold"],
    },
    {
        "in": "The mlsfs file share holds the books.",
        "hits": ["share_note"],
    },
    {
        "in": "Ollama front-end proxy on port 11500 (Tailscale:",
        "hits": ["port_words"],
    },
    {
        "in": "Share the book with a friend.",
        "hits": [],
    },
]

DENY_LABELS = {"smb_share", "share_note", "port_inventory_words", "port_inventory_bold"}


class TestRedactText(unittest.TestCase):
    """Data-driven tests for redact_text and hard_hits from verified rows."""

    def test_redact_rows(self):
        for row in REDACT_ROWS:
            with self.subTest(inp=row["in"]):
                new_text, counts = public_infra.redact_text(row["in"])
                self.assertEqual(new_text, row["out"])
                self.assertEqual(public_infra.hard_hits(row["in"]), row["hits_before"])
                self.assertEqual(public_infra.hard_hits(new_text), row["hits_after"])


class TestDenyLines(unittest.TestCase):
    """Data-driven tests for deny_lines from verified rows."""

    def test_deny_rows(self):
        for row in DENY_ROWS:
            with self.subTest(inp=row["in"]):
                hits = public_infra.hard_hits(row["in"])
                self.assertEqual(hits, row["hits"])
                kept, n_removed = public_infra.deny_lines(row["in"])
                should_remove = bool(set(hits) & DENY_LABELS)
                if should_remove:
                    self.assertEqual(n_removed, 1)
                    self.assertEqual(kept, "")
                else:
                    self.assertEqual(n_removed, 0)
                    self.assertEqual(kept, row["in"])


class TestMachineNames(unittest.TestCase):
    """Test 1: machine names are kept unchanged."""

    def test_machine_names_are_kept(self):
        text = "nimo129 and mlsfs and tower3 (t3) stay"
        new_text, counts = public_infra.redact_text(text)
        self.assertEqual(new_text, text)
        self.assertEqual(counts, {})


class TestCountsPerLabel(unittest.TestCase):
    """Test 2: counts per label are accurate."""

    def test_counts_per_label(self):
        text = "C:\\Games\\a and D:\\x and relay:8126"
        _, counts = public_infra.redact_text(text)
        self.assertEqual(counts.get("drive_path"), 2)
        self.assertEqual(counts.get("host_port"), 1)


class TestMergeBaseline(unittest.TestCase):
    """Tests 3 & 4: merge_baseline adds items and is idempotent."""

    def _empty_cfg(self):
        return {
            "deny_paths": [],
            "deny_page_content": [],
            "deny_line_content": [],
            "deny_roles": [],
        }

    def test_merge_baseline_adds_and_is_idempotent(self):
        cfg = self._empty_cfg()
        public_infra.merge_baseline(cfg)
        snapshot = {k: list(v) for k, v in cfg.items()}

        # All baseline items present
        for p in public_infra.BASELINE_DENY_PATHS:
            self.assertIn(p, cfg["deny_paths"])
        for item in public_infra.BASELINE_DENY_PAGE:
            self.assertIn(item, cfg["deny_page_content"])
        for item in public_infra.BASELINE_DENY_ROLES:
            self.assertIn(item, cfg["deny_roles"])
        for rule in public_infra.DENY_LINE_RULES:
            self.assertIn(rule, cfg["deny_line_content"])

        # Running again does not duplicate
        public_infra.merge_baseline(cfg)
        self.assertEqual(cfg, snapshot)

        # Custom rules stay first and unchanged
        cfg2 = self._empty_cfg()
        custom_path = "/custom/secret"
        custom_role = "custom_role"
        cfg2["deny_paths"].append(custom_path)
        cfg2["deny_roles"].append(custom_role)
        public_infra.merge_baseline(cfg2)
        self.assertEqual(cfg2["deny_paths"][0], custom_path)
        self.assertEqual(cfg2["deny_roles"][0], custom_role)

    def test_merge_baseline_cannot_be_emptied(self):
        cfg = self._empty_cfg()
        # All lists are already empty; merge_baseline must still add baseline
        public_infra.merge_baseline(cfg)
        for p in public_infra.BASELINE_DENY_PATHS:
            self.assertIn(p, cfg["deny_paths"])
        for item in public_infra.BASELINE_DENY_PAGE:
            self.assertIn(item, cfg["deny_page_content"])
        for item in public_infra.BASELINE_DENY_ROLES:
            self.assertIn(item, cfg["deny_roles"])
        for rule in public_infra.DENY_LINE_RULES:
            self.assertIn(rule, cfg["deny_line_content"])


class TestRoleDenied(unittest.TestCase):
    """Test 5: role_denied checks profile.json / manifest.json."""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmpdir)

    def _write_json(self, filename, data):
        path = os.path.join(self.tmpdir, filename)
        with open(path, "w") as f:
            json.dump(data, f)

    def test_role_denied(self):
        # profile.json with title "CFO assistant", roles ["cfo"] -> True
        self._write_json("profile.json", {"title": "CFO assistant"})
        self.assertTrue(public_infra.role_denied(self.tmpdir, ["cfo"]))

        # profile.json with title "Cooking helper", roles ["cfo"] -> False
        self._write_json("profile.json", {"title": "Cooking helper"})
        self.assertFalse(public_infra.role_denied(self.tmpdir, ["cfo"]))

        # manifest.json with role "Finance bot", roles ["finance"] -> True
        self._write_json("manifest.json", {"role": "Finance bot"})
        self.assertTrue(public_infra.role_denied(self.tmpdir, ["finance"]))

        # "Financial" does not match role "finance" (whole word)
        self._write_json("manifest.json", {"role": "Financial"})
        self.assertFalse(public_infra.role_denied(self.tmpdir, ["finance"]))
        # "Financial" matches role "financial"
        self.assertTrue(public_infra.role_denied(self.tmpdir, ["financial"]))

        # Invalid JSON -> False
        bad_path = os.path.join(self.tmpdir, "profile.json")
        with open(bad_path, "w") as f:
            f.write("NOT JSON{{{")
        self.assertFalse(public_infra.role_denied(self.tmpdir, ["cfo"]))

        # Missing files -> False
        empty_dir = os.path.join(self.tmpdir, "empty")
        os.makedirs(empty_dir)
        self.assertFalse(public_infra.role_denied(empty_dir, ["cfo"]))


class TestPathRoleDenied(unittest.TestCase):
    """Test 6: path_role_denied walks up to base."""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmpdir)

    def _write_json(self, dirpath, filename, data):
        os.makedirs(dirpath, exist_ok=True)
        path = os.path.join(dirpath, filename)
        with open(path, "w") as f:
            json.dump(data, f)

    def test_path_role_denied(self):
        base = os.path.join(self.tmpdir, "base")
        deep = os.path.join(base, "a", "b")
        os.makedirs(deep)

        # profile.json in base/a titled "Finance" -> file in base/a/b is denied
        self._write_json(os.path.join(base, "a"), "profile.json", {"title": "Finance"})
        file_path = os.path.join(deep, "file.md")
        self.assertTrue(public_infra.path_role_denied(file_path, base, ["finance"]))

        # Only a sibling dir has it -> False
        base2 = os.path.join(self.tmpdir, "base2")
        deep2 = os.path.join(base2, "x", "y")
        os.makedirs(deep2)
        self._write_json(os.path.join(base2, "sibling"), "profile.json", {"title": "Finance"})
        file_path2 = os.path.join(deep2, "file.md")
        self.assertFalse(public_infra.path_role_denied(file_path2, base2, ["finance"]))

        # profile.json ABOVE base is ignored
        outer = os.path.join(self.tmpdir, "outer")
        base3 = os.path.join(outer, "base3")
        os.makedirs(base3)
        self._write_json(outer, "profile.json", {"title": "Finance"})
        file_path3 = os.path.join(base3, "file.md")
        self.assertFalse(public_infra.path_role_denied(file_path3, base3, ["finance"]))


class TestScanTree(unittest.TestCase):
    """Test 7: scan_tree reports labels, not matched text."""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmpdir)

    def test_scan_tree_reports_labels_not_text(self):
        x_dir = os.path.join(self.tmpdir, "public", "x")
        os.makedirs(x_dir)

        with open(os.path.join(x_dir, "a.md"), "w") as f:
            f.write("see C:\\Games\\x")
        with open(os.path.join(x_dir, "b.md"), "w") as f:
            f.write("This file is perfectly clean and has no issues.")

        result = public_infra.scan_tree(self.tmpdir)
        self.assertEqual(result, [("public/x/a.md", "drive_path")])
        self.assertNotIn("Games", repr(result))


class TestRedactionIdempotent(unittest.TestCase):
    """Test 8: redact_text is idempotent."""

    def test_redaction_is_idempotent(self):
        for row in REDACT_ROWS:
            with self.subTest(inp=row["in"]):
                first, _ = public_infra.redact_text(row["in"])
                second, _ = public_infra.redact_text(first)
                self.assertEqual(second, first)


class TestNoPlaceholderMatchesAnyRule(unittest.TestCase):
    """Test 9: no label from REDACT_RULES appears in hits_after."""

    def test_no_placeholder_matches_any_rule(self):
        redact_labels = {r["label"] for r in public_infra.REDACT_RULES}
        for row in REDACT_ROWS:
            with self.subTest(inp=row["in"]):
                hits_after = public_infra.hard_hits(row["out"])
                self.assertFalse(
                    set(hits_after) & redact_labels,
                    f"hits_after {hits_after} overlaps REDACT_RULES labels {redact_labels}",
                )



class TestGenericSmbMentionKept(unittest.TestCase):
    def test_protocol_discussion_is_not_a_reach_note(self):
        self.assertEqual(public_infra.hard_hits("No live SQLite on SMB"), [])
        self.assertEqual(public_infra.hard_hits("Writes over SMB can corrupt a database"), [])
        self.assertEqual(public_infra.hard_hits("There is no `net use` here"), [])
        self.assertEqual(public_infra.hard_hits("Mount the SMB share name alpha1"), ["share_note", "smb_share"])

if __name__ == "__main__":
    unittest.main()
