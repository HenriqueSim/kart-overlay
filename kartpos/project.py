"""Project files: a race's video, positions, overtakes, badge look and export path.

Every video has an automatic project in FOLDER. Once the user saves or opens a named
project, the automatic one points to it, so choosing the video brings that one back.
"""
import json
from dataclasses import asdict
from pathlib import Path

from .analyzer import Event
from .system import DATA

FOLDER = DATA / "projects"
AGAIN = ("Finding overtakes again starts the automatic list over.\n\n"
         "Passes you added or changed yourself are kept, but passes you deleted can come back, "
         "and corrections made in the opening laps are lost.\n\n"
         "To keep this version, save the project under another name first. Continue?")


def file_for(video):
    """The automatic project file of a video."""
    video = Path(video)
    return FOLDER / f"{video.stem}_{video.stat().st_size}.json"


def current(video):
    """The project last used with this video."""
    named = load(file_for(video)).get("current")
    return Path(named) if named and Path(named).is_file() else file_for(video)


def use(video, file):
    """Remember `file` as the project to bring back for this video."""
    auto = file_for(video)
    same = Path(file).resolve() == auto.resolve()
    if not same or load(auto).get("current"):
        save(auto, video=str(video), current=None if same else str(file))


def read(file):
    """Project data with `events` as Event objects. ValueError when it is not a project."""
    try:
        data = json.loads(Path(file).read_text(encoding="utf-8"))
        data["events"] = [Event(**e) for e in data["events"]]
        data["video"]
        return data
    except (ValueError, KeyError, TypeError) as e:
        raise ValueError("This is not a Kart Position project.") from e


def load(file):
    """Like read, but {} when there is nothing usable."""
    try:
        return read(file)
    except (OSError, ValueError):
        return {}


def write(file, data):
    """Replace the whole project file."""
    file = Path(file)
    data = {**data, "events": [asdict(e) for e in data.get("events", [])]}
    file.parent.mkdir(parents=True, exist_ok=True)
    part = file.with_name(file.name + ".tmp")
    part.write_text(json.dumps(data, indent=1), encoding="utf-8")
    part.replace(file)


def save(file, **changes):
    """Update the given values and keep everything else."""
    write(file, {**load(file), **changes})
