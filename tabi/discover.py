from collections import deque
from dataclasses import asdict, replace
from datetime import date, datetime
from pathlib import Path
from threading import Event
from webbrowser import open as open_browser

from rich.text import Text
from textual import on
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.events import Resize
from textual.message import Message
from textual.screen import ModalScreen
from textual.timer import Timer
from textual.widgets import Button, Checkbox, DataTable, Footer, Input, Label, RadioButton, RadioSet, SelectionList, Static, TextArea

from .crawler import GRANTS_ID, LIVE_FEEDS, CrawlCancelled, CrawlError, SourceCrawler, listing_link
from .fixtures import CATEGORIES, COUNTRIES, CRAWL_LISTINGS, LISTINGS, Listing
from .sources import DEMO_SOURCES, FIXTURE_BATCHES, Source, Sources, source_url
from .state import load_state, save_state


STAGES = ("Saved", "Preparing Docs")
LIVE_SOURCES = {key: Source(key, feed.name, feed.origin + feed.entries[0], feed.country, feed.category)
                for key, feed in LIVE_FEEDS.items()}


def deadline_text(listing: Listing, pattern: str = "%d %b %Y") -> str:
    return date.fromisoformat(listing.deadline).strftime(pattern) if listing.deadline else "Unknown"


class LiveCrawlFinished(Message):
    def __init__(self, source_id: str, cancelled: Event, listings: list[Listing], error: CrawlError | None) -> None:
        super().__init__()
        self.source_id = source_id
        self.cancelled = cancelled
        self.listings = listings
        self.error = error


def listing_details(listing: Listing, saved: bool, tracked: dict[str, str] | None = None) -> Text:
    heading = f"{CATEGORIES[listing.category]}  ·  Saved" if saved else CATEGORIES[listing.category]
    if listing.availability:
        heading += f"  ·  Applications: {listing.availability}"
    text = Text(heading, style="#e3b7ba")
    text.append(f"\n\n{listing.title}\n", style="bold #efe7da")
    text.append(f"{listing.organization}\n{listing.location}\n\n", style="#b0bdb4")
    text.append("Apply by\n", style="#b0bdb4")
    text.append(f"{deadline_text(listing)}\n\n")
    text.append("Funding / pay\n", style="#e3b7ba")
    text.append(f"{listing.compensation}\n\n", style="bold #c4d8af")
    text.append(listing.description)
    if listing.url and listing.source_id in LIVE_FEEDS:
        text.append(f"\n\nSource: {LIVE_FEEDS[listing.source_id].name} · o opens listing", style="#b0bdb4")
    if tracked:
        text.append(f"\n\nApplication · {tracked['stage']}", style="bold #c4d8af")
        if tracked["note"]:
            text.append("\nPersonal note\n", style="#e3b7ba")
            text.append(tracked["note"])
    return text


class TargetPicker(ModalScreen[tuple[set[str], set[str], bool] | None]):
    BINDINGS = [
        Binding("escape", "cancel", "Cancel"),
        Binding("enter", "apply", "Save & crawl", priority=True),
    ]

    def __init__(self, countries: set[str], categories: set[str], remember: bool) -> None:
        super().__init__()
        self.countries = countries
        self.categories = categories
        self.remember = remember

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="target-dialog", classes="dialog"):
            yield Label("Where to next?", classes="dialog-title")
            yield Label("Space toggles a target. Tab moves between panes.")
            with Horizontal(id="target-options"):
                with Vertical():
                    yield Label("Countries", classes="section-title")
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
        countries = self.query_one("#countries", SelectionList).selected
        categories = self.query_one("#categories", SelectionList).selected
        apply = self.query_one("#apply-targets", Button)
        apply.disabled = not countries or not categories
        summary = "Select at least one country and one type."
        if not apply.disabled:
            summary = f"{len(countries)} selected destinations · {len(categories)} selected types"
        self.query_one("#target-summary", Static).update(summary)

    def action_cancel(self) -> None:
        self.dismiss(None)

    def action_apply(self) -> None:
        if self.focused is self.query_one("#cancel-targets", Button):
            self.action_cancel()
            return
        countries = set(self.query_one("#countries", SelectionList).selected)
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
    BINDINGS = [Binding("escape", "dismiss", "Back"), Binding("o", "open_original", "Open source")]

    def __init__(self, listing: Listing, saved: bool, tracked: dict[str, str] | None) -> None:
        super().__init__()
        self.url = listing.url
        self.source_id = listing.source_id
        self.content = listing_details(listing, saved, tracked)

    def compose(self) -> ComposeResult:
        with VerticalScroll(classes="dialog", id="detail-dialog"):
            yield Static(self.content)
            yield Button("Back to results", id="close-details")

    @on(Button.Pressed, "#close-details")
    def close_details(self) -> None:
        self.dismiss()

    def action_open_original(self) -> None:
        if self.url and listing_link(self.source_id, self.url):
            open_browser(self.url)


