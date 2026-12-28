"""Decides whether a match fits what the file name says about its season.

A league's seasons are matched one at a time, and the same two teams meet every season. A
match is only trusted when the teams, the date, the year and the round in the name agree
with it. When they fit more than one game, the file is left unmatched.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass
from enum import IntEnum
from typing import Any

from ..config import SportConfig
from ..models import Episode, Season, Show
from ..utils import normalize_token
from .date_utils import dates_within_proximity, parse_date_from_groups
from .structured import DATE_TOLERANCE_DAYS
from .team_resolver import strip_team_noise

_YEAR = re.compile(r"(?<!\d)(?:19|20)\d{2}(?!\d)")
# "2026.27" is left out, because it may also be round 27 in 2026
_WHOLE_SEASON = re.compile(r"(?<!\d)(20\d{2})(?:[\s._/-]+(?=20\d{2})|[/-])(\d{4}|\d{2})(?!\d)")
_ROUND = re.compile(r"(?<![a-z0-9])(?:week|matchweek|mw|matchday|md)[\s._-]*(\d{1,2})(?!\d)", re.IGNORECASE)
_ROUND_AFTER_YEAR = re.compile(r"(?<!\d)20\d{2}[\s._]+(\d{1,2})[\s._]+(?!\d)")
_PRE_SEASON = re.compile(r"pre[\s._-]*season", re.IGNORECASE)
_MATCHUP = re.compile(r"\s+(vs\.?|v|at|@)\s+", re.IGNORECASE)
_SEPARATORS = {"vs", "v", "at", "@"}
_AWAY_FIRST = {"at", "@"}
_LEAGUE_WORDS = {"rs", "ps", "po", "epl", "cl", "ucl"}
_MIN_WORD_LENGTH = 3
_MAX_TEAM_WORDS = 6


class SeasonFit(IntEnum):
    """How well a match agrees with the file name."""

    CONTRADICTED = 0
    POSSIBLE = 1
    LIKELY = 2
    CONFIRMED = 3


@dataclass(frozen=True)
class NamedGame:
    """The two teams in a file name. A side holds every team it may mean, or none."""

    left: frozenset[str]
    right: frozenset[str]
    separator: str


@dataclass(frozen=True)
class Verdict:
    """The game a file belongs to, or the reason why that is unclear."""

    season: Season | None = None
    episode: Episode | None = None
    fit: SeasonFit = SeasonFit.CONTRADICTED
    reason: str = ""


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


def judge(
    filename: str,
    sport: SportConfig,
    show: Show,
    season: Season,
    episode: Episode,
    groups: dict[str, Any],
    alias_lookup: dict[str, str],
    *,
    named_season: Season | None = None,
    home_first: bool = False,
) -> Verdict:
    """Check a match against the file name, and pick the right meeting of the two teams.

    Args:
        named_season: The season (round) the file name asks for, if any
        home_first: Whether names of this sport put the home team first around "vs"
    """
    checks_season = sport.season_discovery is not None
    playing = _sides(episode.title, alias_lookup)
    if playing is None:
        fit = _fit(sport, show, episode, groups, filename) if checks_season else SeasonFit.CONFIRMED
        if fit is SeasonFit.CONTRADICTED:
            return Verdict(reason=f"'{episode.title}' in {show.title} was on {episode.originally_available}")
        return Verdict(season, episode, fit)

    date = file_date(groups)
    teams = frozenset(playing)
    named = _named_game(filename, groups, show, sport, alias_lookup)
    if named is not None and _is_another_game(named, teams, checks_season, date, episode):
        return Verdict(reason=f"'{episode.title}' is another game")

    games = [
        (candidate_season, candidate)
        for candidate_season in show.seasons
        for candidate in candidate_season.episodes
        if (sides := _sides(candidate.title, alias_lookup)) is not None and frozenset(sides) == teams
    ]
    if date is not None:
        return _judge_by_date(show, season, episode, date, games, named, alias_lookup, checks_season)
    if not checks_season:
        return Verdict(season, episode, SeasonFit.CONFIRMED)
    return _judge_by_year(filename, sport, show, episode, groups, games, named, alias_lookup, named_season, home_first)


def _judge_by_date(
    show: Show,
    season: Season,
    episode: Episode,
    date: dt.date,
    games: list[tuple[Season, Episode]],
    named: NamedGame | None,
    alias_lookup: dict[str, str],
    checks_season: bool,
) -> Verdict:
    aired = [game for game in games if game[1].originally_available is not None]
    near = [game for game in aired if dates_within_proximity(date, game[1].originally_available, DATE_TOLERANCE_DAYS)]
    if not near:
        if episode.originally_available is None:
            return Verdict(season, episode, SeasonFit.POSSIBLE)
        if checks_season:
            return Verdict(reason=f"'{episode.title}' in {show.title} was on {episode.originally_available}")
        return Verdict(season, episode, SeasonFit.CONFIRMED)

    closest = min(abs((date - game[1].originally_available).days) for game in near)
    best = [game for game in near if abs((date - game[1].originally_available).days) == closest]
    if len(best) > 1:
        best = _with_home_team(best, named, alias_lookup, home_first=False) or best
    if len(best) > 1:
        same_day = len({game[1].originally_available for game in best}) == 1
        if checks_season or not same_day:
            return Verdict(reason=f"'{episode.title}' was played {len(best)} times around {date}")
        return Verdict(season, episode, SeasonFit.CONFIRMED)
    return Verdict(*best[0], SeasonFit.CONFIRMED)


def _judge_by_year(
    filename: str,
    sport: SportConfig,
    show: Show,
    episode: Episode,
    groups: dict[str, Any],
    games: list[tuple[Season, Episode]],
    named: NamedGame | None,
    alias_lookup: dict[str, str],
    named_season: Season | None,
    home_first: bool,
) -> Verdict:
    fits = [(_fit(sport, show, game, groups, filename), season, game) for season, game in games]
    fits = [entry for entry in fits if entry[0] is not SeasonFit.CONTRADICTED]
    if not fits:
        return Verdict(reason=f"'{episode.title}' in {show.title} was on {episode.originally_available}")

    named_round = named_season.display_number if named_season else _named_round(filename)
    if named_round is not None:
        in_round = [entry for entry in fits if entry[1].display_number == named_round]
        if in_round:
            fits = [
                (max(fit, SeasonFit.LIKELY), season, game)
                if not home_first or _with_home_team([(season, game)], named, alias_lookup, home_first)
                else (fit, season, game)
                for fit, season, game in in_round
            ]
        elif max(entry[0] for entry in fits) is not SeasonFit.CONFIRMED:
            return Verdict(reason=f"'{episode.title}' is in {fits[0][1].title}, not round {named_round}")

    best = max(entry[0] for entry in fits)
    top = [(season, game) for fit, season, game in fits if fit is best]
    if len(top) > 1:
        top = _with_home_team(top, named, alias_lookup, home_first) or top
    if len(top) > 1:
        return Verdict(fit=best, reason=f"the teams of '{episode.title}' meet {len(top)} times in {show.title}")
    return Verdict(*top[0], best)


def _fit(sport: SportConfig, show: Show, episode: Episode, groups: dict[str, Any], filename: str) -> SeasonFit:
    if sport.season_discovery.pin_year:
        return SeasonFit.CONFIRMED

    aired = episode.originally_available
    date = file_date(groups)
    if date is not None:
        if aired is None:
            return SeasonFit.POSSIBLE
        return SeasonFit.CONFIRMED if dates_within_proximity(date, aired) else SeasonFit.CONTRADICTED

    whole = next((found for found in _WHOLE_SEASON.finditer(filename) if _is_next_year(found[1], found[2])), None)
    if whole or groups.get("start_year"):
        start = int(whole[1] if whole else groups["start_year"])
        return SeasonFit.CONFIRMED if start == first_year(show) else SeasonFit.CONTRADICTED

    label = next((groups[key] for key in ("season_year", "year", "date_year") if groups.get(key)), None)
    named = _YEAR.search(str(label)) if label else None
    if named is None and "structured_matchup" in groups:
        named = _YEAR.search(filename)
    if named is None:
        return SeasonFit.LIKELY if groups.get("home") and groups.get("away") else SeasonFit.CONFIRMED
    if aired is not None and aired.year == int(named[0]):
        return SeasonFit.LIKELY
    return SeasonFit.POSSIBLE if int(named[0]) == first_year(show) else SeasonFit.CONTRADICTED


def _is_next_year(start: str, end: str) -> bool:
    return str(int(start) + 1).endswith(end)


def _named_round(filename: str) -> int | None:
    found = _ROUND.search(filename) or _ROUND_AFTER_YEAR.search(filename)
    return int(found[1]) if found and not _PRE_SEASON.search(filename) else None


def _is_another_game(
    named: NamedGame, teams: frozenset[str], checks_season: bool, date: dt.date | None, episode: Episode
) -> bool:
    left, right = named.left & teams, named.right & teams
    if (named.left and not left) or (named.right and not right) or (left == right and len(left) == 1):
        return True
    if not checks_season:
        return False

    clear = sum(len(side) == 1 for side in (named.left, named.right))
    if clear == 2:
        return False
    # One team plays one game a day, so the other name may be a spelling nobody has listed
    return clear == 0 or date is None or date != episode.originally_available


def _with_home_team(
    games: list[tuple[Season, Episode]], named: NamedGame | None, alias_lookup: dict[str, str], home_first: bool
) -> list[tuple[Season, Episode]]:
    if named is None or not (named.separator in _AWAY_FIRST or home_first):
        return []
    home = named.right if named.separator in _AWAY_FIRST else named.left
    return [game for game in games if _sides(game[1].title, alias_lookup)[0] in home] if len(home) == 1 else []


def _sides(title: str, alias_lookup: dict[str, str]) -> tuple[str, str] | None:
    """Return the home and the away team of an episode title, or None if it is not a game."""
    parts = _MATCHUP.split(title)
    if len(parts) != 3:
        return None
    first, second = (normalize_token(alias_lookup.get(normalize_token(name), name)) for name in (parts[0], parts[2]))
    return (second, first) if parts[1].lower() in _AWAY_FIRST else (first, second)


def _named_game(
    filename: str, groups: dict[str, Any], show: Show, sport: SportConfig, alias_lookup: dict[str, str]
) -> NamedGame | None:
    words = [word for word in re.split(r"[\s._-]+", filename) if word]
    position = next((i for i, word in enumerate(words) if i > 0 and word.lower() in _SEPARATORS), None)
    if position is not None:
        before, after, separator = words[:position], words[position + 1 :], words[position].lower()
    elif groups.get("away") and groups.get("home"):
        before, after = (re.split(r"[\s._-]+", str(groups[key])) for key in ("away", "home"))
        separator = "vs"
    else:
        return None

    league = _LEAGUE_WORDS | {word.lower() for word in re.findall(r"\w+", f"{sport.name} {show.title}")}
    teams = {
        side: _title_words(name)
        for season in show.seasons
        for episode in season.episodes
        if len(parts := _MATCHUP.split(episode.title)) == 3
        for name in (parts[0], parts[2])
        if (side := normalize_token(alias_lookup.get(normalize_token(name), name)))
    }
    return NamedGame(
        left=_teams_next_to(before[::-1], teams, league, alias_lookup, reverse=True),
        right=_teams_next_to(after, teams, league, alias_lookup, reverse=False),
        separator=separator,
    )


def _teams_next_to(
    words: list[str], teams: dict[str, set[str]], league: set[str], alias_lookup: dict[str, str], *, reverse: bool
) -> frozenset[str]:
    """Return the teams that the words beside the separator may mean, nearest word first."""

    def joined(count: int) -> str:
        return " ".join(words[:count][::-1] if reverse else words[:count])

    for count in range(min(_MAX_TEAM_WORDS, len(words)), 0, -1):
        token = normalize_token(joined(count))
        team = normalize_token(alias_lookup[token]) if token in alias_lookup else token
        if team in teams or (token in alias_lookup and not _MATCHUP.search(alias_lookup[token])):
            return frozenset({team})

    end = next((i for i, word in enumerate(words) if word.lower() in league or not strip_team_noise(word)), len(words))
    named = _title_words(joined(min(end, _MAX_TEAM_WORDS)))
    if not named:
        return frozenset()
    return frozenset(team for team, own in teams.items() if own and (_covers(own, named) or _covers(named, own)))


def _title_words(text: str) -> set[str]:
    return {token for word in re.split(r"[\s._/-]+", text) if len(token := normalize_token(word)) >= _MIN_WORD_LENGTH}


def _covers(words: set[str], part: set[str]) -> bool:
    return all(any(word.startswith(piece) for word in words) for piece in part)
