"""World Sportbike: no real release name is known, so the names follow World Superbike and Supersport."""

from __future__ import annotations

from fnmatch import fnmatchcase

import pytest

from playbook.config import SeasonSelector, SportConfig, load_config
from playbook.matcher import compile_patterns, match_file_to_episode
from playbook.matcher.season_selector import select_season
from playbook.models import Episode, Season, Show
from playbook.validation import validate_config_data

SESSIONS = {
    "Free Practice": ["FP", "Practice"],
    "Superpole": [],
    "Warm Up One": ["Warm Up 1"],
    "Race One": [],
    "Warm Up Two": ["Warm Up 2"],
    "Race Two": [],
}
SPORTBIKE = {
    2026: [
        "Pirelli Portuguese Round",
        "Pirelli Dutch Round",
        "Czech Round",
        "Aragon Round",
        "Pirelli Emilia-Romagna Round",
        "Acerbis French Round",
        "Acerbis Italian Round",
        "Pirelli Spanish Round",
    ],
    2027: [
        "Pirelli Portuguese Round",
        "Valencian Round",
        "Pirelli Dutch Round",
        "Aragon Round",
        "Emilia-Romagna Round",
        "Prosecco DOC UK Round",
        "Acerbis French Round",
        "Estoril Round",
    ],
}


def _show(year: int, rounds: list[str]) -> Show:
    return Show(
        key=f"world-sportbike-{year}",
        title=f"World Sportbike {year}",
        summary=None,
        metadata={},
        seasons=[
            Season(
                key=str(number),
                title=title,
                summary=None,
                index=number,
                display_number=number,
                round_number=number,
                episodes=[
                    Episode(
                        title=session,
                        summary=None,
                        originally_available=None,
                        index=position,
                        display_number=position,
                        aliases=aliases,
                    )
                    for position, (session, aliases) in enumerate(SESSIONS.items(), 1)
                ],
            )
            for number, title in enumerate(rounds, 1)
        ],
    )


@pytest.fixture(scope="module")
def sports(tmp_path_factory: pytest.TempPathFactory) -> dict[str, SportConfig]:
    path = tmp_path_factory.mktemp("config") / "playbook.yaml"
    path.write_text("sports: []\n", encoding="utf-8")
    return {sport.id: sport for sport in load_config(path).sports}


@pytest.fixture(scope="module")
def find(sports: dict[str, SportConfig]):
    sport = sports["world_sportbike"]
    patterns = compile_patterns(sport)

    def find(name: str) -> str | None:
        year = next(year for year in SPORTBIKE if str(year) in name)
        if not any(fnmatchcase(name, glob) for glob in sport.source_globs):
            return None
        result = match_file_to_episode(name, sport, _show(year, SPORTBIKE[year]), patterns, suppress_warnings=True)
        return f"{result['season'].display_number}: {result['episode'].title}" if result else None

    return find


def test_the_show_follows_the_year(sports: dict[str, SportConfig]) -> None:
    assert [sports["world_sportbike"].resolve_show_slug(year) for year in (2026, 2027)] == [
        "world-sportbike-2026",
        "world-sportbike-2027",
    ]


@pytest.mark.parametrize(
    ("place", "own", "superbike", "year"),
    [
        ("Portugal.Algarve", 1, 2, 2026),
        ("Portugal", 1, 2, 2026),
        ("Netherlands", 2, 3, 2026),
        ("Czech.Republic", 3, 5, 2026),
        ("Spain.Aragon", 4, 6, 2026),
        ("Italy.Misano", 5, 7, 2026),
        ("France", 6, 9, 2026),
        ("Italy.Cremona", 7, 10, 2026),
        ("Spain.Jerez", 8, 12, 2026),
        ("Portugal.Algarve", 1, 2, 2027),
        ("Spain.Valencia", 2, 3, 2027),
        ("Netherlands", 3, 4, 2027),
        ("Spain.Aragon", 4, 5, 2027),
        ("Italy", 5, 7, 2027),
        ("UK", 6, 8, 2027),
        ("France.Magny-Cours", 7, 9, 2027),
        ("Portugal.Estoril", 8, 11, 2027),
    ],
)
def test_the_place_decides_the_round(find, place: str, own: int, superbike: int, year: int) -> None:
    for number in (own, superbike):
        name = f"WSPB.{year}.Round{number:02d}.{place}.Race.One.WEB-DL.1080p.H264.English-MWR.mkv"
        assert find(name) == f"{own}: Race One"


@pytest.mark.parametrize(
    ("written", "session"),
    [
        ("FP", "Free Practice"),
        ("FP1", "Free Practice"),
        ("Superpole", "Superpole"),
        ("Race.One", "Race One"),
        ("Race.2", "Race Two"),
        ("Warm.Up.One", "Warm Up One"),
        ("Warm.Up.2", "Warm Up Two"),
        ("Race", None),
        ("Warm.Up", None),
        ("FP2", None),
        ("Superpole.Race", None),
        ("Race.One.Highlights", None),
    ],
)
def test_sessions(find, written: str, session: str | None) -> None:
    name = f"WSPB.2026.Round03.Netherlands.{written}.TNT.WEB-DL.1080p.H264.DDP5.1.English-MWR.mkv"
    assert find(name) == (f"2: {session}" if session else None)


