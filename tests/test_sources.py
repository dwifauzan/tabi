import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from textual.widgets import Checkbox, DataTable, Input, Select

from tabi.discover import Discover
from tabi.sources import RemoveSource, Sources


class SourcesTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.state_path = Path(folder.name) / "user.json"

    async def test_compact_sources_shows_health_and_selected_failure(self):
        app = Discover(self.state_path)
        source_id = next(iter(app.sources))
        app.source_health[source_id] = "Parsing error"
        app.source_errors[source_id] = "Could not read listings"
        async with app.run_test(size=(60, 24)) as pilot:
            await pilot.press("4")
            table = app.screen.query_one(DataTable)
            self.assertLessEqual(table.virtual_size.width, table.scrollable_content_region.width)
            frame = "\n".join(row.text for row in app.screen._compositor.render_strips())
            for label in ("Source", "Health", "Last OK", "Could not read listings", "Retry selected"):
                self.assertIn(label, frame)

    async def test_add_validate_and_reload_rss_source(self):
        app = Discover(self.state_path)
        async with app.run_test(size=(60, 24)) as pilot:
            await pilot.press("4")
            screen = app.screen
            self.assertIsInstance(screen, Sources)
            self.assertEqual(screen.query_one(DataTable).row_count, len(app.sources))
            self.assertFalse(screen.query_one("#source-form").display)
            await pilot.press("a")
            country = screen.query_one("#feed-country", Select)
            country.value = "DE"
            screen.query_one(Checkbox).value = False
            field = screen.query_one("#feed-url", Input)
            field.value = "research.example/rss"
            await pilot.press("enter")
            self.assertEqual(country.value, "DE")
            self.assertEqual(field.value, "research.example/rss")
            self.assertTrue(app.source_logs[-1][0])
            self.assertTrue(screen.query_one("#feed-message").has_class("log-error"))
            field.value = "https://RESEARCH.example:443/rss#section"
            await pilot.press("enter")
            source = Discover(self.state_path).sources["https://research.example/rss"]
            self.assertEqual(source.country, "DE")
            self.assertFalse(source.enabled)
            self.assertFalse(app.crawl_queue)
            self.assertEqual(screen.selected_source().id, source.id)
            self.assertFalse(screen.query_one("#feed-message").has_class("log-error"))
            field.value = "https://research.example/rss"
            await pilot.press("enter")
            self.assertIn("already registered", app.source_logs[-1][1])

    async def test_disable_batch_stop_remove_and_undo(self):
        app = Discover(self.state_path)
        async with app.run_test(size=(132, 36)) as pilot:
            await pilot.press("4", "space")
            screen = app.screen
            disabled = screen.selected_source().id
            self.assertFalse(app.sources[disabled].enabled)
            await pilot.press("R", "p")
            self.assertTrue(app.crawl_paused)
            self.assertEqual(str(screen.query_one("#source-pause").label), "Resume p")
            self.assertNotIn(disabled, app.crawl_queue)
            await pilot.pause(0.4)
            self.assertEqual(app.crawl_finished, 0)
            first = app.crawl_queue[0]
            await pilot.press("p", "s")
            await pilot.pause(0.5)
            self.assertEqual(app.crawl_finished, 1)
            self.assertEqual(app.source_health[first], "Demo OK")
            self.assertIn("koyo-platform", app.listings)
            before = app.listings.copy()
            await pilot.press("d")
            self.assertIsInstance(app.screen, RemoveSource)
            await pilot.press("escape")
            self.assertIn(disabled, app.sources)
            await pilot.press("d")
            await pilot.click("#confirm-remove")
            self.assertNotIn(disabled, app.sources)
            self.assertEqual(app.listings, before)
            await pilot.press("ctrl+z")
            self.assertFalse(Discover(self.state_path).sources[disabled].enabled)
            await pilot.press("slash", *"rhein", "enter", "r")
            await pilot.pause(0.5)
            self.assertEqual(app.listings, before)
            self.assertTrue(app.source_logs[-1][0])
            self.assertFalse(screen.query_one("#retry-failed").disabled)
            await pilot.click("#retry-failed")
            self.assertIn("Rhein Institute:DE:SCH", app.crawl_queue)
            await pilot.press("1")
            self.assertIs(app.screen, app.default_screen)
