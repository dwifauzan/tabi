import os
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from rich.console import Group
from rich.table import Table
from rich.text import Text
from textual import on
from textual.binding import Binding
from textual.containers import Horizontal, HorizontalScroll, Vertical, VerticalScroll
from textual.events import DescendantFocus, Resize
from textual.screen import ModalScreen
from textual.widgets import Button, Footer, Input, Label, OptionList, Select, SelectionList, Static, TextArea
from textual.widgets.option_list import Option

from .fixtures import CATEGORIES, COUNTRIES, Listing
from .navigation import CRAWL_PROFILE_NAME, SHORTCUTS, Navigation, set_label
from .rss import public_url


STAGES = ("Saved", "Preparing Docs", "Submitted", "Interview / Result")
MANUAL_SOURCE = "manual"


def stage_name(stage: str) -> str:
    return "Applied" if stage == "Submitted" else stage


def local_timezone() -> str:
    # shortcut: systems without /etc/localtime (Windows) start in UTC, until Tabi supports them.
    system = str(Path("/etc/localtime").resolve()).partition("zoneinfo/")[2]
    for name in (os.environ.get("TZ", "").lstrip(":"), system):
        try:
            if name:
                return ZoneInfo(name).key
        except (ZoneInfoNotFoundError, ValueError, OSError):
            continue
    return "UTC"


def check_deadline(value: object) -> None:
    try:
        if date.fromisoformat(value).isoformat() != value:
            raise ValueError
    except (ValueError, TypeError):
        raise ValueError("Enter a deadline in YYYY-MM-DD format.") from None


def manual_listing(key: str, fields: object) -> Listing:
    if not isinstance(fields, dict) or not key.startswith("manual:"):
        raise ValueError("Invalid manually added opportunity.")
    title, url = fields.get("title"), fields.get("url")
    category, country = fields.get("category"), fields.get("country")
    deadline = fields.get("deadline")
    if not isinstance(title, str) or not title.strip():
        raise ValueError("Enter a title.")
    if not public_url(url):
        raise ValueError("Enter a valid HTTP or HTTPS listing URL.")
    if not isinstance(category, str) or category not in CATEGORIES:
        raise ValueError("Choose a category.")
    if not isinstance(country, str) or country not in COUNTRIES:
        raise ValueError("Choose a country.")
    if deadline is not None:
        check_deadline(deadline)
    listing = Listing(key, category, country, title, "Manually added", COUNTRIES[country], deadline,
                      "Check source", "", url=url, source_id=MANUAL_SOURCE)
    if not listing.title.strip():
        raise ValueError("Enter a title.")
    return listing


def valid_tracking(key: str, item: object) -> bool:
    if (not isinstance(item, dict) or item.get("stage") not in STAGES
            or not isinstance(item.get("note"), str) or not isinstance(item.get("archived", False), bool)):
        return False
    if "manual_listing" in item:
        try:
            manual_listing(key, item["manual_listing"])
        except ValueError:
            return False
    if item.get("deadline") is not None:
        try:
            check_deadline(item["deadline"])
        except ValueError:
            return False
    for field in ("documents", "document_items", "extra_notes", "activity"):
        values = item.get(field, [])
        if not isinstance(values, list) or not all(isinstance(value, str) for value in values):
            return False
    for field in ("deadline_reminder", "interview_reminder"):
        value = item.get(field)
        if value is not None and (type(value) is not int or not 0 <= value <= 30):
            return False
    interview = item.get("interview")
    if interview is None:
        return True
    try:
        return datetime.fromisoformat(interview).tzinfo is not None
    except (ValueError, TypeError):
        return False


def notes_for(tracked: dict) -> list[str]:
    return ([tracked["note"]] if tracked["note"] else []) + tracked.get("extra_notes", [])


def documents_for(listing: Listing, tracked: dict) -> list[str]:
    required = [] if listing.documents == "Check source" else listing.documents.split(",")
    return list(dict.fromkeys([part.strip() for part in required if part.strip()]
                              + tracked.get("document_items", []) + tracked.get("documents", [])))


