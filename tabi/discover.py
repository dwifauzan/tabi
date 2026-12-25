from collections import deque
from dataclasses import asdict, replace
from datetime import UTC, date, datetime
from json import dumps
from pathlib import Path
from threading import Event
from time import monotonic
from urllib.parse import urlsplit
from webbrowser import open as open_browser
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from rich.text import Text
from textual import on
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.events import Resize
from textual.message import Message
from textual.screen import ModalScreen
from textual.timer import Timer
from textual.widgets import Button, Checkbox, DataTable, Footer, Input, Label, ProgressBar, RadioButton, RadioSet, SelectionList, Static, TextArea

from .applications import (
    MANUAL_SOURCE, STAGES, Applications, Choose, EditValue, documents_for, local_timezone, manual_listing,
    notes_for, reminders_due, stage_name, valid_tracking,
)
from .crawler import GRANTS_ID, LIVE_FEEDS, CrawlCancelled, CrawlError, SourceCrawler, listing_link, source_trust
from .fixtures import CATEGORIES, COUNTRIES, CRAWL_LISTINGS, LISTINGS, Listing
from .navigation import CRAWL_PROFILE_NAME, SHORTCUTS, Navigation, ShortcutHelp, set_label
from .network import RequestBudget
from .rss import RSSCrawler, public_address, public_url, rss_id_prefix, rss_listing_link
from .sources import DEMO_SOURCES, FIXTURE_BATCHES, Source, Sources, source_url
from .state import load_state, save_state


LIVE_SOURCES = {key: Source(key, feed.name, feed.origin + feed.entries[0], feed.country, feed.category)
                for key, feed in LIVE_FEEDS.items()}
# RSS sources use their URL as the ID, so one the user already added is not duplicated.
LIVE_SOURCES |= {url: Source(url, name, url, country, category) for url, name, country, category in (
    ("https://indbeasiswa.com/feed", "INDBeasiswa", "ID", "SCH"),
    ("https://beasiswa.id/feed/", "Beasiswa.id", "ID", "SCH"),
    ("https://www.cambodiajobs.biz/feeds/posts/default/-/Cambodia%20Jobs", "Cambodia Jobs", "KH", "JOB"),
    ("https://www.scholars4dev.com/category/country/australia-scholarships/feed/", "Scholars4Dev Australia", "AU", "SCH"),
)}
UNTRACKED_CACHE_LIMIT = 2000
UNTRACKED_CACHE_BYTES = 16 * 1024 * 1024


def deadline_text(listing: Listing, pattern: str = "%d %b %Y") -> str:
    return date.fromisoformat(listing.deadline).strftime(pattern) if listing.deadline else "Unknown"


def openable(source_id: str | None, url: str) -> bool:
    return listing_link(source_id, url) or rss_listing_link(source_id, url)


class LiveCrawlFinished(Message):
    def __init__(self, source_id: str, cancelled: Event, listings: list[Listing], error: CrawlError | None) -> None:
        super().__init__()
        self.source_id = source_id
        self.cancelled = cancelled
        self.listings = listings
        self.error = error


def observation_time(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value)
        if stamp.tzinfo is not None:
            return stamp.astimezone(UTC).isoformat(timespec="microseconds")
    except (ValueError, OverflowError):
        pass
    return None


def listing_details(listing: Listing, saved: bool, tracked: dict[str, str] | None = None) -> Text:
    heading = f"{CATEGORIES[listing.category]}  ·  Saved" if saved else CATEGORIES[listing.category]
    if listing.availability:
        heading += f"  ·  Applications: {listing.availability}"
    text = Text(heading, style="#e3b7ba")
    text.append(f"\n\n{listing.title}\n", style="bold #efe7da")
    text.append(f"{listing.organization}\n{listing.location}\n\n", style="#b0bdb4")
    if trust := source_trust(listing.source_id):
        text.append(f"Source trust  {trust}\n", style="#e2c99e" if trust == "Unverified" else "#b0bdb4")
        if trust == "Unverified":
            text.append("Confirm on the organization's own website. Never pay to apply.\n\n", style="bold #e2c99e")
    text.append(f"Apply by  {deadline_text(listing)}\n", style="#b0bdb4")
    if listing.last_seen:
        seen = datetime.fromisoformat(listing.last_seen).astimezone()
        text.append(f"Last seen  {seen:%d %b %Y}\n", style="#b0bdb4")
    if listing.not_seen:
        text.append("Not seen in the latest refresh\n", style="#e2c99e")
    text.append("Funding / pay\n", style="#e3b7ba")
    text.append(f"{listing.compensation}\n", style="bold #c4d8af")
    if listing.language_test_required is not None:
        test = "required" if listing.language_test_required else "not required"
        text.append(f"Language test  {test}\n", style="#b0bdb4")
    if documents := documents_for(listing, tracked or {}):
        completed = (tracked or {}).get("documents", [])
        text.append("\nApplication checklist\n", style="#e3b7ba")
        for document in documents:
            text.append(f"{'[x]' if document in completed else '[ ]'} {document}\n")
    if listing.url and listing.source_id in LIVE_FEEDS:
        text.append(f"\n\nSource: {LIVE_FEEDS[listing.source_id].name} · o opens listing", style="#b0bdb4")
    elif listing.source_id == MANUAL_SOURCE:
        text.append(f"\n\nOriginal listing · {urlsplit(listing.url).hostname}", style="#b0bdb4")
    elif listing.url:
        host = urlsplit(listing.url).hostname
        text.append(f"\n\nSource: RSS / Atom · opens {host}", style="#b0bdb4")
    if tracked:
        text.append(f"\n\nApplication · {stage_name(tracked['stage'])}", style="bold #c4d8af")
        if notes := notes_for(tracked):
            text.append("\nPersonal notes\n", style="#e3b7ba")
            text.append("\n\n".join(notes))
    text.append(f"\n\n{listing.description}")
    return text


