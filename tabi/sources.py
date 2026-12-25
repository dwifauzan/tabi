from dataclasses import dataclass, replace
from typing import TYPE_CHECKING
from urllib.parse import urlsplit, urlunsplit
from webbrowser import open as open_browser

from rich.text import Text
from textual import on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.events import Resize
from textual.screen import ModalScreen
from textual.widgets import Button, Checkbox, DataTable, Footer, Input, Label, ProgressBar, Select, Static

from .fixtures import CATEGORIES, COUNTRIES, CRAWL_LISTINGS, LISTINGS, Listing
from .navigation import CRAWL_PROFILE_NAME, SHORTCUTS, Navigation, set_label
from .rss import public_url

if TYPE_CHECKING:
    from .discover import Discover


@dataclass(frozen=True)
class Source:
    id: str
    name: str
    url: str
    country: str
    category: str
    enabled: bool = True


def source_url(value: str) -> str:
    value = value.strip()
    if any(char.isspace() or ord(char) < 32 or char == "\\" for char in value):
        raise ValueError("Enter a URL without spaces or backslashes.")
    try:
        url = urlsplit(value)
        host = url.hostname
        port = url.port
    except ValueError as error:
        raise ValueError("Enter a valid HTTP or HTTPS URL.") from error
    if url.scheme not in ("http", "https") or not host or url.username is not None:
        raise ValueError("Enter an HTTP or HTTPS URL with a host and no credentials.")
    authority = f"[{host}]" if ":" in host else host
    if port is not None and (url.scheme, port) not in (("http", 80), ("https", 443)):
        authority += f":{port}"
    return urlunsplit((url.scheme, authority, url.path or "/", url.query, ""))


DEMO_SOURCES: dict[str, Source] = {}
FIXTURE_BATCHES: dict[str, list[Listing]] = {}
for listing in (*LISTINGS, *CRAWL_LISTINGS):
    key = f"{listing.organization}:{listing.country}:{listing.category}"
    if key not in DEMO_SOURCES:
        host = listing.organization.lower().replace(" ", "-")
        DEMO_SOURCES[key] = Source(key, listing.organization, f"https://{host}.example/{listing.category.lower()}",
                                   listing.country, listing.category)
    FIXTURE_BATCHES.setdefault(key, []).append(listing)


class RemoveSource(ModalScreen[bool]):
    BINDINGS = [Binding("escape", "dismiss", "Cancel")]

    def __init__(self, source: Source) -> None:
        super().__init__()
        self.source = source

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Label(f"Remove {self.source.name}?", classes="dialog-title", markup=False)
            yield Static(f"{urlsplit(self.source.url).hostname} · {COUNTRIES[self.source.country]} · "
                         f"{CATEGORIES[self.source.category]}", markup=False)
            yield Static("Stored opportunities and application notes will be kept.")
            with Horizontal(classes="dialog-actions"):
                yield Button("Cancel", id="cancel-remove")
                yield Button("Remove source", id="confirm-remove", variant="error")

    @on(Button.Pressed)
    def confirm(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == "confirm-remove")


