"""Finding seasons on TVSportsDB, and filing each download in the right one."""

from __future__ import annotations

import datetime as dt
import logging
from pathlib import Path

import pytest

from playbook.config import AppConfig, SportConfig, load_config
from playbook.models import Episode, Season, Show
from playbook.processor import Processor
from playbook.season_discovery import add_discovered_seasons, season_year
from playbook.tvsportsdb.client import TVSportsDBClient, TVSportsDBUnreachableError
from playbook.validation import validate_config_data


def _show(slug: str, title: str, seasons: list[tuple[int, str, list[tuple[str, str | None]]]]) -> Show:
    return Show(
        key=slug,
        title=title,
        summary=None,
        metadata={"slug": slug},
        seasons=[
            Season(
                key=f"{slug}-{number}",
                title=name,
                summary=None,
                index=number,
                display_number=number,
                round_number=number,
                episodes=[
                    Episode(
                        title=episode,
                        summary=None,
                        originally_available=dt.date.fromisoformat(aired) if aired else None,
                        index=position,
                        display_number=position,
                        metadata={"id": f"{slug}-{number}-{position}"},
                    )
                    for position, (episode, aired) in enumerate(episodes, 1)
                ],
            )
            for number, name, episodes in seasons
        ],
    )


def _weekend(day: str) -> list[tuple[str, str | None]]:
    return [(name, day) for name in ("Free Practice 1", "Free Practice 2", "Free Practice 3", "Qualifying", "Race")]


def _event(day: str) -> list[tuple[str, str | None]]:
    return [(name, day) for name in ("Early Prelims", "Prelims", "Main Card")]


def _skating(day: str) -> list[tuple[str, str | None]]:
    return [(name, day) for name in ("Women Short Program", "Women Free Program")]


SHOWS = [
    _show("formula-e-2024-2025", "Formula E 2024-2025", [(1, "Sao Paulo ePrix", _weekend("2024-12-07"))]),
    _show(
        "formula-e-2025-2026",
        "Formula E 2025-2026",
        [(1, "Sao Paulo ePrix", _weekend("2025-12-06")), (2, "Mexico City ePrix", _weekend("2026-01-10"))],
    ),
    _show("formula-e-2026-2027", "Formula E 2026-2027", [(1, "Mexico City ePrix", _weekend("2027-01-15"))]),
    _show("ufc-2026", "UFC 2026", [(43, "UFC 335 Oliveira vs Lopes", _event("2026-12-12"))]),
    _show(
        "ufc-2027", "UFC 2027", [(3, "UFC 336 Van vs Kape", _event("2027-01-23")), (6, "UFC 337", _event("2027-02-20"))]
    ),
    _show(
        "nfl-2025",
        "NFL 2025",
        [
            (1, "Week 1", [("Denver Broncos at Kansas City Chiefs", "2025-09-07")]),
            (17, "Week 17", [("Kansas City Chiefs at Denver Broncos", "2026-01-04")]),
        ],
    ),
    _show(
        "nfl-2026",
        "NFL 2026",
        [
            (1, "Week 1", [("Denver Broncos at Kansas City Chiefs", "2026-09-13")]),
            (17, "Week 17", [("Kansas City Chiefs at Denver Broncos", "2027-01-03")]),
        ],
    ),
    _show("nba-2025-2026", "NBA 2025-2026", [(11, "Week 11", [("Boston Celtics vs Miami Heat", "2026-01-02")])]),
    _show("nba-2026-2027", "NBA 2026-2027", [(11, "Week 11", [("Boston Celtics vs Miami Heat", "2027-01-05")])]),
    _show(
        "nhl-2025-2026",
        "NHL 2025-2026",
        [(1, "Week 1", [("Toronto Maple Leafs vs Montreal Canadiens", "2025-10-08")])],
    ),
    _show(
        "nhl-2026-2027",
        "NHL 2026-2027",
        [
            (
                0,
                "Pre-Season",
                [
                    ("Montreal Canadiens vs Toronto Maple Leafs", "2026-09-19"),
                    ("Toronto Maple Leafs vs Montreal Canadiens", "2026-09-19"),
                ],
            ),
            (1, "Week 1", [("Toronto Maple Leafs vs Montreal Canadiens", "2026-10-07")]),
        ],
    ),
    _show(
        "english-premier-league-2025-2026",
        "English Premier League 2025-2026",
        [
            (1, "Matchweek 1", [("Liverpool vs Arsenal", "2025-08-16")]),
            (20, "Matchweek 20", [("Arsenal vs Liverpool", "2026-01-08")]),
        ],
    ),
    _show(
        "english-premier-league-2026-2027",
        "English Premier League 2026-2027",
        [
            (1, "Matchweek 1", [("Arsenal vs Liverpool", "2026-08-22")]),
            (20, "Matchweek 20", [("Liverpool vs Arsenal", "2027-01-02")]),
        ],
    ),
    _show(
        "uefa-champions-league-2025-2026",
        "UEFA Champions League 2025-2026",
        [(7, "Matchday 7", [("Arsenal vs Inter Milan", "2026-01-20")])],
    ),
    _show(
        "uefa-champions-league-2026-2027",
        "UEFA Champions League 2026-2027",
        [(7, "Matchday 7", [("Arsenal vs Inter Milan", "2027-01-19")])],
    ),
    _show(
        "isu-figure-skating-2025-2026",
        "ISU Figure Skating 2025-2026",
        [
            (3, "Grand Prix Canada 2025", _skating("2025-11-01")),
            (6, "Grand Prix Finland 2025", _skating("2025-11-22")),
            (8, "European Championships 2026", _skating("2026-01-14")),
        ],
    ),
    _show(
        "isu-figure-skating-2026-2027",
        "ISU Figure Skating 2026-2027",
        [
            (2, "Grand Prix Canada 2026", _skating("2026-10-31")),
            (3, "Grand Prix China 2026", _skating("2026-11-07")),
            (4, "Grand Prix USA 2026", _skating("2026-11-14")),
            (5, "Grand Prix Finland 2026", _skating("2026-11-21")),
            (6, "Grand Prix Japan NHK Trophy 2026", _skating("2026-11-28")),
            (8, "European Championships 2027", _skating("2027-01-27")),
        ],
    ),
]