class TargetPicker(ModalScreen[tuple[set[str], set[str], bool] | None]):
    BINDINGS = [
        Binding("escape", "cancel", "Cancel"),
        Binding("enter", "apply", "Save & crawl", priority=True),
    ]

    def __init__(self, countries: set[str], categories: set[str], remember: bool, sources=()) -> None:
        super().__init__()
        self.countries = set(countries)
        self.categories = categories
        self.remember = remember
        self.sources = tuple(sources)
        self.visible_countries = set(COUNTRIES)

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="target-dialog", classes="dialog"):
            yield Label("Where to next?", classes="dialog-title")
            yield Label("Space toggles a target. Tab moves between panes.")
            with Horizontal(id="target-options"):
                with Vertical():
                    yield Label("Countries", classes="section-title")
                    yield Input(placeholder="Find a country…", id="country-search")
                    yield SelectionList(
                        *((name, code, code in self.countries) for code, name in COUNTRIES.items()),
                        id="countries",
                    )
                with Vertical():
                    yield Label("Opportunity types", classes="section-title")
                    yield SelectionList(
                        *((name, code, code in self.categories) for code, name in CATEGORIES.items()),
                        id="categories",
                    )
                    yield Label(f"Profile · {CRAWL_PROFILE_NAME}", classes="profile-name")
            yield Checkbox("Remember on next launch", self.remember, id="remember-targets")
            yield Static(id="target-summary")
            with Horizontal(classes="dialog-actions"):
                yield Button("Cancel", id="cancel-targets")
                yield Button("Save & crawl", id="apply-targets", variant="success")

    def on_mount(self) -> None:
        self.query_one("#countries", SelectionList).focus()
        self.update_summary()

    @on(SelectionList.SelectedChanged)
    def update_summary(self) -> None:
        countries = self.selected_countries()
        categories = self.query_one("#categories", SelectionList).selected
        apply = self.query_one("#apply-targets", Button)
        apply.disabled = not countries or not categories
        summary = "Select at least one country and one type."
        if not apply.disabled:
            ready = sum(source.enabled and source.country in countries and source.category in categories
                        for source in self.sources)
            summary = f"{len(countries)} destinations · {len(categories)} types · {ready} sources ready"
        self.query_one("#target-summary", Static).update(summary)

    def selected_countries(self) -> set[str]:
        return (self.countries - self.visible_countries) | set(self.query_one("#countries", SelectionList).selected)

    @on(Input.Changed, "#country-search")
    def filter_countries(self, event: Input.Changed) -> None:
        self.countries = self.selected_countries()
        query = event.value.strip().casefold()
        matches = [(code, name) for code, name in COUNTRIES.items() if query in f"{code} {name}".casefold()]
        self.visible_countries = {code for code, _ in matches}
        widget = self.query_one("#countries", SelectionList)
        widget.clear_options()
        widget.add_options((name, code, code in self.countries) for code, name in matches)
        self.update_summary()

    def action_cancel(self) -> None:
        self.dismiss(None)

    def action_apply(self) -> None:
        if self.focused is self.query_one("#cancel-targets", Button):
            self.action_cancel()
            return
        if self.focused is self.query_one("#country-search", Input):
            matches = self.query_one("#countries", SelectionList)
            if matches.option_count:
                matches.highlighted = 0
                matches.focus()
            return
        countries = self.selected_countries()
        categories = set(self.query_one("#categories", SelectionList).selected)
        if countries and categories:
            self.dismiss((countries, categories, self.query_one("#remember-targets", Checkbox).value))

    @on(Button.Pressed, "#cancel-targets")
    def cancel_pressed(self) -> None:
        self.action_cancel()

    @on(Button.Pressed, "#apply-targets")
    def apply_pressed(self) -> None:
        self.action_apply()


class Details(ModalScreen[None]):
    BINDINGS = [Binding("escape", "dismiss", "Back"), Binding("o", "open_original", "Open source"),
                Binding("n", "add_note", "Add note")]

    def __init__(self, listing: Listing, saved: bool, tracked: dict[str, str] | None) -> None:
        super().__init__()
        self.listing = listing
        self.content = listing_details(listing, saved, tracked)

    def compose(self) -> ComposeResult:
        with VerticalScroll(classes="dialog", id="detail-dialog"):
            yield Button("Add note", id="details-add-note", compact=True)
            yield Static(self.content, id="details-content")
            if self.listing.url and (self.listing.source_id == MANUAL_SOURCE
                                     or openable(self.listing.source_id, self.listing.url)):
                yield Button("Open original listing", id="details-open-original")
            yield Button("Back to results", id="close-details")

    @on(Button.Pressed, "#close-details")
    def close_details(self) -> None:
        self.dismiss()

    @on(Button.Pressed, "#details-open-original")
    def action_open_original(self) -> None:
        self.app.open_listing_url(self.listing)

    @on(Button.Pressed, "#details-add-note")
    def action_add_note(self) -> None:
        self.app.add_listing_note(self.listing)


class Compare(ModalScreen[tuple[str, Listing] | None]):
    BINDINGS = [
        Binding("1", "focus_listing(0)", "First"), Binding("2", "focus_listing(1)", "Second"),
        Binding("b", "choose('save')", "Save focused"), Binding("o", "choose('details')", "Open focused listing"),
        Binding("escape", "dismiss", "Back"),
    ]

    def __init__(self, listings: list[Listing]) -> None:
        super().__init__()
        self.listings = listings
        self.focused_listing = 0

    def compose(self) -> ComposeResult:
        with VerticalScroll(classes="dialog", id="compare-dialog"):
            yield Label("Compare 2 opportunities", classes="dialog-title")
            yield Label("1 / 2  Focus   b  Save   o  Details", id="compare-help")
            with Horizontal(id="compare-columns"):
                for index, listing in enumerate(self.listings):
                    text = Text(listing.title, style="bold #c4d8af")
                    text.append(f"\n{listing.organization}\n{listing.location}\n\n")
                    if trust := source_trust(listing.source_id):
                        text.append("Source trust\n", style="#e3b7ba")
                        text.append(f"{trust}\n\n", style="bold #e2c99e" if trust == "Unverified" else "")
                    text.append("Funding / pay\n", style="#e3b7ba")
                    text.append(f"{listing.compensation}\n\n")
                    text.append("Apply by\n", style="#e3b7ba")
                    text.append(f"{deadline_text(listing)}\n\n")
                    text.append("Duration / start\n", style="#e3b7ba")
                    text.append(f"{listing.duration}\n\n")
                    text.append("Required documents\n", style="#e3b7ba")
                    text.append(listing.documents)
                    yield Static(text, id=f"comparison-{index}", classes="comparison-item")
            yield Button("Back to results", id="close-compare")

    def on_mount(self) -> None:
        self.action_focus_listing(0)

    def action_focus_listing(self, index: int) -> None:
        self.focused_listing = index
        for position, column in enumerate(self.query(".comparison-item")):
            column.set_class(position == index, "focused-listing")

    def action_choose(self, action: str) -> None:
        self.dismiss((action, self.listings[self.focused_listing]))

    @on(Button.Pressed, "#close-compare")
    def close_compare(self) -> None:
        self.dismiss()


class Track(ModalScreen[dict | None]):
    BINDINGS = [Binding("escape", "dismiss", "Cancel"), Binding("ctrl+s,ctrl+enter", "save", "Save", priority=True)]

    def __init__(self, listing: Listing, tracked: dict[str, str] | None) -> None:
        super().__init__()
        self.listing = listing
        self.tracked = tracked or {"stage": STAGES[1], "note": ""}

    def compose(self) -> ComposeResult:
        with VerticalScroll(classes="dialog", id="track-dialog"):
            yield Label("Track this opportunity", classes="dialog-title")
            yield Label(self.listing.title, markup=False)
            yield Label("Application stage", classes="section-title")
            yield RadioSet(*(RadioButton(stage_name(stage), value=stage == self.tracked["stage"]) for stage in STAGES))
            yield Label("Personal note · optional", classes="section-title")
            yield TextArea(self.tracked["note"], id="personal-note")
            if documents := documents_for(self.listing, self.tracked):
                yield Label("Application checklist", classes="section-title")
                yield SelectionList(*((Text(name), name, name in self.tracked.get("documents", [])) for name in documents),
                                    id="application-checklist")
            with Horizontal(classes="dialog-actions"):
                yield Button("Cancel", id="cancel-track")
                yield Button("Track application", id="save-track", variant="success")

    @on(Button.Pressed, "#save-track")
    def action_save(self) -> None:
        stage = self.query_one(RadioSet).pressed_button
        if stage is not None:
            value = next(stage_id for stage_id in STAGES if stage_name(stage_id) == str(stage.label))
            result = {"stage": value, "note": self.query_one(TextArea).text.strip()}
            checklist = self.query_one_optional("#application-checklist", SelectionList)
            if checklist is not None:
                result["documents"] = checklist.selected
            self.dismiss(result)

    @on(Button.Pressed, "#cancel-track")
    def cancel_track(self) -> None:
        self.dismiss(None)


