"""Snooker: every tournament is a show, and a file holds one match between two players."""

from __future__ import annotations

import copy
import datetime as dt
from fnmatch import fnmatchcase
from pathlib import Path

import pytest

from playbook.config import SportConfig, load_config
from playbook.matcher import compile_patterns, match_file_to_episode
from playbook.models import Episode, Season, Show
from playbook.season_discovery import add_discovered_seasons

DATA = Path(__file__).parent / "data"


def _load_shows() -> dict[str, Show]:
    """Read the tournaments as TVSportsDB had them on 2026-12-29."""
    shows: dict[str, Show] = {}
    for line in (DATA / "snooker_shows.tsv").read_text(encoding="utf-8").splitlines():
        first, second, third = line.split("\t")
        if first.startswith("# "):
            slug, year = first[2:], int(third)
            show = shows.setdefault(slug, Show(key=slug, title=second, summary=None, seasons=[], metadata={}))
            season = Season(
                key=f"{slug}-{year}",
                title=third,
                summary=None,
                index=year,
                display_number=year,
                round_number=year,
                episodes=[],
            )
            show.seasons.append(season)
        else:
            season.episodes.append(
                Episode(
                    title=third,
                    summary=None,
                    originally_available=dt.date.fromisoformat(second) if second else None,
                    index=int(first),
                    display_number=int(first),
                )
            )
    return shows


SHOWS = _load_shows()
FILES = [
    line.split("\t") for line in (DATA / "snooker_files.tsv").read_text(encoding="utf-8").splitlines() if line.strip()
]


@pytest.fixture(scope="module")
def sports(tmp_path_factory: pytest.TempPathFactory) -> list[SportConfig]:
    path = tmp_path_factory.mktemp("config") / "playbook.yaml"
    path.write_text("sports: []\n", encoding="utf-8")
    return [sport for sport in add_discovered_seasons(load_config(path).sports, SHOWS) if sport.base_id == "snooker"]


@pytest.fixture(scope="module")
def find(sports: list[SportConfig]):
    patterns = {sport.id: compile_patterns(sport) for sport in sports}

    def find(name: str) -> list[str]:
        """Return every episode that any tournament files the name as."""
        if not any(fnmatchcase(name, glob) for glob in sports[0].source_globs):
            return []
        found = []
        for sport in sports:
            result = match_file_to_episode(name, sport, SHOWS[sport.show_slug], patterns[sport.id])
            if result:
                code = f"S{result['season'].display_number}E{result['episode'].display_number:02d}"
                found.append(f"{sport.show_slug.removeprefix('snooker-')} {code}")
        return found

    return find


@pytest.fixture(scope="module")
def reasons(sports: list[SportConfig]):
    patterns = {sport.id: compile_patterns(sport) for sport in sports}

    def reasons(name: str) -> list[tuple[str, str]]:
        found: list[tuple[str, str]] = []
        for sport in sports:
            match_file_to_episode(name, sport, SHOWS[sport.show_slug], patterns[sport.id], diagnostics=found)
        return [(severity, text) for severity, text in found if "The name does not say Snooker" not in text]

    return reasons


def test_every_tournament_has_its_own_sport(sports: list[SportConfig]) -> None:
    assert {sport.show_slug for sport in sports} == set(SHOWS)
    assert len({sport.id for sport in sports}) == len({sport.name for sport in sports}) == len(SHOWS) == 24


@pytest.mark.parametrize(("name", "slug", "year", "number"), FILES, ids=[entry[0] for entry in FILES])
def test_real_downloads(find, name: str, slug: str, year: str, number: str) -> None:
    expected = [f"{slug.removeprefix('snooker-')} S{year}E{int(number):02d}"] if slug else []
    assert find(name) == expected


