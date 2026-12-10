import os
import sys
import json
import shutil
import tempfile
import subprocess
import unittest
from os.path import abspath, join, dirname

HERE = dirname(abspath(__file__))
sys.path.insert(0, HERE)

import public_sources

REPO_ROOT = abspath(join(HERE, "..", ".."))
JSYAML = join(REPO_ROOT, "node_modules", "js-yaml")

try:
    import yaml
except ImportError:
    yaml = None

BUN = shutil.which("bun")

ALLOW_GROUPS = ["kidbooks", "games", "dev", "travel", "fleet"]


class StrictLoader(yaml.SafeLoader if yaml else object):
    """SafeLoader that raises on duplicate mapping keys."""

    def construct_mapping(self, node, deep=False):
        keys = [self.construct_object(k, deep=True) for k, _ in node.value]
        seen = set()
        dup = None
        for k in keys:
            if k in seen:
                dup = k
                break
            seen.add(k)
        if dup is not None:
            raise yaml.constructor.ConstructorError(
                "while constructing a mapping",
                node.start_mark,
                f"found duplicate key {dup}",
                node.start_mark,
            )
        return super().construct_mapping(node, deep)


CHECK_JS = """\
const yaml = require(process.argv[2]); const fs = require("fs"); \
const files = JSON.parse(fs.readFileSync(process.argv[3], "utf8")); \
const out = {}; for (const [k, v] of Object.entries(files)) { \
try { const d = yaml.load(v); out[k] = (d && typeof d === "object") ? "ok" : "not-a-mapping"; } \
catch (e) { out[k] = String(e.message).split("\\n")[0]; } } \
console.log(JSON.stringify(out));
"""


def frontmatter(text):
    """Extract the YAML frontmatter block from *text*.

    Returns everything between the opening ``---\\n`` and the closing
    ``\\n---\\n``.  Fails if the page does not start with ``---\\n`` or
    if the closing delimiter is missing.
    """
    if not text.startswith("---\n"):
        self.fail("page does not begin with frontmatter")
    end = text.find("\n---\n", 4)
    if end == -1:
        self.fail("frontmatter has no closing ---\\n delimiter")
    return text[4:end]