@pytest.mark.parametrize(
    ("missing", "written"), [("Free Practice", "FP"), ("Warm Up Two", "Warm.Up.2"), ("Race Two", "Race.2")]
)
def test_a_session_that_the_round_lacks_is_left_alone(sports, missing: str, written: str) -> None:
    sport = sports["world_sportbike"]
    show = _show(2026, SPORTBIKE[2026])
    name = f"WSPB.2026.Round02.Portugal.{written}.STAN.WEB-DL.1080p.H264.English-MWR.mkv"
    assert match_file_to_episode(name, sport, show, compile_patterns(sport))["episode"].title == missing
    for season in show.seasons:
        season.episodes = [episode for episode in season.episodes if episode.title != missing]
    assert match_file_to_episode(name, sport, show, compile_patterns(sport), suppress_warnings=True) is None


@pytest.mark.parametrize("prefix", ["WSPB", "WSSPB", "SPB", "WorldSPB", "World.Sportbike", "WorldSportbike"])
def test_likely_names_of_the_class(find, sports: dict[str, SportConfig], prefix: str) -> None:
    for separator in ". ":
        name = f"{prefix}.2026.Round05.Czech.Republic.Race.Two.WEB-DL.1080p.H264.English-MWR"
        name = f"{name.replace('.', separator)}.mkv"
        assert find(name) == "3: Race Two"
        assert [sport.id for sport in sports.values() if any(fnmatchcase(name, g) for g in sport.source_globs)] == [
            "world_sportbike"
        ]


@pytest.mark.parametrize(
    "name",
    [
        "WSPB.2026.Round07.Italy.Race.One.WEB-DL.1080p.H264.English-MWR.mkv",
        "WSPB.2026.Round06.Spain.Race.One.WEB-DL.1080p.H264.English-MWR.mkv",
        "WSPB.2026.Round01.Netherlands.Race.One.WEB-DL.1080p.H264.English-MWR.mkv",
        "WSPB.2026.Round03.Netherlands.Pre.Race.One.WEB-DL.1080p.H264.English-MWR.mkv",
        "WSPB.2026.Round03.Netherlands.Race.One.TNT.Highlights.WEB-DL.1080p.H264.English-MWR.mkv",
        "WSPB.2026.Round11.Portugal.Race.One.WEB-DL.1080p.H264.English-MWR.mkv",
        "WSPB.2027.Round10.Italy.Race.One.WEB-DL.1080p.H264.English-MWR.mkv",
        "WSPB.2026.Round04.Hungary.Race.One.WEB-DL.1080p.H264.English-MWR.mkv",
        "WSPB.2026.Round03.Netherlands.Misano.Race.One.WEB-DL.1080p.H264.English-MWR.mkv",
        "WorldSPB 2027 - Round 02 - SpanishGP - Full Weekend (1080p50 DornaRip HEVC AAC x265-deef).mkv",
        "Isle.of.Man.TT.2026x07.Sportbike.1.ITV4HD.1080p.mkv",
    ],
)
def test_unclear_files_are_left_alone(find, name: str) -> None:
    assert find(name) is None


@pytest.mark.parametrize(
    "place", ["Portugal.Sportbike", "Portugal.Algarve.Sportbike", "Portugal-Sportbike", "Portugal.WorldSportbike"]
)
def test_sportbike_under_the_superbike_name_is_not_a_superbike_race(find, sports, place: str) -> None:
    name = f"WSBK.2026.Round02.{place}.Race.One.WEB-DL.1080p.H264.English-MWR.mkv"
    superbike = sports["world_superbike"]
    for text in (name, name.removesuffix(".mkv").replace(".", " ") + ".mkv"):
        assert find(text) == "1: Race One"
        assert not any(pattern.regex.search(text) for pattern in compile_patterns(superbike))
        real = (
            text.replace("WorldSportbike", "Algarve").replace("Sportbike", "Algarve").replace("Portugal-", "Portugal.")
        )
        assert any(pattern.regex.search(real) for pattern in compile_patterns(superbike))


def test_a_round_that_is_not_a_number_gives_no_match() -> None:
    selector = SeasonSelector(mode="location", group="location", places={"Assen": ["Dutch"]})
    show = _show(2026, SPORTBIKE[2026])
    assert select_season(show, selector, {"location": "Assen", "round": "3"}).display_number == 2
    assert select_season(show, selector, {"location": "Assen", "round": "R3"}) is None


def test_the_validator_knows_places() -> None:
    selector = {"mode": "location", "group": "location", "places": {"Assen": ["Dutch"]}}
    sport = {"id": "x", "show_slug": "x", "file_patterns": [{"regex": "x", "season_selector": selector}]}
    assert validate_config_data({"settings": {}, "sports": [sport]}).is_valid
    selector["places"] = {"Assen": "Dutch"}
    assert not validate_config_data({"settings": {}, "sports": [sport]}).is_valid
