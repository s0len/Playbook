"""Decides whether a match fits what the file name says about its season.

A league's seasons are matched one at a time, and the same two teams meet every season. A
match is only trusted when the date, the year and the teams in the name agree with it.
"""

from __future__ import annotations

import datetime as dt
import re
from enum import IntEnum
from typing import Any

from ..config import SportConfig
from ..models import Episode, Season, Show
from ..utils import normalize_token
from .date_utils import dates_within_proximity, parse_date_from_groups
from .team_resolver import extract_teams_from_text, strip_team_noise

_YEAR = re.compile(r"(?<!\d)(?:19|20)\d{2}(?!\d)")
_MATCHUP = re.compile(r"\s+(vs\.?|v|at|@)\s+", re.IGNORECASE)
_MIN_WORD_LENGTH = 4


class SeasonFit(IntEnum):
    """How well a match agrees with the file name."""

    CONTRADICTED = 0
    POSSIBLE = 1
    LIKELY = 2
    CONFIRMED = 3


def first_year(show: Show) -> int | None:
    """Return the calendar year a season show starts in."""
    named = _YEAR.search(show.key)
    if named:
        return int(named[0])
    aired = [e.originally_available.year for season in show.seasons for e in season.episodes if e.originally_available]
    return min(aired, default=None)


def file_date(groups: dict[str, Any]) -> dt.date | None:
    """Return the full date in a file name, or None if it has none."""
    structured = groups.get("structured_date")
    if structured:
        return dt.date.fromisoformat(str(structured))
    return parse_date_from_groups(groups)


def season_fit(sport: SportConfig, show: Show, episode: Episode, groups: dict[str, Any]) -> SeasonFit:
    """Compare a match with the date or year in the file name."""
    if sport.season_discovery is None or sport.season_discovery.pin_year:
        return SeasonFit.CONFIRMED

    aired = episode.originally_available
    date = file_date(groups)
    if date is not None:
        if aired is None:
            return SeasonFit.POSSIBLE
        return SeasonFit.CONFIRMED if dates_within_proximity(date, aired) else SeasonFit.CONTRADICTED

    label = _year_label(groups)
    years = [int(year) for year in _YEAR.findall(label)]
    if not years:
        return SeasonFit.LIKELY if groups.get("home") and groups.get("away") else SeasonFit.CONFIRMED

    if _names_whole_season(groups):
        return SeasonFit.CONFIRMED if years[0] == first_year(show) else SeasonFit.CONTRADICTED
    if aired is not None and aired.year == years[0]:
        return SeasonFit.LIKELY
    return SeasonFit.POSSIBLE if years[0] == first_year(show) else SeasonFit.CONTRADICTED


def is_in_another_round(named_season: Season | None, season: Season, groups: dict[str, Any]) -> bool:
    """Return True if the round in the file name is not the round the game was found in.

    With only a year to go on, such a game may just as well be next season's meeting.
    """
    if named_season is None or named_season is season or file_date(groups) is not None:
        return False
    return not _names_whole_season(groups)


def _year_label(groups: dict[str, Any]) -> str:
    keys = ("start_year", "season_year", "year", "date_year")
    return str(next((groups[key] for key in keys if groups.get(key)), ""))


def _names_whole_season(groups: dict[str, Any]) -> bool:
    label = _year_label(groups)
    return bool(groups.get("start_year") or len(_YEAR.findall(label)) > 1 or re.search(r"\d{4}-\d{2}$", label))


def teams_contradict(groups: dict[str, Any], episode: Episode, alias_lookup: dict[str, str]) -> bool:
    """Return True if the two teams in the file name are not the two teams of the episode."""
    named = [groups.get("away"), groups.get("home")]
    playing = {normalize_token(team) for team in extract_teams_from_text(episode.title, alias_lookup)}
    if not all(named) or len(playing) != 2:
        return False

    title_words = _words(" ".join([episode.title, *episode.aliases]))
    unknown = 0
    for name in named:
        token = normalize_token(str(name))
        canonical = alias_lookup.get(token)
        if token in playing or (canonical and normalize_token(canonical) in playing):
            continue
        if canonical:
            return True
        if not _words(str(name)) & title_words:
            unknown += 1
    return unknown == 2 or (unknown == 1 and file_date(groups) is None)


def settle_same_day_games(
    season: Season, episode: Episode, groups: dict[str, Any], alias_lookup: dict[str, str]
) -> Episode | None:
    """Pick between games where the same two teams meet twice on one day.

    Release names put either team first around "vs", so only "at" and "@" tell who is at home.
    """
    if not groups.get("away") or not groups.get("home") or episode.originally_available is None:
        return episode
    teams = _home_and_away(episode.title, alias_lookup)
    if teams is None:
        return episode
    games = [
        other
        for other in season.episodes
        if other.originally_available == episode.originally_available
        and (sides := _home_and_away(other.title, alias_lookup)) is not None
        and set(sides) == set(teams)
    ]
    if len(games) < 2:
        return episode
    if str(groups.get("separator", "")).lower() not in {"at", "@"}:
        return None
    home, away = (strip_team_noise(re.sub(r"[._-]+", " ", str(groups[key]))) for key in ("home", "away"))
    wanted = (_canonical(home, alias_lookup), _canonical(away, alias_lookup))
    at_home = [game for game in games if _home_and_away(game.title, alias_lookup) == wanted]
    return at_home[0] if len(at_home) == 1 else None


def _canonical(name: str, alias_lookup: dict[str, str]) -> str:
    return normalize_token(alias_lookup.get(normalize_token(name), name))


def _home_and_away(title: str, alias_lookup: dict[str, str]) -> tuple[str, str] | None:
    parts = _MATCHUP.split(title)
    if len(parts) != 3:
        return None
    first, second = _canonical(parts[0], alias_lookup), _canonical(parts[2], alias_lookup)
    return (second, first) if parts[1].lower() in {"at", "@"} else (first, second)


def _words(text: str) -> set[str]:
    return {token for word in re.findall(r"[^\W\d_]+", text) if len(token := normalize_token(word)) >= _MIN_WORD_LENGTH}
