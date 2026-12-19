import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile


def load_state(path: Path) -> dict:
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    if not isinstance(state, dict):
        raise ValueError("Expected a JSON object")
    return state


def save_state(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as file:
        temporary = Path(file.name)
        try:
            json.dump(state, file, ensure_ascii=False, indent=2)
            file.close()
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