def _names(show: Show, season: Season, episode: Episode) -> list[str]:
    label, *session, matchup = episode.title.split(" - ")
    one, two = matchup.split(" vs ")
    event = show.title.removeprefix("Snooker - ")
    session_text = session[0] if session else ""
    written = {
        "Final": ("Final", "FINAL", "final"),
        "Semi Final": ("SF", "Semi-Final", "semi.final"),
        "Quarter Final": ("QF", "Quarter-Final", "quarter.final"),
        "Wildcard": ("Wildcard", "Wildcard Round", "wild.card"),
        "R1": ("R1", "Round 1", "1st.round"),
        "R2": ("R2", "Round 2", "2nd.round"),
        "R3": ("R3", "Round 3", "3rd.round"),
        "R4": ("R4", "Round 4", "round.4"),
    }[label]
    aired = episode.originally_available
    wrong = aired.replace(day=aired.day % 28 + 1, month=aired.month % 12 + 1)

    def dotted(*parts: str) -> str:
        return ".".join(parts).lower().replace("'", "").replace(" ", ".").replace("-", ".").replace("..", ".")

    event_first = [event, str(season.display_number), written[2], session_text, one, "vs", two]
    return [
        f"Snooker-{aired}_{one}@{two}_{event}_{written[0]}{'_' * bool(session)}{session_text}_720p50.mkv",
        f"Snooker {aired:%d-%m-%Y}-{two}@{one}-{event.replace(' ', '_')}-{written[1]} {session_text}-720p50.mkv",
        f"Snooker-{wrong}_{one}@{two}_{event}_{written[0]} {session_text}_720p50.mkv",
        f"snooker.{dotted(*filter(None, event_first))}.1080p.web.h264-epoworks.mkv",
    ]


@pytest.mark.parametrize("slug", SHOWS)
def test_every_match_of_every_tournament_is_found(find, slug: str) -> None:
    show = SHOWS[slug]
    wrong = {
        name: found
        for season in show.seasons
        for episode in season.episodes
        if " vs " in episode.title
        for name in _names(show, season, episode)
        if (found := find(name))
        != [f"{slug.removeprefix('snooker-')} S{season.display_number}E{episode.display_number:02d}"]
    }
    assert wrong == {}


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("World.Snooker.Championship.2026.Final.Shaun.Murphy.vs.Wu.Yize.1080p.WEB.h264-EPOWORKS.mkv", "S2026E31"),
        ("World.Championship.Snooker.2026.Final.Shaun.Murphy.v.Wu.Yize.720p.HDTV.x264-GRP.mkv", "S2026E31"),
        ("Snooker World Championships 2026 Final Shaun Murphy vs Wu Yize 720p.mkv", "S2026E31"),
        ("www.UIndex.org    -    World.Snooker.Championship.2026.Final.Shaun.Murphy.vs.Wu.Yize.1080p.mkv", "S2026E31"),
    ],
)
def test_other_ways_to_write_the_world_championship(find, name: str, expected: str) -> None:
    assert find(name) == [f"world-championship {expected}"]


@pytest.mark.parametrize(
    "name",
    [
        "Snooker 04-12-2026 Ronnie O'Sullivan vs Judd Trump UK Championship QF 720p50 EN Eurosport.mkv",
        "Snooker 04-12-2026 UK Championship Quarter Final Judd Trump vs Ronnie O’Sullivan 1080p50 EN BBC.mkv",
        "Snooker.UK.Championship.2026.Last.8.Judd.Trump.vs.Ronnie.OSullivan.1080p.WEB.h264-GRP.mkv",
        "Snooker.UK.Championship.2026.Quarter.Final.Judd.Trump.vs.Ronnie.OSulivan.1080p.WEB.h264-GRP.mkv",
        "Snooker.UK.Championship.2026.QF.Trump.Judd.vs.OSullivan.Ronnie.1080p.WEB.h264-GRP.mkv",
    ],
)
def test_other_ways_to_write_the_same_match(find, name: str) -> None:
    assert find(name) == ["uk-championship S2026E26"]