class Sources(ModalScreen[None]):
    app: "Discover"
    BINDINGS = [
        Binding("1", "dismiss", "Discover", show=False), Binding("escape", "back", "Back", show=False),
        Binding("slash", "search", "Search"),
        Binding("space", "toggle", "Enable / disable", show=False), Binding("r", "run_selected", "Run selected"),
        Binding("R", "run_all", "Run enabled", key_display="R", show=False), Binding("a", "add", "Add source"),
        Binding("d", "remove", "Remove", show=False), Binding("ctrl+z", "undo", "Undo", show=False),
        Binding("p", "pause", "Pause / resume", show=False), Binding("s", "stop", "Stop after current", show=False),
        Binding("e", "errors", "Toggle errors", show=False),
        Binding("2", "section(2)", "Applications", show=False), Binding("3", "section(3)", "Agenda", show=False),
        Binding("f", "follow", "Follow logs", show=False), Binding("y", "copy_logs", "Copy logs", show=False),
        Binding("o", "open_portal", "Open portal", show=False),
        SHORTCUTS,
    ]

    def __init__(self) -> None:
        super().__init__()
        self.source_rows: list[Source] = []
        self.errors_only = False
        self.follow_logs = True
        self.portal_width = 0

    def compose(self) -> ComposeResult:
        with Horizontal(id="source-nav"):
            mode = "Live" if self.app.live else "Offline demo"
            yield Label(f"旅  tabi     Sources · {mode}     Profile · {CRAWL_PROFILE_NAME}")
        yield Navigation(4)
        with Horizontal(id="source-toolbar"):
            yield Label("Sources & scrapers", classes="dialog-title")
            yield Button("Add source", id="show-feed-form")
            yield Button("Run all enabled", id="run-enabled")
        with Horizontal(id="source-actions"):
            yield Button("Run selected r", id="run-selected", compact=True)
            yield Button("Retry failed", id="retry-failed", compact=True)
        yield Static(id="source-run-scope", markup=False)
        yield Static(id="source-selection", markup=False)
        with Horizontal(id="source-workspace"):
            with Vertical(id="source-list", classes="pane"):
                yield Input(placeholder="Search sources…", id="source-search")
                yield DataTable(cursor_type="row", zebra_stripes=True, id="source-table")
                yield Static(id="source-count")
            with VerticalScroll(id="source-form", classes="pane"):
                yield Label("Add a custom source", classes="dialog-title")
                yield Select((("RSS / Atom feed", "feed"), ("Website", "website")), allow_blank=False,
                             id="source-type")
                yield Label("Source URL")
                yield Input(placeholder="https://example.org/feed.xml", id="feed-url")
                with Horizontal(id="source-fields"):
                    with Vertical():
                        yield Label("Country")
                        yield Select(((name, code) for code, name in COUNTRIES.items()),
                                     allow_blank=False, id="feed-country")
                    with Vertical():
                        yield Label("Category")
                        yield Select(((name, code) for code, name in CATEGORIES.items()),
                                     allow_blank=False, id="feed-category")
                yield Checkbox("Enable after adding", value=True, id="feed-enabled")
                yield Button("Add source", id="add-feed", variant="success")
                yield Static(id="feed-message", markup=False)
        with Vertical(id="source-activity", classes="pane"):
            with Horizontal(id="log-toolbar"):
                yield Label("Live logs", id="logs-title")
                yield Button("Errors e", id="log-errors", compact=True)
                yield Button("Follow f", id="log-follow", compact=True)
                yield Button("Copy y", id="log-copy", compact=True)
            yield Static(id="log-latest", markup=False)
            with VerticalScroll(id="log-scroll"):
                yield Static(id="source-logs", markup=False)
            with Horizontal(id="source-run-status"):
                yield Label(id="source-run-label")
                yield ProgressBar(total=1, show_eta=False, id="source-run-meter")
                yield Button("Pause p", id="source-pause", compact=True)
                yield Button("Stop s", id="source-stop", compact=True)
        yield Footer(compact=True)

    def on_mount(self) -> None:
        self.resize_table()
        self.query_one(DataTable).focus()

    def on_resize(self, event: Resize) -> None:
        self.set_class(event.size.width < 100, "compact-sources")
        self.set_class(event.size.height < 30, "short-sources")
        self.call_after_refresh(self.resize_table)

    def resize_table(self) -> None:
        table = self.query_one(DataTable)
        compact = self.has_class("compact-sources")
        # Keep Health and Last OK on screen in the compact table.
        width = max(10 if compact else 18, table.size.width - (38 if compact else 65))
        if width != self.portal_width or len(table.columns) != (4 if compact else 7):
            self.portal_width = width
            self.update_sources()

    def on_screen_resume(self) -> None:
        table = self.query_one_optional(DataTable)
        if table is not None and table.columns:
            self.update_sources()

    def selected_source(self) -> Source | None:
        index = self.query_one(DataTable).cursor_row
        return self.source_rows[index] if 0 <= index < len(self.source_rows) else None

    def update_sources(self) -> None:
        selected = self.selected_source()
        query = self.query_one("#source-search", Input).value.strip().casefold()
        self.source_rows = [source for source in self.app.sources.values()
                        if query in f"{source.name} {source.url} {COUNTRIES[source.country]} {CATEGORIES[source.category]}".casefold()]
        table = self.query_one(DataTable)
        row = min(table.cursor_row, max(0, len(self.source_rows) - 1))
        compact = self.has_class("compact-sources")
        rebuild = len(table.columns) != (4 if compact else 7) or table.ordered_columns[1].width != self.portal_width
        table.clear(columns=rebuild)
        if rebuild:
            columns = (("On", 2), ("Source", self.portal_width), ("Health", 15), ("Last OK", 11)) if compact else (
                ("On", 2), ("Source / portal", self.portal_width), ("Country", 7),
                ("Category", 12), ("Last OK", 11), ("Items", 5), ("Health", 12))
            for label, width in columns:
                table.add_column(label, width=width)
        for index, source in enumerate(self.source_rows):
            if self.app.live:
                count = sum(listing.source_id == source.id for listing in self.app.listings.values())
            else:
                count = sum(listing.id in self.app.listings for listing in FIXTURE_BATCHES.get(source.id, []))
            last_health = self.app.source_health.get(source.id, "Ready")
            health, color = last_health, "#b0bdb4"
            if last_health in ("Live OK", "Demo OK"):
                color = "#c4d8af"
            elif last_health not in ("Ready", "No demo data"):
                color = "#e3b7ba"
            if source.id in self.app.crawl_queue:
                health, color = "Queued", "#e2c99e"
                if self.app.crawl_queue[0] == source.id:
                    health = "Paused" if self.app.crawl_paused else "Running"
            if not source.enabled:
                health, color = "Disabled", "#b0bdb4"
            portal = Text(source.name, overflow="ellipsis", no_wrap=True)
            portal.append(f"\n{urlsplit(source.url).netloc}", style="#b0bdb4")
            last_success = self.app.source_last_success.get(source.id)
            last_checked = last_success[5:16].replace("T", " ") if last_success else "Never"
            status = Text(health, style=color, overflow="ellipsis", no_wrap=True)
            cells = (status, last_checked) if compact else (
                source.country, CATEGORIES[source.category], last_checked, str(count), status)
            table.add_row("✓" if source.enabled else "–", portal, *cells, height=2, key=source.id)
            if selected and selected.id == source.id:
                row = index
        table.move_cursor(row=row)
        self.update_selection()
        enabled = sum(source.enabled for source in self.app.sources.values())
        outside = sum(source.enabled and not self.app.matches_source_targets(source) for source in self.app.sources.values())
        self.query_one("#source-run-scope", Static).update(
            f"All enabled includes {outside} outside Discover" if outside else "All enabled sources match Discover"
        )
        self.query_one("#retry-failed", Button).disabled = not self.failed_sources()
        count = f"{len(self.source_rows)} shown · {enabled} enabled"
        if self.app.crawl_queue:
            status = "Paused" if self.app.crawl_paused else "Running"
            count += f" · {status} ({len(self.app.crawl_queue)} queued)"
        self.query_one("#source-count", Static).update(count)
        logs = [(error, message) for error, message in self.app.source_logs if error or not self.errors_only]
        history = Text("\n").join(Text(message, style="#e3b7ba" if error else "#b0bdb4") for error, message in logs)
        self.query_one("#source-logs", Static).update(history if logs else "No activity to show.")
        latest = self.query_one("#log-latest", Static)
        latest.display = bool(logs)
        if logs:
            error, message = logs[-1]
            latest.update(message)
            latest.set_class(error, "log-error")
        self.query_one("#log-errors", Button).set_class(self.errors_only, "active-view")
        self.query_one("#log-follow", Button).set_class(self.follow_logs, "active-view")
        finished = self.app.crawl_finished
        total = finished + len(self.app.crawl_queue)
        self.query_one("#source-run-label", Label).update(f"{finished}/{total} finished" if total else "Ready")
        self.query_one("#source-run-meter", ProgressBar).update(total=total or 1, progress=finished)
        set_label(self.query_one("#source-pause", Button), "Resume p" if self.app.crawl_paused else "Pause p")
        self.query_one("#source-pause", Button).disabled = not self.app.crawl_queue
        self.query_one("#source-stop", Button).disabled = not self.app.crawl_queue
        if self.follow_logs:
            self.query_one("#log-scroll", VerticalScroll).scroll_end(animate=False)

    @on(DataTable.RowHighlighted, "#source-table")
    def update_selection(self) -> None:
        source = self.selected_source()
        detail = self.query_one("#source-selection", Static)
        run = self.query_one("#run-selected", Button)
        run.disabled = (source is None or not source.enabled or source.id in self.app.crawl_queue)
        error = self.app.source_errors.get(source.id) if source else None
        set_label(run, "Retry selected r" if error else "Run selected r")
        detail.display = source is not None
        if source is not None:
            summary = f"{source.name} · {COUNTRIES[source.country]} · {CATEGORIES[source.category]}"
            detail.update(error or summary)
            detail.set_class(error is not None, "source-selection-error")

    def visible_logs(self) -> str:
        return "\n".join(message for error, message in self.app.source_logs if error or not self.errors_only)

    def action_section(self, number: int) -> None:
        self.app.show_section(number)

    def action_back(self) -> None:
        if self.has_class("show-feed-form"):
            self.focus_table()
        else:
            self.dismiss()

    @on(Input.Changed, "#source-search")
    def filter_sources(self) -> None:
        self.update_sources()

    @on(Input.Submitted, "#source-search")
    def focus_table(self) -> None:
        self.remove_class("show-feed-form")
        self.query_one("#show-feed-form", Button).label = "Add source"
        self.query_one(DataTable).focus()
        self.call_after_refresh(self.resize_table)

    def action_search(self) -> None:
        self.query_one("#source-search", Input).focus()

    @on(Button.Pressed, "#show-feed-form")
    def action_add(self) -> None:
        if self.has_class("show-feed-form"):
            self.focus_table()
            return
        self.add_class("show-feed-form")
        self.query_one("#show-feed-form", Button).label = "Close form"
        self.query_one("#feed-url", Input).focus()
        self.call_after_refresh(self.resize_table)

    @on(Button.Pressed, "#add-feed")
    @on(Input.Submitted, "#feed-url")
    def add_feed(self) -> None:
        field = self.query_one("#feed-url", Input)
        message = self.query_one("#feed-message", Static)
        website = self.query_one("#source-type", Select).value == "website"
        enabled = self.query_one(Checkbox).value
        try:
            url = source_url(field.value)
            if any(source.url == url for source in self.app.sources.values()):
                raise ValueError("This source URL is already registered.")
            if website:
                catalog = self.app.live_catalog if self.app.live else DEMO_SOURCES
                registered = next((item for item in catalog.values() if item.url == url), None)
                if registered is None:
                    raise ValueError("This website needs a compatible crawler. Add an RSS or Atom URL if available.")
                source = replace(registered, enabled=enabled)
            else:
                if not public_url(url):
                    raise ValueError("Enter a public HTTP(S) feed URL on its standard port.")
                source = Source(url, urlsplit(url).hostname, url, self.query_one("#feed-country", Select).value,
                                self.query_one("#feed-category", Select).value, enabled)
        except ValueError as error:
            message.update(str(error))
            message.add_class("log-error")
            self.app.log_source(str(error), error=True)
            field.focus()
            return
        response = "Website source added" if website else "RSS source added"
        self.app.change_source(source.id, source, response)
        for index, row in enumerate(self.source_rows):
            if row.id == source.id:
                self.query_one(DataTable).move_cursor(row=index)
                break
        field.value = ""
        message.remove_class("log-error")
        if self.app.matches_source_targets(source):
            message.update(response + (". First check queued." if source.enabled else ". Enable it to check for listings."))
        else:
            message.update(f"{response} for {COUNTRIES[source.country]} · {CATEGORIES[source.category]}. "
                           "Include these targets in Discover to see its listings.")
        if source.enabled:
            self.app.queue_sources([source.id])

    def action_toggle(self) -> None:
        if self.focused is self.query_one(DataTable) and (source := self.selected_source()):
            self.app.change_source(source.id, replace(source, enabled=not source.enabled),
                                   "Source disabled" if source.enabled else "Source enabled")

    def action_remove(self) -> None:
        if source := self.selected_source():
            def remove(confirmed: bool | None) -> None:
                if confirmed:
                    self.app.change_source(source.id, None, "Source removed · stored listings kept")

            self.app.push_screen(RemoveSource(source), remove)

    def action_undo(self) -> None:
        self.app.undo_source()

    @on(Button.Pressed, "#run-selected")
    def action_run_selected(self) -> None:
        if source := self.selected_source():
            self.app.queue_sources([source.id])

    @on(Button.Pressed, "#run-enabled")
    def action_run_all(self) -> None:
        self.app.queue_sources([source.id for source in self.app.sources.values() if source.enabled])

    def failed_sources(self) -> list[str]:
        return [key for key, source in self.app.sources.items()
                if source.enabled and key in self.app.source_errors and key not in self.app.crawl_queue]

    @on(Button.Pressed, "#retry-failed")
    def retry_failed(self) -> None:
        self.app.queue_sources(self.failed_sources())

    @on(Button.Pressed, "#source-pause")
    def action_pause(self) -> None:
        self.app.action_pause_crawl()

    @on(Button.Pressed, "#source-stop")
    def action_stop(self) -> None:
        self.app.stop_crawl()

    @on(Button.Pressed, "#log-errors")
    def action_errors(self) -> None:
        self.errors_only = not self.errors_only
        self.update_sources()

    @on(Button.Pressed, "#log-follow")
    def action_follow(self) -> None:
        self.follow_logs = not self.follow_logs
        self.update_sources()

    @on(Button.Pressed, "#log-copy")
    def action_copy_logs(self) -> None:
        self.app.copy_to_clipboard(self.visible_logs())
        self.notify("Visible logs copied.")

    def action_open_portal(self) -> None:
        if (source := self.selected_source()) and public_url(source.url):
            if source.id == source.url:
                self.app.open_feed_link(source.url, source.url)
            else:
                open_browser(source.url)
