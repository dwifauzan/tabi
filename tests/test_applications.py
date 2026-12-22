import unittest
from dataclasses import asdict, replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

from textual.widgets import Input, OptionList, SelectionList, TextArea

from tabi.applications import AgendaEvent, calendar_text, local_interview
from tabi.crawler import parse_grants
from tabi.discover import Discover
from tabi.state import save_state


def existing_live_listing():
    listings, _ = parse_grants(b"""<ul class='grants_list'><li>
       <h2><a href='/grants/fellowship'>A real-source listing fixture</a></h2>
       <dl><dt>Location</dt><dd>England</dd><dt>Closing date</dt><dd>10 May 2035</dd></dl>
       </li></ul>""")
    return replace(listings[0], documents="CV, Transcript")


class ApplicationsFlowTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "user.json"
        self.listing = existing_live_listing()
        self.key = self.listing.id
        save_state(self.path.with_name("listings.json"), {"listings": [asdict(self.listing)]})
        save_state(self.path, {"tracked": {self.key: {"stage": "Saved", "note": "Existing note"}}})

    async def test_tab_focus_selects_the_focused_lane_before_editing(self):
        other = replace(self.listing, id="govuk-find-a-grant:/grants/other", title="Another listing",
                        url="https://www.find-government-grants.service.gov.uk/grants/other")
        save_state(self.path.with_name("listings.json"), {"listings": [asdict(self.listing), asdict(other)]})
        save_state(self.path, {"tracked": {self.key: {"stage": "Saved", "note": "First note"},
                                          other.id: {"stage": "Preparing Docs", "note": "Second note"}}})
        app = Discover(self.path, live=True)
        async with app.run_test(size=(132, 38)) as pilot:
            await pilot.press("2", "tab")
            self.assertEqual(app.focused.id, "lane-1")
            self.assertEqual(app.screen.selection, other.id)
            await pilot.press("e")
            self.assertEqual(app.screen.query_one(TextArea).text, "Second note")
            await pilot.press("escape", "tab")
            self.assertEqual(app.focused.id, "lane-2")
            self.assertIsNone(app.screen.selection)

    async def test_closed_application_is_excluded_from_both_upcoming_filters(self):
        today = datetime.now(UTC).date()
        listing = replace(self.listing, deadline=(today + timedelta(days=2)).isoformat(), availability="Closed")
        save_state(self.path.with_name("listings.json"), {"listings": [asdict(listing)]})
        app = Discover(self.path, live=True)
        async with app.run_test(size=(100, 32)) as pilot:
            await pilot.press("2")
            self.assertEqual(app.screen.query_one("#lane-0", OptionList).option_count, 1)
            await pilot.press("f")
            self.assertEqual(app.screen.query_one("#lane-0", OptionList).option_count, 0)
            await pilot.press("3")
            self.assertEqual(app.screen.query_one("#deadline-list", OptionList).option_count, 0)
            await pilot.press("f")
            self.assertEqual(app.screen.query_one("#deadline-list", OptionList).option_count, 1)

    async def test_moves_checklist_notes_archive_and_undo(self):
        app = Discover(self.path, live=True)
        async with app.run_test(size=(132, 38)) as pilot:
            await pilot.press("2", "m", "down", "enter")
            self.assertEqual(app.tracked[self.key]["stage"], "Preparing Docs")
            self.assertEqual(app.screen.query_one("#lane-1", OptionList).option_count, 1)
            assert await pilot.click("#tracking-add-document")
            app.screen.query_one("#tracking-value", Input).value = "Portfolio"
            await pilot.press("enter")
            docs = app.screen.query_one("#tracking-documents", SelectionList)
            docs.focus()
            await pilot.press("space")
            await pilot.press("n")
            app.screen.query_one(TextArea).text = "Second note"
            await pilot.press("ctrl+s")
            notes = app.screen.query_one("#tracking-notes", OptionList)
            notes.focus()
            notes.highlighted = 1
            await pilot.press("delete", "down", "enter")
            self.assertEqual(app.tracked[self.key]["extra_notes"], [])
            await pilot.press("ctrl+z")
            self.assertEqual(app.tracked[self.key]["extra_notes"], ["Second note"])
            app.screen.query_one("#lane-1", OptionList).focus()
            await pilot.press("x")
            self.assertEqual(app.screen.query_one("#lane-1", OptionList).option_count, 0)
        record = Discover(self.path, live=True).tracked[self.key]
        self.assertEqual(record["note"], "Existing note")
        self.assertEqual(record["documents"], ["CV"])
        self.assertEqual(record["document_items"], ["Portfolio"])
        self.assertTrue(record["archived"])
        self.assertIn("Application archived", record["activity"][0])

    async def test_interview_timezone_reminder_export_and_open_application(self):
        app = Discover(self.path, live=True)
        async with app.run_test(size=(100, 32)) as pilot:
            await pilot.press("2", "i")
            app.screen.query_one("#tracking-value", Input).value = "2035-05-04 09:30"
            await pilot.press("enter", "3", "z")
            app.screen.query_one("#tracking-value", Input).value = "Asia/Tokyo"
            await pilot.press("enter")
            self.assertEqual(app.screen.query_one("#deadline-list", OptionList).option_count, 2)
            bindings = app.screen.active_bindings
            self.assertNotIn("m", bindings)
            self.assertNotIn("n", bindings)
            self.assertEqual(bindings["e"].binding.description, "Export .ics")
            await pilot.press("u", "down", "enter", "e")
            exported, = self.path.parent.glob("agenda-*.ics")
            calendar = exported.read_text()
            self.assertIn("DTSTART:20350504T093000Z", calendar)
            self.assertIn("DTSTART;VALUE=DATE:20350510", calendar)
            self.assertIn("TRIGGER:-P1D", calendar)
            await pilot.press("a")
            self.assertFalse(app.screen.agenda)
            self.assertEqual(app.screen.selection, self.key)
        restored = Discover(self.path, live=True)
        self.assertEqual(restored.agenda_timezone, "Asia/Tokyo")
        self.assertEqual(restored.tracked[self.key]["interview_reminder"], 1)

    async def test_board_shows_four_document_rows_together(self):
        listing = replace(self.listing, documents="CV, Transcript, Portfolio, Reference letter")
        save_state(self.path.with_name("listings.json"), {"listings": [asdict(listing)]})
        app = Discover(self.path, live=True)
        async with app.run_test(size=(144, 44)) as pilot:
            await pilot.press("2")
            frame = "\n".join(row.text for row in app.screen._compositor.render_strips())
            for document in ("CV", "Transcript", "Portfolio", "Reference letter"):
                self.assertIn(document, frame)
            self.assertIn("10 May · 0/4 ready", frame)


