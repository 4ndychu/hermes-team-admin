"""Offline tests: the parts of hermes-team-admin that need no Hermes install.

Run from the repo root:  python3 -m unittest discover -s tests -v

Everything that talks to a gateway or runs `hermes` is covered by the live
checklist in the README ("Verify on your machine"), not here.
"""
import os
import struct
import sys
import tempfile
import unittest
import zlib

_TMP = tempfile.mkdtemp(prefix="hta-test-")
_TEAM = os.path.join(_TMP, "team")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))

import hermes_agents as agents  # noqa: E402
import hermes_rooms as rooms  # noqa: E402

# Point every path the tool writes to at a temp folder, so the tests never touch a real ~/.hermes.
rooms.TEAM_DIR = agents.TEAM_DIR = _TEAM
rooms.LOG_PATH = os.path.join(_TEAM, "admin-log.md")
rooms.BACKUP_ROOT = os.path.join(_TMP, "backups")
agents.TEAM_FILE = os.path.join(_TEAM, "TEAM.md")
agents.MAIN_SOUL = os.path.join(_TMP, "SOUL.md")


def _read(path: str, mode: str = "r"):
    with open(path, mode, **({} if "b" in mode else {"encoding": "utf-8"})) as fh:
        return fh.read()


def _png(width: int, height: int) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    raw = b"".join(b"\x00" + b"\x00\x00\x00" * width for _ in range(height))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


class KeyPolicy(unittest.TestCase):
    ENV = (
        "# Per-profile secrets\n"
        "OPENROUTER_API_KEY=fake-value-1\n"
        "export ANTHROPIC_API_KEY = fake-value-2\n"
        "STRIPE_SECRET_KEY=fake-value-3\n"
        "SERVICE_PEM=\"-----BEGIN BLOCK-----\n"
        "OPENAI_API_KEY=not-a-real-key-just-a-line-inside-the-pem\n"
        "-----END BLOCK-----\"\n"
        "WEBHOOK_URL=https://example.com/hook\n"
        "\n"
        "AWS_ACCESS_KEY_ID=fake-value-4\n"
    )

    def _env(self) -> str:
        path = os.path.join(tempfile.mkdtemp(dir=_TMP), ".env")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(self.ENV)
        os.chmod(path, 0o600)
        return path

    def test_provider_keeps_model_keys_only(self):
        path = self._env()
        kept, removed = agents.scrub_env(path, "provider", set())
        self.assertEqual(kept, ["OPENROUTER_API_KEY", "ANTHROPIC_API_KEY"])
        self.assertEqual(removed, ["STRIPE_SECRET_KEY", "SERVICE_PEM", "WEBHOOK_URL", "AWS_ACCESS_KEY_ID"])
        text = _read(path)
        self.assertIn("fake-value-1", text)
        for gone in ("fake-value-3", "BEGIN BLOCK", "not-a-real-key", "END BLOCK", "example.com", "fake-value-4"):
            self.assertNotIn(gone, text)
        self.assertEqual(agents.env_key_names(path), ["OPENROUTER_API_KEY", "ANTHROPIC_API_KEY"])
        self.assertIn("# Per-profile secrets", text)
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)

    def test_keep_keys_adds_names(self):
        path = self._env()
        kept, _ = agents.scrub_env(path, "provider", {"AWS_ACCESS_KEY_ID"})
        self.assertIn("AWS_ACCESS_KEY_ID", kept)
        self.assertIn("fake-value-4", _read(path))

    def test_multiline_value_that_is_kept_stays_whole(self):
        path = self._env()
        kept, removed = agents.scrub_env(path, "none", {"SERVICE_PEM"})
        self.assertEqual(kept, ["SERVICE_PEM"])
        text = _read(path)
        self.assertIn("-----BEGIN BLOCK-----\nOPENAI_API_KEY=not-a-real-key", text)
        self.assertIn("-----END BLOCK-----\"", text)
        self.assertNotIn("fake-value-1", text)
        self.assertNotIn("OPENAI_API_KEY", removed)

    def test_none_removes_everything(self):
        path = self._env()
        kept, removed = agents.scrub_env(path, "none", set())
        self.assertEqual(kept, [])
        self.assertEqual(len(removed), 6)
        self.assertEqual(agents.env_key_names(path), [])

    def test_all_changes_nothing(self):
        path = self._env()
        kept, removed = agents.scrub_env(path, "all", set())
        self.assertEqual(removed, [])
        self.assertEqual(_read(path), self.ENV)
        self.assertIn("STRIPE_SECRET_KEY", kept)

    def test_missing_file_is_fine(self):
        self.assertEqual(agents.scrub_env(os.path.join(_TMP, "nope", ".env"), "provider", set()), ([], []))


