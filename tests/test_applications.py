import os
import unittest
from dataclasses import asdict, replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zoneinfo import ZoneInfo

from textual.widgets import Input, OptionList, Select, SelectionList, Static, TextArea

from tabi.applications import AgendaEvent, calendar_text, local_interview, local_timezone, valid_tracking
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
        save_state(self.path, {"agenda_timezone": "UTC",
                               "tracked": {self.key: {"stage": "Saved", "note": "Existing note"}}})

    async def test_add_manual_opportunity_and_reopen_it_from_agenda(self):
        app = Discover(self.path, live=True)
        async with app.run_test(size=(48, 20)) as pilot:
            await pilot.press("2", "a")
            app.screen.query_one("#opportunity-title", Input).value = "Research fellowship"
            url = app.screen.query_one("#opportunity-url", Input)
            url.value = "file:///tmp/listing"
            await pilot.press("ctrl+s")
            self.assertIn("valid HTTP", str(app.screen.query_one("#opportunity-error", Static).render()))
            self.assertEqual(len(app.tracked), 1)
            url.value = "https://example.org/opportunities/fellowship"
            app.screen.query_one("#opportunity-category", Select).value = "SCH"
            app.screen.query_one("#opportunity-country", Select).value = "JP"
            deadline = app.screen.query_one("#opportunity-deadline", Input)
            deadline.value = "2035-06-31"
            await pilot.press("ctrl+s")
            self.assertIn("YYYY-MM-DD", str(app.screen.query_one("#opportunity-error", Static).render()))
            deadline.value = "2035-06-30"
            app.screen.query_one("#opportunity-note", TextArea).text = "Ask for a reference"
            await pilot.press("ctrl+s")
            self.assertEqual(app.screen.query_one("#lane-0", OptionList).option_count, 2)
            key = app.screen.selection
            self.assertEqual(app.screen.selected().title, "Research fellowship")
            self.assertNotIn(key, app.listings)
            self.assertEqual(app.tracked[key]["note"], "Ask for a reference")
            await pilot.press("d")
            self.assertTrue(app.screen.query_one("#details-open-original"))
            await pilot.press("escape")

        reopened = Discover(self.path, live=True)
        async with reopened.run_test(size=(100, 32)) as pilot:
            await pilot.press("3")
            manual = next(event for event in reopened.screen.events.values() if event.listing.id == key)
            self.assertEqual(manual.local_date(reopened.screen.zone), date(2035, 6, 30))
            await pilot.press("e")
            calendar = next(self.path.parent.glob("agenda-*.ics")).read_text()
            self.assertIn("DTSTART;VALUE=DATE:20350630", calendar)
            self.assertIn("URL:https://example.org/opportunities/fellowship", calendar)
            await pilot.press("down", "a")
            self.assertEqual(reopened.screen.selected().id, key)
            self.assertEqual(reopened.screen.query_one("#tracking-notes", OptionList).option_count, 1)
            self.assertTrue(await pilot.click("#tracking-add-opportunity"))
            await pilot.press("escape")
            self.assertEqual(len(reopened.tracked), 2)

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

    async def test_set_deadline_drives_agenda_and_survives_refresh(self):
        source = replace(self.listing, deadline=None)
        save_state(self.path.with_name("listings.json"), {"listings": [asdict(source)]})
        app = Discover(self.path, live=True)
        async with app.run_test(size=(100, 32)) as pilot:
            await pilot.press("2", "t")
            field = app.screen.query_one("#tracking-value", Input)
            field.value = "2035-02-30"
            await pilot.press("enter")
            self.assertIn("YYYY-MM-DD", str(app.screen.query_one("#tracking-error", Static).render()))
            field.value = "2035-03-01"
            await pilot.press("enter", "u", "enter")
            self.assertEqual(app.tracked[self.key]["deadline_reminder"], 0)
            app.merge_listings(source.source_id, [replace(source, deadline="2035-02-01")])
            app.screen.update_rows()
            self.assertIn("Source deadline: 01 Feb 2035", str(app.screen.query_one("#tracking-detail", Static).render()))
            await pilot.press("3")
            event, = app.screen.events.values()
            self.assertEqual(event.when, date(2035, 3, 1))
            self.assertEqual(app.listings[self.key].deadline, "2035-02-01")
        reopened = Discover(self.path, live=True)
        self.assertEqual(reopened.application_listing(self.key).deadline, "2035-03-01")
        async with reopened.run_test(size=(100, 32)) as pilot:
            await pilot.press("2", "t")
            reopened.screen.query_one("#tracking-value", Input).value = ""
            await pilot.press("enter")
            self.assertIsNone(reopened.application_listing(self.key).deadline)
        self.assertFalse(valid_tracking(self.key, {"stage": "Saved", "note": "", "deadline": "soon"}))

    async def test_manual_deadline_can_be_changed_and_removed(self):
        key = "manual:one"
        fields = {"title": "Manual", "url": "https://example.org/job", "category": "JOB", "country": "JP",
                  "deadline": "2035-01-01"}
        save_state(self.path, {"tracked": {key: {"stage": "Saved", "note": "", "manual_listing": fields}}})
        app = Discover(self.path, live=True)
        async with app.run_test(size=(100, 32)) as pilot:
            await pilot.press("2")
            for value, expected in (("2035-02-02", "2035-02-02"), ("", None)):
                await pilot.press("t")
                app.screen.query_one("#tracking-value", Input).value = value
                await pilot.press("enter")
                self.assertEqual(app.application_listing(key).deadline, expected)

    async def test_default_terminal_size_keeps_tabs_and_card_visible(self):
        app = Discover(self.path, live=True)
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.press("2")
            await pilot.pause()
            frame = "\n".join(row.text for row in app.screen._compositor.render_strips())
            for label in ("[2] Applications", "Add new", "Saved  1", "Preparing Docs  0", "A real-source"):
                self.assertIn(label, frame)

    async def test_changed_button_labels_are_not_cut_off(self):
        app = Discover(self.path, live=True)
        async with app.run_test(size=(110, 34)) as pilot:
            for keys, label in ((("2", "f"), "Due this week ✓"), (("3", "f"), "All deadlines")):
                await pilot.press(*keys)
                await pilot.pause()
                self.assertIn(label, "\n".join(row.text for row in app.screen._compositor.render_strips()))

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
    def test_new_users_start_in_their_local_timezone(self):
        with patch.dict(os.environ, {"TZ": "Asia/Jakarta"}), TemporaryDirectory() as folder:
            self.assertEqual(local_timezone(), "Asia/Jakarta")
            path = Path(folder) / "user.json"
            self.assertEqual(Discover(path).agenda_timezone, "Asia/Jakarta")
            save_state(path, {"agenda_timezone": "UTC"})
            self.assertEqual(Discover(path).agenda_timezone, "UTC")
        with patch.dict(os.environ, {"TZ": "Not/AZone"}), patch("tabi.applications.Path.resolve", return_value="/etc/localtime"):
            self.assertEqual(local_timezone(), "UTC")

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
