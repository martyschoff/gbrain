import os, sys, json, re, shutil, tempfile, unittest
from unittest import mock
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import entity_pages

# ---------------------------------------------------------------------------
# Synthetic sensitive samples (built by concatenation so this file never
# contains a literal match for any of them)
# ---------------------------------------------------------------------------
EMAIL = "pat" + "@" + "example.org"
PHONE = "555" + "-010-" + "4477"
IP = "192.0.2" + ".17"
TAILNET = "box.tail" + "0000a.ts" + ".net"
ACCT = "account number " + "12345678"
DOB = "bo" + "rn 1990-01-02"

# ---------------------------------------------------------------------------
# Independent copy of the proposal's rules (not imported from the module)
# ---------------------------------------------------------------------------
PROPOSAL_PREFIXES = {
    "bot": "bots/", "machine": "machines/", "model": "models/",
    "routine": "routines/", "repo": "repos/",
}
PROPOSAL_LINK_FIELDS = {
    "bot": {"host": "machine", "machine": "machine", "models": "model",
            "routines": "routine", "maintains": None},
    "model": {"host": "machine", "machine": "machine"},
    "routine": {"host": "machine", "machine": "machine"},
    "repo": {"project": "project"},
    "machine": {"location": "rental", "rental": "rental", "owner": "person"},
}
TARGET_PREFIX = {
    "machine": "machines/", "model": "models/",
    "routine": "routines/", "project": "projects/",
}

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def write_bot(tmp, bot_id, profile=None, routines=None):
    """Create <tmp>/<bot_id>/ with optional profile.json / routines.json."""
    d = os.path.join(tmp, bot_id)
    os.makedirs(d, exist_ok=True)
    if profile is not None:
        with open(os.path.join(d, "profile.json"), "w") as f:
            json.dump(profile, f)
    if routines is not None:
        with open(os.path.join(d, "routines.json"), "w") as f:
            json.dump(routines, f)
    return d


def parse_fm(text):
    """Parse the frontmatter block written by render_page.

    Returns (fm_dict, body_str).  Scalar values are decoded via json.loads;
    list values are collected from subsequent ``  - `` lines.
    """
    assert text.startswith("---\n"), "missing frontmatter start"
    end = text.index("\n---\n", 4)
    fm = {}
    current_key = None
    for line in text[4:end].split("\n"):
        if line.startswith("  - "):
            fm.setdefault(current_key, []).append(json.loads(line[4:]))
        elif line.endswith(":"):
            current_key = line[:-1]
        elif ": " in line:
            k, v = line.split(": ", 1)
            fm[k] = json.loads(v) if v[:1] in '"[{' else v
            current_key = k
    body = text[end + 5:].lstrip("\n")
    return fm, body


# ---------------------------------------------------------------------------
# Test suite
# ---------------------------------------------------------------------------