class Service:
    """A Playbook installation with the default sports and a stand-in for TVSportsDB."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.shows = {show.key: show for show in SHOWS}
        self.root = tmp_path
        for name in ("source", "dest"):
            (tmp_path / name).mkdir()
        monkeypatch.setattr(TVSportsDBClient, "list_show_slugs", lambda _: list(self.shows))
        monkeypatch.setattr(TVSportsDBClient, "saved_show_slugs", lambda _: [])
        monkeypatch.setattr("playbook.metadata_loader._load_show_from_api", self._load)

    def _load(self, _client, _adapter, sport: SportConfig, _stats) -> Show | None:
        return self.shows.get(sport.show_slug)

    def config(self, sports: str = "[]", settings: str = "") -> AppConfig:
        path = self.root / "config.yaml"
        path.write_text(
            f"settings:\n  source_dir: {self.root}/source\n  destination_dir: {self.root}/dest\n"
            f"  cache_dir: {self.root}/cache\n  state_dir: {self.root}/state\n{settings}sports: {sports}\n"
        )
        return load_config(path)

    def run(self, *names: str, sports: str = "[]", settings: str = "") -> Processor:
        for name in names:
            (self.root / "source" / name).write_text(name)
        processor = Processor(self.config(sports, settings), enable_notifications=False)
        self.stats = processor.process_all()
        return processor

    def library(self) -> dict[str, str]:
        return {p.read_text(): p.relative_to(self.root / "dest").as_posix() for p in self.root.glob("dest/**/*.mkv")}


@pytest.fixture
def service(tmp_path, monkeypatch) -> Service:
    return Service(tmp_path, monkeypatch)


@pytest.mark.parametrize(
    ("template", "slug", "expected"),
    [
        ("ufc-{year}", "ufc-2027", 2027),
        ("ufc-{year}", "ufc-2027-extra", None),
        ("ufc-{year}", "xufc-2027", None),
        ("nhl-{year}-{next_year}", "nhl-2026-2027", 2026),
        ("nhl-{year}-{next_year}", "nhl-2026-2028", None),
        ("formula-e-{previous_year}-{year}", "formula-e-2026-2027", 2027),
        ("formula-e-{previous_year}-{year}", "formula-e-2026", None),
    ],
)
def test_season_year(template, slug, expected) -> None:
    assert season_year(template, slug) == expected


def test_default_sports_find_new_seasons(service) -> None:
    sports = add_discovered_seasons(service.config().sports, [*service.shows, "ufc-2028", "europa-league-2026-2027"])
    found = {sport.id: (sport.show_slug, sport.variant_year) for sport in sports if sport.discovered}

    assert found == {
        "formula_e_2027": ("formula-e-2026-2027", 2027),
        "isu_figure_skating_2026": ("isu-figure-skating-2026-2027", None),
        "nhl_2026": ("nhl-2026-2027", None),
        "ufc_2027": ("ufc-2027", 2027),
        "ufc_2028": ("ufc-2028", 2028),
    }
    again = add_discovered_seasons(sports, ["ufc-2027"])
    assert [sport.id for sport in again if sport.discovered] == ["ufc_2027"]


FILES = {
    "FormulaE.2026.Round01.Brazil.Race.STAN.WEB-DL.1080p.H264.English-MWR.mkv": "Formula E 2025-2026 - S01E05",
    "FormulaE.2026.Round02.Mexico.Race.STAN.WEB-DL.1080p.H264.English-MWR.mkv": "Formula E 2025-2026 - S02E05",
    "FormulaE.2027.Round01.Mexico.Race.STAN.WEB-DL.1080p.H264.English-MWR.mkv": "Formula E 2026-2027 - S01E05",
    "FormulaE.2028.Round01.Mexico.Race.STAN.WEB-DL.1080p.H264.English-MWR.mkv": None,
    "UFC.335.Oliveira.vs.Lopes.PPV.1080p.WEB.h264-VERUM.mkv": "UFC 2026 - S43E03",
    "UFC.336.Van.vs.Kape.PPV.1080p.WEB.h264-VERUM.mkv": "UFC 2027 - S03E03",
    "UFC.337.Smith.vs.Jones.Prelims.1080p.WEB.h264-VERUM.mkv": "UFC 2027 - S06E02",
    "UFC.338.Doe.vs.Roe.PPV.1080p.WEB.h264-VERUM.mkv": None,
    "NFL 04-01-2026 Week 17 Kansas City Chiefs vs Denver Broncos 1080p60_EN_FOX.mkv": "NFL 2025 - S17E01",
    "NFL 03-01-2027 Week 17 Kansas City Chiefs vs Denver Broncos 1080p60_EN_FOX.mkv": "NFL 2026 - S17E01",
    "NFL 02-01-2028 Week 17 Kansas City Chiefs vs Denver Broncos 1080p60_EN_FOX.mkv": None,
    "NBA RS 2026 Boston Celtics vs Miami Heat 02 01 1080pEN60fps.mkv": "NBA 2025-2026 - S11E01",
    "NBA RS 2027 Boston Celtics vs Miami Heat 05 01 1080pEN60fps.mkv": "NBA 2026-2027 - S11E01",
    "NBA RS 2028 Boston Celtics vs Miami Heat 04 01 1080pEN60fps.mkv": None,
    "NHL RS 2025 Montreal Canadiens vs Toronto Maple Leafs 08 10 720pEN60fps.mkv": "NHL 2025-2026 - S01E01",
    "NHL RS 2026 Montreal Canadiens vs Toronto Maple Leafs 07 10 720pEN60fps.mkv": "NHL 2026-2027 - S01E01",
    "NHL RS 2027 Montreal Canadiens vs Toronto Maple Leafs 06 10 720pEN60fps.mkv": None,
    "EPL 2026 Arsenal vs Liverpool 08 01 1080p60.mkv": "English Premier League 2025-2026 - S20E01",
    "EPL 2026 Arsenal vs Liverpool 22 08 1080p60.mkv": "English Premier League 2026-2027 - S01E01",
    "EPL 2027 01 02 Liverpool vs Arsenal 1080p60.mkv": "English Premier League 2026-2027 - S20E01",
    "EPL 2027 Arsenal vs Liverpool 21 08 1080p60.mkv": None,
    "UEFA Champions League 2026 Arsenal vs Inter Milan 20 01 2026 1080p.mkv": "UEFA Champions League 2025-2026 - S07E01",
    "UEFA Champions League 2027 Arsenal vs Inter Milan 19 01 2027 1080p.mkv": "UEFA Champions League 2026-2027 - S07E01",
    "UEFA Champions League 2028 Arsenal vs Inter Milan 18 01 2028 1080p.mkv": None,
    "Figure Skating Grand Prix Finland 2025 Women Free Program 22 11 1080pEN50fps.mkv": (
        "ISU Figure Skating 2025-2026 - S06E02"
    ),
    "Figure Skating Grand Prix Canada 2026 Women Free Program 31 10 1080pEN50fps.mkv": (
        "ISU Figure Skating 2026-2027 - S02E02"
    ),
    "Figure Skating Grand Prix China 2026 Women Free Program 07 11 1080pEN50fps.mkv": (
        "ISU Figure Skating 2026-2027 - S03E02"
    ),
    "Figure Skating Grand Prix USA 2026 Women Free Program 14 11 1080pEN50fps.mkv": (
        "ISU Figure Skating 2026-2027 - S04E02"
    ),
    "Figure Skating Grand Prix Finland 2026 Women Free Program 21 11 1080pEN50fps.mkv": (
        "ISU Figure Skating 2026-2027 - S05E02"
    ),
    "Figure Skating Grand Prix Japan 2026 Women Free Program 28 11 1080pEN50fps.mkv": (
        "ISU Figure Skating 2026-2027 - S06E02"
    ),
    "Figure Skating Grand Prix Finland 2027 Women Free Program 20 11 1080pEN50fps.mkv": None,
}


def _numbers(library: dict[str, str]) -> dict[str, str]:
    return {name: " - ".join(Path(place).name.split(" - ")[:2]) for name, place in library.items()}


def test_every_file_goes_to_its_own_season_or_stays_unmatched(service) -> None:
    service.run(*FILES)

    placed = _numbers(service.library())

    assert {name: placed.get(name) for name in FILES} == FILES
    assert service.stats.errors == []


def test_matchweek_tells_two_meetings_in_one_year_apart(service) -> None:
    service.run(
        "EPL.2026.01.Arsenal.vs.Liverpool.1080p.WEB.h264-X.mkv",
        "EPL.2026.20.Arsenal.vs.Liverpool.1080p.WEB.h264-X.mkv",
        "EPL.2027.01.Arsenal.vs.Liverpool.1080p.WEB.h264-X.mkv",
    )

    assert _numbers(service.library()) == {
        "EPL.2026.01.Arsenal.vs.Liverpool.1080p.WEB.h264-X.mkv": "English Premier League 2026-2027 - S01E01",
        "EPL.2026.20.Arsenal.vs.Liverpool.1080p.WEB.h264-X.mkv": "English Premier League 2025-2026 - S20E01",
    }


def test_two_games_on_one_day_need_the_home_team(service) -> None:
    unclear = "NHL 2026 RS Toronto Maple Leafs vs Montreal Canadiens 19 09 1080pEN60fps.mkv"
    at_toronto = "NHL RS 2026 Montreal Canadiens @ Toronto Maple Leafs 19 09 720pEN60fps.mkv"
    at_montreal = "NHL RS 2026 Toronto Maple Leafs @ Montreal Canadiens 19 09 720pEN60fps.mkv"

    service.run(unclear, at_toronto, at_montreal)

    assert _numbers(service.library()) == {
        at_montreal: "NHL 2026-2027 - S00E01",
        at_toronto: "NHL 2026-2027 - S00E02",
    }


def test_file_waits_while_the_other_season_cannot_be_loaded(service) -> None:
    name = "UEFA.Champions.League.2026.Arsenal.vs.Inter.Milan.1080pEN50fps.mkv"
    later = service.shows["uefa-champions-league-2026-2027"]
    service.shows["uefa-champions-league-2026-2027"] = None

    service.run(name)
    assert service.library() == {}
    assert any("could not be loaded" in warning for warning in service.stats.warnings)

    service.shows["uefa-champions-league-2026-2027"] = later
    service.run()
    assert _numbers(service.library()) == {name: "UEFA Champions League 2025-2026 - S07E01"}


def test_file_that_fits_two_seasons_is_left_alone(service) -> None:
    show = service.shows["nfl-2026"]
    twin = _show("nfl-2027", "NFL 2027", [(17, "Week 17", [("Kansas City Chiefs at Denver Broncos", "2027-01-03")])])
    service.shows = {"nfl-2026": show, "nfl-2027": twin}

    service.run("NFL 03-01-2027 Week 17 Kansas City Chiefs vs Denver Broncos 1080p60_EN_FOX.mkv")

    assert service.library() == {}
    assert any("Fits both NFL 2026 and NFL 2027" in warning for warning in service.stats.warnings)


def test_new_season_is_used_as_soon_as_it_exists(service, caplog) -> None:
    name = "UFC.336.Van.vs.Kape.PPV.1080p.WEB.h264-VERUM.mkv"
    show = service.shows.pop("ufc-2027")
    processor = service.run(name)
    assert service.library() == {}

    service.shows["ufc-2027"] = show
    with caplog.at_level(logging.INFO):
        processor.process_all()
        processor.process_all()

    assert _numbers(service.library()) == {name: "UFC 2027 - S03E03"}
    assert (
        sum(
            "New Season Found" in record.getMessage() and "ufc-2027" in record.getMessage() for record in caplog.records
        )
        == 1
    )


def test_library_survives_an_outage(service, monkeypatch) -> None:
    names = [name for name, place in FILES.items() if place]
    records = len(list(service.run(*names).processed_store.iter_all()))
    before = service.library()

    def unreachable(*_args, **_kwargs):
        raise TVSportsDBUnreachableError("down")

    monkeypatch.setattr("playbook.metadata_loader._load_show_from_api", unreachable)
    monkeypatch.setattr(TVSportsDBClient, "list_show_slugs", lambda _: [])
    processor = service.run()

    assert service.library() == before
    assert service.stats.errors == []
    assert len(list(processor.processed_store.iter_all())) == records == len(names)


def test_own_sport_keeps_its_meaning(service) -> None:
    own = "[{id: ufc, name: Mine, show_slug: ufc-2026, pattern_sets: [ufc]}, {id: nhl, name: Off, enabled: false, show_slug: x}]"

    processor = service.run("UFC.336.Van.vs.Kape.PPV.1080p.WEB.h264-VERUM.mkv", sports=own)

    assert service.library() == {}
    ids = {sport.id for sport in processor.config.sports}
    assert "ufc" in ids
    assert not {sport_id for sport_id in ids if sport_id.startswith(("ufc_", "nhl"))}


def test_changing_settings_keeps_the_found_seasons(service, monkeypatch) -> None:
    processor = service.run()
    monkeypatch.setattr(type(processor._dynamic_loader), "saved_show_slugs", lambda _: list(service.shows))

    processor.replace_config(service.config())

    assert "ufc_2027" in {sport.id for sport in processor.config.sports}


@pytest.mark.parametrize("gone", [False, True])
def test_records_from_before_nhl_2026_27_do_not_move_files(service, gone) -> None:
    """Until 2.25 the id nhl_2026 stood for the 2025-26 show."""
    name = "NHL RS 2025 Montreal Canadiens vs Toronto Maple Leafs 08 10 720pEN60fps.mkv"
    processor = service.run(name)
    before = service.library()
    record = processor.processed_store.get_by_source(str(service.root / "source" / name))
    record.sport_id = "nhl_2026"
    processor.processed_store.record_processed(record)
    if gone:
        (service.root / "source" / name).unlink()
    digests = processor.metadata_fingerprints
    digests.update("nhl_2026", digests.get("nhl_2025"))
    digests.save()

    service.run()
    service.run()

    assert service.library() == before


def test_show_under_another_id_is_not_added_again(service) -> None:
    own = "[{id: my_ufc, name: Mine, show_slug: ufc-2027, pattern_sets: [ufc]}]"

    processor = service.run(sports=own)

    assert [sport.id for sport in processor.config.sports if sport.show_slug == "ufc-2027"] == ["my_ufc"]


def test_show_that_a_template_covers_is_not_added(service) -> None:
    own = "[{id: my_ufc, name: Mine, show_slug_template: 'ufc-{year}', pattern_sets: [ufc]}]"

    processor = service.run(sports=own)

    assert not [sport.id for sport in processor.config.sports if sport.show_slug == "ufc-2027"]


@pytest.mark.parametrize(
    "sport",
    ["{id: ufc_2027, name: Off, enabled: false}", "{id: x, name: Off, enabled: false, show_slug: ufc-2027}"],
)
def test_switched_off_season_stays_off(service, sport) -> None:
    processor = service.run("UFC.336.Van.vs.Kape.PPV.1080p.WEB.h264-VERUM.mkv", sports=f"[{sport}]")

    assert "ufc-2027" not in {sport.show_slug for sport in processor.config.sports}
    assert service.library() == {}


def test_disabled_sports_covers_found_seasons(service) -> None:
    path = service.root / "config.yaml"
    service.config()
    path.write_text(path.read_text().replace("settings:\n", "settings:\n  disabled_sports: [ufc_2027]\n"))

    sports = Processor(load_config(path), enable_notifications=False)._load_sports()

    assert sports
    assert "ufc-2027" not in {runtime.sport.show_slug for runtime in sports}


def test_template_and_discovery_together_are_refused(service) -> None:
    own = "[{id: x, name: X, show_slug_template: 'ufc-{year}', season_discovery: {show_slug: 'ufc-{year}'}}]"

    with pytest.raises(ValueError, match="either season_discovery or show_slug_template"):
        service.config(own)


def test_new_settings_are_complete_when_they_are_published(service, monkeypatch) -> None:
    processor = service.run()
    monkeypatch.setattr(type(processor._dynamic_loader), "saved_show_slugs", lambda _: list(service.shows))
    published = []
    monkeypatch.setattr(
        Processor,
        "__setattr__",
        lambda self, name, value: (
            published.append({sport.id for sport in value.sports}) if name == "config" else None,
            object.__setattr__(self, name, value),
        )[1],
    )

    processor.replace_config(service.config())

    assert len(published) == 1
    assert "ufc_2027" in published[0]


LEAGUES = [
    _show(
        "nba-2025-2026",
        "NBA 2025-2026",
        [
            (
                13,
                "Week 13",
                [
                    ("Boston Celtics at Miami Heat", "2026-01-15"),
                    ("Boston Celtics at Miami Heat", "2026-01-17"),
                    ("Utah Jazz at Dallas Mavericks", "2026-01-15"),
                    ("Detroit Pistons at New York Knicks", "2026-01-16"),
                ],
            ),
            (16, "Week 16", [("New York Knicks at Detroit Pistons", "2026-02-06")]),
            (20, "Week 20", [("Utah Jazz at Dallas Mavericks", "2026-03-06")]),
        ],
    ),
    _show(
        "nba-2026-2027",
        "NBA 2026-2027",
        [
            (4, "Week 4", [("New York Knicks at Detroit Pistons", "2026-11-13")]),
            (20, "Week 20", [("Utah Jazz at Dallas Mavericks", "2027-03-05")]),
        ],
    ),
    _show(
        "nfl-2025",
        "NFL 2025",
        [
            (5, "Week 5", [("Dallas Cowboys at New York Jets", "2025-10-05")]),
            (12, "Week 12", [("New England Patriots at Miami Dolphins", "2025-11-23")]),
            (18, "Week 18", [("Miami Dolphins at New England Patriots", "2026-01-04")]),
        ],
    ),
    _show("nfl-2026", "NFL 2026", [(3, "Week 3", [("Miami Dolphins at New England Patriots", "2026-09-27")])]),
    _show(
        "english-premier-league-2025-2026",
        "English Premier League 2025-2026",
        [
            (3, "Matchweek 3", [("Manchester United vs Fulham", "2025-08-30")]),
            (19, "Matchweek 19", [("Sunderland vs Manchester City", "2026-01-01")]),
        ],
    ),
    _show(
        "english-premier-league-2026-2027",
        "English Premier League 2026-2027",
        [
            (2, "Matchweek 2", [("Bournemouth vs Everton", "2026-08-29"), ("Brentford vs Fulham", "2026-08-29")]),
            (19, "Matchweek 19", [("Sunderland vs Hull City", "2027-01-02")]),
            (27, "Matchweek 27", [("Hull City vs Manchester City", "2027-02-27")]),
            (38, "Matchweek 38", [("Manchester United vs Fulham", "2027-05-30")]),
        ],
    ),
]

GAMES = {
    # Another game: one of the two teams plays someone else that day
    "EPL.2026.08.29.Everton.vs.Brentford.1080p50.x264.EN.SKY.mkv": None,
    "NFL.2025.10.05.Dallas.Cowboys.Vs.San.Francisco.49ers.720p.WEB.mkv": None,
    "NBA.2026.01.15.Celtics.vs.Mavericks.1080p.WEB.h264-X.mkv": None,
    # The same teams again two days later
    "NBA.2026.01.15.Celtics.vs.Heat.1080p.WEB.h264-X.mkv": "NBA 2025-2026 - S13E01",
    "NBA.2026.01.17.Celtics.vs.Heat.1080p.WEB.h264-X.mkv": "NBA 2025-2026 - S13E02",
    "NBA.2026.01.16.Celtics.vs.Heat.1080p.WEB.h264-X.mkv": None,
    # A team name that is not on any list, on the day the other team plays
    "NBA.2026.01.15.Uta.Vs.Mavericks.1080p.WEB.h264-X.mkv": "NBA 2025-2026 - S13E03",
    # No date, but a year and a round
    "NFL.2025.Week.18.Miami.Dolphins.vs.New.England.Patriots.1080p.mkv": "NFL 2025 - S18E01",
    "NBA.2026.Week.16.New.York.Knicks.vs.Detroit.Pistons.1080p.mkv": "NBA 2025-2026 - S16E01",
    "EPL 2026 2027 Week 38 Manchester United vs Fulham 1080p.mkv": "English Premier League 2026-2027 - S38E01",
    "NFL.2025.12.Miami.Dolphins.vs.New.England.Patriots.1080p.mkv": "NFL 2025 - S12E01",
    # The same teams in the same round of both seasons, and a year that fits either
    "NBA.2026.Week.20.Utah.Jazz.vs.Dallas.Mavericks.1080p.mkv": None,
    # A year only, and the teams meet more than once in it
    "NBA.2026.New.York.Knicks.vs.Detroit.Pistons.1080p.mkv": None,
    # Clubs that share a word
    "EPL.2026.19.Sunderland.vs.Hull.City.1080p.mkv": "English Premier League 2026-2027 - S19E01",
    "EPL.2027.27.Hull.City.vs.Manchester.City.1080p.mkv": "English Premier League 2026-2027 - S27E01",
    "EPL.2027.19.Manchester.United.vs.City.1080p.mkv": None,
}


def test_games_are_told_apart_by_teams_date_and_round(service) -> None:
    service.shows = {show.key: show for show in LEAGUES}

    service.run(*GAMES)

    placed = _numbers(service.library())
    assert {name: placed.get(name) for name in GAMES} == GAMES


def test_own_league_never_gets_another_game(service) -> None:
    own = "[{id: mine, name: Mine, show_slug: nba-2025-2026, pattern_sets: [nba]}]"
    service.shows = {show.key: show for show in LEAGUES}
    right = "NBA RS 2026 Boston Celtics vs Miami Heat 17 01 1080pEN60fps.mkv"
    between = "NBA RS 2026 Boston Celtics vs Miami Heat 16 01 1080pEN60fps.mkv"
    another = "NBA RS 2026 Boston Celtics vs Dallas Mavericks 15 01 1080pEN60fps.mkv"

    service.run(right, between, another, sports=own)

    assert _numbers(service.library()) == {right: "NBA 2025-2026 - S13E02"}


SNOOKER = {
    "snooker-world-championship": [("Final - Shaun Murphy vs Wu Yize", "2026-05-04")],
    "snooker-masters": [("R1 - Judd Trump vs Mark Allen", "2026-01-12")],
    "snooker-german-masters": [("R2 - Judd Trump vs Mark Allen", "2026-01-28")],
    "snooker-uk-championship": [
        ("Quarter Final - Judd Trump vs Ronnie O'Sullivan", "2026-12-04"),
        ("Semi Final - Judd Trump vs Mark Allen", "2026-12-05"),
    ],
}


@pytest.fixture
def snooker(service) -> Service:
    for slug, matches in SNOOKER.items():
        name = " ".join(word.capitalize() for word in slug.split("-")[1:]).replace("Uk", "UK")
        service.shows[slug] = _show(slug, f"Snooker - {name}", [(2026, "2026", matches)])
    return service


def test_every_tournament_becomes_a_sport(snooker) -> None:
    sports = add_discovered_seasons(snooker.config().sports, snooker.shows)
    found = {sport.id: (sport.name, sport.show_slug) for sport in sports if sport.base_id == "snooker"}

    assert found == {
        "snooker_world_championship": ("Snooker World Championship", "snooker-world-championship"),
        "snooker_masters": ("Snooker Masters", "snooker-masters"),
        "snooker_german_masters": ("Snooker German Masters", "snooker-german-masters"),
        "snooker_uk_championship": ("Snooker UK Championship", "snooker-uk-championship"),
    }
    assert add_discovered_seasons(sports, snooker.shows) == sports


@pytest.mark.parametrize(
    "off", ["snooker_masters", "snooker-masters", "snooker_world_championship", "snooker-world-championship"]
)
def test_one_tournament_can_be_switched_off(snooker, off) -> None:
    for _ in range(2):
        sports = add_discovered_seasons(snooker.config().sports, snooker.shows, {off})
        used = {sport.show_slug for sport in sports if sport.base_id == "snooker" and sport.enabled}
        assert used == set(SNOOKER) - {off.replace("_", "-")}


@pytest.mark.parametrize("slug", ["snooker-world-championship", "snooker-uk-championship"])
@pytest.mark.parametrize("sport_id", ["mine", "snooker_world_championship"])
def test_a_tournament_in_your_own_config_keeps_its_files(snooker, slug, sport_id) -> None:
    show = snooker.shows[slug]
    title = show.seasons[0].episodes[0].title
    round_, players = title.split(" - ")
    name = f"Snooker {show.title.split(' - ')[1]} 2026 {round_} {players} 1080p.mkv".replace("Quarter Final", "QF")
    own = (
        f"[{{id: {sport_id}, name: Mine, show_slug: {slug}, "
        "destination: {root_template: Mine, season_dir_template: '2026', episode_template: 'S{season_number}E{episode_number}.mkv'}, "
        f"file_patterns: [{{regex: '(?P<year>2026) .*1080p', season_selector: {{mode: round, group: year}}, "
        f'episode_selector: {{group: session, default_value: "{title}"}}}}]}}]'
    )
    processor = snooker.run(name, sports=own)
    before = snooker.library()
    assert list(before) == [name] and before[name].startswith("Mine/")

    show.seasons[0].episodes[0].summary = "changed"
    processor.process_all()

    assert snooker.library() == before
    used = [sport.name for sport in processor.config.sports if sport.show_slug == slug and sport.enabled]
    assert used == ["Mine"]


def test_snooker_files_are_linked_and_named_after_the_tournament(snooker) -> None:
    names = [
        "Snooker-2026-12-04_Judd Trump@Ronnie O'Sullivan_UK Championship_QF_720p50.mkv",
        "Snooker 25-12-2026-Mark Allen@Judd Trump-UK_Championship-SF-720p50.mkv",
        "Snooker-2026-01-28_Mark Allen@Judd Trump_German Masters_R2_720p50.mkv",
        "Snooker-2026-12-12-Shoot Out-Round 3_720p50.mkv",
        "Snooker.UK.Championship.2026.QF.Judd.Trump.vs.Ronnie.OSullivan.1080p.WEB.h264-GRP-sample.mkv",
    ]

    snooker.run(*names)

    assert snooker.library() == {
        names[0]: (
            "Snooker - UK Championship/2026/"
            "Snooker - UK Championship - S2026E01 - Quarter Final - Judd Trump vs Ronnie O_Sullivan.mkv"
        ),
        names[1]: (
            "Snooker - UK Championship/2026/"
            "Snooker - UK Championship - S2026E02 - Semi Final - Judd Trump vs Mark Allen.mkv"
        ),
        names[2]: (
            "Snooker - German Masters/2026/Snooker - German Masters - S2026E01 - R2 - Judd Trump vs Mark Allen.mkv"
        ),
    }
    assert snooker.stats.errors == []
    assert snooker.stats.warnings == []


def test_a_renumbered_match_moves_its_file(snooker) -> None:
    name = "Snooker-2026-12-04_Judd Trump@Ronnie O'Sullivan_UK Championship_QF_720p50.mkv"
    processor = snooker.run(name)
    matches = [("R1 - Judd Trump vs Mark Allen", "2026-12-01"), *SNOOKER["snooker-uk-championship"]]
    snooker.shows["snooker-uk-championship"] = _show(
        "snooker-uk-championship", "Snooker - UK Championship", [(2026, "2026", matches)]
    )

    processor.process_all()

    assert list(snooker.library().values()) == [
        "Snooker - UK Championship/2026/"
        "Snooker - UK Championship - S2026E02 - Quarter Final - Judd Trump vs Ronnie O_Sullivan.mkv"
    ]


def _own_snooker(tournaments: str, more: str = "") -> str:
    return f"{{id: mine, name: Mine, show_slug: x, pattern_sets: [snooker], tournaments: {tournaments}{more}}}"


def test_tournaments_in_your_own_config(snooker) -> None:
    processor = snooker.run(
        sports=f"[{_own_snooker("{show_slug: 'snooker-{tournament}'}")}, {{id: snooker, enabled: false, name: Off, show_slug: y}}]"
    )

    assert {sport.id for sport in processor.config.sports if sport.tournaments} == {
        "mine",
        "mine_german_masters",
        "mine_masters",
        "mine_uk_championship",
        "mine_world_championship",
    }


def test_tournaments_are_found_without_the_default_sports(snooker) -> None:
    name = "Snooker-2026-12-04_Judd Trump@Ronnie O'Sullivan_UK Championship_QF_720p50.mkv"
    own = _own_snooker("{show_slug: 'snooker-{tournament}'}")
    processor = snooker.run(name, sports=f"[{own}]", settings="  use_default_sports: false\n")
    assert {sport.base_id for sport in processor.config.sports} == {"mine"}
    assert list(snooker.library()) == [name]


def test_two_sports_can_list_the_same_tournament(snooker) -> None:
    name = "Snooker World Championship 2026 Final Shaun Murphy vs Wu Yize 1080p.mkv"
    own = _own_snooker("{show_slug: 'snooker-{tournament}'}").replace(
        "show_slug: x", "show_slug: snooker-world-championship"
    )
    snooker.run(name, sports=f"[{own}]")
    assert list(snooker.library()) == [name]


def test_a_tournament_that_is_gone_disappears(snooker) -> None:
    sports = add_discovered_seasons(snooker.config().sports, snooker.shows)
    again = add_discovered_seasons(sports, ["snooker-masters"])
    assert [sport.id for sport in again if sport.base_id == "snooker"] == [
        "snooker_world_championship",
        "snooker_masters",
    ]


def test_the_first_tournament_you_list_is_the_template(snooker) -> None:
    name = "Snooker-2026-01-28_Mark Allen@Judd Trump_German Masters_R2_720p50.mkv"
    variants = (
        ", variants: [{id_suffix: world_championship, show_slug: snooker-world-championship}, "
        "{id_suffix: uk_championship, show_slug: snooker-uk-championship, destination: {root_template: UK only}}]"
    )
    own = _own_snooker("{show_slug: 'snooker-{tournament}'}", variants).replace("id: mine", "id: snooker")
    snooker.run(name, sports=f"[{own}]")
    assert snooker.library()[name].startswith("Snooker - German Masters/")


@pytest.mark.parametrize(
    ("tournaments", "more", "message"),
    [
        ("{show_slug: snooker-masters}", "", "must contain {tournament}"),
        ("{show_slug: 'snooker-{tournament}'}", ", season_discovery: {show_slug: 'x-{year}'}", "use only one of"),
    ],
)
def test_wrong_tournaments_in_your_own_config(service, tournaments, more, message) -> None:
    with pytest.raises(ValueError, match=message):
        service.config(f"[{_own_snooker(tournaments, more)}]")


@pytest.mark.parametrize(("slug", "valid"), [("snooker-{tournament}", True), ("snooker-masters", False)])
def test_the_validator_knows_tournaments(slug, valid) -> None:
    sport = {"id": "mine", "show_slug": "x", "pattern_sets": ["snooker"], "tournaments": {"show_slug": slug}}
    assert validate_config_data({"settings": {}, "sports": [sport]}).is_valid is valid