class TestPublicYaml(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()

        # ---- fixture tree --------------------------------------------------
        kb = join(cls.tmp, "kb")
        kb2 = join(cls.tmp, "kb2")

        def _w(base, rel, content):
            p = join(base, rel)
            os.makedirs(dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8") as f:
                f.write(content)

        _w(kb, "story/one.md", '# Say "hi": a title # not a comment\n\nGoldie runs.\n')
        _w(kb, "story/two.md", "# Plain\n\ntext\n")
        _w(kb, "notes/colon.md", "# key: value & more\n\nbody\n")
        _w(kb2, "readme.md", "# Tools\n\nbody\n")

        fleet_models = join(cls.tmp, "fleet-models.md")
        with open(fleet_models, "w", encoding="utf-8") as f:
            f.write(
                "## Models by host\n"
                "\n### alpha1 (a1)\n"
                "- `:11500` Ollama: model-a:1b, model-b:2b\n"
                "\n### beta2\n"
                "- `:11500` Ollama: model-c:3b\n"
                "\n### gamma3\n"
                "- `:11500` Ollama: model-d:4b\n"
            )

        # ---- config --------------------------------------------------------
        cfg = {
            "version": 1,
            "visibility": "world",
            "allow_groups": ALLOW_GROUPS,
            "deny_groups": [],
            "roots": {"work": cls.tmp},
            "limits": {
                "max_file_bytes": 4000,
                "max_total_bytes": 200000,
                "max_dropped_lines": 8,
            },
            "deny_paths": [],
            "deny_page_content": [],
            "deny_line_content": [],
            "sources": [
                {
                    "id": "books",
                    "group": "kidbooks",
                    "title": "Books",
                    "root": "work",
                    "base": "kb",
                    "repo": "https://github.com/example-owner/example-repo",
                    "include": ["**/*.md"],
                },
                {
                    "id": "tools",
                    "group": "dev",
                    "title": "Tools",
                    "root": "work",
                    "base": "kb2",
                    "repo": None,
                    "include": ["*.md"],
                },
            ],
            "fleet": {
                "root": "work",
                "models_file": "fleet-models.md",
                "plan_basis": "Checked-in config for tests.",
                "always_on": ["alpha1", "gamma*"],
                "aliases": {"alpha1": ["a1"]},
            },
        }

        import public_infra
        public_infra.merge_baseline(cfg)

        cls.pages, cls.report = public_sources.build_public_pages(
            cfg, public_sources.resolve_roots(cfg), fleet=True,
        )
        cls.pages = {k: v.decode("utf-8") for k, v in cls.pages.items()}

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    # ------------------------------------------------------------------------
    # 1. Fixture covers docs, index, machines and plan
    # ------------------------------------------------------------------------
    def test_fixture_covers_docs_index_machine_and_plan(self):
        paths = list(self.pages.keys())
        has_doc = any("story-one" in p for p in paths)
        self.assertTrue(has_doc, "expected a doc page from story/one.md")

        has_index = any("index.md" in p for p in paths)
        self.assertTrue(has_index, "expected an index.md page")

        machine_pages = [p for p in paths if "public/fleet/machines/" in p]
        self.assertGreaterEqual(len(machine_pages), 2,
                                "need at least two machine pages")

        has_plan = any("public/fleet/low-power-plan.md" in p for p in paths)
        self.assertTrue(has_plan, "expected a low-power-plan page")

        self.assertGreaterEqual(len(paths), 6, "need at least 6 pages")

    # ------------------------------------------------------------------------
    # 2. Every page has frontmatter with required keys (string processing)
    # ------------------------------------------------------------------------
    def test_every_page_has_frontmatter_with_required_keys(self):
        for path, text in self.pages.items():
            fm = frontmatter(text)

            lines = [l.strip() for l in fm.split("\n") if l.strip()]

            has_type = any(l.startswith("type:") for l in lines)
            self.assertTrue(has_type, f"missing type: key in {path}")

            has_title = any(l.startswith("title:") for l in lines)
            self.assertTrue(has_title, f"missing title: key in {path}")

            has_vis = any(l == 'visibility: "world"' for l in lines)
            self.assertTrue(has_vis, f'missing visibility: "world" in {path}')

            has_group = any(l.startswith("group:") for l in lines)
            self.assertTrue(has_group, f"missing group: key in {path}")

            # No top-level non-indented key appears twice.
            keys = []
            for l in fm.split("\n"):
                stripped = l.strip()
                if not stripped or stripped.startswith(" ") or stripped.startswith("-"):
                    continue
                colon = stripped.find(":")
                if colon != -1:
                    keys.append(stripped[:colon])

            dup_keys = set()
            seen = set()
            for k in keys:
                if k in seen:
                    dup_keys.add(k)
                seen.add(k)
            self.assertEqual(len(dup_keys), 0,
                             f"duplicate keys {dup_keys} found in {path}")

    # ------------------------------------------------------------------------
    # 3. PyYAML parses every page (skipUnless yaml)
    # ------------------------------------------------------------------------
    @unittest.skipIf(yaml is None, "PyYAML not available")
    def test_pyyaml_parses_every_page(self):
        for path, text in self.pages.items():
            fm = frontmatter(text)
            d = yaml.load(fm, Loader=StrictLoader)
            self.assertIsInstance(d, dict, f"frontmatter of {path} is not a dict")

            self.assertEqual(d["visibility"], "world",
                             f"visibility wrong in {path}")

            self.assertIn(d["group"], ALLOW_GROUPS,
                          f"group '{d['group']}' not in allowed groups ({path})")

        # For the page derived from kb/story/one.md assert title is non-empty str.
        one_page = None
        for path in self.pages:
            if "story" in path and "one" in path:
                one_page = path
                break
        self.assertIsNotNone(one_page, "no page found for story/one.md")

        fm = frontmatter(self.pages[one_page])
        d = yaml.load(fm, Loader=StrictLoader)
        title = d["title"]
        self.assertIsInstance(title, str, f"title is not a string in {one_page}")
        self.assertTrue(len(title) > 0, f"title is empty in {one_page}")

    def assertNotEmpty(self, s):
        """Assert *s* is a non-empty string."""
        self.assertTrue(len(s) > 0, "expected non-empty string")

    # ------------------------------------------------------------------------
    # 4. js-yaml parses every page (skip if BUN or JSYAML missing)
    # ------------------------------------------------------------------------
    @unittest.skipIf(BUN is None, "bun not available")
    @unittest.skipIf(not os.path.exists(JSYAML), "js-yaml module not found")
    def test_js_yaml_parses_every_page(self):
        tmp = tempfile.mkdtemp()
        try:
            check_js = join(tmp, "check.js")
            with open(check_js, "w", encoding="utf-8") as f:
                f.write(CHECK_JS)

            json_path = join(tmp, "pages.json")
            mapping = {p: frontmatter(t) for p, t in self.pages.items()}
            with open(json_path, "w", encoding="utf-8") as f:
                json.dump(mapping, f)

            result = subprocess.run(
                [BUN, check_js, JSYAML, json_path],
                capture_output=True, text=True, timeout=120, cwd=REPO_ROOT,
            )
            self.assertEqual(result.returncode, 0,
                             f"bun exited with {result.returncode}: {result.stderr}")

            out = json.loads(result.stdout)
            failing = [p for p, v in out.items() if v != "ok"]
            self.assertEqual(len(failing), 0,
                             f"pages that failed js-yaml parsing: {failing}")
        finally:
            shutil.rmtree(tmp)

    # ------------------------------------------------------------------------
    # 5. Duplicate key control is detected (guards the guard)
    # ------------------------------------------------------------------------
    DUP_FM = 'type: "plan"\ngroup: "fleet"\ngroup: fleet\n'

    @unittest.skipIf(yaml is None, "PyYAML not available")
    def test_duplicate_key_control_is_detected(self):
        with self.assertRaises(yaml.constructor.ConstructorError):
            yaml.load(self.DUP_FM, Loader=StrictLoader)

    @unittest.skipIf(BUN is None, "bun not available")
    @unittest.skipIf(not os.path.exists(JSYAML), "js-yaml module not found")
    def test_duplicate_key_control_is_detected(self):
        tmp = tempfile.mkdtemp()
        try:
            check_js = join(tmp, "check.js")
            with open(check_js, "w", encoding="utf-8") as f:
                f.write(CHECK_JS)

            json_path = join(tmp, "dup.json")
            mapping = {"dup": self.DUP_FM}
            with open(json_path, "w", encoding="utf-8") as f:
                json.dump(mapping, f)

            result = subprocess.run(
                [BUN, check_js, JSYAML, json_path],
                capture_output=True, text=True, timeout=120, cwd=REPO_ROOT,
            )
            self.assertEqual(result.returncode, 0,
                             f"bun exited with {result.returncode}: {result.stderr}")

            out = json.loads(result.stdout)
            self.assertNotEqual(out["dup"], "ok",
                                "duplicate-key frontmatter should not parse as ok")
        finally:
            shutil.rmtree(tmp)

    # ------------------------------------------------------------------------
    # 6. No page has two group keys
    # ------------------------------------------------------------------------
    def test_no_page_has_two_group_keys(self):
        for path, text in self.pages.items():
            fm = frontmatter(text)
            group_lines = [l.strip() for l in fm.split("\n") if l.strip().startswith("group:")]
            self.assertEqual(len(group_lines), 1,
                             f"expected exactly one group: line in {path}, "
                             f"found {len(group_lines)}")


if __name__ == "__main__":
    unittest.main()