class TestEntityPages(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp()

        # --- fixture bots ---------------------------------------------------
        write_bot(self.tmp, "alphabot",
                   profile={"name": "Alpha Bot", "title": "Coding router",
                            "description": "Routes coding work."},
                   routines=[
                       {"name": "Nightly digest", "schedule": "0 3 * * *",
                        "prompt": "SECRET-PROMPT-TEXT"},
                       {"name": "Weekly review", "schedule": "0 9 * * 1",
                        "prompt": "x"},
                   ])
        write_bot(self.tmp, "ledgerbot",
                   profile={"name": "Ledger", "title": "CFO assistant",
                            "description": "Tracks the portfolio."},
                   routines=[
                       {"name": "Market open check", "schedule": "30 9 * * 1-5",
                        "prompt": "y"},
                   ])
        # memory/profile.md that must never appear anywhere
        os.makedirs(os.path.join(self.tmp, "ledgerbot", "memory"), exist_ok=True)
        with open(os.path.join(self.tmp, "ledgerbot", "memory", "profile.md"),
                  "w") as f:
            f.write("holdings: 100 shares")

        os.makedirs(os.path.join(self.tmp, "barebot"), exist_ok=True)

        self.bots = {
            "alphabot": os.path.join(self.tmp, "alphabot"),
            "ledgerbot": os.path.join(self.tmp, "ledgerbot"),
            "barebot": os.path.join(self.tmp, "barebot"),
        }

        # --- project map ----------------------------------------------------
        self.project_map_path = os.path.join(self.tmp, "project-map.json")
        with open(self.project_map_path, "w") as f:
            json.dump({"version": 1, "projects": [
                {"slug": "alpha", "repo": "toolrepo", "prs": [], "terms": []},
                {"slug": "beta", "repo": "toolrepo", "prs": [], "terms": []},
                {"slug": "gamma", "repo": "siterepo", "prs": [], "terms": []},
            ]}, f)

        # --- cfg ----------------------------------------------------------------
        self.cfg = {
            "summary_hosts": [
                {"label": "lab-1", "url": "http://127.0.0.1:9",
                 "model": "qwen3-coder:30b"},
                {"label": "lab-2", "url": "http://127.0.0.1:9",
                 "model": "qwen3-coder:30b"},
                {"label": "bad.example.net", "url": "http://127.0.0.1:9",
                 "model": "tiny:7b"},
            ],
            "project_map": self.project_map_path,
        }

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ==================================================================
    # 1. Frontmatter per type
    # ==================================================================
    def test_frontmatter_per_type(self):
        pages, report = entity_pages.build_entity_pages(self.bots, self.cfg)
        page_texts = {k: v.decode("utf-8") for k, v in pages.items()}

        for path, text in page_texts.items():
            fm, body = parse_fm(text)
            # type matches the folder prefix
            folder = path.split("/")[0] + "/"
            expected_type = None
            for t, prefix in PROPOSAL_PREFIXES.items():
                if prefix == folder:
                    expected_type = t
                    break
            self.assertIsNotNone(expected_type, f"unknown folder in {path}")
            self.assertEqual(fm["type"], expected_type)
            # title is a non-empty string
            self.assertIsInstance(fm["title"], str)
            self.assertTrue(len(fm["title"]) > 0)
            # keys are a subset of {"type","title"} | ALLOWED_FIELDS[type]
            allowed = {"type", "title"} | set(entity_pages.ALLOWED_FIELDS[expected_type])
            self.assertTrue(set(fm.keys()).issubset(allowed),
                            f"unexpected keys in {path}: {set(fm.keys()) - allowed}")
            # machine kind when present
            if expected_type == "machine" and "kind" in fm:
                self.assertIn(fm["kind"], {"computer", "server", "printer", "network-gear"})
            # body starts with "# " + title
            self.assertTrue(body.startswith("# " + fm["title"]),
                            f"body of {path} does not start with heading")

        # --- exact expected content -------------------------------------------
        # bots/alphabot.md
        fm, body = parse_fm(page_texts["bots/alphabot.md"])
        self.assertEqual(fm["role"], "Coding router")
        self.assertEqual(sorted(fm["routines"]),
                         ["routines/alphabot-nightly-digest",
                          "routines/alphabot-weekly-review"])

        # routines/alphabot-nightly-digest.md
        fm, body = parse_fm(page_texts["routines/alphabot-nightly-digest.md"])
        self.assertEqual(fm["schedule"], "0 3 * * *")
        self.assertNotIn("bot", fm)

        # models/qwen3-coder-30b.md
        fm, body = parse_fm(page_texts["models/qwen3-coder-30b.md"])
        self.assertEqual(sorted(fm["host"]), ["machines/lab-1", "machines/lab-2"])

        # machines/lab-1.md and machines/lab-2.md exist
        self.assertIn("machines/lab-1.md", pages)
        self.assertIn("machines/lab-2.md", pages)

        # repos/toolrepo.md
        fm, body = parse_fm(page_texts["repos/toolrepo.md"])
        self.assertEqual(sorted(fm["project"]), ["projects/alpha", "projects/beta"])

        # repos/siterepo.md
        fm, body = parse_fm(page_texts["repos/siterepo.md"])
        self.assertEqual(fm["project"], "projects/gamma")

    # ==================================================================
    # 2. Link fill-in
    # ==================================================================
    def test_link_fill_in(self):
        pages, report = entity_pages.build_entity_pages(self.bots, self.cfg)
        page_texts = {k: v.decode("utf-8") for k, v in pages.items()}

        for path, text in page_texts.items():
            fm, body = parse_fm(text)
            page_type = fm["type"]
            link_fields = PROPOSAL_LINK_FIELDS.get(page_type, {})
            for field, target_type in link_fields.items():
                if target_type is None:
                    continue
                if field not in fm:
                    continue
                val = fm[field]
                values = val if isinstance(val, list) else [val]
                for v in values:
                    prefix = TARGET_PREFIX[target_type]
                    self.assertTrue(v.startswith(prefix),
                                    f"{path}: {field}={v} should start with {prefix}")
                    # machines/, models/, routines/ must name an existing page
                    if target_type in ("machine", "model", "routine"):
                        expected_page = prefix + v[len(prefix):] + ".md"
                        self.assertIn(expected_page, pages,
                                      f"{path}: link {v} points to missing page")

        # SECRET-PROMPT-TEXT must not appear in any page
        for path, text in page_texts.items():
            self.assertNotIn("SECRET-PROMPT-TEXT", text,
                             f"SECRET-PROMPT-TEXT found in {path}")

    # ==================================================================
    # 3. Folder layout
    # ==================================================================
    def test_folder_layout(self):
        pages, report = entity_pages.build_entity_pages(self.bots, self.cfg)
        forbidden_prefixes = ("trips/", "vehicles/", "rentals/", "games/",
                              "subscriptions/", "storage/", "studies/", "people/")
        pattern = re.compile(r"(bots|machines|models|routines|repos)/[a-z0-9-]+\.md")

        for key in pages:
            self.assertRegex(key, pattern, f"key {key!r} does not match layout")
            for fp in forbidden_prefixes:
                self.assertFalse(key.startswith(fp),
                                 f"key {key!r} starts with forbidden prefix {fp}")

        # report["written"] counts match actual pages per folder
        folder_counts = {}
        for key in pages:
            folder = key.split("/")[0]
            folder_counts[folder] = folder_counts.get(folder, 0) + 1
        for type_name, dir_name in entity_pages.TYPE_DIRS.items():
            self.assertEqual(report["written"].get(type_name, 0),
                             folder_counts.get(dir_name, 0),
                             f"written count mismatch for {dir_name}")

    # ==================================================================
    # 4. Skip when unknown
    # ==================================================================
    def test_skip_when_unknown(self):
        pages, report = entity_pages.build_entity_pages(self.bots, self.cfg)
        page_texts = {k: v.decode("utf-8") for k, v in pages.items()}

        # bots/barebot.md exists with title "barebot", no role, no routines
        self.assertIn("bots/barebot.md", pages)
        fm, body = parse_fm(page_texts["bots/barebot.md"])
        self.assertEqual(fm["title"], "barebot")
        self.assertNotIn("role", fm)
        self.assertNotIn("routines", fm)

        # no machine page has "kind"
        for path, text in page_texts.items():
            if path.startswith("machines/"):
                fm, body = parse_fm(text)
                self.assertNotIn("kind", fm)

        # no machines/bad* page
        for path in pages:
            self.assertFalse(path.startswith("machines/bad"),
                             f"unexpected machine page {path}")

        # models/tiny-7b.md has no "host"
        self.assertIn("models/tiny-7b.md", pages)
        fm, body = parse_fm(page_texts["models/tiny-7b.md"])
        self.assertNotIn("host", fm)

        # report["skipped"] has exactly the 8 keys of SKIPPED_TYPES
        self.assertEqual(set(report["skipped"].keys()),
                         set(entity_pages.SKIPPED_TYPES.keys()))
        self.assertEqual(len(report["skipped"]), 8)

        # cfg {} gives only bot and routine pages
        pages2, report2 = entity_pages.build_entity_pages(self.bots, {})
        for key in pages2:
            folder = key.split("/")[0]
            self.assertIn(folder, ("bots", "routines"),
                          f"unexpected folder {folder} with empty cfg")

        # a project_map path that does not exist gives no repos pages, no exception
        cfg_bad = {"project_map": os.path.join(self.tmp, "nonexistent.json")}
        pages3, report3 = entity_pages.build_entity_pages(self.bots, cfg_bad)
        for key in pages3:
            self.assertFalse(key.startswith("repos/"),
                             f"unexpected repos page {key} with missing project_map")

        # summary_lines(report) contains the skipped line for trip
        lines = entity_pages.summary_lines(report)
        found = any("entities type=trip skipped=no_structured_source" in l
                     for l in lines)
        self.assertTrue(found,
                        f"summary_lines missing trip skipped line: {lines}")

    # ==================================================================
    # 5. Privacy
    # ==================================================================
    def test_privacy(self):
        # (a) privacy_filter drops each seeded line and keeps "plain line"
        for sample in (EMAIL, PHONE, IP, TAILNET, ACCT, DOB):
            text = sample + "\nplain line\n"
            kept, dropped = entity_pages.privacy_filter(text)
            self.assertNotIn(sample, kept,
                             f"privacy_filter did not drop {sample!r}")
            self.assertIn("plain line", kept)
            self.assertGreater(dropped, 0)

        # (b) a bot whose description is a sensitive sample gets empty body
        for sample in (EMAIL, PHONE, IP, TAILNET, ACCT, DOB):
            write_bot(self.tmp, "privtest",
                      profile={"name": "PrivTest", "title": "t",
                               "description": sample})
            bots = {"privtest": os.path.join(self.tmp, "privtest")}
            pages, report = entity_pages.build_entity_pages(bots, {})
            page_texts = {k: v.decode("utf-8") for k, v in pages.items()}
            for path, text in page_texts.items():
                self.assertNotIn(sample, text,
                                 f"sensitive sample leaked into {path}")

        # (c) a bot whose profile name is EMAIL gets title == bot_id
        write_bot(self.tmp, "emailbot",
                   profile={"name": EMAIL, "title": "t", "description": "d"})
        bots = {"emailbot": os.path.join(self.tmp, "emailbot")}
        pages, report = entity_pages.build_entity_pages(bots, {})
        page_texts = {k: v.decode("utf-8") for k, v in pages.items()}
        self.assertIn("bots/emailbot.md", pages)
        fm, body = parse_fm(page_texts["bots/emailbot.md"])
        self.assertEqual(fm["title"], "emailbot")

        # (d) summary_hosts label of IP or TAILNET makes no machine page
        cfg_priv = {
            "summary_hosts": [
                {"label": IP, "url": "http://127.0.0.1:9", "model": "m1"},
                {"label": TAILNET, "url": "http://127.0.0.1:9", "model": "m2"},
            ],
        }
        pages, report = entity_pages.build_entity_pages({}, cfg_priv)
        for key in pages:
            self.assertFalse(key.startswith("machines/"),
                             f"unexpected machine page {key} with IP/TAILNET label")

        # (e) apply_line_drop is called at least once per page
        with mock.patch.object(entity_pages, "apply_line_drop",
                               wraps=entity_pages.apply_line_drop) as m:
            pages, report = entity_pages.build_entity_pages(self.bots, self.cfg)
            self.assertGreaterEqual(m.call_count, len(pages))
            filtered_texts = {c.args[0] for c in m.call_args_list}
            for path, payload in pages.items():
                self.assertIn(payload.decode("utf-8"), filtered_texts, path)

        # (f) when apply_line_drop reports a dropped line on the rendered page
        #     bots/alphabot.md is absent and report["dropped_pages"] >= 1
        def fake_drop(text):
            if "type: bot" in text and "Alpha Bot" in text:
                return ("", [1])
            return (text, [])

        with mock.patch.object(entity_pages, "apply_line_drop", side_effect=fake_drop):
            pages, report = entity_pages.build_entity_pages(self.bots, self.cfg)
            self.assertNotIn("bots/alphabot.md", pages)
            self.assertGreaterEqual(report["dropped_pages"], 1)

    # ==================================================================
    # 6. Finance exclusion
    # ==================================================================
    def test_finance_exclusion(self):
        pages, report = entity_pages.build_entity_pages(self.bots, self.cfg)
        page_texts = {k: v.decode("utf-8") for k, v in pages.items()}

        # bots/ledgerbot.md has title "Ledger", role "CFO assistant",
        # no "routines", body contains "_Profile-level facts only._"
        # and not "portfolio"
        self.assertIn("bots/ledgerbot.md", page_texts)
        fm, body = parse_fm(page_texts["bots/ledgerbot.md"])
        self.assertEqual(fm["title"], "Ledger")
        self.assertEqual(fm["role"], "CFO assistant")
        self.assertNotIn("routines", fm)
        self.assertIn("_Profile-level facts only._", body)
        self.assertNotIn("portfolio", body)

        # no page key starts with "routines/ledgerbot"
        for key in pages:
            self.assertFalse(key.startswith("routines/ledgerbot"),
                             f"unexpected routine page {key}")

        # "holdings", "Market open check", "100 shares" appear in no page
        for forbidden in ("holdings", "Market open check", "100 shares"):
            for path, text in page_texts.items():
                self.assertNotIn(forbidden, text,
                                 f"{forbidden!r} found in {path}")

        # profile_only=("alphabot",) makes alphabot profile-only too
        pages2, report2 = entity_pages.build_entity_pages(
            self.bots, self.cfg, profile_only=("alphabot",))
        page_texts2 = {k: v.decode("utf-8") for k, v in pages2.items()}
        fm2, body2 = parse_fm(page_texts2["bots/alphabot.md"])
        self.assertNotIn("routines", fm2)
        self.assertIn("_Profile-level facts only._", body2)
        for key in pages2:
            self.assertFalse(key.startswith("routines/alphabot-"),
                             f"unexpected routine page {key}")

    # ==================================================================
    # 7. Collisions
    # ==================================================================
    def test_collisions(self):
        write_bot(self.tmp, "machines",
                   profile={"name": "Machine Bot", "title": "t",
                            "description": "d"})
        bots_with_collision = dict(self.bots)
        bots_with_collision["machines"] = os.path.join(self.tmp, "machines")
        pages, report = entity_pages.build_entity_pages(bots_with_collision, self.cfg)

        # all machines/ pages are dropped
        for key in pages:
            self.assertFalse(key.startswith("machines/"),
                             f"machines/ page {key} survived collision")

        # report["collisions"] > 0
        self.assertGreater(report["collisions"], 0)

    def test_privacy_ipv4_sentence_end(self):
        samples_dropped = [
            "Host is 192.0.2.20. Check it.",
            "Runs on 198.51.100.5.",
            "Host 203.0.113.9."
        ]
        samples_kept = [
            "1.2.3.4.5",
            "v1.2.3"
        ]

        for sample in samples_dropped:
            text = sample + "\nplain line\n"
            kept, dropped = entity_pages.privacy_filter(text)
            self.assertNotIn(sample, kept,
                             f"privacy_filter did not drop {sample!r}")
            self.assertGreater(dropped, 0,
                               f"privacy_filter did not drop {sample!r} (dropped count is 0)")

        for sample in samples_kept:
            text = sample + "\nplain line\n"
            kept, dropped = entity_pages.privacy_filter(text)
            self.assertIn(sample, kept,
                          f"privacy_filter incorrectly dropped {sample!r}")
            self.assertEqual(dropped, 0,
                             f"privacy_filter incorrectly dropped {sample!r} (dropped count is not 0)")

    def test_privacy_compressed_ipv6(self):
        samples_dropped = [
            "fe80::1",
            "::1",
            "2001:db8::1",
            "2001:db8:85a3::8a2e:370:7334",
            "Server fd7a:115c:a1e0::5 is up",
            "::ffff:192.0.2.1",
            "fd7a:115c:a1e0:ab12:4843:cd96:6200:1234"
        ]

        for sample in samples_dropped:
            text = sample + "\nplain line\n"
            kept, dropped = entity_pages.privacy_filter(text)
            self.assertNotIn(sample, kept,
                             f"privacy_filter did not drop {sample!r}")
            self.assertGreater(dropped, 0,
                               f"privacy_filter did not drop {sample!r} (dropped count is 0)")

    def test_privacy_dob_dotted(self):
        samples_dropped = [
            "D.O.B. 1999",
            "d.o.b."
        ]
        samples_kept = [
            "Reborn",
            "newborn"
        ]

        for sample in samples_dropped:
            text = sample + "\nplain line\n"
            kept, dropped = entity_pages.privacy_filter(text)
            self.assertNotIn(sample, kept,
                             f"privacy_filter did not drop {sample!r}")
            self.assertGreater(dropped, 0,
                               f"privacy_filter did not drop {sample!r} (dropped count is 0)")

        for sample in samples_kept:
            text = sample + "\nplain line\n"
            kept, dropped = entity_pages.privacy_filter(text)
            self.assertIn(sample, kept,
                          f"privacy_filter incorrectly dropped {sample!r}")
            self.assertEqual(dropped, 0,
                             f"privacy_filter incorrectly dropped {sample!r} (dropped count is not 0)")

    def test_privacy_colon_strings_kept(self):
        samples_kept = [
            "ratio 3:2:1:1",
            "scheduled 09:00:00:00",
            "timecode 01:02:03:04",
            "checks 12:30:45:12 frames",
            "Daily at 12:30:45",
            "3:2 ratio",
            "tailored suit",
            "detail1234"
        ]

        for sample in samples_kept:
            text = sample + "\nplain line\n"
            kept, dropped = entity_pages.privacy_filter(text)
            self.assertIn(sample, kept,
                          f"privacy_filter incorrectly dropped {sample!r}")
            self.assertEqual(dropped, 0,
                             f"privacy_filter incorrectly dropped {sample!r} (dropped count is not 0)")

    def test_finance_keywords_profile_only(self):
        bots = {}
        for bot_id, title, desc, routines in [
            ("budgethelper", "Budget helper", "Tracks stocks, ETF and 401k balances", [{"name": "Check x", "schedule": "0 9 * * *"}]),
            ("bankhelper", "Banking assistant", "Checks bank balances", [{"name": "Check x", "schedule": "0 9 * * *"}]),
            ("taxhelper", "Accountant", "Does taxes and 401(k)", [{"name": "Check x", "schedule": "0 9 * * *"}])
        ]:
            bots[bot_id] = write_bot(self.tmp, bot_id,
                                     profile={"name": bot_id, "title": title, "description": desc},
                                     routines=routines)

        # Add a plain bot without finance keywords
        bots["plainbot"] = write_bot(self.tmp, "plainbot",
                                      profile={"name": "plainbot", "title": "Coder", "description": "Writes code."},
                                      routines=[{"name": "Check x", "schedule": "0 9 * * *"}])

        pages, report = entity_pages.build_entity_pages(bots, {})

        # Check that finance bots have profile-only pages
        for bot_id in ["budgethelper", "bankhelper", "taxhelper"]:
            page_key = f"bots/{bot_id}.md"
            self.assertIn(page_key, pages)
            body = pages[page_key].decode("utf-8")
            fm, _ = parse_fm(body)
            self.assertIn("_Profile-level facts only._", body)
            self.assertNotIn("routines", fm)
            for key in pages.keys():
                self.assertFalse(key.startswith(f"routines/{bot_id}-"))

        # Check that plain bot has routine page
        page_key = "bots/plainbot.md"
        self.assertIn(page_key, pages)
        body = pages[page_key].decode("utf-8")
        fm, _ = parse_fm(body)
        self.assertNotIn("_Profile-level facts only._", body)
        self.assertIn("routines", fm)
        self.assertTrue(any(key.startswith("routines/plainbot-") for key in pages.keys()))

    def test_dangling_links_routines_collision(self):
        routines_bot_dir = write_bot(self.tmp, "routines",
                                     profile={"name": "R", "title": "Coder"},
                                     routines=[{"name": "x", "schedule": "0 1 * * *"}])
        alice_bot_dir = write_bot(self.tmp, "alice",
                                   profile={"name": "A", "title": "Coder"},
                                   routines=[{"name": "y", "schedule": "0 1 * * *"}])

        bots = {"routines": routines_bot_dir, "alice": alice_bot_dir}
        pages, report = entity_pages.build_entity_pages(bots, {})

        # No page should start with 'routines/'
        for key in pages.keys():
            self.assertFalse(key.startswith("routines/"))

        # Check that routines are not referenced in bot pages
        alice_body = pages["bots/alice.md"].decode("utf-8")
        self.assertNotIn("routines/alice-y", alice_body)

        routines_body = pages["bots/routines.md"].decode("utf-8")
        self.assertNotIn("routines/routines-x", routines_body)

    def test_routine_pages_have_no_bot_field(self):
        bot_dir = write_bot(self.tmp, "testbot",
                            profile={"name": "testbot", "title": "Test Bot"},
                            routines=[{"name": "routine1", "schedule": "0 1 * * *"}])

        bots = {"testbot": bot_dir}
        pages, report = entity_pages.build_entity_pages(bots, {})

        # Check that routine page exists and has no 'bot' field
        routine_page_key = "routines/testbot-routine1.md"
        self.assertIn(routine_page_key, pages)
        body = pages[routine_page_key].decode("utf-8")
        fm, _ = parse_fm(body)
        self.assertNotIn("bot", fm)
        self.assertIn("schedule", fm)

    def test_privacy_ipv6_trailing_double_colon(self):
        samples_dropped = [
            "Subnet fd00::",
            "route 2001:db8:1:2:3:4:5::",
            "fd7a:115c:a1e0::",
            "2001:db8::",
            "1::",
            "subnet fd00::.",
        ]
        for sample in samples_dropped:
            text = sample + "\nplain line\n"
            kept, dropped = entity_pages.privacy_filter(text)
            self.assertGreater(dropped, 0,
                               f"privacy_filter did not drop {sample!r}")
        # End-to-end: build_entity_pages must scrub IPv6 addresses
        bot_dir = write_bot(self.tmp, "nb",
                            profile={"name": "Net", "title": "Network",
                                     "description": "Watches subnet fd7a:115c:a1e0:: and 2001:db8::"})
        pages, report = entity_pages.build_entity_pages({"nb": bot_dir}, {})
        page_text = pages["bots/nb.md"].decode()
        self.assertNotIn("fd7a:115c:a1e0", page_text)
        self.assertNotIn("2001:db8", page_text)

    def test_finance_keywords_need_context(self):
        not_profile_only = [
            ("Stock photo helper", ""),
            ("Trading-card collection tracker", ""),
            ("Helper", "Uses bank of design templates"),
        ]
        for title, description in not_profile_only:
            profile = {"title": title, "description": description}
            self.assertFalse(
                entity_pages.is_profile_only("b", profile, ()),
                f"is_profile_only should be False for {title!r} / {description!r}")
        is_profile_only_cases = [
            ("Budget helper", "Tracks stocks, ETF and 401k balances"),
            ("Banking assistant", ""),
            ("Helper", "Checks bank balances"),
            ("Accountant", "Does taxes and 401(k)"),
            ("CFO assistant", ""),
            ("Helper", "Watches my Holdings and stocks"),
        ]
        for title, description in is_profile_only_cases:
            profile = {"title": title, "description": description}
            self.assertTrue(
                entity_pages.is_profile_only("b", profile, ()),
                f"is_profile_only should be True for {title!r} / {description!r}")

    def test_privacy_ipv6_prose_double_colon_kept(self):
        kept_samples = ["a::b", "Foo::bar", "namespace::method"]
        for sample in kept_samples:
            text = sample + "\nplain line\n"
            kept, dropped = entity_pages.privacy_filter(text)
            self.assertEqual(dropped, 0,
                             f"privacy_filter unexpectedly dropped {sample!r}")
        dropped_samples = ["fe80::1", "fd00::"]
        for sample in dropped_samples:
            text = sample + "\nplain line\n"
            kept, dropped = entity_pages.privacy_filter(text)
            self.assertGreater(dropped, 0,
                               f"privacy_filter did not drop {sample!r}")

    def test_prune_dangling_links_no_closing_frontmatter(self):
        pg = {"bots/a.md": b"---\ntype: bot\nno end"}
        original = dict(pg)
        entity_pages._prune_dangling_links(pg)
        self.assertEqual(pg, original)

    def test_privacy_version_dotted_quad_kept(self):
        kept_samples = ["version 1.2.3.4", "v1.2.3.4"]
        for sample in kept_samples:
            text = sample + "\nplain line\n"
            kept, dropped = entity_pages.privacy_filter(text)
            self.assertEqual(dropped, 0,
                             f"privacy_filter unexpectedly dropped {sample!r}")
        dropped_samples = ["192.0.2.10", "Host is 192.0.2.20. Check it."]
        for sample in dropped_samples:
            text = sample + "\nplain line\n"
            kept, dropped = entity_pages.privacy_filter(text)
            self.assertGreater(dropped, 0,
                               f"privacy_filter did not drop {sample!r}")

    # ==================================================================
    # 8. Determinism
    # ==================================================================
    def test_determinism(self):
        pages1, report1 = entity_pages.build_entity_pages(self.bots, self.cfg)
        pages2, report2 = entity_pages.build_entity_pages(self.bots, self.cfg)
        self.assertEqual(pages1, pages2)
        self.assertEqual(report1, report2)


if __name__ == "__main__":
    unittest.main()
