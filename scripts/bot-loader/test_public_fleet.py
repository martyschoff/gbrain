import os, sys, json, re, shutil, tempfile, unittest
from unittest import mock
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import public_fleet
import entity_pages

# Sensitive sample strings built by concatenation so this file never contains a literal match
EMAIL = "pat" + "@" + "example.org"
PHONE = "555" + "-010-" + "4477"
IP = "192.0.2" + ".17"
TAILNET = "box.tail" + "0000a.ts" + ".net"
DOB = "bo" + "rn 1990-01-02"
POSTAL = "Springfield, " + "IL " + "62704"

MODELS_FILE_CONTENT = """\
# Fleet models

## Models by host

### alpha1
- `:11500` Ollama, `http://x.example:11500/v1`: hf.co/vendor/Model-A-GGUF:Q4_K_M, hf.co/vendor/Model-B-GGUF:Q4_K_M
- `:11500` Ollama, `http://x.example:11500/v1`: hf.co/vendor/Model-A-GGUF:Q4_K_M

### beta2 (b2)
- `:11500` Ollama, `http://x.example:11500/v1`: hf.co/vendor/Model-C-GGUF:Q4_K_M, hf.co/vendor/Model-D-GGUF:Q8_0

### gamma3 (Tailscale name gamma3-long-name)
- `:11500` Ollama, `http://x.example:11500/v1`: hf.co/vendor/Model-E-GGUF:Q4_K_M

### delta4
- `:11500` Ollama, `http://x.example:11500/v1`: hf.co/vendor/Model-F-GGUF:Q4_K_M

Note: some machines may have answered 502 errors.
Contact {email} or {phone} for access. Box is at {ip} on the {tailnet} tailnet.

## Example call

```
curl http://x.example:11500/v1/completions
```
""".format(email=EMAIL, phone=PHONE, ip=IP, tailnet=TAILNET)


class TestParseFleetModels(unittest.TestCase):

    def test_returns_machine_to_models_deduped_in_first_seen_order(self):
        machines, aliases = public_fleet.parse_fleet_models_and_aliases(MODELS_FILE_CONTENT)
        self.assertIn("alpha1", machines)
        self.assertIn("beta2", machines)
        self.assertIn("gamma3", machines)
        self.assertIn("delta4", machines)
        # alpha1 has Model-A twice in the file; should be deduped
        self.assertEqual(machines["alpha1"], ["hf.co/vendor/Model-A-GGUF:Q4_K_M", "hf.co/vendor/Model-B-GGUF:Q4_K_M"])
        self.assertEqual(machines["beta2"], ["hf.co/vendor/Model-C-GGUF:Q4_K_M", "hf.co/vendor/Model-D-GGUF:Q8_0"])
        self.assertEqual(machines["gamma3"], ["hf.co/vendor/Model-E-GGUF:Q4_K_M"])
        self.assertEqual(machines["delta4"], ["hf.co/vendor/Model-F-GGUF:Q4_K_M"])

    def test_machine_names_are_lower_cased(self):
        text = "## Models by host\n\n### Alpha1\n- `:11500` Ollama, `http://x.example:11500/v1`: hf.co/vendor/Model-X-GGUF:Q4_K_M\n"
        machines, aliases = public_fleet.parse_fleet_models_and_aliases(text)
        self.assertIn("alpha1", machines)
        self.assertNotIn("Alpha1", machines)

    def test_no_urls_ports_or_ips_in_model_ids(self):
        machines, aliases = public_fleet.parse_fleet_models_and_aliases(MODELS_FILE_CONTENT)
        for machine, models in machines.items():
            for model in models:
                self.assertNotIn("http", model)
                self.assertNotIn(":11500", model)
                self.assertNotIn(IP, model)
                self.assertNotIn(".ts.net", model)

    def test_parenthetical_notes_stripped_from_model_ids(self):
        text = "## Models by host\n\n### alpha1\n- `:11500` Ollama, `http://x.example:11500/v1`: hf.co/vendor/Model-A-GGUF:Q4_K_M (note), hf.co/vendor/Model-B-GGUF:Q4_K_M\n"
        machines, aliases = public_fleet.parse_fleet_models_and_aliases(text)
        self.assertEqual(machines["alpha1"], ["hf.co/vendor/Model-A-GGUF:Q4_K_M", "hf.co/vendor/Model-B-GGUF:Q4_K_M"])

    def test_hf_co_vendor_style_ids_are_kept(self):
        machines, aliases = public_fleet.parse_fleet_models_and_aliases(MODELS_FILE_CONTENT)
        for machine, models in machines.items():
            for model in models:
                self.assertRegex(model, r"^[A-Za-z0-9][A-Za-z0-9._:/-]*$")

    def test_note_and_answered_502_lines_ignored(self):
        machines, aliases = public_fleet.parse_fleet_models_and_aliases(MODELS_FILE_CONTENT)
        # The "Note:" and "answered 502" lines should not produce any machine entries
        for key in machines:
            self.assertNotIn("note", key)
            self.assertNotIn("502", key)

    def test_example_call_section_ignored(self):
        machines, aliases = public_fleet.parse_fleet_models_and_aliases(MODELS_FILE_CONTENT)
        # Only machines from "## Models by host" section should appear
        self.assertEqual(set(machines.keys()), {"alpha1", "beta2", "gamma3", "delta4"})