@dataclass(frozen=True)
class AgendaEvent:
    listing: Listing
    kind: str
    when: date | datetime
    reminder: int | None

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.listing.id}"

    def local_date(self, zone: ZoneInfo) -> date:
        return self.when.astimezone(zone).date() if isinstance(self.when, datetime) else self.when

    def label(self, zone: ZoneInfo) -> str:
        if isinstance(self.when, datetime):
            return self.when.astimezone(zone).strftime("%d %b %Y · %H:%M %Z")
        return self.when.strftime("%d %b %Y") + " · Time not listed"

    def is_past(self, now: datetime) -> bool:
        if isinstance(self.when, datetime):
            return self.when < now
        return self.when < now.date()

    def remaining(self, now: datetime) -> str:
        if self.is_past(now):
            return "Passed"
        if isinstance(self.when, datetime):
            days, hours = divmod(int((self.when - now).total_seconds() // 3600), 24)
            return f"{days}d {hours:02}h left" if days or hours else "Less than 1h left"
        days = (self.when - now.date()).days
        return f"{days} days left" if days else "Today"

    def reminder_due(self, now: datetime) -> bool:
        if self.reminder is None or not self.is_upcoming(now):
            return False
        if isinstance(self.when, datetime):
            if self.reminder == 0:
                return now < self.when and self.when.astimezone(now.tzinfo).date() == now.date()
            return self.when - timedelta(days=self.reminder) <= now
        return self.when - timedelta(days=self.reminder) <= now.date()

    def is_upcoming(self, now: datetime) -> bool:
        return not self.is_past(now) and (self.kind == "Interview" or self.listing.availability != "Closed")


def tracked_events(listing: Listing, tracked: dict) -> list[AgendaEvent]:
    events = []
    if listing.deadline:
        events.append(AgendaEvent(listing, "Application deadline", date.fromisoformat(listing.deadline),
                                  tracked.get("deadline_reminder")))
    if tracked.get("interview"):
        events.append(AgendaEvent(listing, "Interview", datetime.fromisoformat(tracked["interview"]),
                                  tracked.get("interview_reminder")))
    return events


def reminders_due(rows, now: datetime) -> int:
    return sum(event.reminder_due(now) for listing, tracked in rows if not tracked.get("archived")
               for event in tracked_events(listing, tracked))


def local_interview(value: str, zone: ZoneInfo) -> datetime:
    local = datetime.strptime(value, "%Y-%m-%d %H:%M")
    candidates = {candidate.astimezone(UTC) for fold in (0, 1)
                  if (candidate := local.replace(tzinfo=zone, fold=fold)).astimezone(UTC)
                  .astimezone(zone).replace(tzinfo=None) == local}
    if len(candidates) != 1:
        raise ValueError("This time is ambiguous or skipped in the selected timezone.")
    return candidates.pop()


def calendar_text(events: list[AgendaEvent], now: datetime) -> str:
    def escape(value: str) -> str:
        return value.replace("\\", "\\\\").replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\\n").replace(",", "\\,").replace(";", "\\;")

    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Tabi//Deadline Agenda//EN", "CALSCALE:GREGORIAN"]
    for event in events:
        uid = sha256(event.key.encode()).hexdigest()
        when = event.when
        start = ("DTSTART:" + when.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ") if isinstance(when, datetime)
                 else "DTSTART;VALUE=DATE:" + when.strftime("%Y%m%d"))
        title = escape(f"{event.kind}: {event.listing.title}")
        lines.extend(["BEGIN:VEVENT", f"UID:{uid}@tabi", "DTSTAMP:" + now.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ"),
                      start, f"SUMMARY:{title}"])
        if event.listing.url:
            lines.append("URL:" + event.listing.url)
        if event.reminder is not None:
            offset = f"-P{event.reminder}D" if event.reminder else "PT0M"
            lines.extend(["BEGIN:VALARM", f"TRIGGER:{offset}", "ACTION:DISPLAY", f"DESCRIPTION:{title}", "END:VALARM"])
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    folded = []
    for line in lines:
        piece = ""
        size = 0
        for char in line:
            length = len(char.encode("utf-8"))
            if size + length > 75:
                folded.append(piece)
                piece, size = " ", 1
            piece += char
            size += length
        folded.append(piece)
    return "\r\n".join(folded) + "\r\n"


class Choose(ModalScreen[str | None]):
    BINDINGS = [Binding("escape", "dismiss", "Cancel")]

    def __init__(self, title: str, context: str, choices: tuple[str, ...], current: str | None = None,
                 *, destructive: str | None = None) -> None:
        super().__init__()
        self.title_text, self.context, self.choices, self.current = title, context, choices, current
        self.destructive = destructive

    def compose(self):
        with VerticalScroll(classes="dialog"):
            yield Label(self.title_text, classes="dialog-title")
            yield Static(self.context, markup=False)
            yield OptionList(*(Option(Text(choice, style="#e3b7ba" if choice == self.destructive else ""), id=choice)
                               for choice in self.choices), classes="tracking-choices")
            yield Button("Cancel", id="cancel-choice")

    def on_mount(self) -> None:
        options = self.query_one(OptionList)
        options.highlighted = self.choices.index(self.current) if self.current in self.choices else 0
        options.focus()

    @on(OptionList.OptionSelected)
    def select_choice(self, event: OptionList.OptionSelected) -> None:
        self.dismiss(event.option_id)

    @on(Button.Pressed, "#cancel-choice")
    def cancel_choice(self) -> None:
        self.dismiss(None)


class EditValue(ModalScreen[str | None]):
    BINDINGS = [Binding("escape", "dismiss", "Cancel"), Binding("ctrl+s,ctrl+enter", "save", "Save", priority=True)]

    def __init__(self, title: str, context: str, value: str = "", *, multiline: bool = False, validate=None) -> None:
        super().__init__()
        self.title_text, self.context, self.value = title, context, value
        self.multiline, self.validate_value = multiline, validate

    def compose(self):
        with VerticalScroll(classes="dialog"):
            yield Label(self.title_text, classes="dialog-title")
            yield Static(self.context, markup=False)
            if self.multiline:
                yield TextArea(self.value, id="tracking-value")
            else:
                yield Input(self.value, id="tracking-value")
            yield Static(id="tracking-error", markup=False)
            with Horizontal(classes="dialog-actions"):
                yield Button("Cancel", id="cancel-value")
                yield Button("Save note" if self.multiline else "Save", id="save-value", variant="success")

    def on_mount(self) -> None:
        self.query_one("#tracking-value").focus()

    @on(Input.Submitted, "#tracking-value")
    @on(Button.Pressed, "#save-value")
    def action_save(self) -> None:
        field = self.query_one("#tracking-value")
        value = (field.text if isinstance(field, TextArea) else field.value).strip()
        try:
            if self.validate_value is not None:
                self.validate_value(value)
            elif not value:
                raise ValueError("Enter a note before saving.")
        except (ValueError, ZoneInfoNotFoundError) as error:
            self.query_one("#tracking-error", Static).update(str(error))
            return
        self.dismiss(value)

    @on(Button.Pressed, "#cancel-value")
    def cancel_value(self) -> None:
        self.dismiss(None)


class AddOpportunity(ModalScreen[tuple[str, dict] | None]):
    BINDINGS = [Binding("escape", "dismiss", "Cancel"), Binding("ctrl+s", "save", "Save", priority=True)]

    def compose(self):
        with VerticalScroll(classes="dialog", id="opportunity-dialog"):
            yield Label("Add opportunity", classes="dialog-title")
            yield Label("Title")
            yield Input(id="opportunity-title")
            yield Label("Listing URL")
            yield Input(placeholder="https://…", id="opportunity-url")
            with Horizontal(id="opportunity-target"):
                yield Select([(label, key) for key, label in CATEGORIES.items()],
                             prompt="Category", id="opportunity-category")
                yield Select([(label, key) for key, label in COUNTRIES.items()],
                             prompt="Country", id="opportunity-country")
            yield Label("Deadline (optional)")
            yield Input(placeholder="YYYY-MM-DD", id="opportunity-deadline")
            yield Label("Note (optional)")
            yield TextArea(id="opportunity-note")
            yield Static(id="opportunity-error", markup=False)
            with Horizontal(classes="dialog-actions"):
                yield Button("Cancel", id="opportunity-cancel")
                yield Button("Save", id="opportunity-save", variant="success")

    def on_mount(self) -> None:
        self.query_one("#opportunity-title", Input).focus()

    @on(Button.Pressed, "#opportunity-save")
    def action_save(self) -> None:
        fields = {field: self.query_one(f"#opportunity-{field}", Input).value.strip()
                  for field in ("title", "url", "deadline")}
        fields["deadline"] = fields["deadline"] or None
        for field in ("category", "country"):
            fields[field] = self.query_one(f"#opportunity-{field}", Select).value
        key = f"manual:{uuid4()}"
        try:
            manual_listing(key, fields)
        except ValueError as error:
            self.query_one("#opportunity-error", Static).update(str(error))
            return
        note = self.query_one("#opportunity-note", TextArea).text.strip()
        self.dismiss((key, {"stage": STAGES[0], "note": note, "manual_listing": fields}))

    @on(Button.Pressed, "#opportunity-cancel")
    def cancel(self) -> None:
        self.dismiss(None)


class Applications(ModalScreen[None]):
    BINDINGS = [
        Binding("1,escape", "dismiss", "Discover", show=False), Binding("2", "section(2)", "Applications", show=False),
        Binding("3", "section(3)", "Agenda", show=False), Binding("g", "agenda", "Deadline agenda", show=False),
        Binding("4", "section(4)", "Sources", show=False),
        Binding("slash", "search", "Search"), Binding("f", "filter", "Filter", show=False),
        Binding("m", "move", "Move", tooltip="Move application to another stage"),
        Binding("a", "add_opportunity", "Add opportunity", show=False),
        Binding("a", "application('agenda')", "Open application", show=False),
        Binding("d", "application('board')", "View details", show=False),
        Binding("n", "note", "Add note"), Binding("e", "edit_or_export('note')", "Edit note", show=False),
        Binding("e", "edit_or_export('calendar')", "Export .ics"),
        Binding("delete", "remove_note", "Remove note", show=False), Binding("ctrl+z", "undo", "Undo", show=False),
        Binding("o", "original", "Original listing", show=False), Binding("x", "archive", "Archive", show=False),
        Binding("v", "archived", "Archived", show=False), Binding("i", "interview", "Interview", show=False),
        Binding("t", "deadline", "Set deadline", show=False),
        Binding("u", "reminder", "Reminder"), Binding("z", "timezone", "Timezone", show=False),
        Binding("h", "lane(-1)", "Left lane", show=False), Binding("l", "lane(1)", "Right lane", show=False),
        Binding("j", "item(1)", "Next", show=False), Binding("k", "item(-1)", "Previous", show=False),
        SHORTCUTS,
    ]

    def __init__(self, agenda: bool = False, selection: str | None = None) -> None:
        super().__init__(classes="tracking-page")
        self.agenda = agenda
        self.selection = selection
        self.event_key = None
        self.events: dict[str, AgendaEvent] = {}
        self.filtered = agenda
        self.archived = False
        self.loading = False
        self.documents: list[str] = []

    @property
    def zone(self) -> ZoneInfo:
        return ZoneInfo(self.app.agenda_timezone)

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action == "edit_or_export":
            return parameters == (("calendar" if self.agenda else "note"),)
        if action == "application":
            return parameters == (("agenda" if self.agenda else "board"),)
        if action in ("search", "move", "note", "remove_note", "archive", "archived", "interview", "deadline", "lane",
                      "add_opportunity"):
            return not self.agenda
        if action == "timezone":
            return self.agenda
        return super().check_action(action, parameters)

    def compose(self):
        with Horizontal(classes="tracking-header"):
            yield Label("旅  tabi", classes="tracking-brand")
            yield Label(f"Profile · {CRAWL_PROFILE_NAME}", id="tracking-profile", classes="profile-name")
            yield Label(id="tracking-clock", markup=False)
        yield Navigation(3 if self.agenda else 2)
        with Horizontal(classes="tracking-toolbar"):
            yield Label("Deadline agenda" if self.agenda else "Applications", classes="page-title")
            yield Button("Upcoming" if self.agenda else "Due this week", id="tracking-filter",
                         compact=not self.agenda)
            if self.agenda:
                yield Button("Timezone", id="tracking-zone")
                yield Button("Export .ics", id="tracking-export")
            else:
                yield Button("Add new", id="tracking-add-opportunity", compact=True, tooltip="Add opportunity manually")
        if not self.agenda:
            yield Input(placeholder="Search applications…", id="tracking-search")
            with HorizontalScroll(id="application-board"):
                for index, stage in enumerate(STAGES):
                    with Vertical(classes="application-lane pane"):
                        yield Label(stage_name(stage), id=f"lane-label-{index}", classes="section-title")
                        yield OptionList(id=f"lane-{index}", classes="application-cards")
            with HorizontalScroll(id="application-panels"):
                with VerticalScroll(classes="tracking-panel pane"):
                    yield Label("Selected application", classes="section-title")
                    yield Static(id="tracking-detail")
                    yield Button("Move to another stage", id="tracking-move", compact=True)
                    with Horizontal(classes="note-actions"):
                        yield Button("Original listing", id="tracking-original", compact=True)
                        yield Button("Archive", id="tracking-archive", compact=True)
                    with Horizontal(classes="note-actions"):
                        yield Button("Deadline agenda", id="tracking-agenda", compact=True)
                        yield Button("Reminder", id="tracking-reminder", compact=True)
                    yield Button("Set deadline", id="tracking-deadline", compact=True)
                    yield Button("Set interview date", id="tracking-interview", compact=True)
                with Vertical(classes="tracking-panel pane"):
                    yield Label("Documents", id="documents-label", classes="section-title")
                    yield SelectionList(id="tracking-documents", compact=True)
                    yield Button("Add document", id="tracking-add-document", compact=True)
                with VerticalScroll(classes="tracking-panel pane"):
                    yield Label("Personal notes", classes="section-title")
                    yield OptionList(id="tracking-notes")
                    with Horizontal(classes="note-actions"):
                        yield Button("Add", id="tracking-note", compact=True)
                        yield Button("Edit", id="tracking-edit-note", compact=True)
                        yield Button("Remove", id="tracking-remove-note", compact=True)
                    yield Label("Recent activity", classes="section-title")
                    yield Static(id="tracking-activity", markup=False)
        else:
            with HorizontalScroll(id="deadline-panes"):
                yield OptionList(id="deadline-list", classes="pane")
                with VerticalScroll(id="deadline-detail", classes="pane"):
                    yield Label("Selected deadline", classes="section-title")
                    yield Static(id="tracking-detail")
                    yield Button("Set reminder", id="tracking-reminder", compact=True)
                    yield Button("Open application", id="tracking-application", compact=True)
                    yield Button("Original listing", id="tracking-original", compact=True)
        yield Static(id="tracking-summary", markup=False)
        yield Footer(compact=True)

    def on_mount(self) -> None:
        self.update_rows()
        self.focus_selection()
        self.set_interval(60, self.update_rows)

    def on_resize(self, event: Resize) -> None:
        self.set_class(event.size.width < 100, "compact-tracking")
        self.set_class(event.size.height < 32, "short-tracking")

    def on_screen_resume(self) -> None:
        if self.query_one_optional("#tracking-summary") is not None:
            self.update_rows()

    def selected(self) -> Listing | None:
        return self.app.application_listing(self.selection) if self.selection in self.app.tracked else None

    def tracked_rows(self):
        return [(listing, tracked) for listing, tracked in self.app.application_rows()
                if bool(tracked.get("archived")) == self.archived]

    def update_rows(self) -> None:
        now = datetime.now(self.zone)
        self.query_one("#tracking-clock", Label).update(now.strftime("%d %b %Y · %H:%M %Z"))
        rows = self.tracked_rows()
        self.loading = True
        try:
            if self.agenda:
                summary = self.update_agenda(rows, now)
            else:
                summary = self.update_board(rows, now)
            self.query_one("#tracking-summary", Static).update(summary)
            self.update_detail()
        finally:
            self.loading = False

    def fill(self, widget: OptionList, items: list[Option], selection: str | None, *, cards: bool = False) -> None:
        with widget.prevent(OptionList.OptionHighlighted):
            widget.clear_options().add_options(
                [part for index, item in enumerate(items) for part in ((None, item) if index else (item,))]
                if cards else items
            )
            widget.highlighted = next((i for i, item in enumerate(items) if item.id == selection), 0 if items else None)

    def update_board(self, rows, now: datetime) -> str:
        query = self.query_one("#tracking-search", Input).value.casefold().strip()
        week = now.date() + timedelta(days=7)
        visible = [(listing, tracked) for listing, tracked in rows
                   if query in f"{listing.title} {listing.organization} {listing.location}".casefold()
                   and (not self.filtered or any(event.is_upcoming(now) and event.local_date(self.zone) <= week
                                                 for event in tracked_events(listing, tracked)))]
        visible.sort(key=lambda row: (row[0].deadline is None, row[0].deadline or "", row[0].title))
        if not any(listing.id == self.selection for listing, _ in visible):
            self.selection = visible[0][0].id if visible else None
        for index, stage in enumerate(STAGES):
            options = []
            for listing, record in visible:
                if record["stage"] != stage:
                    continue
                title = Text(listing.title, style="bold")
                title.append(f"\n{listing.organization} · {listing.location}", style="#b0bdb4")
                events = tracked_events(listing, record)
                event = next((event for event in reversed(events) if event.kind == "Interview"), events[0] if events else None)
                label = event.local_date(self.zone).strftime("%d %b") if event else "Deadline not listed"
                if event and event.kind == "Interview":
                    label = "Interview · " + label
                docs = documents_for(listing, record)
                if docs:
                    label += f" · {len(set(record.get('documents', [])).intersection(docs))}/{len(docs)} ready"
                title.append("\n" + label, style="#e2c99e")
                options.append(Option(title, id=listing.id))
            self.query_one(f"#lane-label-{index}", Label).update(f"{stage_name(stage)}  {len(options)}")
            self.fill(self.query_one(f"#lane-{index}", OptionList), options, self.selection, cards=True)
        set_label(self.query_one("#tracking-filter", Button), "Due this week ✓" if self.filtered else "Due this week")
        if not rows:
            return ("No archived applications." if self.archived else
                    "Add an opportunity or track a listing from Discover.")
        return f"{len(visible)} shown · {len(rows)} {'archived' if self.archived else 'tracked'}"

    def update_agenda(self, rows, now: datetime) -> str:
        events = [event for listing, tracked in rows for event in tracked_events(listing, tracked)]
        upcoming = [event for event in events if event.is_upcoming(now)]
        shown = upcoming if self.filtered else events
        shown.sort(key=lambda event: (event.local_date(self.zone), event.label(self.zone), event.listing.title))
        self.events = {event.key: event for event in shown}
        if self.event_key not in self.events:
            self.event_key = next((event.key for event in shown if event.listing.id == self.selection),
                                  shown[0].key if shown else None)
        self.selection = self.events[self.event_key].listing.id if self.event_key else None
        options = []
        for event in shown:
            countdown = event.remaining(now)
            if event.kind == "Application deadline" and event.listing.availability == "Closed":
                countdown = "Closed"
            heading = Table.grid(expand=True, padding=(0, 1))
            heading.add_column(ratio=1)
            heading.add_column(justify="right")
            heading.add_row(Text(event.label(self.zone), style="#b0bdb4"), Text(countdown, style="#e2c99e"))
            prompt = Group(heading, Text(event.listing.title, style="bold"),
                           Text(event.kind + (" · Reminder set" if event.reminder is not None else ""), style="#b0bdb4"))
            options.append(Option(prompt, id=event.key))
        self.fill(self.query_one("#deadline-list", OptionList), options, self.event_key, cards=True)
        set_label(self.query_one("#tracking-filter", Button), "Upcoming" if self.filtered else "All deadlines")
        set_label(self.query_one("#tracking-zone", Button), str(self.zone))
        urgent = sum(event.local_date(self.zone) <= now.date() + timedelta(days=3) for event in upcoming)
        due = reminders_due(rows, now)
        if not events:
            return "No tracked deadlines. Track a listing with a deadline or record an interview."
        return f"{len(upcoming)} upcoming · {urgent} urgent · {due} reminders due"

    def update_detail(self) -> None:
        listing = self.selected()
        detail = Text("Select an entry." if listing else "No entry selected.")
        if listing:
            tracked = self.app.tracked[listing.id]
            detail = Text(stage_name(tracked["stage"]) + "\n", style="#c4d8af")
            detail.append(f"{listing.title}\n", style="bold #efe7da")
            source = self.app.listings.get(listing.id)
            if source and source.deadline and source.deadline != listing.deadline:
                detail.append(f"Source deadline: {date.fromisoformat(source.deadline):%d %b %Y}\n", style="#e3b7ba")
            if self.agenda:
                event = self.events.get(self.event_key)
                if event:
                    detail.append(f"{event.label(self.zone)}\n{event.kind}\n\n", style="#e2c99e")
                    if not isinstance(event.when, datetime):
                        detail.append("You set this date.\n" if tracked.get("deadline") else "The source lists a date only.\n",
                                      style="#b0bdb4")
                    else:
                        detail.append(f"Your view: {self.zone}\n", style="#b0bdb4")
                    docs = documents_for(listing, tracked)
                    if docs:
                        detail.append(f"{len(tracked.get('documents', []))}/{len(docs)} documents ready\n")
                    if event.reminder is None:
                        detail.append("No reminder set")
                    elif event.reminder == 0:
                        detail.append("Reminder: On the day")
                    else:
                        detail.append(f"Reminder: {event.reminder} day(s) before")
            else:
                detail.append(f"{listing.organization} · {listing.location}\n")
                for event in tracked_events(listing, tracked):
                    detail.append(f"{event.kind}: {event.label(self.zone)}\n", style="#e2c99e")
                if not tracked_events(listing, tracked):
                    detail.append("Deadline not listed\n", style="#b0bdb4")
        self.query_one("#tracking-detail", Static).update(detail)
        if self.agenda:
            for button in self.query("#deadline-detail Button"):
                button.disabled = listing is None
            return
        tracked = self.app.tracked[listing.id] if listing else {"note": ""}
        docs = documents_for(listing, tracked) if listing else []
        self.documents = docs
        checked = set(tracked.get("documents", []))
        checklist = self.query_one("#tracking-documents", SelectionList)
        highlighted = checklist.highlighted or 0
        with checklist.prevent(SelectionList.SelectedChanged):
            checklist.clear_options().add_options((Text(doc), doc, doc in checked) for doc in docs)
            checklist.highlighted = min(highlighted, len(docs) - 1) if docs else None
        self.query_one("#documents-label", Label).update(
            f"Documents · {len(checked.intersection(docs))}/{len(docs)} ready" if docs else "Documents · No requirements listed")
        note_list = self.query_one("#tracking-notes", OptionList)
        previous = note_list.highlighted
        notes = notes_for(tracked)
        self.fill(note_list, [Option(Text(note), id=str(i)) for i, note in enumerate(notes)],
                  str(previous) if previous is not None else None)
        self.query_one("#tracking-activity", Static).update("\n".join(tracked.get("activity", [])[:6]) or "No activity yet.")
        for id in ("tracking-move", "tracking-deadline", "tracking-interview", "tracking-note", "tracking-edit-note", "tracking-remove-note",
                   "tracking-original", "tracking-archive", "tracking-agenda", "tracking-reminder", "tracking-add-document"):
            self.query_one(f"#{id}", Button).disabled = listing is None or (id in ("tracking-edit-note", "tracking-remove-note") and not notes)
        self.query_one("#tracking-archive", Button).label = "Restore" if self.archived else "Archive"

    def focus_selection(self) -> None:
        if self.agenda:
            self.query_one("#deadline-list", OptionList).focus()
        else:
            listing = self.selected()
            stage = self.app.tracked[listing.id]["stage"] if listing else STAGES[0]
            self.query_one(f"#lane-{STAGES.index(stage)}", OptionList).focus()

    @on(DescendantFocus, ".application-cards")
    def focus_lane(self, event: DescendantFocus) -> None:
        lane = event.widget
        if isinstance(lane, OptionList) and not self.loading and lane is self.focused:
            selected = lane.get_option_at_index(lane.highlighted).id if lane.highlighted is not None else None
            if self.selection != selected:
                self.selection = selected
                self.update_detail()

    @on(OptionList.OptionHighlighted, ".application-cards, #deadline-list")
    @on(OptionList.OptionSelected, ".application-cards, #deadline-list")
    def select_entry(self, event) -> None:
        if self.loading:
            return
        if self.agenda and event.option_id in self.events:
            self.event_key = event.option_id
            self.selection = self.events[event.option_id].listing.id
        elif not self.agenda and event.option_id in self.app.tracked:
            self.selection = event.option_id
        else:
            return
        self.update_detail()
        if isinstance(event, OptionList.OptionSelected):
            self.action_application() if self.agenda else self.action_move()

    @on(SelectionList.SelectionToggled, "#tracking-documents")
    def save_checklist(self, event: SelectionList.SelectionToggled) -> None:
        if not self.loading and (listing := self.selected()):
            selected = event.selection_list.selected
            state = "ready" if event.selection.value in selected else "pending"
            self.app.update_tracking(listing.id, {"documents": selected}, f"{event.selection.value} marked {state}")

    @on(Button.Pressed, "#tracking-add-document")
    def add_document(self) -> None:
        if not (listing := self.selected()):
            return
        tracked = self.app.tracked[listing.id]

        def save(name: str | None) -> None:
            if name and name not in documents_for(listing, tracked):
                self.app.update_tracking(listing.id, {"document_items": [*tracked.get("document_items", []), name]},
                                         f"Document added: {name}")

        self.app.push_screen(EditValue("Add document", listing.title), save)

    @on(Input.Changed, "#tracking-search")
    def search_changed(self) -> None:
        self.update_rows()

    def action_section(self, number: int) -> None:
        self.app.show_section(number)

    @on(Button.Pressed, "#tracking-agenda")
    def action_agenda(self) -> None:
        if not self.agenda:
            self.app.show_section(3, selection=self.selection)

    def action_search(self) -> None:
        if not self.agenda:
            self.query_one("#tracking-search", Input).focus()

    @on(Button.Pressed, "#tracking-filter")
    def action_filter(self) -> None:
        self.filtered = not self.filtered
        self.update_rows()

    def action_lane(self, delta: int) -> None:
        if not self.agenda:
            focused = self.focused
            if isinstance(focused, OptionList) and (focused.id or "").startswith("lane-"):
                index = int(focused.id[-1])
                lane = self.query_one(f"#lane-{max(0, min(3, index + delta))}", OptionList)
                lane.focus()
            else:
                self.focus_selection()

    def action_item(self, delta: int) -> None:
        if isinstance(self.focused, OptionList):
            self.focused.action_cursor_down() if delta > 0 else self.focused.action_cursor_up()

    @on(Button.Pressed, "#tracking-move")
    def action_move(self) -> None:
        if not self.agenda and (listing := self.selected()):
            current = self.app.tracked[listing.id]["stage"]

            def save(label: str | None) -> None:
                stage = next((stage for stage in STAGES if stage_name(stage) == label), current)
                if stage != current:
                    self.app.update_tracking(listing.id, {"stage": stage}, f"Moved {stage_name(current)} → {label}")
                    self.focus_selection()

            context = f"{listing.title}\nCurrent stage: {stage_name(current)}\nStage changes update your tracker only."
            self.app.push_screen(Choose("Move application", context, tuple(map(stage_name, STAGES)),
                                        stage_name(current)), save)

    def note_index(self, notes: list[str]) -> int:
        index = self.query_one("#tracking-notes", OptionList).highlighted
        return min(index if index is not None else len(notes) - 1, len(notes) - 1)

    def save_notes(self, listing: Listing, notes: list[str], activity: str) -> None:
        self.app.update_tracking(listing.id, {"note": notes[0] if notes else "", "extra_notes": notes[1:]}, activity)

    def edit_note(self, *, new: bool) -> None:
        if self.agenda or not (listing := self.selected()):
            return
        notes = notes_for(self.app.tracked[listing.id])
        if not new and not notes:
            return
        index = self.note_index(notes) if not new else len(notes)

        def save(note: str | None) -> None:
            if note is not None:
                notes[index:index + 1] = [note]
                self.save_notes(listing, notes, "Personal note added" if new else "Personal note edited")

        self.app.push_screen(EditValue("Add a personal note" if new else "Edit personal note", listing.title,
                                       notes[index] if not new else "", multiline=True), save)

    @on(Button.Pressed, "#tracking-note")
    def action_note(self) -> None:
        self.edit_note(new=True)

    @on(Button.Pressed, "#tracking-edit-note, #tracking-export")
    def action_edit_or_export(self, _context: str | None = None) -> None:
        if self.agenda:
            self.export_calendar()
        else:
            self.edit_note(new=False)

    @on(Button.Pressed, "#tracking-remove-note")
    def action_remove_note(self) -> None:
        if self.agenda or not (listing := self.selected()):
            return
        notes = notes_for(self.app.tracked[listing.id])
        if not notes:
            return
        index = self.note_index(notes)

        def remove(choice: str | None) -> None:
            if choice == "Remove note":
                notes.pop(index)
                self.save_notes(listing, notes, "Personal note removed")

        self.app.push_screen(
            Choose("Remove this note?", notes[index], ("Keep note", "Remove note"), destructive="Remove note"), remove
        )

    @on(Button.Pressed, "#tracking-deadline")
    def action_deadline(self) -> None:
        if self.agenda or not (listing := self.selected()):
            return
        tracked = self.app.tracked[listing.id]
        manual = tracked.get("manual_listing")

        def check(value: str) -> None:
            if value:
                check_deadline(value)

        def save(value: str | None) -> None:
            if value is not None and value != (listing.deadline or ""):
                deadline = value or None
                changes = {"manual_listing": manual | {"deadline": deadline}} if manual else {"deadline": deadline}
                self.app.update_tracking(listing.id, changes, "Deadline set" if deadline else "Deadline cleared")

        clear = "remove it" if manual else "use the source's date"
        self.app.push_screen(EditValue("Application deadline", f"YYYY-MM-DD. Clear the field to {clear}.",
                                       listing.deadline or "", validate=check), save)

    @on(Button.Pressed, "#tracking-interview")
    def action_interview(self) -> None:
        if self.agenda or not (listing := self.selected()):
            return
        existing = self.app.tracked[listing.id].get("interview")
        zone = self.zone
        value = datetime.fromisoformat(existing).astimezone(zone).strftime("%Y-%m-%d %H:%M") if existing else ""

        def parse(value: str) -> str | None:
            if not value:
                return None
            return local_interview(value, zone).isoformat()

        def save(value: str | None) -> None:
            if value is not None:
                interview = parse(value)
                changes = {"interview": interview, "stage": "Interview / Result"} if interview else {"interview": None}
                self.app.update_tracking(listing.id, changes, "Interview scheduled" if interview else "Interview removed")

        self.app.push_screen(EditValue("Interview date and time", f"YYYY-MM-DD HH:MM · {zone}. Clear the field to remove it.",
                                       value, validate=parse), save)

    @on(Button.Pressed, "#tracking-reminder")
    def action_reminder(self) -> None:
        listing = self.selected()
        if not listing:
            return
        event = self.events.get(self.event_key) if self.agenda else next(iter(tracked_events(
            listing, self.app.tracked[listing.id])), None)
        if not event:
            self.notify("Press t to set a deadline or i to set an interview first.")
            return
        choices = {"On the day": 0, "1 day before": 1, "3 days before": 3, "7 days before": 7, "Remove reminder": None}
        field = "interview_reminder" if event.kind == "Interview" else "deadline_reminder"

        def save(choice: str | None) -> None:
            if choice is not None:
                self.app.update_tracking(listing.id, {field: choices[choice]},
                                         "Reminder removed" if choices[choice] is None else f"Reminder set · {choice}")

        self.app.push_screen(Choose("Set reminder", event.label(self.zone), tuple(choices)), save)

    @on(Button.Pressed, "#tracking-zone")
    def action_timezone(self) -> None:
        def save(zone: str | None) -> None:
            if zone:
                self.app.agenda_timezone = zone
                self.app.persist()
                self.update_rows()

        self.app.push_screen(EditValue("View timezone", "Enter an IANA timezone, for example Asia/Jakarta or UTC.",
                                       str(self.zone), validate=ZoneInfo), save)

    def export_calendar(self) -> None:
        if not self.events:
            self.notify("No agenda entries to export.")
            return
        folder = self.app.state_path.parent
        try:
            folder.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(mode="w", encoding="utf-8", newline="", suffix=".ics", prefix="agenda-",
                                    dir=folder, delete=False) as file:
                file.write(calendar_text(list(self.events.values()), datetime.now(UTC)))
        except OSError:
            self.notify("Calendar export failed.", severity="error")
            return
        self.notify(f"Calendar exported to {file.name}")

    @on(Button.Pressed, "#tracking-add-opportunity")
    def action_add_opportunity(self) -> None:
        def save(result: tuple[str, dict] | None) -> None:
            if result is None:
                return
            self.archived = self.filtered = False
            self.query_one("#tracking-search", Input).value = ""
            self.selection, record = result
            self.app.update_tracking(self.selection, record, "Opportunity added")
            self.focus_selection()

        self.app.push_screen(AddOpportunity(), save)

    @on(Button.Pressed, "#tracking-application")
    def action_application(self, context: str | None = None) -> None:
        if listing := self.selected():
            if self.agenda:
                self.app.show_section(2, selection=listing.id)
            else:
                self.app.open_listing_details(listing)

    @on(Button.Pressed, "#tracking-original")
    def action_original(self) -> None:
        if listing := self.selected():
            self.app.open_listing_url(listing)

    @on(Button.Pressed, "#tracking-archive")
    def action_archive(self) -> None:
        if not self.agenda and (listing := self.selected()):
            self.app.update_tracking(listing.id, {"archived": not self.archived},
                                     "Application restored" if self.archived else "Application archived")

    def action_archived(self) -> None:
        if not self.agenda:
            self.archived = not self.archived
            self.update_rows()
            self.notify("Showing archived applications." if self.archived else "Showing active applications.")

    def action_undo(self) -> None:
        self.app.action_undo_tracking()
