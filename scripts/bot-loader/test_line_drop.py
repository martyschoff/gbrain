import os
import tempfile
import unittest
from pathlib import Path

from line_drop import apply_line_drop, line_hits, has_content_hit, scan_tree


class LineDropTest(unittest.TestCase):
    def test_apply_line_drop_password(self):
        PW = "pass" + "word: hunter2-xyz"
        result, dropped = apply_line_drop("intro\n\n" + PW + "\n\noutro\n")
        self.assertEqual(result, "intro\n\n\noutro\n")
        self.assertEqual(dropped, [3])

    def test_apply_line_drop_private_key(self):
        BEGIN = "-----BEGIN " + "RSA PRIVATE KEY-----"
        result, dropped = apply_line_drop(BEGIN + "\nk\n\n-----END RSA PRIVATE KEY-----\nnext\n")
        self.assertEqual(result, "next\n")
        self.assertEqual(dropped, [1, 2, 3, 4])

    def test_apply_line_drop_private_key_partial(self):
        BEGIN = "-----BEGIN " + "RSA PRIVATE KEY-----"
        result, dropped = apply_line_drop(BEGIN + "\nk\n\nz")
        self.assertEqual(result, "")
        self.assertEqual(dropped, [1, 2, 3, 4])

    def test_apply_line_drop_email(self):
        result, dropped = apply_line_drop("From: Ann <a@" + "example.org>\nTo: Bob <b@" + "example.org>\nSubject: hi\nDate: Mon\n\nbody line\n")
        self.assertEqual(result, "\nbody line\n")
        self.assertEqual(dropped, [1, 2, 3, 4])

    def test_apply_line_drop_placeholder(self):
        result, dropped = apply_line_drop("api_key=<YOUR_KEY>\nx\n")
        self.assertEqual(result, "api_key=<YOUR_KEY>\nx\n")
        self.assertEqual(dropped, [])

    def test_apply_line_drop_whitespace_only(self):
        result, dropped = apply_line_drop("a\n   \n\t\nb")
        self.assertEqual(result, "a\n   \n\t\nb")
        self.assertEqual(dropped, [])

    def test_apply_line_drop_token(self):
        result, dropped = apply_line_drop("x " + "sk-ant-" + "a"*20 + " y\nz\n")
        self.assertEqual(result, "z\n")
        self.assertEqual(dropped, [1])

    def test_apply_line_drop_phone(self):
        result, dropped = apply_line_drop("call 555-123-4567\nok\n")
        self.assertEqual(result, "ok\n")
        self.assertEqual(dropped, [1])

    def test_apply_line_drop_empty(self):
        result, dropped = apply_line_drop("")
        self.assertEqual(result, "")
        self.assertEqual(dropped, [])

    def test_apply_line_drop_token_and_password(self):
        TOKLINE = "gh" + "p_" + "A"*36
        result, dropped = apply_line_drop(TOKLINE + "\nkeep\n")
        self.assertEqual(result, "keep\n")
        self.assertEqual(dropped, [1])

    def test_line_hits_password(self):
        PW = "pass" + "word: hunter2-xyz"
        hits = line_hits("intro\n\n" + PW + "\n\noutro\n")
        self.assertTrue(hits)
        self.assertEqual({h.line for h in hits}, {3})
        self.assertNotIn("hunter2-xyz", str(hits))

    def test_has_content_hit(self):
        TOKEN = "sk-ant-" + "a"*20
        self.assertTrue(has_content_hit(TOKEN))
        self.assertFalse(has_content_hit("plain words\n"))

    def test_scan_tree(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            (root / "clean.md").write_text("hello\n")
            (root / "tok.md").write_text("sk-ant-" + "a"*20 + "\n")
            (root / "sub").mkdir()
            (root / "sub" / "notes.md").write_text("From: Ann <a@" + "example.org>\nTo: Bob <b@" + "example.org>\nSubject: hi\nDate: Mon\n\nbody line\n")
            (root / "id_rsa").write_text("not a key\n")

            result = scan_tree(str(root))
            self.assertIn(("tok.md", "content"), result)
            self.assertIn(("sub/notes.md", "content"), result)
            self.assertIn(("id_rsa", "name"), result)

    def test_scan_tree_nul_byte(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            (root / "file.md").write_text("hello\n")
            (root / "bad.md").write_bytes(b"hello\x00world\n")

            result = scan_tree(str(root))
            self.assertNotIn(("file.md", "content"), result)
            self.assertNotIn(("bad.md", "content"), result)
