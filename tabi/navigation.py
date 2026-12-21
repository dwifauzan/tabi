from rich.text import Text
from textual import on
from textual.containers import Horizontal
from textual.widgets import Button, Label


CRAWL_PROFILE_NAME = "global-east"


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