UNCLEAR = {
    "no such match": "Snooker.UK.Championship.2026.Quarter.Final.Judd.Trump.vs.Steve.Davis.1080p.WEB.mkv",
    "other round": "Snooker.UK.Championship.2026.Semi.Final.Judd.Trump.vs.Ronnie.OSullivan.1080p.WEB.mkv",
    "two rounds": "Snooker.UK.Championship.2026.QF.SF.Judd.Trump.vs.Ronnie.OSullivan.1080p.WEB.mkv",
    "other year": "Snooker.UK.Championship.2025.Quarter.Final.Judd.Trump.vs.Ronnie.OSullivan.1080p.WEB.mkv",
    "no year": "Snooker.UK.Championship.Quarter.Final.Judd.Trump.vs.Ronnie.OSullivan.1080p.WEB.mkv",
    "surnames only": "Snooker.UK.Championship.2026.Quarter.Final.Trump.vs.OSullivan.1080p.WEB.mkv",
    "wrong date and no round": "Snooker-2026-06-04_Judd Trump@Ronnie O'Sullivan_UK Championship_720p50.mkv",
    "misspelled and no round": "Snooker-2026-12-04_Judd Trump@Ronnie OSulivan_UK Championship_720p50.mkv",
    "part of a match": "Snooker.UK.Championship.2026.Quarter.Final.Judd.Trump.vs.Ronnie.OSullivan.Part.2.1080p.mkv",
    "highlights": "Snooker.UK.Championship.2026.Quarter.Final.Judd.Trump.vs.Ronnie.OSullivan.Highlights.1080p.mkv",
    "highlights last": "Snooker.UK.Championship.2026.QF.Judd.Trump.vs.Ronnie.OSullivan.1080p.WEB.Highlights.mkv",
    "sample": "Snooker.UK.Championship.2026.QF.Judd.Trump.vs.Ronnie.OSullivan.1080p.WEB.h264-GRP-sample.mkv",
    "no tournament": "Snooker-2026-12-04_Judd Trump@Ronnie O'Sullivan_QF_720p50.mkv",
    "seniors": "Snooker.UK.Seniors.Championship.2026.Quarter.Final.Judd.Trump.vs.Ronnie.OSullivan.1080p.mkv",
    "women": "Snooker UK Championship Womens 2026 Quarter Final Judd Trump vs Ronnie O'Sullivan 1080p.mkv",
    "whole day": "UK Championship Snooker 2026. Day 6. BBC.mkv",
    "world championship part": "World.Snooker.Championship.2026.Final.Shaun.Murphy.vs.Wu.Yize.Part.4.1080p.WEB.h264.mkv",
}


@pytest.mark.parametrize("name", UNCLEAR.values(), ids=UNCLEAR)
def test_unclear_files_are_left_alone(find, name: str) -> None:
    assert find(name) == []


PARTS = [
    *(
        "_1",
        "_2",
        " (1)",
        "_P2",
        "-P2",
        " S2",
        "_1of2",
        "_1 of 2",
        " Evening",
        "_Day2",
        "_Frames1-8",
        " 2nd Half",
        "-Part2",
        "-CD1",
        "-EveningSession",
        "-SecondHalf",
        "-GRP [Highlights]",
        " Eurosport (1)",
        " Eurosport (2)",
        "_BBC_2",
        " AAC 1-2",
        "-pt2",
    ),
    *(
        " Highlights1",
        " HL",
        " Press Conference",
        " Analysis",
        " Mini Match",
        " 上半场",
        "上半场",
        "-sample",
        " Session 3",
    ),
]


@pytest.mark.parametrize("part", PARTS)
def test_a_part_named_after_the_resolution_is_left_alone(find, part: str) -> None:
    for start in (
        "Snooker-2026-12-04_Judd Trump@Ronnie O'Sullivan_UK Championship_QF_720p50",
        "Snooker.UK.Championship.2026.Quarter.Final.Judd.Trump.vs.Ronnie.OSullivan.1080p.WEB.h264",
    ):
        assert find(f"{start}.mkv") == ["uk-championship S2026E26"]
        assert find(f"{start}{part}.mkv") == []


