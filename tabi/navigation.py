from rich.table import Table
from rich.text import Text
from textual import on
from textual.binding import Binding
from textual.containers import Horizontal, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Label, Static


CRAWL_PROFILE_NAME = "global-east"
SHORTCUTS = Binding("question_mark", "app.show_shortcuts", "Keys", key_display="?")


def set_label(button: Button, label: str) -> None:
    # Textual keeps the old button width when only the label changes.
    if str(button.label) != label:
        button.label = label
        button.refresh(layout=True)


class ShortcutHelp(ModalScreen[None]):
    BINDINGS = [Binding("escape,question_mark", "dismiss", "Close")]

    def __init__(self, shortcuts: list[tuple[str, str]]) -> None:
        super().__init__()
        self.shortcuts = shortcuts

    def compose(self):
        with VerticalScroll(classes="dialog", id="shortcut-dialog"):
            yield Label("Keyboard shortcuts", classes="dialog-title")
            table = Table.grid(padding=(0, 2))
            table.add_column(style="bold #c4d8af")
            table.add_column()
            for key, description in self.shortcuts:
                table.add_row(Text(key), Text(description))
            yield Static(table)
            yield Button("Close  Esc", id="close-shortcuts", compact=True)

    def on_mount(self) -> None:
        self.query_one(VerticalScroll).focus()

    @on(Button.Pressed, "#close-shortcuts")
    def close_shortcuts(self) -> None:
        self.dismiss()


class Navigation(Horizontal):
    def __init__(self, active: int) -> None:
        super().__init__(classes="navigation")
        self.active = active

    def compose(self):
        for number, name in enumerate(("Discover", "Applications", "Agenda", "Sources"), 1):
            title = Text(f"[{number}] {name}")
            if number == self.active:
                yield Label(title, classes="active-tab")
            else:
                yield Button(title, id=f"section-{number}", compact=True)

    @on(Button.Pressed)
    def select_section(self, event: Button.Pressed) -> None:
        event.stop()
        self.app.show_section(int(event.button.id.rsplit("-", 1)[1]))