class Roster(unittest.TestCase):
    def setUp(self):
        if os.path.exists(agents.TEAM_FILE):
            os.remove(agents.TEAM_FILE)

    def test_add_makes_the_file_then_appends(self):
        agents.team_add_row("| Researcher (@researcher) | Finds sources | small-model | `~/x` |")
        agents.team_add_row("| Editor (@editor) | Drafts | big-model | `~/y` |")
        lines = _read(agents.TEAM_FILE).splitlines()
        self.assertEqual(lines[0], "# Team")
        table = [line for line in lines if line.startswith("|")]
        self.assertEqual(table[:2], agents.TEAM_TABLE_HEAD)
        self.assertEqual([row.split("(@")[1].split(")")[0] for row in table[2:]], ["researcher", "editor"])

    def test_add_to_a_file_with_no_table(self):
        os.makedirs(os.path.dirname(agents.TEAM_FILE), exist_ok=True)
        with open(agents.TEAM_FILE, "w", encoding="utf-8") as fh:
            fh.write("# My own notes\n\nNo table here yet.\n")
        agents.team_add_row("| A (@a) | job | m | w |")
        text = _read(agents.TEAM_FILE)
        self.assertTrue(text.startswith("# My own notes\n\nNo table here yet.\n"))
        self.assertTrue(text.rstrip().endswith("| A (@a) | job | m | w |"))

    def test_retitle_and_remove(self):
        agents.team_add_row("| Researcher (@researcher) | Finds sources | small-model | `~/x` |")
        agents.team_add_row("| Editor (@editor) | Drafts | big-model | `~/y` |")
        self.assertEqual(agents.team_retitle("researcher", "Analyst | Lead"), 1)
        text = _read(agents.TEAM_FILE)
        self.assertIn("| Analyst / Lead (@researcher) | Finds sources |", text)
        self.assertEqual(agents.team_remove_row("researcher"), 1)
        self.assertEqual(agents.team_remove_row("researcher"), 0)
        self.assertNotIn("@researcher", _read(agents.TEAM_FILE))
        self.assertIn("@editor", _read(agents.TEAM_FILE))

    def test_missing_roster_is_fine(self):
        self.assertEqual(agents.team_remove_row("ghost"), 0)
        self.assertEqual(agents.team_retitle("ghost", "X"), 0)

    def test_cell_cannot_break_the_table(self):
        self.assertEqual(agents._cell("a | b\nc"), "a / b c")