@pytest.mark.parametrize(
    "ending",
    [
        *("720p50", "1080p.WEB.h264-EPOWORKS", "1080p.WEB-DL.AAC2.0.H.264-GRP", "2160p.WEB-DL.DDP5.1.H.265-GRP"),
        *(
            "1080p.AV1.10bit-MeGusta",
            "1080p.HEVC.x265-MeGusta[TGx]",
            "720p50 EN Eurosport",
            "1080p.WEB.h264.GERMAN-GRP",
        ),
        *(
            "GERMAN.1080p.WEB.h264-GRP",
            "1080p.iP.WEB-DL.AAC2.0.H.264-GRP",
            "1080p.HEVC.x265-MeGusta[eztv.re]",
            "iNTERNAL.1080p.WEB.h264-GRP",
            "TNT Sports 1 720p50",
            "BBC iPlayer WEB-DL 1080p",
            "BBC Two 720p",
            "1080p@50fps",
        ),
    ],
)
def test_release_details_do_not_matter(find, ending: str) -> None:
    start = "Snooker.UK.Championship.2026.Quarter.Final.Judd.Trump.vs.Ronnie.OSullivan"
    assert find(f"{start}.{ending}.mkv") == ["uk-championship S2026E26"]


@pytest.mark.parametrize(
    "group", ["EveningSession", "Part1of2", "2ndSession", "FirstHalf", "Womens", "Highlights", "CD2"]
)
def test_a_release_group_that_says_something_is_read(find, group: str) -> None:
    start = "Snooker.UK.Championship.2026.Quarter.Final.Judd.Trump.vs.Ronnie.OSullivan.1080p.WEB.h264"
    assert find(f"{start}-GRP.mkv") == ["uk-championship S2026E26"]
    assert find(f"{start}-{group}.mkv") == []


def test_a_word_right_after_the_resolution_is_not_a_release_group(find) -> None:
    start = "Snooker-2026-12-04_Judd Trump@Ronnie O'Sullivan_UK Championship_QF_720p50"
    assert find(f"{start}-Ceremony.mkv") == []


def test_numbers_between_known_words_are_not_dropped(find) -> None:
    for middle in ("Judd Trump (2) vs Ronnie O'Sullivan", "Judd Trump vs 2 Ronnie O'Sullivan"):
        assert find(f"Snooker UK Championship 2026 QF {middle} 1080p.mkv") == []
    assert find("Snooker UK Championship QF 2026 1-2 Judd Trump vs Ronnie O'Sullivan 1080p.mkv") == []


def test_a_number_on_a_name_is_not_a_misspelling(find) -> None:
    start = "Snooker World Championship 2026 Final Wu Yize vs Shaun Murph"
    assert find(f"{start}y.mkv") == find(f"{start}yy.mkv") == ["world-championship S2026E31"]
    assert find(f"{start}y2.mkv") == []


def test_a_round_can_be_written_twice(find) -> None:
    start = "Snooker UK Championship 2026 Judd Trump vs Ronnie O'Sullivan"
    assert find(f"{start} Quarter-Final (Last 8) 1080p.mkv") == ["uk-championship S2026E26"]
    assert find(f"{start} Quarter-Final (Last 16) 1080p.mkv") == []
    assert find(f"Snooker 04-12-2026 {start[8:]} Last 16 1080p.mkv") == []


def test_a_fitting_date_can_replace_the_round(find) -> None:
    assert find("Snooker-2026-12-04_Judd Trump@Ronnie O'Sullivan_UK Championship_720p50.mkv") == [
        "uk-championship S2026E26"
    ]


def test_a_longer_tournament_name_is_not_the_shorter_one(find) -> None:
    match = "Quarter.Final.Judd.Trump.vs.Ronnie.OSullivan.1080p.WEB.mkv"
    for season in SHOWS["snooker-masters"].seasons:
        for episode in season.episodes:
            label, matchup = episode.title.split(" - ")
            for event in (
                "Saudi Arabia Snooker Masters",
                "Snooker European Masters",
                "Snooker World Masters",
                "Snooker German Masters",
            ):
                assert find(f"{event} {season.title} {label} {matchup} 1080p.mkv") == []
    for event in ("Welsh.Open", "German.Masters", "World.Championship", "World.Open"):
        assert find(f"Snooker.{event}.Qualifiers.2026.{match}") == []


def test_a_match_with_one_episode_per_session_needs_the_session(find) -> None:
    show = SHOWS["snooker-tour-championship"]
    episode = show.seasons[0].episodes[0]
    label, session, matchup = episode.title.split(" - ")
    start = f"Snooker Tour Championship 2026 {label} {matchup}"
    expected = [f"tour-championship S2026E{episode.display_number:02d}"]

    assert find(f"{start} 1080p.mkv") == []
    assert find(f"{start} {session} 1080p.mkv") == expected
    assert find(f"{start} {session.replace('Session ', 'Part')} 1080p.mkv") == expected
    assert find(f"{start} 1st Session 1080p.mkv") == expected
    assert find(f"{start} Session 9 1080p.mkv") == []