class Discover(App[None]):
    live_catalog = LIVE_SOURCES
    CSS_PATH = "discover.tcss"
    ENABLE_COMMAND_PALETTE = False
    BINDINGS = [
        Binding("slash", "search", "Search"),
        Binding("c", "targets", "Edit targets", show=False),
        Binding("b", "bookmark", "Bookmark", show=False),
        Binding("s", "saved", "All / Saved", show=False),
        Binding("space", "select_compare", "Select for comparison", show=False),
        Binding("v", "compare", "Compare", show=False),
        Binding("a", "track", "Track"),
        Binding("n", "add_note", "Add note"),
        Binding("u", "undo_tracking", "Undo tracking", show=False),
        Binding("r", "crawl", "Refresh"),
        Binding("o", "open_original", "Open source", show=False),
        Binding("4", "sources", "Sources", show=False),
        Binding("2", "section(2)", "Applications", show=False),
        Binding("3", "section(3)", "Agenda", show=False),
        Binding("p", "pause_crawl", "Pause / resume", show=False),
        Binding("x", "toggle_filter('hide-expired')", "Hide expired", show=False),
        Binding("l", "toggle_filter('no-language-test')", "No language test", show=False),
        Binding("f", "toggle_filter('official-only')", "Official sources only", show=False),
        Binding("d", "track", "Edit checklist or note", show=False),
        Binding("escape", "clear_search", "Clear search", show=False),
        Binding("q", "quit", "Quit", show=False),
        SHORTCUTS,
    ]

    def __init__(self, state_path: Path = Path(".tabi/user.json"), *, live: bool = False) -> None:
        super().__init__()
        self.live = live
        self.state_path = state_path
        self.state_error = False
        self.countries = ({source.country for source in LIVE_SOURCES.values()} if live
                          else {listing.country for listing in LISTINGS})
        self.categories = set(CATEGORIES)
        self.listing_path = state_path.with_name("listings.json")
        self.listing_error = False
        self.source_last_success: dict[str, str] = {}
        self.visit_started = datetime.now(UTC).isoformat(timespec="microseconds")
        self.previous_visit = self.visit_started
        self.listings = self.restore_live_listings() if live else {listing.id: listing for listing in LISTINGS}
        self.bookmarks: set[str] = set()
        self.tracked: dict[str, dict] = {}
        self.compare_ids: list[str] = []
        self.tracking_undo: tuple[str, dict | None, bool] | None = None
        self.agenda_timezone = local_timezone()
        self.remember_targets = True
        self.restore_state()
        if live:
            self.migrate_rss_references()
            self.prune_listings()
        self.saved_only = False
        self.new_only = False
        self.rows: list[Listing] = []
        self.compact: bool | None = None
        self.opportunity_width = 0
        self.crawl_timer: Timer | None = None
        self.crawl_queue: list[str] = []
        self.crawl_finished = 0
        self.crawl_failed = 0
        self.crawl_new = 0
        self.crawl_stopping = False
        self.crawl_paused = False
        self.sources = dict(LIVE_SOURCES if live else DEMO_SOURCES)
        self.source_path = state_path.with_name("sources-live.json" if live else "sources.json")
        self.source_error = False
        self.source_health: dict[str, str] = {}
        self.source_errors: dict[str, str] = {}
        self.source_logs: deque[tuple[bool, str]] = deque(maxlen=40)
        self.source_undo: tuple[str, Source | None] | None = None
        self.crawlers = {key: SourceCrawler(key) for key in LIVE_FEEDS} if live else {}
        self.live_active: Event | None = None
        self.live_pause = Event()
        self.restore_sources()

    def restore_live_listings(self) -> dict[str, Listing]:
        try:
            cache_state = load_state(self.listing_path)
            records = cache_state.get("listings", [])
            if not isinstance(records, list):
                raise ValueError("Expected a listings array")
            listings = [Listing(**record) for record in records]
            for listing in listings:
                source = LIVE_SOURCES[listing.source_id] if listing.source_id in LIVE_FEEDS else None
                if (not isinstance(listing.url, str) or not openable(listing.source_id, listing.url)
                        or listing.country not in COUNTRIES or listing.category not in CATEGORIES
                        or (source is not None and (listing.country, listing.category) != (source.country, source.category))
                        or listing.availability not in (None, "Open", "Closed", "Check source")
                        or (listing.language_test_required is not None and not isinstance(listing.language_test_required, bool))
                        or (listing.deadline is not None and not isinstance(listing.deadline, str))
                        or not all(isinstance(field, str) for field in (
                            listing.id, listing.title, listing.organization, listing.location, listing.compensation,
                            listing.description, listing.duration, listing.documents))):
                    raise ValueError("Invalid cached listing")
                deadline_text(listing)
            cache = {}
            for listing in listings:
                if listing.source_id not in LIVE_FEEDS:
                    legacy_prefix = f"{listing.source_id}:"
                    if listing.id.startswith(legacy_prefix):
                        entry = listing.id[len(legacy_prefix):]
                        listing = replace(listing, id=rss_id_prefix(listing.source_id) + entry)
                cache[listing.id] = replace(listing, first_seen=observation_time(listing.first_seen),
                                            last_seen=observation_time(listing.last_seen), not_seen=listing.not_seen is True)
            successes = cache_state.get("source_last_success", {})
            if isinstance(successes, dict):
                for key, value in successes.items():
                    if isinstance(value, str):
                        try:
                            checked = datetime.fromisoformat(value)
                        except ValueError:
                            continue
                        self.source_last_success[key] = checked.isoformat(timespec="minutes")
            return cache
        except (OSError, TypeError, ValueError):
            self.listing_error = True
            return {}

    def migrate_rss_references(self) -> None:
        # The cache retains the entry ID, so an interrupted save can retry the preference migration.
        candidates: dict[str, list[str]] = {}
        for listing in self.listings.values():
            if listing.source_id in LIVE_FEEDS:
                continue
            prefix = rss_id_prefix(listing.source_id)
            if listing.id.startswith(prefix):
                old_id = f"{listing.source_id}:{listing.id[len(prefix):]}"
                if old_id in self.bookmarks:
                    candidates.setdefault(old_id, []).append(listing.id)
        for old_id, matches in candidates.items():
            if len(matches) != 1:
                continue
            new_id = matches[0]
            if old_id in self.tracked:
                if new_id in self.tracked and self.tracked[new_id] != self.tracked[old_id]:
                    continue
                self.tracked[new_id] = self.tracked.pop(old_id)
            self.bookmarks.remove(old_id)
            self.bookmarks.add(new_id)

    def prune_listings(self) -> None:
        protected = self.bookmarks | self.tracked.keys()
        untracked = 0
        remaining_bytes = UNTRACKED_CACHE_BYTES
        expired = []
        for key in reversed(self.listings):
            if key in protected:
                continue
            if untracked >= UNTRACKED_CACHE_LIMIT:
                expired.append(key)
                continue
            size = len(dumps(asdict(self.listings[key]), ensure_ascii=False, indent=2).encode("utf-8"))
            if size > remaining_bytes:
                expired.append(key)
                continue
            untracked += 1
            remaining_bytes -= size
        for key in expired:
            del self.listings[key]

    def restore_state(self) -> None:
        try:
            state = load_state(self.state_path)
            targets = state.get("live_targets", {}) if self.live else state
            if not isinstance(targets, dict):
                raise ValueError("Invalid crawl targets")
            countries = targets.get("countries", list(self.countries))
            categories = targets.get("categories", list(self.categories))
            bookmarks = state.get("bookmarks", [])
            tracked = state.get("tracked", {})
            remember = targets.get("remember_targets", True)
            if (not isinstance(remember, bool) or not isinstance(tracked, dict)
                    or not all(isinstance(items, list) and all(isinstance(item, str) for item in items)
                               for items in (countries, categories, bookmarks))
                    or not all(valid_tracking(key, item) for key, item in tracked.items())):
                raise ValueError("Invalid Discover preferences")
        except (OSError, ValueError):
            self.state_error = True
            return

        self.remember_targets = remember
        if self.live:
            self.previous_visit = observation_time(state.get("last_live_visit")) or self.visit_started
        try:
            self.agenda_timezone = ZoneInfo(state.get("agenda_timezone", self.agenda_timezone)).key
        except (ZoneInfoNotFoundError, TypeError, ValueError):
            pass
        if remember:
            self.countries = set(COUNTRIES).intersection(countries) or self.countries
            self.categories = set(CATEGORIES).intersection(categories) or self.categories
        fixtures = {listing.id: listing for listing in (*LISTINGS, *CRAWL_LISTINGS)}
        self.tracked = tracked
        self.bookmarks = set(bookmarks) | self.tracked.keys()
        if not self.live:
            self.listings.update((key, fixtures[key]) for key in self.bookmarks if key in fixtures)

    def persist(self) -> None:
        if self.state_error:
            self.notify("Preferences are unreadable. This change is session-only.", severity="error")
            return
        try:
            state = load_state(self.state_path)
            targets = {
                "countries": sorted(self.countries) if self.remember_targets else [],
                "categories": sorted(self.categories) if self.remember_targets else [],
                "remember_targets": self.remember_targets,
            }
            if self.live:
                state["live_targets"] = targets
                state["last_live_visit"] = self.visit_started
            else:
                state.update(targets)
            state.update(bookmarks=sorted(self.bookmarks), tracked=self.tracked, agenda_timezone=self.agenda_timezone)
            save_state(self.state_path, state)
        except (OSError, ValueError):
            self.notify("Could not save preferences. This change is session-only.", severity="error")

    def compose(self) -> ComposeResult:
        with Horizontal(id="masthead"):
            yield Label("旅  tabi", id="brand")
            yield Label("Global opportunities", id="masthead-title")
            yield Label("Live sources" if self.live else "Offline demo", id="demo-label")
        yield Navigation(1)
        with Horizontal(id="workspace"):
            with VerticalScroll(id="filters", classes="pane"):
                yield Label("Destinations", classes="section-title")
                yield Static(id="target-list", markup=False)
                yield Button("Edit targets  c", id="edit-targets")
                yield Label("Deadline", classes="section-title")
                yield Checkbox("Hide expired  x", compact=True, id="hide-expired")
                yield Checkbox("No language test  l", compact=True, id="no-language-test")
                yield Checkbox("Official only  f", compact=True, id="official-only")
                yield Label("Your applications", classes="section-title")
                yield Static(id="tracked-summary", markup=False)
                yield Label(f"Profile · {CRAWL_PROFILE_NAME}", classes="profile-name")
            with Vertical(id="results", classes="pane"):
                with Horizontal(id="result-views"):
                    yield Button("All", id="all-view", classes="active-view")
                    yield Button("Saved", id="saved-view")
                    yield Button("New", id="new-view", tooltip="New since last visit")
                    yield Button("Refresh listings", id="refresh-listings", variant="success")
                yield Static(id="refresh-scope", markup=False)
                yield Input(placeholder="Search title, organization, keyword…", id="search")
                yield DataTable(cursor_type="row", zebra_stripes=True, id="listings")
                with Vertical(id="empty"):
                    yield Static("No matching opportunities.", id="empty-message", markup=False)
                    yield Button("Clear search", id="clear-search", compact=True)
                    yield Button("View Sources", id="empty-sources", compact=True)
                yield Label(id="result-count")
            with Vertical(id="details", classes="pane"):
                yield Label("Selected opportunity", classes="section-title")
                with Horizontal(id="listing-actions"):
                    yield Button("Track", id="track-listing", compact=True)
                    yield Button("Save", id="save-listing", compact=True)
                    yield Button("Add note", id="note-listing", compact=True)
                with VerticalScroll(id="detail-content"):
                    yield Static(id="listing-details")
                yield Button("Open original listing", id="open-original", compact=True)
        with Vertical(id="crawl-status"):
            with Horizontal(id="crawl-overview"):
                yield Label("Live" if self.live else "Demo", id="crawl-label")
                yield ProgressBar(total=1, show_eta=False, id="crawl-meter")
                yield Static("Refresh listings to check matching sources.", id="crawl-progress", markup=False)
                yield Button("View Sources 4", id="crawl-sources", compact=True, classes="crawl-help")
        yield Footer(compact=True)

    def action_show_shortcuts(self) -> None:
        shortcuts: dict[str, list[str]] = {}
        for namespace, binding, enabled, _ in self.screen.active_bindings.values():
            if enabled and namespace in (self, self.screen) and not binding.system and binding != SHORTCUTS:
                shortcuts.setdefault(binding.tooltip or binding.description, []).append(self.get_key_display(binding))
        self.push_screen(ShortcutHelp([(" / ".join(keys), label) for label, keys in shortcuts.items()]))

    def on_mount(self) -> None:
        self.update_layout(self.size.width)
        self.update_targets()
        self.query_one("#crawl-sources", Button).display = False
        self.query_one(DataTable).focus()
        if self.state_error:
            self.notify("Could not read Discover preferences. Changes are session-only.", severity="error")
        elif self.live:
            self.persist()
        if self.listing_error:
            self.notify("Could not read the listing cache. It will be kept for recovery.", severity="error")
        now = datetime.now(ZoneInfo(self.agenda_timezone))
        if due := reminders_due(self.application_rows(), now):
            self.notify(f"{due} application reminder(s) due · press 3 for Agenda")

    def on_unmount(self) -> None:
        if self.live_active is not None:
            self.live_active.set()

    def on_resize(self, event: Resize) -> None:
        if self.query("#listings"):
            self.update_layout(event.size.width)

    def update_layout(self, width: int) -> None:
        compact = width < 120
        wide = width >= 132
        # Reserve space for the sidebars, panel spacing, and the remaining columns.
        opportunity_width = max(8, width - 14) if compact else width - (110 if wide else 104)
        screen = self.default_screen
        if (compact == self.compact and opportunity_width == self.opportunity_width
                and wide == screen.has_class("wide-discover")):
            return
        self.compact = compact
        self.opportunity_width = opportunity_width
        screen.set_class(compact, "compact")
        screen.set_class(wide, "wide-discover")
        self.refresh_results(rebuild_columns=True)

    def update_targets(self) -> None:
        # Only the chosen ones, so a longer country list does not push the filters off screen.
        destinations = [f"[x] {name}" for code, name in COUNTRIES.items() if code in self.countries]
        categories = [f"{'[x]' if code in self.categories else '[ ]'} {name}"
                      for code, name in CATEGORIES.items()]
        self.query_one("#target-list", Static).update(
            "\n".join([*destinations, "", "Opportunity types", *categories])
        )
        self.update_refresh_scope()

    def matches_source_targets(self, source: Source) -> bool:
        return source.country in self.countries and source.category in self.categories

    def matching_source_ids(self) -> list[str]:
        return [source.id for source in self.sources.values() if source.enabled and self.matches_source_targets(source)]

    def update_refresh_scope(self) -> None:
        def label(names, selected, noun):
            values = [name for key, name in names.items() if key in selected]
            return ", ".join(values) if len(values) < 3 else f"{len(values)} {noun}"

        countries = label(COUNTRIES, self.countries, "destinations")
        categories = label(CATEGORIES, self.categories, "types")
        count = len(self.matching_source_ids())
        self.default_screen.query_one("#refresh-scope", Static).update(
            f"{countries} · {categories} · {count} enabled {'source' if count == 1 else 'sources'}"
        )

    def matches_targets(self, listing: Listing) -> bool:
        return listing.country in self.countries and listing.category in self.categories

    def selected_listing(self) -> Listing | None:
        index = self.query_one(DataTable).cursor_row
        return self.rows[index] if 0 <= index < len(self.rows) else None

    def refresh_results(self, *, rebuild_columns: bool = False) -> None:
        table = self.query_one(DataTable)
        selected = self.selected_listing()
        hide_expired = self.query_one("#hide-expired", Checkbox).value
        no_test = self.query_one("#no-language-test", Checkbox).value
        official = self.query_one("#official-only", Checkbox).value
        today = date.today().isoformat()
        query = self.query_one("#search", Input).value.strip().casefold()
        self.rows = sorted(
            (listing for listing in map(self.application_listing, self.listings)
             if self.matches_targets(listing)
             and (not hide_expired or (listing.availability != "Closed" and (not listing.deadline or listing.deadline >= today)))
             and (not no_test or listing.language_test_required is False)
             and (not official or source_trust(listing.source_id) == "Official")
             and (not self.saved_only or listing.id in self.bookmarks)
             and (not self.new_only or self.is_new(listing))
             and query in f"{listing.title} {listing.organization} {listing.description}".casefold()),
            key=lambda listing: (listing.deadline is None, listing.deadline or ""),
        )
        table.clear(columns=rebuild_columns)
        if rebuild_columns:
            table.add_column("Type", width=4)
            table.add_column("Opportunity", width=self.opportunity_width)
            if not self.compact:
                table.add_column("Country", width=8)
                table.add_column("Deadline", width=9)
        selected_row = 0
        for index, listing in enumerate(self.rows):
            marker = "✓ " if listing.id in self.compare_ids else ""
            title = Text(marker + listing.title, overflow="ellipsis", no_wrap=True)
            status = "Not seen · " if listing.not_seen else "New · " if self.is_new(listing) else ""
            if source_trust(listing.source_id) == "Unverified":
                status = "Unverified · " + status
            title.append(f"\n{status}{listing.organization}", style="#b0bdb4")
            code = listing.category + ("*" if listing.id in self.bookmarks else "")
            cells = [code, title]
            if not self.compact:
                cells.extend([listing.country, deadline_text(listing, "%d %b %y")])
            table.add_row(*cells, height=2, key=listing.id)
            if selected and listing.id == selected.id:
                selected_row = index
        self.update_empty_results(query)
        self.query_one("#all-view", Button).set_class(not self.saved_only and not self.new_only, "active-view")
        saved_button = self.query_one("#saved-view", Button)
        saved_button.set_class(self.saved_only, "active-view")
        set_label(saved_button, f"Saved {len(self.bookmarks & self.listings.keys())}")
        self.query_one("#new-view", Button).set_class(self.new_only, "active-view")
        suffix = " · Enter for details" if self.rows else ""
        if self.new_only:
            suffix = " · Since last visit" + suffix
        if hide_expired or no_test or official:
            suffix = " · " + " · ".join(label for enabled, label in (
                (hide_expired, "Expired hidden"), (no_test, "No language test"),
                (official, "Official only")) if enabled)
        if self.compare_ids:
            suffix = f" · {len(self.compare_ids)}/2 selected · v compare"
        self.query_one("#result-count", Label).update(f"{len(self.rows)} matches{suffix}")
        table.move_cursor(row=selected_row)
        self.show_details()
        self.query_one("#tracked-summary", Static).update("\n".join(
            f"{stage_name(stage)}  {sum(item['stage'] == stage and not item.get('archived') for item in self.tracked.values())}"
            for stage in STAGES))

    def update_empty_results(self, query: str) -> None:
        screen = self.default_screen
        screen.query_one("#results").set_class(not self.rows, "no-results")
        missing_sources = not self.matching_source_ids()
        if query:
            message = "No listings match this search."
        elif self.saved_only:
            message = "No saved listings match your current targets and filters."
        elif missing_sources:
            message = "No enabled sources match your targets."
        elif self.crawl_queue:
            message = "Checking sources for listings…"
        elif self.new_only:
            message = "No new listings since your last visit."
        elif any(self.matches_targets(listing) for listing in self.listings.values()):
            message = "No listings match your filters."
        else:
            message = "No listings for these targets yet. Refresh to check for new listings."
        screen.query_one("#empty-message", Static).update(message)
        screen.query_one("#clear-search", Button).display = bool(query)
        screen.query_one("#empty-sources", Button).display = missing_sources and not query and not self.saved_only

    def is_new(self, listing: Listing) -> bool:
        return listing.first_seen is not None and listing.first_seen > self.previous_visit

    @on(DataTable.RowHighlighted, "#listings")
    def show_details(self) -> None:
        details = self.query_one_optional("#listing-details", Static)
        if details is None:
            return
        listing = self.selected_listing()
        content = (listing_details(listing, listing.id in self.bookmarks, self.tracked.get(listing.id))
                   if listing else "No listing selected.")
        details.update(content)
        self.query_one("#track-listing", Button).disabled = listing is None
        self.query_one("#note-listing", Button).disabled = listing is None
        saved = self.query_one("#save-listing", Button)
        saved.disabled = listing is None
        set_label(saved, "Saved" if listing and listing.id in self.bookmarks else "Save")
        self.query_one("#open-original", Button).display = bool(listing and listing.url and openable(listing.source_id, listing.url))

    @on(DataTable.RowSelected, "#listings")
    def open_details(self) -> None:
        if listing := self.selected_listing():
            self.open_listing_details(listing)

    def open_listing_details(self, listing: Listing) -> None:
        self.push_screen(Details(listing, listing.id in self.bookmarks, self.tracked.get(listing.id)))

    @on(Button.Pressed, "#open-original")
    def action_open_original(self) -> None:
        if listing := self.selected_listing():
            self.open_listing_url(listing)

    def open_listing_url(self, listing: Listing) -> None:
        if listing.url and listing_link(listing.source_id, listing.url):
            open_browser(listing.url)
        elif listing.url and rss_listing_link(listing.source_id, listing.url):
            self.open_feed_link(listing.url, listing.source_id)
        elif listing.url and listing.source_id == MANUAL_SOURCE:
            self.open_feed_link(listing.url, listing.url)
        else:
            self.notify("No original listing link is available.")

    def open_feed_link(self, url: str, source_url: str) -> None:
        if not public_url(url) or not public_url(source_url):
            return
        parts = urlsplit(url)
        host = parts.hostname
        source_host = urlsplit(source_url).hostname

        def confirm(choice: str | None) -> None:
            if choice != "Open in browser":
                return

            def check() -> None:
                try:
                    budget = RequestBudget(Event(), monotonic() + 5)
                    public_address(host, 443 if parts.scheme == "https" else 80, budget)
                except (CrawlError, OSError):
                    self.call_from_thread(self.notify, f"Could not verify {host} as a public host.", severity="error")
                else:
                    self.call_from_thread(open_browser, url)

            self.run_worker(check, thread=True)

        if host.rstrip(".") != source_host.rstrip("."):
            self.push_screen(Choose("Open external listing?", f"Feed: {source_host}\nDestination: {host}",
                                    ("Stay in Tabi", "Open in browser")), confirm)
        else:
            confirm("Open in browser")

    @on(Input.Changed, "#search")
    def search_changed(self) -> None:
        self.refresh_results()

    @on(Input.Submitted, "#search")
    def focus_results(self) -> None:
        self.query_one(DataTable).focus()

    def action_search(self) -> None:
        self.query_one("#search", Input).focus()

    @on(Button.Pressed, "#clear-search")
    def action_clear_search(self) -> None:
        self.query_one("#search", Input).value = ""
        self.focus_results()

    @on(Button.Pressed, "#edit-targets")
    def action_targets(self) -> None:
        self.push_screen(TargetPicker(self.countries, self.categories, self.remember_targets, self.sources.values()),
                         self.apply_targets)

    @on(Checkbox.Changed, "#hide-expired, #no-language-test, #official-only")
    def filter_changed(self) -> None:
        self.refresh_results()

    def action_toggle_filter(self, id: str) -> None:
        checkbox = self.query_one(f"#{id}", Checkbox)
        checkbox.value = not checkbox.value

    def apply_targets(self, targets: tuple[set[str], set[str], bool] | None) -> None:
        if targets is not None:
            self.countries, self.categories, self.remember_targets = targets
            self.compare_ids.clear()
            self.persist()
            self.update_targets()
            self.refresh_results()
            self.start_target_refresh(restart=True)

    @on(Button.Pressed, "#all-view, #saved-view, #new-view")
    def select_view(self, event: Button.Pressed) -> None:
        self.saved_only = event.button.id == "saved-view"
        self.new_only = event.button.id == "new-view"
        self.refresh_results()

    def action_saved(self) -> None:
        self.saved_only = not self.saved_only
        self.new_only = False
        self.refresh_results()

    @on(Button.Pressed, "#save-listing")
    def action_bookmark(self) -> None:
        if listing := self.selected_listing():
            if listing.id in self.tracked:
                self.notify("This listing is bookmarked with its tracked application.")
                return
            self.bookmarks.symmetric_difference_update({listing.id})
            self.persist()
            self.refresh_results()

    def action_select_compare(self) -> None:
        if not isinstance(self.focused, DataTable) or not (listing := self.selected_listing()):
            return
        if listing.id in self.compare_ids:
            self.compare_ids.remove(listing.id)
        elif len(self.compare_ids) < 2:
            self.compare_ids.append(listing.id)
        else:
            self.notify("Deselect one listing before choosing another.")
        self.refresh_results()

    def action_compare(self) -> None:
        if len(self.compare_ids) == 2:
            self.push_screen(Compare([self.application_listing(key) for key in self.compare_ids]), self.finish_comparison)
        else:
            self.notify("Select two listings with Space to compare them.")

    def finish_comparison(self, choice: tuple[str, Listing] | None) -> None:
        if choice is not None:
            action, listing = choice
            if action == "details":
                if listing.url and openable(listing.source_id, listing.url):
                    self.open_listing_url(listing)
                else:
                    self.open_listing_details(listing)
            else:
                self.bookmarks.add(listing.id)
                self.persist()
                self.refresh_results()

    @on(Button.Pressed, "#track-listing")
    def action_track(self) -> None:
        if listing := self.selected_listing():
            self.track_listing(listing)

    def track_listing(self, listing: Listing) -> None:
        def save_tracking(tracked: dict | None) -> None:
            if tracked is not None:
                self.update_tracking(listing.id, tracked, "Application updated" if listing.id in self.tracked else None)

        self.push_screen(Track(listing, self.tracked.get(listing.id)), save_tracking)

    @on(Button.Pressed, "#note-listing")
    def action_add_note(self) -> None:
        if listing := self.selected_listing():
            self.add_listing_note(listing)

    def add_listing_note(self, listing: Listing) -> None:
        context = listing.title
        if listing.id not in self.tracked:
            context += "\nSaving this note will add the listing to Preparing Docs in Applications."

        def save(note: str | None) -> None:
            if note is None:
                return
            tracked = self.tracked.get(listing.id)
            notes = notes_for(tracked) if tracked else []
            notes.append(note)
            changes = {"note": notes[0], "extra_notes": notes[1:]}
            if tracked is None:
                changes["stage"] = STAGES[1]
            self.update_tracking(listing.id, changes, "Personal note added")
            if isinstance(self.screen, Details) and self.screen.listing.id == listing.id:
                self.screen.query_one("#details-content", Static).update(
                    listing_details(listing, True, self.tracked[listing.id])
                )

        self.push_screen(EditValue("Add a personal note", context, multiline=True), save)

    def application_listing(self, key: str) -> Listing | None:
        tracked = self.tracked.get(key, {})
        fields = tracked.get("manual_listing")
        listing = manual_listing(key, fields) if fields is not None else self.listings.get(key)
        # Keep the user's date out of the listing cache, which each refresh replaces.
        return replace(listing, deadline=tracked["deadline"]) if listing and tracked.get("deadline") else listing

    def application_rows(self):
        for key, tracked in self.tracked.items():
            if listing := self.application_listing(key):
                yield listing, tracked

    def update_tracking(self, key: str, changes: dict, activity: str | None = None) -> None:
        previous = self.tracked.get(key)
        updated = (previous or {}) | changes
        if previous == updated:
            return
        self.tracking_undo = (key, previous, key in self.bookmarks)
        if activity:
            entry = f"{datetime.now().astimezone():%d %b %H:%M %Z}  {activity}"
            updated["activity"] = [entry, *updated.get("activity", [])][:20]
        self.tracked[key] = updated
        self.bookmarks.add(key)
        self.notify(f"{activity or 'Application tracked'} · Undo available")
        self.persist()
        self.refresh_results()
        if isinstance(self.screen, Applications):
            self.screen.update_rows()

    def action_undo_tracking(self) -> None:
        if self.tracking_undo is None:
            return
        key, previous, was_saved = self.tracking_undo
        self.tracking_undo = None
        if previous is None:
            self.tracked.pop(key)
        else:
            self.tracked[key] = previous
        if not was_saved:
            self.bookmarks.discard(key)
        self.persist()
        self.refresh_results()
        if isinstance(self.screen, Applications):
            self.screen.update_rows()
        self.notify("Tracking change undone.")

    def restore_sources(self) -> None:
        try:
            state = load_state(self.source_path)
            records = state.get("sources")
            if records is None:
                return
            if not isinstance(records, list):
                raise ValueError("Expected a source list")
            sources = [Source(**record) for record in records]
            if not all(isinstance(source.id, str) and isinstance(source.name, str)
                       and isinstance(source.enabled, bool) and isinstance(source.url, str)
                       and source_url(source.url) == source.url and source.country in COUNTRIES
                       and source.category in CATEGORIES for source in sources):
                raise ValueError("Invalid source configuration")
            restored = {source.id: source for source in sources}
            if len(restored) != len(sources):
                raise ValueError("Duplicate source IDs")
            if self.live:
                previous_catalog = state.get("catalog", [GRANTS_ID])
                if not isinstance(previous_catalog, list) or not all(isinstance(key, str) for key in previous_catalog):
                    raise ValueError("Invalid live source catalog")
                for key, source in LIVE_SOURCES.items():
                    if key in restored:
                        if key not in LIVE_FEEDS:
                            continue  # Keep the country and category the user chose for this feed.
                        restored[key] = replace(source, enabled=restored[key].enabled)
                    elif key not in previous_catalog:
                        restored[key] = source
            self.sources = restored
        except (OSError, TypeError, ValueError):
            self.source_error = True
            self.source_logs.append((True, "Source settings are unreadable. Changes are session-only."))

    def action_sources(self) -> None:
        self.show_section(4)

    def action_section(self, number: int) -> None:
        self.show_section(number)

    def show_section(self, number: int, *, selection: str | None = None) -> None:
        if number == 1:
            if self.screen is not self.default_screen:
                self.pop_screen()
            return
        screen = Sources() if number == 4 else Applications(agenda=number == 3, selection=selection)
        if self.screen is self.default_screen:
            self.push_screen(screen)
        elif not (isinstance(self.screen, Sources) and number == 4
                  or isinstance(self.screen, Applications) and self.screen.agenda == (number == 3) and number in (2, 3)):
            self.switch_screen(screen)

    def log_source(self, message: str, *, error: bool = False) -> None:
        status = "ERROR" if error else "INFO"
        self.source_logs.append((error, f"{datetime.now():%H:%M:%S}  {status}  {message}"))
        if isinstance(self.screen, Sources) and self.screen.is_mounted:
            self.screen.update_sources()

    def change_source(self, key: str, source: Source | None, message: str, *, record_undo: bool = True) -> None:
        previous = self.sources.get(key)
        if record_undo:
            restored = replace(previous, enabled=False) if previous is not None and source is None else previous
            self.source_undo = (key, restored)
        if source is None:
            self.sources.pop(key, None)
        else:
            self.sources[key] = source
        if (source is None or not source.enabled) and key in self.crawl_queue:
            if self.live_active is not None and key == self.crawl_queue[0]:
                self.live_active.set()
            self.crawl_queue.remove(key)
            if not self.crawl_queue:
                self.stop_crawl()
        self.update_refresh_scope()
        query = self.default_screen.query_one("#search", Input).value.strip()
        self.update_empty_results(query)
        self.log_source(f"{message} · {(source or previous).name}")
        if self.source_error:
            self.notify("Source settings are unreadable. This change is session-only.", severity="error")
            return
        try:
            state = {"sources": [asdict(item) for item in self.sources.values()]}
            if self.live:
                state["catalog"] = list(LIVE_SOURCES)
            save_state(self.source_path, state)
        except OSError:
            self.log_source("Could not persist sources. This change is session-only.", error=True)

    def undo_source(self) -> None:
        if self.source_undo is not None:
            key, previous = self.source_undo
            self.source_undo = None
            self.change_source(key, previous, "Source change undone", record_undo=False)

    @on(Button.Pressed, "#refresh-listings")
    def action_crawl(self) -> None:
        if self.crawl_queue:
            self.notify("Refresh in progress." if not self.crawl_paused else "Refresh paused. Press p to resume.")
            return
        self.start_target_refresh()

    def start_target_refresh(self, *, restart: bool = False) -> None:
        if restart:
            if self.live_active is not None:
                self.live_active.set()
            if self.crawl_timer is not None:
                self.crawl_timer.stop()
                self.crawl_timer = None
            self.crawl_queue.clear()
            self.crawl_paused = False
            self.live_pause.clear()
        matching = self.matching_source_ids()
        if matching:
            self.queue_sources(matching)
        else:
            self.crawl_finished = self.crawl_failed = self.crawl_new = 0
            self.crawl_stopping = False
            self.update_crawl_status("No enabled sources match your targets.", show_sources=True)
            self.log_source("No enabled sources match the Discover targets")

    def queue_sources(self, ids: list[str]) -> None:
        queued = [key for key in dict.fromkeys(ids) if self.sources[key].enabled and key not in self.crawl_queue]
        if self.live:
            for key in queued:
                if key not in self.crawlers:
                    source = self.sources[key]
                    if key == source.url and public_url(source.url):
                        self.crawlers[key] = RSSCrawler(source)
                    else:
                        self.source_health[key] = "Unsupported"
                        message = f"{source.name} · Live adapter unavailable"
                        self.source_errors[key] = message
                        self.log_source(message, error=True)
            queued = [key for key in queued if key in self.crawlers]
        if not queued:
            self.notify("No additional enabled sources to check.")
            self.log_source("No additional enabled sources to queue.")
            return
        if not self.crawl_queue:
            self.crawl_finished = self.crawl_failed = self.crawl_new = 0
        self.crawl_stopping = False
        self.crawl_queue.extend(queued)
        mode = "live" if self.live else "demo"
        self.update_crawl_status(f"Queued {len(queued)} {mode} sources.")
        self.log_source(f"Queued {len(queued)} {mode} sources")
        self.schedule_crawl()

    @on(Button.Pressed, "#empty-sources, #crawl-sources")
    def open_crawl_sources(self) -> None:
        self.show_section(4)

    def update_crawl_status(self, message: str, *, show_sources: bool = False) -> None:
        screen = self.default_screen
        total = self.crawl_finished + len(self.crawl_queue)
        mode = "Live" if self.live else "Demo"
        label = f"{mode} {self.crawl_finished}/{total}" if total else mode
        screen.query_one("#crawl-label", Label).update(label)
        screen.query_one("#crawl-meter", ProgressBar).update(total=total or 1, progress=self.crawl_finished)
        screen.query_one("#crawl-progress", Static).update(message)
        screen.query_one("#crawl-sources", Button).display = show_sources
        set_label(
            screen.query_one("#refresh-listings", Button),
            "Refresh paused" if self.crawl_paused else "Refreshing…" if self.crawl_queue else "Refresh listings"
        )
        self.update_empty_results(screen.query_one("#search", Input).value.strip())

    def finish_crawl_step(self, source_id: str, *, failed: bool, new: int, message: str) -> None:
        if failed:
            self.crawl_failed += 1
            self.source_errors[source_id] = message
        else:
            self.crawl_new += new
            self.source_errors.pop(source_id, None)
        self.log_source(message, error=failed)
        if self.crawl_queue:
            self.update_crawl_status(f"Checking {self.sources[self.crawl_queue[0]].name}…")
            return
        checked = self.crawl_finished - self.crawl_failed
        if self.crawl_failed:
            if checked == 0:
                cached = any(self.matches_targets(item) for item in self.listings.values())
                message = "Couldn’t refresh · " + ("Showing saved results" if cached else "No saved results")
            else:
                message = f"{checked} of {self.crawl_finished} checked · {self.crawl_new} new · {self.crawl_failed} failed"
        elif self.crawl_stopping:
            message = f"Stopped · {checked} checked · {self.crawl_new} new"
        else:
            unit = "listing" if self.crawl_new == 1 else "listings"
            message = (f"{checked} checked · {self.crawl_new} new {unit}" if self.crawl_new
                       else "Up to date · No new listings")
        self.update_crawl_status(message, show_sources=bool(self.crawl_failed))

    def schedule_crawl(self) -> None:
        if not self.crawl_queue or self.crawl_paused:
            return
        if self.live:
            if self.live_active is None:
                self.start_live_crawl()
        elif self.crawl_timer is None:
            self.crawl_timer = self.set_timer(0.35, self.finish_source)

    def start_live_crawl(self) -> None:
        source_id = self.crawl_queue[0]
        crawler = self.crawlers[source_id]
        if isinstance(crawler, RSSCrawler):
            crawler.source = self.sources[source_id]
        name = self.sources[source_id].name
        self.update_crawl_status(f"Checking {name}…")
        cancelled = self.live_active = Event()
        self.log_source(f"{name} · fetching public results")

        def fetch() -> None:
            listings: list[Listing] = []
            error = None
            try:
                listings = crawler.crawl(cancelled, self.live_pause)
            except CrawlCancelled:
                pass
            except CrawlError as failure:
                error = failure
            except Exception as failure:
                error = CrawlError("Crawl error", f"Unexpected {type(failure).__name__}")
            self.post_message(LiveCrawlFinished(source_id, cancelled, listings, error))

        self.run_worker(fetch, thread=True)

    @on(LiveCrawlFinished)
    def finish_live_crawl(self, event: LiveCrawlFinished) -> None:
        if event.cancelled is not self.live_active:
            return
        self.live_active = None
        if event.cancelled.is_set():
            self.schedule_crawl()
            return
        self.crawl_queue.pop(0)
        self.crawl_finished += 1
        source_id = event.source_id
        name = self.sources[source_id].name
        new = 0
        if event.error is not None:
            self.source_health[source_id] = event.error.status
            message = f"{name} · {event.error} · cached listings kept"
        else:
            new = self.merge_listings(source_id, event.listings)
            self.prune_listings()
            self.compare_ids = [key for key in self.compare_ids if key in self.listings]
            self.source_health[source_id] = "Live OK"
            self.source_last_success[source_id] = datetime.now().isoformat(timespec="minutes")
            message = f"{name} · {len(event.listings)} seen · {new} new"
            if self.listing_error:
                self.log_source("Listing cache is unreadable. Results are session-only.", error=True)
            else:
                try:
                    save_state(self.listing_path, {"listings": [asdict(item) for item in self.listings.values()],
                                                   "source_last_success": self.source_last_success})
                except OSError:
                    self.log_source("Could not save the listing cache. Results are session-only.", error=True)
        self.refresh_results()
        self.finish_crawl_step(source_id, failed=event.error is not None, new=new, message=message)
        if isinstance(self.screen, Applications):
            self.screen.update_rows()
        self.schedule_crawl()

    def merge_listings(self, source_id: str, batch: list[Listing]) -> int:
        seen = {listing.id: listing for listing in batch}
        stamp = datetime.now(UTC).isoformat(timespec="microseconds")
        if self.live:
            for key, listing in self.listings.items():
                if listing.source_id == source_id and key not in seen and not listing.not_seen:
                    self.listings[key] = replace(listing, not_seen=True)
        new = 0
        for key, listing in seen.items():
            previous = self.listings.pop(key, None)
            new += previous is None
            self.listings[key] = replace(listing, first_seen=previous.first_seen if previous else stamp,
                                         last_seen=stamp, not_seen=False)
        return new

    def finish_source(self) -> None:
        self.crawl_timer = None
        if not self.crawl_queue or self.crawl_paused:
            return
        key = self.crawl_queue.pop(0)
        source = self.sources[key]
        batch = FIXTURE_BATCHES.get(key, [])
        failed = key == "Rhein Institute:DE:SCH"
        new = 0
        if failed:
            self.source_health[key] = "Parsing error"
            message = f"{source.name} · demo parsing error · stored listings kept"
        else:
            new = self.merge_listings(key, batch)
            self.source_health[key] = "Demo OK" if batch else "No demo data"
            self.source_last_success[key] = datetime.now().isoformat(timespec="minutes")
            message = f"{source.name} · {new} new" if batch else f"{source.name} · no demo feed data"
        self.crawl_finished += 1
        self.refresh_results()
        self.finish_crawl_step(key, failed=failed, new=new, message=message)
        if isinstance(self.screen, Applications):
            self.screen.update_rows()
        self.schedule_crawl()

    def action_pause_crawl(self) -> None:
        if not self.crawl_queue:
            return
        self.crawl_paused = not self.crawl_paused
        if self.crawl_paused:
            self.live_pause.set()
        else:
            self.live_pause.clear()
        if self.crawl_timer is not None:
            self.crawl_timer.stop()
            self.crawl_timer = None
        message = "Crawl paused" if self.crawl_paused else "Crawl resumed"
        self.update_crawl_status(message)
        self.log_source(message)
        self.schedule_crawl()

    def stop_crawl(self) -> None:
        active_live = self.live_active is not None and not self.live_active.is_set()
        if (active_live or self.crawl_timer is not None) and self.crawl_queue:
            del self.crawl_queue[1:]
            self.crawl_stopping = True
            if active_live:
                self.crawl_paused = False
                self.live_pause.clear()
            message = "Stopping after the current source"
        else:
            if self.crawl_timer is not None:
                self.crawl_timer.stop()
                self.crawl_timer = None
            self.crawl_queue.clear()
            self.crawl_paused = False
            self.live_pause.clear()
            message = "Crawl stopped"
        self.update_crawl_status(message)
        self.log_source(message)
