from datetime import date

from rich.text import Text
from textual import on
from textual.binding import Binding
from textual.screen import ModalScreen
from textual.widgets import DataTable, Footer, Label, Static

from .navigation import Navigation


class Applications(ModalScreen[None]):
    BINDINGS = [
        Binding("1,escape", "dismiss", "Discover"),
        Binding("2", "section(2)", "Applications"), Binding("3", "section(3)", "Agenda"),
        Binding("4", "section(4)", "Sources"), Binding("a", "edit", "Edit tracking"),
    ]

    def __init__(self, agenda: bool = False) -> None:
        super().__init__(classes="tracking-page")
        self.agenda = agenda

    def compose(self):
        yield Navigation(3 if self.agenda else 2)
        yield Label("Agenda" if self.agenda else "Applications", classes="page-title")
        yield DataTable(cursor_type="row", zebra_stripes=True, classes="pane", id="tracked-table")
        yield Static(id="tracking-summary", markup=False)
        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one(DataTable)
        table.add_columns("Opportunity", "Stage", "Deadline")
        self.update_rows()
        table.focus()

    def on_screen_resume(self) -> None:
        table = self.query_one_optional(DataTable)
        if table is not None and table.columns:
            self.update_rows()

    def update_rows(self) -> None:
        table = self.query_one(DataTable)
        rows = [(listing, self.app.tracked[key]) for key, listing in self.app.listings.items()
                if key in self.app.tracked and (not self.agenda or listing.deadline)]
        rows.sort(key=lambda item: (item[0].deadline is None, item[0].deadline or "", item[0].title))
        table.clear()
        today = date.today()
        for listing, tracked in rows:
            due = date.fromisoformat(listing.deadline) if listing.deadline else None
            deadline = due.strftime("%d %b %Y") if due else "Unknown"
            if self.agenda and due and due < today and tracked["stage"] != "Submitted":
                deadline += " · overdue"
            table.add_row(Text(listing.title), tracked["stage"], deadline, key=listing.id)
        empty = "No tracked deadlines." if self.agenda else "No tracked opportunities. Press a in Discover to track one."
        self.query_one("#tracking-summary", Static).update(f"{len(rows)} entries" if rows else empty)

    def action_section(self, number: int) -> None:
        self.app.show_section(number)

    def action_edit(self) -> None:
        table = self.query_one(DataTable)
        if table.row_count:
            key = table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value
            self.app.track_listing(self.app.listings[key])

    @on(DataTable.RowSelected)
    def open_selected(self, event: DataTable.RowSelected) -> None:
        self.app.open_listing_details(self.app.listings[event.row_key.value])