def test_a_session_on_the_date_of_the_other_session_is_unclear(find) -> None:
    match = "Barry Hawkins@Thepchaiya Un-Nooh_Tour Championship_R1_Session"
    assert find(f"Snooker-2026-03-30_{match} 1_720p50.mkv") == ["tour-championship S2026E01"]
    assert find(f"Snooker-2026-03-31_{match} 2_720p50.mkv") == ["tour-championship S2026E06"]
    assert find(f"Snooker-2026-03-31_{match} 1_720p50.mkv") == []


def test_a_part_of_a_session_is_not_the_session(find) -> None:
    start = "Snooker Wuhan Open 2026 Final Zhao Xintong vs Chang Bingyu Session 1"
    assert find(f"{start} 720p50.mkv") == ["wuhan-open S2026E30"]
    assert find(f"{start} Part 1 720p50.mkv") == []


def _own_show(sports: list[SportConfig], slug: str, seasons: dict[int, tuple[str, str]]):
    show = Show(key=slug, title=SHOWS[slug].title, summary=None, metadata={}, seasons=[])
    for year, (title, aired) in seasons.items():
        episode = Episode(
            title=title,
            summary=None,
            originally_available=dt.date.fromisoformat(aired) if aired else None,
            index=1,
            display_number=1,
        )
        show.seasons.append(
            Season(key=str(year), title=str(year), summary=None, index=year, display_number=year, episodes=[episode])
        )
    sport = next(sport for sport in sports if sport.show_slug == slug)

    def find(name: str) -> int | None:
        result = match_file_to_episode(name, sport, show, compile_patterns(sport))
        return result["season"].display_number if result else None

    return find


def test_qualifiers(sports: list[SportConfig]) -> None:
    match = {2027: ("R1 - Jak Jones vs Tom Ford", "2027-04-06")}
    qualifiers = _own_show(sports, "snooker-world-championship-qualifiers", match)
    main = _own_show(sports, "snooker-world-championship", match)
    for name in (
        "World.Snooker.Championship.2027.Qualifiers.Round.1.Jak.Jones.vs.Tom.Ford.1080p.WEB.h264-GRP.mkv",
        "Snooker World Championship Qualifying 2027 R1 Jak Jones vs Tom Ford 1080p.mkv",
    ):
        assert (qualifiers(name), main(name)) == (2027, None)
    name = "World.Snooker.Championship.2027.Round.1.Jak.Jones.vs.Tom.Ford.1080p.WEB.h264-GRP.mkv"
    assert (qualifiers(name), main(name)) == (None, 2027)


def test_the_next_edition_is_not_filed_as_the_last_one(sports: list[SportConfig]) -> None:
    title = "R1 - Jak Jones vs Tom Ford"
    slug = "snooker-german-masters-qualifiers"
    for date in ("2026-12-15", "15-12-2026", "12-15-2026"):
        name = f"Snooker-{date}_Jak Jones@Tom Ford_German Masters Qualifiers_R1_720p50.mkv"
        assert _own_show(sports, slug, {2026: (title, "2025-12-10")})(name) is None
        assert _own_show(sports, slug, {2026: (title, "2025-12-10"), 2027: (title, "2026-12-15")})(name) == 2027


def test_german_is_a_tournament_and_not_a_language(sports: list[SportConfig]) -> None:
    find = _own_show(sports, "snooker-masters", {2026: ("Quarter Final - John Higgins vs Zhao Xintong", "2026-01-15")})
    assert find("Snooker 1080p Masters 2026 QF John Higgins vs Zhao Xintong German.mkv") == 2026
    assert find("Snooker 1080p German Masters 2026 QF John Higgins vs Zhao Xintong.mkv") is None


