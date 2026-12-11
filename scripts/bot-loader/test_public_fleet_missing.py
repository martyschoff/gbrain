import os, sys, shutil, tempfile, unittest
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import public_fleet

MODELS_FILE_CONTENT = """\
# Fleet models

## Models by host

### alpha1
- `:11500` Ollama, `http://x.example:11500/v1`: hf.co/vendor/Model-A-GGUF:Q4_K_M

### beta2
- `:11500` Ollama, `http://x.example:11500/v1`: hf.co/vendor/Model-C-GGUF:Q4_K_M
"""


class TestFleetPlanMissingRoot(unittest.TestCase):

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmpdir)

    def _make_cfg(self, root_key="work", models_file="fleet-models.md"):
        return {
            "fleet": {
                "root": root_key,
                "models_file": models_file,
                "plan_basis": "Checked-in config. Example basis.",
                "always_on": ["alpha1", "gamma*"],
                "aliases": {},
            }
        }

    def test_missing_root_plan_page_exists_and_says_not_available(self):
        cfg = self._make_cfg(root_key="nonexistent")
        roots = {"work": self.tmpdir}
        pages, report = public_fleet.build_fleet_pages(cfg, roots)
        self.assertEqual(report["fleet_source"], "missing_root")
        self.assertIn("public/fleet/low-power-plan.md", pages)
        text = pages["public/fleet/low-power-plan.md"].decode("utf-8")
        self.assertIn("not available", text)
        self.assertNotIn("not in the models file", text)

    def test_missing_models_file_plan_page_exists_and_says_not_available(self):
        models_path = os.path.join(self.tmpdir, "fleet-models.md")
        with open(models_path, "w") as f:
            f.write(MODELS_FILE_CONTENT)
        cfg = self._make_cfg(root_key="work", models_file="nonexistent.md")
        roots = {"work": self.tmpdir}
        pages, report = public_fleet.build_fleet_pages(cfg, roots)
        self.assertEqual(report["fleet_source"], "missing")
        self.assertIn("public/fleet/low-power-plan.md", pages)
        text = pages["public/fleet/low-power-plan.md"].decode("utf-8")
        self.assertIn("not available", text)
        self.assertNotIn("not in the models file", text)

    def test_missing_root_plan_page_has_frontmatter(self):
        cfg = self._make_cfg(root_key="nonexistent")
        roots = {"work": self.tmpdir}
        pages, report = public_fleet.build_fleet_pages(cfg, roots)
        text = pages["public/fleet/low-power-plan.md"].decode("utf-8")
        self.assertIn('type: "plan"', text)
        self.assertIn('title: "Fleet low-power plan"', text)
        self.assertIn('visibility: "world"', text)
        self.assertIn('group: "fleet"', text)

    def test_normal_root_produces_full_plan(self):
        models_path = os.path.join(self.tmpdir, "fleet-models.md")
        with open(models_path, "w") as f:
            f.write(MODELS_FILE_CONTENT)
        cfg = self._make_cfg()
        roots = {"work": self.tmpdir}
        pages, report = public_fleet.build_fleet_pages(cfg, roots)
        self.assertEqual(report["fleet_source"], "ok")
        self.assertIn("public/fleet/low-power-plan.md", pages)
        text = pages["public/fleet/low-power-plan.md"].decode("utf-8")
        self.assertIn("## Always on", text)
        self.assertIn("## On demand (big chores only)", text)
        self.assertIn("alpha1", text)
        self.assertIn("beta2", text)
        self.assertNotIn("not available", text)


if __name__ == "__main__":
    unittest.main()