class CalendarTest(unittest.TestCase):
    def test_same_day_interview_reminder_follows_agenda_timezone(self):
        tokyo = ZoneInfo("Asia/Tokyo")
        interview = datetime(2035, 5, 10, 9, tzinfo=tokyo)
        event = AgendaEvent(existing_live_listing(), "Interview", interview.astimezone(UTC), 0)
        self.assertFalse(event.reminder_due(datetime(2035, 5, 9, 23, 59, tzinfo=tokyo)))
        self.assertTrue(event.reminder_due(datetime(2035, 5, 10, tzinfo=tokyo)))
        self.assertFalse(event.reminder_due(interview))

    def test_day_only_and_ambiguous_local_time(self):
        with self.assertRaises(ValueError):
            local_interview("2027-11-07 01:30", ZoneInfo("America/New_York"))
        listing = replace(existing_live_listing(), title="é" * 80 + ", Semicolon;")
        event = AgendaEvent(listing, "Application deadline", date(2035, 5, 10), 0)
        now = datetime(2035, 5, 10, tzinfo=UTC)
        self.assertTrue(event.reminder_due(now))
        text = calendar_text([event], now)
        self.assertIn("DTSTART;VALUE=DATE:20350510", text)
        self.assertIn(r"\, Semicolon\;", text)
        self.assertTrue(all(len(line.encode()) <= 75 for line in text.splitlines()))