class TestParseAliases(unittest.TestCase):

    def test_finds_alias_for_beta2(self):
        machines, aliases = public_fleet.parse_fleet_models_and_aliases(MODELS_FILE_CONTENT)
        self.assertIn("beta2", aliases)
        self.assertIn("b2", aliases["beta2"])

    def test_no_alias_for_gamma3(self):
        machines, aliases = public_fleet.parse_fleet_models_and_aliases(MODELS_FILE_CONTENT)
        # gamma3 has "(Tailscale name gamma3-long-name)" which starts with "Tailscale" so not an alias
        self.assertEqual(aliases["gamma3"], [])

    def test_no_alias_for_alpha1(self):
        machines, aliases = public_fleet.parse_fleet_models_and_aliases(MODELS_FILE_CONTENT)
        self.assertEqual(aliases["alpha1"], [])


class TestAlwaysOnMatching(unittest.TestCase):
    """Tests for always_on prefix/exact matching logic used in build_fleet_pages."""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmpdir)
        models_path = os.path.join(self.tmpdir, "fleet-models.md")
        with open(models_path, "w") as f:
            f.write(MODELS_FILE_CONTENT)
        self.cfg = {
            "fleet": {
                "root": "work",
                "models_file": "fleet-models.md",
                "plan_basis": "Checked-in config. Example basis.",
                "always_on": ["alpha1", "gamma*"],
                "aliases": {"alpha1": ["a1"]},
            }
        }
        self.roots = {"work": self.tmpdir}

    def test_exact_name_matches_always_on(self):
        pages, report = public_fleet.build_fleet_pages(self.cfg, self.roots)
        # alpha1 should be always-on
        alpha_page = pages.get("public/fleet/machines/alpha1.md")
        self.assertIsNotNone(alpha_page)
        text = alpha_page.decode("utf-8")
        self.assertIn('power_plan: "always-on"', text)

    def test_prefix_glob_matches_always_on(self):
        pages, report = public_fleet.build_fleet_pages(self.cfg, self.roots)
        # gamma3 should be always-on because "gamma*" prefix matches
        gamma_page = pages.get("public/fleet/machines/gamma3.md")
        self.assertIsNotNone(gamma_page)
        text = gamma_page.decode("utf-8")
        self.assertIn('power_plan: "always-on"', text)

    def test_non_matching_machine_is_on_demand(self):
        pages, report = public_fleet.build_fleet_pages(self.cfg, self.roots)
        # beta2 and delta4 should be on-demand
        for name in ("beta2", "delta4"):
            page = pages.get(f"public/fleet/machines/{name}.md")
            self.assertIsNotNone(page)
            text = page.decode("utf-8")
            self.assertIn('power_plan: "on-demand"', text)