class Compare(ModalScreen[tuple[str, Listing] | None]):
    BINDINGS = [
        Binding("1", "focus_listing(0)", "First"), Binding("2", "focus_listing(1)", "Second"),
        Binding("b", "choose('save')", "Save focused"), Binding("o", "choose('details')", "Details"),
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


class Track(ModalScreen[dict[str, str] | None]):
    BINDINGS = [Binding("escape", "dismiss", "Cancel"), Binding("ctrl+s", "save", "Save", priority=True)]

    def __init__(self, listing: Listing, tracked: dict[str, str] | None) -> None:
        super().__init__()
        self.listing = listing
        self.tracked = tracked or {"stage": STAGES[1], "note": ""}

    def compose(self) -> ComposeResult:
        with VerticalScroll(classes="dialog", id="track-dialog"):
            yield Label("Track this opportunity", classes="dialog-title")
            yield Label(self.listing.title, markup=False)
            yield Label("Application stage", classes="section-title")
            yield RadioSet(*(RadioButton(stage, value=stage == self.tracked["stage"]) for stage in STAGES))
            yield Label("Personal note · optional", classes="section-title")
            yield TextArea(self.tracked["note"], id="personal-note")
            with Horizontal(classes="dialog-actions"):
                yield Button("Cancel", id="cancel-track")
                yield Button("Save  Ctrl+S", id="save-track", variant="success")

    @on(Button.Pressed, "#save-track")
    def action_save(self) -> None:
        stage = self.query_one(RadioSet).pressed_button
        if stage is not None:
            self.dismiss({"stage": str(stage.label), "note": self.query_one(TextArea).text.strip()})

    @on(Button.Pressed, "#cancel-track")
    def cancel_track(self) -> None:
        self.dismiss(None)


class Discover(App[None]):
    CSS_PATH = "discover.tcss"
    ENABLE_COMMAND_PALETTE = False
    BINDINGS = [
        Binding("slash", "search", "Search"),
        Binding("c", "targets", "Targets"),
        Binding("b", "bookmark", "Bookmark"),
        Binding("s", "saved", "All / Saved"),
        Binding("space", "select_compare", "Select"),
        Binding("v", "compare", "Compare"),
        Binding("a", "track", "Track / note"),
        Binding("u", "undo_tracking", "Undo tracking", show=False),
        Binding("r", "crawl", "Crawl"),
        Binding("o", "open_original", "Open source", show=False),
        Binding("4", "sources", "Sources"),
        Binding("escape", "clear_search", "Clear search", show=False),
        Binding("q", "quit", "Quit"),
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
        self.listings = self.restore_live_listings() if live else {listing.id: listing for listing in LISTINGS}
        self.bookmarks: set[str] = set()
        self.tracked: dict[str, dict[str, str]] = {}
        self.compare_ids: list[str] = []
        self.tracking_undo: tuple[str, dict[str, str] | None, bool] | None = None
        self.remember_targets = True
        self.restore_state()
        self.saved_only = False
        self.rows: list[Listing] = []
        self.compact: bool | None = None
        self.crawl_timer: Timer | None = None
        self.crawl_queue: list[str] = []
        self.crawl_finished = 0
        self.crawl_paused = False
        self.sources = dict(LIVE_SOURCES if live else DEMO_SOURCES)
        self.source_path = state_path.with_name("sources-live.json" if live else "sources.json")
        self.source_error = False
        self.source_health: dict[str, str] = {}
        self.source_last_run: dict[str, str] = {}
        self.source_logs: deque[tuple[bool, str]] = deque(maxlen=40)
        self.source_undo: tuple[str, Source | None] | None = None
        self.crawlers = {key: SourceCrawler(key) for key in LIVE_FEEDS} if live else {}
        self.live_active: Event | None = None
        self.live_pause = Event()
        self.restore_sources()

    def restore_live_listings(self) -> dict[str, Listing]:
        try:
            records = load_state(self.listing_path).get("listings", [])
            if not isinstance(records, list):
                raise ValueError("Expected a listings array")
            listings = [Listing(**record) for record in records]
            for listing in listings:
                source = LIVE_SOURCES.get(listing.source_id)
                if (source is None or not isinstance(listing.url, str) or not listing_link(source.id, listing.url)
                        or listing.country != source.country or listing.category != source.category
                        or listing.availability not in (None, "Open", "Closed", "Check source")
                        or (listing.deadline is not None and not isinstance(listing.deadline, str))
                        or not all(isinstance(field, str) for field in (
                            listing.id, listing.title, listing.organization, listing.location, listing.compensation,
                            listing.description, listing.duration, listing.documents))):
                    raise ValueError("Invalid cached listing")
                deadline_text(listing)
            return {listing.id: listing for listing in listings}
        except (OSError, TypeError, ValueError):
            self.listing_error = True
            return {}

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
                    or not all(isinstance(item, dict) and item.get("stage") in STAGES
                               and isinstance(item.get("note"), str) for item in tracked.values())):
                raise ValueError("Invalid Discover preferences")
        except (OSError, ValueError):
            self.state_error = True
            return

        self.remember_targets = remember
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
            else:
                state.update(targets)
            state.update(bookmarks=sorted(self.bookmarks), tracked=self.tracked)
            save_state(self.state_path, state)
        except (OSError, ValueError):
            self.notify("Could not save preferences. This change is session-only.", severity="error")

    def compose(self) -> ComposeResult:
        with Horizontal(id="masthead"):
            yield Label("旅  tabi", id="brand")
            yield Label("Global opportunities", id="masthead-title")
            yield Label("Live sources" if self.live else "Offline demo", id="demo-label")
        with Horizontal(id="navigation"):
            yield Label("[1] Discover", markup=False)
            yield Button(Text("[4] Sources"), id="open-sources", compact=True)
        with Horizontal(id="workspace"):
            with VerticalScroll(id="filters", classes="pane"):
                yield Label("Destinations", classes="section-title")
                yield Static(id="target-list", markup=False)
                yield Button("Edit targets  c", id="edit-targets")
            with Vertical(id="results", classes="pane"):
                with Horizontal(id="result-views"):
                    yield Button("All", id="all-view", classes="active-view")
                    yield Button("Saved", id="saved-view")
                yield Input(placeholder="Search title, organization, keyword…", id="search")
                yield DataTable(cursor_type="row", zebra_stripes=True, id="listings")
                yield Static("No matching opportunities.", id="empty")
                yield Label(id="result-count")
            with VerticalScroll(id="details", classes="pane"):
                yield Label("Selected opportunity", classes="section-title")
                yield Static(id="listing-details")
        with Horizontal(id="crawl-status"):
            yield Label("Live ready" if self.live else "Demo ready", id="crawl-label")
            yield Static("Press r to crawl matching sources." if self.live else "Press r to run a simulated crawl.",
                         id="crawl-progress", markup=False)
        yield Footer()

    def on_mount(self) -> None:
        self.update_layout(self.size.width)
        self.update_targets()
        self.query_one(DataTable).focus()
        if self.state_error:
            self.notify("Could not read Discover preferences. Changes are session-only.", severity="error")
        if self.listing_error:
            self.notify("Could not read the listing cache. It will be kept for recovery.", severity="error")

    def on_unmount(self) -> None:
        if self.live_active is not None:
            self.live_active.set()

    def on_resize(self, event: Resize) -> None:
        if self.query("#listings"):
            self.update_layout(event.size.width)

    def update_layout(self, width: int) -> None:
        compact = width < 120
        if compact == self.compact:
            return
        self.compact = compact
        self.default_screen.set_class(compact, "compact")
        self.refresh_results(rebuild_columns=True)

    def update_targets(self) -> None:
        destinations = [f"{'[x]' if code in self.countries else '[ ]'} {name}"
                        for code, name in COUNTRIES.items()]
        categories = [f"{'[x]' if code in self.categories else '[ ]'} {name}"
                      for code, name in CATEGORIES.items()]
        self.query_one("#target-list", Static).update(
            "\n".join([*destinations, "", "Opportunity types", *categories])
        )

    def matches_targets(self, listing: Listing) -> bool:
        return listing.country in self.countries and listing.category in self.categories

    def selected_listing(self) -> Listing | None:
        index = self.query_one(DataTable).cursor_row
        return self.rows[index] if 0 <= index < len(self.rows) else None

    def refresh_results(self, *, rebuild_columns: bool = False) -> None:
        table = self.query_one(DataTable)
        selected = self.selected_listing()
        query = self.query_one("#search", Input).value.strip().casefold()
        self.rows = sorted(
            (listing for listing in self.listings.values()
             if self.matches_targets(listing)
             and (not self.saved_only or listing.id in self.bookmarks)
             and query in f"{listing.title} {listing.organization} {listing.description}".casefold()),
            key=lambda listing: (listing.deadline is None, listing.deadline or ""),
        )
        table.clear(columns=rebuild_columns)
        if rebuild_columns:
            table.add_column("Type", width=4)
            table.add_column("Opportunity", width=27 if self.compact else 29)
            if not self.compact:
                table.add_column("Country", width=8)
                table.add_column("Deadline", width=9)
        selected_row = 0
        for index, listing in enumerate(self.rows):
            marker = "✓ " if listing.id in self.compare_ids else ""
            title = Text(marker + listing.title, overflow="ellipsis", no_wrap=True)
            title.append(f"\n{listing.organization}", style="#b0bdb4")
            code = listing.category + ("*" if listing.id in self.bookmarks else "")
            cells = [code, title]
            if not self.compact:
                cells.extend([listing.country, deadline_text(listing, "%d %b %y")])
            table.add_row(*cells, height=2, key=listing.id)
            if selected and listing.id == selected.id:
                selected_row = index
        self.query_one("#empty", Static).display = not self.rows
        self.query_one("#all-view", Button).set_class(not self.saved_only, "active-view")
        saved_button = self.query_one("#saved-view", Button)
        saved_button.set_class(self.saved_only, "active-view")
        saved_button.label = f"Saved {len(self.bookmarks & self.listings.keys())}"
        suffix = " · Enter for details" if self.rows else ""
        if self.compare_ids:
            suffix = f" · {len(self.compare_ids)}/2 selected · v compare"
        self.query_one("#result-count", Label).update(f"{len(self.rows)} matches{suffix}")
        table.move_cursor(row=selected_row)
        self.show_details()

    @on(DataTable.RowHighlighted)
    def show_details(self) -> None:
        listing = self.selected_listing()
        content = (listing_details(listing, listing.id in self.bookmarks, self.tracked.get(listing.id))
                   if listing else "No listing selected.")
        self.query_one("#listing-details", Static).update(content)

    @on(DataTable.RowSelected)
    def open_details(self) -> None:
        if listing := self.selected_listing():
            self.open_listing_details(listing)

    def open_listing_details(self, listing: Listing) -> None:
        self.push_screen(Details(listing, listing.id in self.bookmarks, self.tracked.get(listing.id)))

    def action_open_original(self) -> None:
        if (listing := self.selected_listing()) and listing.url and listing_link(listing.source_id, listing.url):
            open_browser(listing.url)

    @on(Input.Changed, "#search")
    def search_changed(self) -> None:
        self.refresh_results()

    @on(Input.Submitted, "#search")
    def focus_results(self) -> None:
        self.query_one(DataTable).focus()

    def action_search(self) -> None:
        self.query_one("#search", Input).focus()

    def action_clear_search(self) -> None:
        self.query_one("#search", Input).value = ""
        self.focus_results()

    @on(Button.Pressed, "#edit-targets")
    def action_targets(self) -> None:
        self.push_screen(TargetPicker(self.countries, self.categories, self.remember_targets), self.apply_targets)

    def apply_targets(self, targets: tuple[set[str], set[str], bool] | None) -> None:
        if targets is not None:
            self.countries, self.categories, self.remember_targets = targets
            self.compare_ids.clear()
            self.persist()
            self.update_targets()
            self.refresh_results()
            self.action_crawl()

    @on(Button.Pressed, "#all-view, #saved-view")
    def select_view(self, event: Button.Pressed) -> None:
        self.saved_only = event.button.id == "saved-view"
        self.refresh_results()

    def action_saved(self) -> None:
        self.saved_only = not self.saved_only
        self.refresh_results()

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
            self.push_screen(Compare([self.listings[key] for key in self.compare_ids]), self.finish_comparison)
        else:
            self.notify("Select two listings with Space to compare them.")

    def finish_comparison(self, choice: tuple[str, Listing] | None) -> None:
        if choice is not None:
            action, listing = choice
            if action == "details":
                self.open_listing_details(listing)
            else:
                self.bookmarks.add(listing.id)
                self.persist()
                self.refresh_results()

    def action_track(self) -> None:
        if listing := self.selected_listing():
            def save_tracking(tracked: dict[str, str] | None) -> None:
                if tracked is not None:
                    self.tracking_undo = (listing.id, self.tracked.get(listing.id), listing.id in self.bookmarks)
                    self.tracked[listing.id] = tracked
                    self.bookmarks.add(listing.id)
                    self.notify("Application updated. Press u to undo.")
                    self.persist()
                    self.refresh_results()

            self.push_screen(Track(listing, self.tracked.get(listing.id)), save_tracking)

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
                        restored[key] = replace(source, enabled=restored[key].enabled)
                    elif key not in previous_catalog:
                        restored[key] = source
            self.sources = restored
        except (OSError, TypeError, ValueError):
            self.source_error = True
            self.source_logs.append((True, "Source settings are unreadable. Changes are session-only."))

    @on(Button.Pressed, "#open-sources")
    def action_sources(self) -> None:
        self.push_screen(Sources())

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

    def action_crawl(self) -> None:
        if self.live_active is not None:
            self.live_active.set()
        if self.crawl_timer is not None:
            self.crawl_timer.stop()
            self.crawl_timer = None
        self.crawl_queue.clear()
        self.crawl_paused = False
        self.live_pause.clear()
        matching = [source.id for source in self.sources.values() if source.enabled
                    and source.country in self.countries and source.category in self.categories]
        if matching:
            self.queue_sources(matching)
        else:
            self.crawl_finished = 0
            self.query_one("#crawl-label", Label).update("Live ready" if self.live else "Demo ready")
            self.query_one("#crawl-progress", Static).update("No enabled sources match these targets.")
            self.log_source("No enabled sources match the Discover targets")

    def queue_sources(self, ids: list[str]) -> None:
        queued = [key for key in ids if self.sources[key].enabled and key not in self.crawl_queue]
        if self.live:
            for key in queued:
                if key not in self.crawlers:
                    self.source_health[key] = "Unsupported"
                    self.log_source(f"{self.sources[key].name} · live adapter unavailable", error=True)
            queued = [key for key in queued if key in self.crawlers]
        if not queued:
            self.log_source("No additional enabled sources to queue.")
            return
        if not self.crawl_queue:
            self.crawl_finished = 0
        self.crawl_queue.extend(queued)
        mode = "live" if self.live else "demo"
        self.update_crawl_status(f"Queued {len(queued)} {mode} sources.")
        self.log_source(f"Queued {len(queued)} {mode} sources")
        self.schedule_crawl()

    def update_crawl_status(self, message: str) -> None:
        total = self.crawl_finished + len(self.crawl_queue)
        status = "paused" if self.crawl_paused else "crawl" if self.crawl_queue else "complete"
        mode = "Live" if self.live else "Demo"
        self.query_one("#crawl-label", Label).update(f"{mode} {status}  {self.crawl_finished}/{total}")
        self.query_one("#crawl-progress", Static).update(message)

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
        name = LIVE_FEEDS[source_id].name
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
        name = LIVE_FEEDS[source_id].name
        self.source_last_run[source_id] = f"{datetime.now():%H:%M:%S}"
        if event.error is not None:
            self.source_health[source_id] = event.error.status
            message = f"{name} · {event.error} · cached listings kept"
        else:
            new = sum(listing.id not in self.listings for listing in event.listings)
            self.listings.update((listing.id, listing) for listing in event.listings)
            self.source_health[source_id] = "Live OK"
            message = f"{name} · {len(event.listings)} seen · {new} new"
            if self.listing_error:
                self.log_source("Listing cache is unreadable. Results are session-only.", error=True)
            else:
                try:
                    save_state(self.listing_path, {"listings": [asdict(item) for item in self.listings.values()]})
                except OSError:
                    self.log_source("Could not save the listing cache. Results are session-only.", error=True)
        self.refresh_results()
        self.update_crawl_status(message)
        self.log_source(message, error=event.error is not None)
        self.schedule_crawl()

    def finish_source(self) -> None:
        self.crawl_timer = None
        if not self.crawl_queue or self.crawl_paused:
            return
        key = self.crawl_queue.pop(0)
        source = self.sources[key]
        batch = FIXTURE_BATCHES.get(key, [])
        failed = key == "Rhein Institute:DE:SCH"
        new = sum(listing.id not in self.listings for listing in batch)
        if failed:
            self.source_health[key] = "Parsing error"
            message = f"{source.name} · demo parsing error · stored listings kept"
        else:
            self.listings.update((listing.id, listing) for listing in batch)
            self.source_health[key] = "Demo OK" if batch else "No demo data"
            message = f"{source.name} · {new} new" if batch else f"{source.name} · no demo feed data"
        self.source_last_run[key] = f"{datetime.now():%H:%M:%S}"
        self.crawl_finished += 1
        self.refresh_results()
        self.update_crawl_status(message)
        self.log_source(message, error=failed)
        self.schedule_crawl()

    def pause_crawl(self) -> None:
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