class HandOff(unittest.TestCase):
    """The lines this tool keeps in the main agent's SOUL.md."""

    def setUp(self):
        self.soul = os.path.join(tempfile.mkdtemp(dir=_TMP), "SOUL.md")
        self._old = agents.MAIN_SOUL
        agents.MAIN_SOUL = self.soul

    def tearDown(self):
        agents.MAIN_SOUL = self._old

    def _write(self, text: str) -> None:
        with open(self.soul, "w", encoding="utf-8") as fh:
            fh.write(text)

    def test_add_then_remove_gives_the_file_back_unchanged(self):
        for before in ("# Main\n\nYou run the team.\n", "# Main\n\n- Be brief.\n", "# Main\n\n\n"):
            self._write(before)
            agents.soul_add_handoff("Pricing work goes to @pricing.")
            self.assertIn(agents.HANDOFF_HEAD + "\n\n- Pricing work goes to @pricing.\n", _read(self.soul))
            self.assertEqual(agents.soul_remove_handoff("pricing"), 1)
            self.assertEqual(_read(self.soul), before)

    def test_lines_stay_together_under_one_heading(self):
        self._write("# Main\n")
        agents.soul_add_handoff("Pricing work goes to @pricing.")
        agents.soul_add_handoff("Research goes to @analyst.")
        self.assertEqual(_read(self.soul), "# Main\n\n" + agents.HANDOFF_HEAD
                         + "\n\n- Pricing work goes to @pricing.\n- Research goes to @analyst.\n")
        agents.soul_remove_handoff("pricing")
        self.assertEqual(_read(self.soul), "# Main\n\n" + agents.HANDOFF_HEAD + "\n\n- Research goes to @analyst.\n")
        agents.soul_remove_handoff("analyst")
        self.assertEqual(_read(self.soul), "# Main\n")

    def test_text_after_the_section_is_kept(self):
        self._write("# Main\n\n" + agents.HANDOFF_HEAD + "\n\n- A goes to @a.\n\n## Rules\n\nBe kind.\n")
        agents.soul_add_handoff("B goes to @b.")
        self.assertEqual(_read(self.soul), "# Main\n\n" + agents.HANDOFF_HEAD
                         + "\n\n- A goes to @a.\n- B goes to @b.\n\n## Rules\n\nBe kind.\n")
        agents.soul_remove_handoff("a")
        agents.soul_remove_handoff("b")
        self.assertEqual(_read(self.soul), "# Main\n\n## Rules\n\nBe kind.\n")

    def test_a_line_naming_two_agents_stays(self):
        text = "# Main\n\n- @a and @b review together.\n- Only @a does billing.\n"
        self._write(text)
        self.assertEqual(agents.soul_remove_handoff("a"), 1)
        self.assertEqual(_read(self.soul), "# Main\n\n- @a and @b review together.\n")
        self.assertEqual(agents.soul_remove_handoff("zed"), 0)

    def test_missing_soul_file(self):
        self.assertEqual(agents.soul_remove_handoff("a"), 0)
        agents.soul_add_handoff("A goes to @a.")
        self.assertEqual(_read(self.soul), agents.HANDOFF_HEAD + "\n\n- A goes to @a.\n")
        agents.soul_remove_handoff("a")
        self.assertEqual(_read(self.soul), "")


class Rename(unittest.TestCase):
    def test_rules_change_tags_paths_and_flags_only(self):
        rules = agents.rename_rules("analyst", "researcher", move_folder=True)
        text = ("Ask @analyst first. Not @scouting, not analyst@example.com, not a boy analyst.\n"
                "Folder ~/.hermes/profiles/analyst/SOUL.md, run `hermes -p analyst chat`, notes in team/analyst/knowledge.md\n"
                "Keep profiles/analyst-old and --profile=analyst as they are.")
        new, count = agents.apply_rules(text, rules)
        self.assertEqual(count, 5)
        self.assertIn("Ask @researcher first. Not @scouting, not analyst@example.com, not a boy analyst.", new)
        self.assertIn("profiles/researcher/SOUL.md", new)
        self.assertIn("hermes -p researcher chat", new)
        self.assertIn("team/researcher/knowledge.md", new)
        self.assertIn("profiles/analyst-old and --profile=researcher as they are.", new)

    def test_folder_rule_is_off_when_the_folder_stays(self):
        rules = agents.rename_rules("analyst", "researcher", move_folder=False)
        self.assertEqual(agents.apply_rules("team/analyst/knowledge.md", rules), ("team/analyst/knowledge.md", 0))


