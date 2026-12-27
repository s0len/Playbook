"""A renumbered episode takes its library file along, with or without the download still on disk."""

from __future__ import annotations

from pathlib import Path

import pytest

from playbook.config import AppConfig, PatternConfig, Settings, SportConfig
from playbook.models import Episode, Season, Show
from playbook.processor import Processor

SESSIONS = ("Practice", "Qualifying", "Race")


def _show(numbers: dict[str, int], season: int = 1) -> Show:
    episodes = [
        Episode(title=t, summary=None, originally_available=None, index=n, display_number=n, metadata={"id": i})
        for i, (t, n) in enumerate(numbers.items(), 1)
    ]
    return Show(
        key="demo-show",
        title="Demo",
        summary=None,
        seasons=[
            Season(
                key="s1",
                title="Opener",
                summary=None,
                index=season,
                episodes=episodes,
                display_number=season,
                round_number=1,
            )
        ],
        metadata={"slug": "demo-show"},
    )


class Library:
    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.settings = Settings(
            source_dir=tmp_path / "source", destination_dir=tmp_path / "dest", cache_dir=tmp_path / "cache"
        )
        self.settings.source_dir.mkdir()
        sport = SportConfig(
            id="demo",
            name="Demo",
            show_slug="demo-show",
            patterns=[PatternConfig(regex=r"(?i)^demo\.r(?P<round>\d{2})\.(?P<session>\w+)\.mkv$")],
        )
        self.config = AppConfig(settings=self.settings, sports=[sport])
        self.show = _show({"Practice": 1, "Qualifying": 2, "Race": 3})
        monkeypatch.setattr("playbook.metadata_loader._load_show_from_api", lambda *a, **k: self.show)
        for name in SESSIONS:
            self.source(name).write_text(name)
        self.run()

    def source(self, name: str) -> Path:
        return self.settings.source_dir / f"demo.r01.{name.lower()}.mkv"

    def run(self) -> Processor:
        processor = Processor(self.config, enable_notifications=False)
        processor.process_all()
        return processor

    def files(self) -> dict[str, str]:
        return {p.name.split(" - ")[1]: p.read_text() for p in self.settings.destination_dir.rglob("*.mkv")}


@pytest.fixture
def library(tmp_path, monkeypatch) -> Library:
    lib = Library(tmp_path, monkeypatch)
    assert lib.files() == {"S01E01": "Practice", "S01E02": "Qualifying", "S01E03": "Race"}
    return lib


@pytest.mark.parametrize("gone", [(), ("Qualifying",), SESSIONS])
def test_library_files_follow_their_episode(library, gone) -> None:
    for name in gone:
        library.source(name).unlink()
    library.show = _show({"Practice": 1, "Race": 2, "Qualifying": 4})

    processor = library.run()

    expected = {"S01E01": "Practice", "S01E02": "Race", "S01E04": "Qualifying"}
    assert library.files() == expected
    records = {Path(r.source_path): r for r in processor.processed_store.iter_all()}
    assert {library.source(n) for n in SESSIONS} == set(records)
    assert records[library.source("Qualifying")].episode_index == 4
    assert Path(records[library.source("Qualifying")].destination_path).exists()

    library.run()
    assert library.files() == expected


def test_file_and_record_stay_when_the_episode_is_gone(library) -> None:
    library.source("Race").unlink()
    library.show = _show({"Practice": 1, "Qualifying": 2})

    processor = library.run()

    assert library.files()["S01E03"] == "Race"
    assert processor.processed_store.get_by_source(str(library.source("Race"))).episode_index == 3


def test_existing_file_is_never_replaced(library) -> None:
    library.source("Race").unlink()
    old = next(library.settings.destination_dir.rglob("*S01E03*"))
    other = old.with_name(old.name.replace("S01E03", "S01E05"))
    other.write_text("something else")
    library.show = _show({"Practice": 1, "Qualifying": 2, "Race": 5})

    library.run()

    assert old.read_text() == "Race"
    assert other.read_text() == "something else"


def test_dry_run_renames_nothing(library) -> None:
    library.source("Race").unlink()
    library.show = _show({"Practice": 1, "Qualifying": 2, "Race": 5})
    library.settings.dry_run = True

    processor = library.run()

    assert library.files()["S01E03"] == "Race"
    assert processor.processed_store.get_by_source(str(library.source("Race"))).episode_index == 3