class TestBuildFleetPages(unittest.TestCase):

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmpdir)
        models_path = os.path.join(self.tmpdir, "fleet-models.md")
        with open(models_path, "w") as f:
            f.write(MODELS_FILE_CONTENT)
        self.cfg = {
            "fleet": {
                "root": "work",
                "models_file": "fleet-models.md",
                "plan_basis": "Checked-in config. Example basis.",
                "always_on": ["alpha1", "gamma*"],
                "aliases": {"alpha1": ["a1"]},
            }
        }
        self.roots = {"work": self.tmpdir}

    def test_writes_machine_pages_for_every_parsed_machine(self):
        pages, report = public_fleet.build_fleet_pages(self.cfg, self.roots)
        for name in ("alpha1", "beta2", "gamma3", "delta4"):
            self.assertIn(f"public/fleet/machines/{name}.md", pages)

    def test_writes_plan_page(self):
        pages, report = public_fleet.build_fleet_pages(self.cfg, self.roots)
        self.assertIn("public/fleet/low-power-plan.md", pages)

    def test_pages_are_dict_str_to_bytes(self):
        pages, report = public_fleet.build_fleet_pages(self.cfg, self.roots)
        self.assertIsInstance(pages, dict)
        for key, value in pages.items():
            self.assertIsInstance(key, str)
            self.assertIsInstance(value, bytes)

    def test_every_page_has_visibility_world_and_group_fleet(self):
        pages, report = public_fleet.build_fleet_pages(self.cfg, self.roots)
        for path, data in pages.items():
            text = data.decode("utf-8")
            self.assertIn('visibility: "world"', text)
            self.assertIn('group: "fleet"', text)

    def test_no_page_contains_ts_net_http_port_or_doc_ip(self):
        pages, report = public_fleet.build_fleet_pages(self.cfg, self.roots)
        for path, data in pages.items():
            text = data.decode("utf-8")
            self.assertNotIn(".ts.net", text)
            self.assertNotIn("http", text)
            self.assertNotIn(":11500", text)
            self.assertNotIn(IP, text)

    def test_machine_page_frontmatter_shape(self):
        pages, report = public_fleet.build_fleet_pages(self.cfg, self.roots)
        text = pages["public/fleet/machines/alpha1.md"].decode("utf-8")
        self.assertIn('type: "machine"', text)
        self.assertIn('title: "alpha1"', text)
        self.assertIn('visibility: "world"', text)
        self.assertIn('group: "fleet"', text)
        self.assertIn('power_plan: "always-on"', text)
        self.assertIn('models_source: "fleet-models.md (box file)"', text)

    def test_machine_page_body_shape(self):
        pages, report = public_fleet.build_fleet_pages(self.cfg, self.roots)
        text = pages["public/fleet/machines/alpha1.md"].decode("utf-8")
        self.assertIn("# alpha1", text)
        self.assertIn("Power plan: always on.", text)
        self.assertIn("## Models", text)
        self.assertIn("- hf.co/vendor/Model-A-GGUF:Q4_K_M", text)
        self.assertIn("- hf.co/vendor/Model-B-GGUF:Q4_K_M", text)

    def test_on_demand_machine_body_shape(self):
        pages, report = public_fleet.build_fleet_pages(self.cfg, self.roots)
        text = pages["public/fleet/machines/beta2.md"].decode("utf-8")
        self.assertIn('power_plan: "on-demand"', text)
        self.assertIn("Power plan: on demand, only for big chores.", text)

    def test_aliases_appear_on_machine_page(self):
        pages, report = public_fleet.build_fleet_pages(self.cfg, self.roots)
        text = pages["public/fleet/machines/alpha1.md"].decode("utf-8")
        self.assertIn("aliases:", text)
        self.assertIn('  - "a1"', text)

    def test_plan_page_frontmatter_shape(self):
        pages, report = public_fleet.build_fleet_pages(self.cfg, self.roots)
        text = pages["public/fleet/low-power-plan.md"].decode("utf-8")
        self.assertIn('type: "plan"', text)
        self.assertIn('title: "Fleet low-power plan"', text)
        self.assertIn('visibility: "world"', text)
        self.assertIn('group: "fleet"', text)
        self.assertIn('plan_basis: "Checked-in config. Example basis."', text)

    def test_plan_page_has_always_on_and_on_demand_headings(self):
        pages, report = public_fleet.build_fleet_pages(self.cfg, self.roots)
        text = pages["public/fleet/low-power-plan.md"].decode("utf-8")
        self.assertIn("## Always on", text)
        self.assertIn("## On demand (big chores only)", text)

    def test_plan_page_lists_always_on_machines(self):
        pages, report = public_fleet.build_fleet_pages(self.cfg, self.roots)
        text = pages["public/fleet/low-power-plan.md"].decode("utf-8")
        # alpha1 is always-on (exact match)
        self.assertIn("alpha1", text)
        # gamma3 is always-on (prefix match)
        self.assertIn("gamma3", text)

    def test_plan_page_lists_on_demand_machines(self):
        pages, report = public_fleet.build_fleet_pages(self.cfg, self.roots)
        text = pages["public/fleet/low-power-plan.md"].decode("utf-8")
        # beta2 and delta4 should be on-demand
        self.assertIn("beta2", text)
        self.assertIn("delta4", text)

    def test_always_on_literal_not_in_file_shows_not_in_models_file(self):
        cfg = {
            "fleet": {
                "root": "work",
                "models_file": "fleet-models.md",
                "plan_basis": "Checked-in config. Example basis.",
                "always_on": ["alpha1", "gamma*", "nonexistent99"],
                "aliases": {},
            }
        }
        pages, report = public_fleet.build_fleet_pages(cfg, self.roots)
        text = pages["public/fleet/low-power-plan.md"].decode("utf-8")
        self.assertIn("nonexistent99", text)
        self.assertIn("(not in the models file)", text)

    def test_aliases_appear_in_plan_bullet(self):
        pages, report = public_fleet.build_fleet_pages(self.cfg, self.roots)
        text = pages["public/fleet/low-power-plan.md"].decode("utf-8")
        # alpha1 has alias a1 from cfg
        self.assertIn("(alias: a1)", text)

    def test_missing_models_file_gives_fleet_source_missing(self):
        cfg = {
            "fleet": {
                "root": "work",
                "models_file": "nonexistent.md",
                "plan_basis": "Checked-in config. Example basis.",
                "always_on": ["alpha1"],
                "aliases": {},
            }
        }
        pages, report = public_fleet.build_fleet_pages(cfg, self.roots)
        self.assertEqual(report["fleet_source"], "missing")
        # No machine pages
        machine_pages = [k for k in pages if "machines/" in k]
        self.assertEqual(len(machine_pages), 0)
        # Plan page still written
        self.assertIn("public/fleet/low-power-plan.md", pages)

    def test_privacy_filter_drops_page_fail_closed(self):
        with mock.patch("entity_pages.privacy_filter", return_value=("", 1)):
            pages, report = public_fleet.build_fleet_pages(self.cfg, self.roots)
        # All pages should be dropped
        self.assertEqual(len(pages), 0)
        self.assertGreaterEqual(len(report["dropped"]), 1)
        for entry in report["dropped"]:
            self.assertEqual(entry["rule"], "fail_closed_page")

    def test_report_bytes_equals_sum_of_page_byte_lengths(self):
        pages, report = public_fleet.build_fleet_pages(self.cfg, self.roots)
        total = sum(len(v) for v in pages.values())
        self.assertEqual(report["bytes"], total)

    def test_report_written_fleet_count(self):
        pages, report = public_fleet.build_fleet_pages(self.cfg, self.roots)
        self.assertEqual(report["written"]["fleet"], len([k for k in pages if "machines/" in k]))

    def test_report_fleet_source_ok(self):
        pages, report = public_fleet.build_fleet_pages(self.cfg, self.roots)
        self.assertEqual(report["fleet_source"], "ok")


if __name__ == "__main__":
    unittest.main()