@pytest.mark.parametrize(
    ("name", "number"),
    [
        ("Snooker.Shoot.Out.2026.Round.1.Session.3.1080p.WEB.h264-GRP.mkv", 130),
        ("Snooker Shoot-Out 2026 2nd Round Session 2 720p50 EN Eurosport.mkv", 133),
        ("Snooker 2026 Shoot Out R4 720p50.mkv", 135),
        ("Snooker.Shoot.Out.2026.Quarter.Finals.Semi.Finals.and.Final.1080p.WEB.h264-GRP.mkv", 136),
        ("Snooker.Shoot.Out.2026.Final.SF.QF.1080p.WEB.h264-GRP.mkv", 136),
        ("Snooker-2026-12-13-Shoot Out-Round 3_720p50.mkv", 134),
        ("Snooker-2026-12-09_Aaron Hill@Mateusz Baranowski_Shoot Out_R1_720p50.mkv", 1),
    ],
)
def test_a_whole_session_is_an_episode(find, name: str, number: int) -> None:
    assert find(name) == [f"shoot-out S2026E{number:02d}"]


def test_a_session_does_not_replace_the_title_in_notifications(sports: list[SportConfig]) -> None:
    sport = next(sport for sport in sports if sport.show_slug == "snooker-shoot-out")
    name = "Snooker-2026-12-10-Shoot Out-Round 1-Session 3_720p50.mkv"
    result = match_file_to_episode(name, sport, SHOWS["snooker-shoot-out"], compile_patterns(sport))
    assert result["groups"] == {"year": "2026", "round": "round 1", "session_number": "3"}


UNCLEAR_SESSIONS = {
    "no session": "Snooker-2026-12-09-Shoot Out-Round 1_720p50.mkv",
    "no round and no date": "Snooker 2026 Shoot Out Session 1 720p50.mkv",
    "no round or session": "Snooker-2026-12-12-Shoot Out_720p50.mkv",
    "no year": "Snooker Shoot Out Round 1 Session 3 720p50.mkv",
    "other year": "Snooker-2025-12-12-Shoot Out-Round 3_720p50.mkv",
    "two years": "Snooker-2026-12-12-Shoot Out 2025-Round 3_720p50.mkv",
    "sessions counted per day": "Snooker-2026-12-10-Shoot Out-Round 1-Session 1_720p50.mkv",
    "date of another round": "Snooker-2026-12-11-Shoot Out-Round 1-Session 1_720p50.mkv",
    "day before the round": "Snooker-2026-12-11-Shoot Out-Round 3_720p50.mkv",
    "day and month swapped": "Snooker 12-10-2026-Shoot Out-Round 1-Session 1_720p50.mkv",
    "date long before": "Snooker-2026-05-01-Shoot Out-Round 3_720p50.mkv",
    "one match": "Snooker-2026-12-12-Shoot Out-Round 3-Full Match_720p50.mkv",
    "match after the codec": "Snooker.Shoot.Out.2026.Round.3.1080p.WEB.h264-Match12.mkv",
    "incomplete": "Snooker.Shoot.Out.2026.Round.3.1080p.WEB.h264-Incomplete.mkv",
    "part in one word": "Snooker-2026-12-11-Shoot Out-Round 2-PartOne_720p50.mkv",
    "one quarter final": "Snooker-2026-12-12-Shoot Out-QF1-SF-FINAL_720p50.mkv",
    "one semi final": "Snooker-2026-12-12-Shoot Out-QF-SF2-FINAL_720p50.mkv",
    "date without that session": "Snooker-2026-12-10-Shoot Out-Session 1_720p50.mkv",
    "date without matches": "Snooker-2026-12-13-Shoot Out-Session 1_720p50.mkv",
    "no such session": "Snooker-2026-12-11-Shoot Out-Round 2-Session 3_720p50.mkv",
    "session of a round in one piece": "Snooker-2026-12-12-Shoot Out-Round 3-Session 1_720p50.mkv",
    "two sessions": "Snooker-2026-12-11-Shoot Out-Round 2-Session 1-Session 2_720p50.mkv",
    "part of a session": "Snooker-2026-12-11-Shoot Out-Round 2-Session 1-Part 2_720p50.mkv",
    "part of a round": "Snooker-2026-12-11-Shoot Out-Round 2-Part 1_720p50.mkv",
    "one round of three": "Snooker-2026-12-12-Shoot Out-Final_720p50.mkv",
    "two rounds": "Snooker-2026-12-12-Shoot Out-Round 3-Round 4_720p50.mkv",
    "day": "Snooker 2026 Shoot Out Day 1 Session 1 720p50.mkv",
    "highlights": "Snooker-2026-12-12-Shoot Out-Round 3-Highlights_720p50.mkv",
    "sample": "snooker-2026-12-12-shoot out-round 3_720p50-sample.mkv",
    "players without a separator": "Snooker-2026-12-12-Shoot Out-Round 3-Zhang Anda_720p50.mkv",
    "other tournament": "Snooker-2026-12-12-Scottish Open-Round 3_720p50.mkv",
}