class Rooms(unittest.TestCase):
    def test_names_are_cleaned_and_the_main_agent_has_aliases(self):
        self.assertEqual(rooms._clean_names(" @Editor, reviewer ,editor,, Hermes, chief, main "),
                         ["editor", "reviewer", "default"])

    def test_main_agent_is_added_unless_told_not_to(self):
        self.assertEqual(rooms._profiles("editor", add_main=True), ["editor", "default"])
        self.assertEqual(rooms._profiles("editor,reviewer", add_main=False), ["editor", "reviewer"])

    def test_room_size_is_enforced_before_anything_is_sent(self):
        with self.assertRaises(SystemExit):
            rooms._profiles("editor", add_main=False)
        with self.assertRaises(SystemExit):
            rooms._profiles("a,b,c,d,e,f,g", add_main=False)

    def test_member_shape_matches_the_desktop_app(self):
        self.assertEqual(rooms._member("default")["handle"], "hermes")
        self.assertEqual(rooms._member("editor"),
                         {"member_id": "editor", "profile": "editor", "handle": "editor",
                          "target": {"kind": "local", "profile": "editor"}})

    def test_find_room_by_name_or_id_and_refuse_ambiguous(self):
        listed = [{"room_id": "1", "name": "Alpha"}, {"room_id": "2", "name": "Beta"}, {"room_id": "3", "name": "beta"}]
        self.assertEqual(rooms._find_room(listed, "alpha")["room_id"], "1")
        self.assertEqual(rooms._find_room(listed, "3")["room_id"], "3")
        with self.assertRaises(SystemExit):
            rooms._find_room(listed, "Beta")
        with self.assertRaises(SystemExit):
            rooms._find_room(listed, "Nope")

    def test_unknown_agents_are_refused_before_anything_is_sent(self):
        home = tempfile.mkdtemp(dir=_TMP)
        os.makedirs(os.path.join(home, "profiles", "analyst"))
        old, rooms.HERMES_DIR = rooms.HERMES_DIR, home
        try:
            rooms._require_agents(["analyst", "default"])
            with self.assertRaises(SystemExit):
                rooms._require_agents(["analyst", "ghost"])
        finally:
            rooms.HERMES_DIR = old

    def test_rooms_with_members_from_another_machine_are_not_changed(self):
        here = rooms._member("analyst")
        far = {"member_id": "far", "profile": "far", "handle": "far", "target": {"kind": "remote"}}
        self.assertEqual(rooms._remote_members({"members": [here]}), [])
        rooms._require_local_only({"name": "A", "members": [here]})
        with self.assertRaises(SystemExit):
            rooms._require_local_only({"name": "B", "members": [here, far]})

    def test_only_listed_gateway_methods_can_be_called(self):
        import asyncio

        class FakeClient:
            async def rpc(self, method, **params):
                return {"method": method}

        gateway = rooms.Gateway(FakeClient())
        self.assertEqual(asyncio.run(gateway.call("groups.list")), {"method": "groups.list"})
        with self.assertRaises(RuntimeError):
            asyncio.run(gateway.call("sessions.delete"))

    def test_log_line_is_written_under_the_team_folder(self):
        rooms.log_action("test action", "detail", None)
        text = _read(rooms.LOG_PATH)
        self.assertTrue(rooms.LOG_PATH.startswith(_TEAM))
        self.assertTrue(text.startswith("# Admin log"))
        self.assertIn("| test action | detail | backup: none", text)


class Pictures(unittest.TestCase):
    def test_png_size_is_read_from_the_header(self):
        self.assertEqual(agents._png_size(_png(160, 160)), (160, 160))
        self.assertEqual(agents._png_size(_png(3, 7)), (3, 7))
        self.assertEqual(agents._png_size(b"\xff\xd8\xff not a png"), (0, 0))

    def test_resize_without_sips_uses_pillow_when_present(self):
        import shutil
        if shutil.which("sips"):
            self.skipTest("macOS: sips handles this")
        try:
            import PIL  # noqa: F401
        except ImportError:
            self.skipTest("Pillow not installed")
        folder = tempfile.mkdtemp(dir=_TMP)
        src, dst = os.path.join(folder, "in.png"), os.path.join(folder, "out.png")
        with open(src, "wb") as fh:
            fh.write(_png(160, 160))
        self.assertTrue(agents._resize_png(src, dst, exact=256))
        self.assertEqual(agents._png_size(_read(dst, "rb")), (256, 256))


class Names(unittest.TestCase):
    def test_env_key_names_never_return_values(self):
        path = os.path.join(tempfile.mkdtemp(dir=_TMP), ".env")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("# c\nA_KEY=secret\n  export B_KEY=other\nnot a key line\n")
        self.assertEqual(agents.env_key_names(path), ["A_KEY", "B_KEY"])

    def test_agent_name_rule(self):
        for good in ("editor", "seo-2", "a_b"):
            self.assertTrue(agents.NAME_RE.match(good))
        for bad in ("Editor", "-x", "has space", "", "x" * 65):
            self.assertFalse(agents.NAME_RE.match(bad))


if __name__ == "__main__":
    unittest.main()
