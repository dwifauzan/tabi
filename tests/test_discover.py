import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from textual.widgets import Checkbox, DataTable, Input, SelectionList, TextArea

from tabi.applications import Applications
from tabi.discover import Compare, Details, Discover, TargetPicker, Track
from tabi.navigation import ShortcutHelp
from tabi.sources import Sources


class DiscoverTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.state_path = Path(folder.name) / "user.json"

    async def test_search_and_bookmark_on_narrow_terminal(self):
        app = Discover(self.state_path)
        async with app.run_test(size=(60, 24)) as pilot:
            self.assertFalse(app.query_one("#details").display)
            self.assertEqual(app.query_one(DataTable).row_count, 8)
            await pilot.press("slash", *"fellowship", "enter")
            self.assertIsInstance(app.focused, DataTable)
            self.assertEqual([row.id for row in app.rows], ["hikari"])
            await pilot.press("enter")
            self.assertIsInstance(app.screen, Details)
            await pilot.press("escape", "b", "s")
            self.assertEqual(app.bookmarks, {"hikari"})
            await pilot.press("escape")
            self.assertEqual(app.query_one(Input).value, "")
            self.assertEqual([row.id for row in app.rows], ["hikari"])
            await pilot.press("b")
            self.assertEqual(app.query_one(DataTable).row_count, 0)
            self.assertTrue(app.query_one("#empty").display)

    async def test_compact_footer_links_to_contextual_shortcuts(self):
        app = Discover(self.state_path)
        async with app.run_test(size=(48, 20)) as pilot:
            for tab, primary, extra in (("1", "Refresh", "Compare"), ("2", "m Move", "Edit note"),
                                        ("3", "Export .ics", "Timezone"), ("4", "Run selected", "Run enabled")):
                await pilot.press(tab)
                footer = app.screen._compositor.render_strips()[-1].text
                self.assertIn(primary, footer)
                self.assertIn("? Keys", footer)
                self.assertNotIn(extra, footer)
                await pilot.press("question_mark")
                self.assertIsInstance(app.screen, ShortcutHelp)
                self.assertIn(extra, [label for _, label in app.screen.shortcuts])
                await pilot.press("escape")

    async def test_sidebar_labels_and_deadline_column_fit_after_resize(self):
        app = Discover(self.state_path)
        app.countries.add("GB")
        async with app.run_test(size=(144, 44)) as pilot:
            await pilot.resize_terminal(120, 36)
            frame = "\n".join(line.text for line in app.screen._compositor.render_strips())
            for label in ("United Kingdom", "Hide expired  x", "No language test  l"):
                self.assertIn(label, frame)
            self.assertNotIn("Switzerland", frame)
            table = app.query_one("#listings", DataTable)
            self.assertLessEqual(table.virtual_size.width, table.scrollable_content_region.width)

    async def test_refresh_keeps_running_batch_and_empty_search_has_clear_action(self):
        app = Discover(self.state_path)
        app.countries, app.categories = {"JP"}, {"JOB"}
        async with app.run_test(size=(100, 30)) as pilot:
            self.assertIn("Japan · Jobs · 1 enabled source", str(app.query_one("#refresh-scope").content))
            app.action_crawl()
            timer = app.crawl_timer
            self.assertIsNotNone(timer)
            app.action_crawl()
            self.assertIs(app.crawl_timer, timer)
            self.assertEqual([row.id for row in app.rows], ["koyo-job"])
            await pilot.pause(0.5)
            self.assertIn("1 new listing", str(app.query_one("#crawl-progress").content))
            app.query_one("#search", Input).value = "nothing-matches"
            await pilot.pause()
            self.assertTrue(app.query_one("#empty").display)
            self.assertLess(app.query_one("#refresh-listings").region.y, app.query_one("#search").region.y)
            self.assertLess(app.query_one("#search").region.y, app.query_one("#empty").region.y)
            self.assertLessEqual(app.query_one("#clear-search").region.bottom, app.query_one("#result-count").region.y)
            self.assertTrue(await pilot.click("#clear-search"))
            self.assertTrue(app.rows)

    async def test_every_shortcut_has_an_action_and_p_pauses(self):
        for owner in (Discover, Applications, Sources, Details, Compare, Track, TargetPicker):
            for binding in owner.BINDINGS:
                target, name = (Discover, binding.action[4:]) if binding.action.startswith("app.") else (owner, binding.action)
                name = name.split("(")[0]
                self.assertTrue(hasattr(target, f"action_{name}"), f"{owner.__name__}: {binding.key}")
        app = Discover(self.state_path)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.press("r", "p")
            self.assertTrue(app.crawl_paused)
            await pilot.press("p")
            self.assertFalse(app.crawl_paused)

    async def test_targets_cancel_apply_and_repeat_crawl(self):
        app = Discover(self.state_path)
        async with app.run_test(size=(132, 36)) as pilot:
            await pilot.press("c", "space", "escape")
            self.assertIn("JP", app.countries)
            await pilot.press("c")
            self.assertIsInstance(app.screen, TargetPicker)
            countries = app.screen.query_one("#countries", SelectionList)
            categories = app.screen.query_one("#categories", SelectionList)
            countries.deselect_all().select("DE")
            categories.deselect_all().select("GRT")
            await pilot.press("enter")
            self.assertEqual(app.countries, {"DE"})
            self.assertEqual(app.categories, {"GRT"})
            await pilot.pause(0.5)
            self.assertEqual([row.id for row in app.rows], ["earth", "earth-city"])
            await pilot.press("r", "c")
            await pilot.pause(0.5)
            await pilot.press("escape")
            self.assertEqual([row.id for row in app.rows], ["earth", "earth-city"])
            self.assertEqual(Discover(self.state_path).countries, {"DE"})
            await pilot.press("c")
            app.screen.query_one(Checkbox).value = False
            await pilot.press("enter")
            self.assertIn("JP", Discover(self.state_path).countries)

    async def test_compare_track_and_reload(self):
        app = Discover(self.state_path)
        async with app.run_test(size=(60, 24)) as pilot:
            await pilot.press("space", "down", "space", "v")
            self.assertIsInstance(app.screen, Compare)
            self.assertEqual([listing.id for listing in app.screen.listings], ["hikari", "koyo-job"])
            await pilot.press("2", "b")
            self.assertEqual(app.bookmarks, {"koyo-job"})
            await pilot.press("a")
            self.assertIsInstance(app.screen, Track)
            app.screen.query_one(TextArea).text = "Prepare a CV\nAsk for a reference"
            await pilot.click("#save-track")
            restored = Discover(self.state_path)
            self.assertEqual(restored.tracked["koyo-job"], {
                "stage": "Preparing Docs", "note": "Prepare a CV\nAsk for a reference",
            })
            await pilot.press("u")
            self.assertEqual(Discover(self.state_path).tracked, {})
            self.assertEqual(app.bookmarks, {"koyo-job"})

    async def test_add_note_tracks_listing_and_preserves_earlier_notes(self):
        app = Discover(self.state_path)
        async with app.run_test(size=(132, 44)) as pilot:
            await pilot.click("#note-listing")
            app.screen.query_one(TextArea).text = "Check eligibility"
            await pilot.press("ctrl+s")
            app.query_one(DataTable).focus()
            await pilot.press("enter")
            self.assertIsInstance(app.screen, Details)
            await pilot.press("n")
            app.screen.query_one(TextArea).text = "Ask for a reference"
            await pilot.press("ctrl+s")
            self.assertIn("Ask for a reference", str(app.screen.query_one("#details-content").content))
            await pilot.press("escape", "2")
            self.assertEqual(app.screen.query_one("#tracking-notes").option_count, 2)
        record = Discover(self.state_path).tracked["hikari"]
        self.assertEqual(record["stage"], "Preparing Docs")
        self.assertEqual(record["note"], "Check eligibility")
        self.assertEqual(record["extra_notes"], ["Ask for a reference"])

    async def test_preserves_unreadable_state(self):
        self.state_path.write_text("{incomplete", encoding="utf-8")
        app = Discover(self.state_path)
        async with app.run_test() as pilot:
            await pilot.press("b")
            self.assertEqual(app.bookmarks, {"hikari"})
            self.assertEqual(self.state_path.read_text(encoding="utf-8"), "{incomplete")

    async def test_enter_in_country_search_moves_to_the_list_before_applying(self):
        app = Discover(self.state_path)
        async with app.run_test(size=(80, 30)) as pilot:
            await pilot.press("c", "shift+tab", *"zzz", "enter")
            self.assertEqual(app.focused.id, "country-search")
            await pilot.press("ctrl+u", *"united", "enter")
            self.assertIsInstance(app.screen, TargetPicker)
            self.assertFalse(app.crawl_queue)
            self.assertEqual(app.focused.id, "countries")
            await pilot.press("space", "enter")
            self.assertIs(app.screen, app.default_screen)
            self.assertIn("GB", app.countries)

    async def test_country_search_and_tracking_tabs(self):
        app = Discover(self.state_path)
        async with app.run_test(size=(80, 30)) as pilot:
            await pilot.press("c")
            app.screen.query_one("#country-search", Input).value = "japan"
            await pilot.pause()
            picker = app.screen
            self.assertEqual(picker.visible_countries, {"JP"})
            self.assertEqual(picker.selected_countries(), app.countries)
            await pilot.press("escape", "a")
            checklist = app.screen.query_one("#application-checklist", SelectionList)
            checklist.select("CV")
            await pilot.press("ctrl+s", "2")
            self.assertEqual(sum(app.screen.query_one(f"#lane-{index}").option_count for index in range(4)), 1)
            await pilot.press("3")
            self.assertTrue(app.screen.agenda)
            self.assertEqual(app.screen.query_one("#deadline-list").option_count, 1)
            await pilot.press("4", "1")
            self.assertIs(app.screen, app.default_screen)
            self.assertEqual(Discover(self.state_path).tracked["hikari"]["documents"], ["CV"])

    async def test_discover_filters_keep_unknown_deadlines_but_require_language_evidence(self):
        app = Discover(self.state_path)
        app.listings["hikari"] = replace(app.listings["hikari"], deadline="2000-01-01")
        app.listings["koyo-job"] = replace(app.listings["koyo-job"], deadline=None, language_test_required=False)
        async with app.run_test() as pilot:
            await pilot.press("x")
            self.assertNotIn("hikari", {row.id for row in app.rows})
            self.assertIn("koyo-job", {row.id for row in app.rows})
            await pilot.press("l")
            self.assertEqual([row.id for row in app.rows], ["koyo-job"])