@pytest.mark.parametrize("name", UNCLEAR_SESSIONS.values(), ids=UNCLEAR_SESSIONS)
def test_an_unclear_session_is_left_alone(find, name: str) -> None:
    assert find(name) == []


def test_a_session_goes_to_its_own_year(sports: list[SportConfig]) -> None:
    title = "R3 - All Matches"
    find = _own_show(sports, "snooker-shoot-out", {2026: (title, "2026-12-12"), 2027: (title, "2027-12-11")})
    assert find("Snooker-2026-12-12-Shoot Out-Round 3_720p50.mkv") == 2026
    assert find("Snooker-2027-12-11-Shoot Out-Round 3_720p50.mkv") == 2027
    assert find("Snooker 2027 Shoot Out Round 3 720p50.mkv") == 2027
    assert find("Snooker 2028 Shoot Out Round 3 720p50.mkv") is None


def test_only_an_episode_with_whole_rounds_takes_a_file_without_players(sports: list[SportConfig]) -> None:
    name = "Snooker 2026 Shoot Out Round 3 720p50.mkv"
    for title in ("R3", "R3 - Match 5", "R3 - TBD vs TBD", "R3 - Highlights - All Matches", "All Matches"):
        assert _own_show(sports, "snooker-shoot-out", {2026: (title, "2026-12-12")})(name) is None
    find = _own_show(sports, "snooker-shoot-out", {2026: ("R1 - Session 1 - Highlights", "2026-12-09")})
    assert find("Snooker 2026 Shoot Out Round 1 Session 1 720p50.mkv") is None


def test_a_session_is_not_guessed_when_only_one_is_known(sports: list[SportConfig]) -> None:
    find = _own_show(sports, "snooker-shoot-out", {2026: ("R3 - All Matches", "2026-12-12")})
    assert find("Snooker-2026-12-12-Shoot Out_720p50.mkv") is None
    find = _own_show(sports, "snooker-shoot-out", {2026: ("R1 - Session 1", "2026-12-09")})
    assert find("Snooker-2026-12-09-Shoot Out-Session 1_720p50.mkv") == 2026
    assert find("Snooker-2026-12-10-Shoot Out-Session 1_720p50.mkv") is None


def test_two_episodes_for_the_same_session_are_unclear(sports: list[SportConfig]) -> None:
    sport = next(sport for sport in sports if sport.show_slug == "snooker-shoot-out")
    show = copy.deepcopy(SHOWS["snooker-shoot-out"])
    name = "Snooker-2026-12-12-Shoot Out-Round 3_720p50.mkv"
    assert match_file_to_episode(name, sport, show, compile_patterns(sport))
    show.seasons[0].episodes += [e for e in show.seasons[0].episodes if e.title == "R3 - All Matches"]
    assert match_file_to_episode(name, sport, show, compile_patterns(sport)) is None


def test_only_the_named_tournament_explains_why_a_file_is_left(reasons) -> None:
    assert reasons(UNCLEAR["no such match"]) == [
        ("warning", "Snooker - UK Championship: no match between these players")
    ]
    assert reasons("Snooker-2026-12-12-Scottish Open-Round 3_720p50.mkv") == [
        ("ignored", "The name does not say which match of Snooker - Scottish Open it is")
    ]
    assert reasons(UNCLEAR_SESSIONS["no session"]) == [
        ("warning", "Snooker - Shoot Out: no episodes hold what the name says")
    ]
