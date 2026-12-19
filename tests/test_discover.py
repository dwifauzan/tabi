import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from textual.widgets import Checkbox, DataTable, Input, SelectionList, TextArea

from tabi.discover import Compare, Details, Discover, TargetPicker, Track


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

    async def test_preserves_unreadable_state(self):
        self.state_path.write_text("{incomplete", encoding="utf-8")
        app = Discover(self.state_path)
        async with app.run_test() as pilot:
            await pilot.press("b")
            self.assertEqual(app.bookmarks, {"hikari"})
            self.assertEqual(self.state_path.read_text(encoding="utf-8"), "{incomplete")
