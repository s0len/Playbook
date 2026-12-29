"""Matches files of a sport where every tournament is a show, such as snooker.

A season is a year, and an episode is one match between two players or one session of it. The
name of a file must hold the tournament, both players and the round of the match, and the year
must be the season's. A date that fits the match can stand in for the round. A date that does
not fit is ignored when the rest agrees. The file is left alone when more than one match fits,
or when the name holds a word that has no known meaning.

Where matches are short, an episode can also hold all the matches of a session or of whole
rounds, such as "R1 - Session 3" or "R4 - All Matches". A file without players belongs to the
one that has its rounds and its session.
"""

from __future__ import annotations

import datetime as dt
import re
import unicodedata
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from enum import IntEnum
from pathlib import Path
from typing import Any

from ..config import SportConfig
from ..models import Episode, Season, Show
from ..utils import normalize_token
from .core import PatternRuntime
from .date_utils import dates_within_proximity
from .similarity import tokens_close

_APOSTROPHES = dict.fromkeys(map(ord, "'’‘`´ʼ"))
_UMLAUTS = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "Ä": "Ae", "Ö": "Oe", "Ü": "Ue"})
_WORD = re.compile(r"@|[^\W_]+")
_DATE = re.compile(
    r"(?<!\d)(?:(?P<y>20\d\d)(?P<s>[\s._-])(?P<m>\d\d)(?P=s)(?P<d>\d\d)"
    r"|(?P<d2>\d{1,2})(?P<s2>[\s._-])(?P<m2>\d{1,2})(?P=s2)(?P<y2>20\d\d))(?!\d)"
)
_YEAR = re.compile(r"20\d\d")
_SITE = re.compile(r"www\.[a-z0-9.-]+\s+-+\s+", re.IGNORECASE)
_FRAME_RATE = re.compile(r"(?<=\d[pi])@(?=\d)", re.IGNORECASE)
_CHANNEL_NUMBER = re.compile(
    r"\b(eurosport|bbc|itv|cctv|tnt(?:[ .]sports?)?)[ .](\d|one|two|three|four)(?=[\s._-]+\w)", re.IGNORECASE
)
_RELEASE_GROUP = re.compile(r"-([a-z0-9]{3,})(?:\s?\[(?:tgx|ettv|rarbg|rartv|eztv(?:\.re|x\.to)?)\])?$", re.IGNORECASE)
_SEPARATORS = {"@", "vs", "v", "versus"}
_FILLERS = {"the"}
_MAX_NAME_WORDS = 5
_MIN_MISSPELLED_LENGTH = 8

_NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6}
_ORDINALS = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6}
_COUNT = rf"\d{{1,3}}|{'|'.join(_NUMBERS)}"
_NTH = rf"\d(?:st|nd|rd|th)|{'|'.join(_ORDINALS)}"
_NAMED_ROUNDS = {
    "final": re.compile(r"finals?"),
    "semi-final": re.compile(r"sf[12]?|semis?|semi ?finals?"),
    "quarter-final": re.compile(r"qf[1-4]?|quarters?|quarter ?finals?"),
    "wildcard": re.compile(r"wild ?cards?(?: round)?"),
}
_LAST_ROUND = re.compile(r"(?:last|l|round of|ro) ?(\d{1,3})")
_NUMBERED_ROUND = re.compile(rf"(?:r|rd|round) ?({_COUNT})|({_NTH}) (?:round|rd)")
_SESSION = re.compile(rf"(?:session|part) ?({_COUNT})|({_NTH}) session")
_NOT_WHOLE = re.compile(r"part.*|match\d*|[qs]f\d")
_WHOLE_ROUNDS = {"all", "matches"}
_JOINS = {"and"}
_FEWEST_LEFT = 8
_ROUND_SIZES = {"final": 2, "semi-final": 4, "quarter-final": 8}

_RESOLUTION = re.compile(r"\d{3,4}[pi]\d{0,3}|720|1080|2160|[48]k|uhd|fhd|hd|sd|\d{2,3} ?fps|(?:25|30|50|60)")
_ENCODING = re.compile(
    r"web(?: ?rip| ?dl)?|hdtv|pdtv|dvb(?:rip)?|satrip|tvrip|hdrip|iptv(?:rip)?|blu ?ray|amzn|ip"
    r"|[hx] ?26[45]|hevc|avc|av1|xvid|mpeg ?2|(?:8|10) ?b(?:it)?|hdr(?:10)?|hlg|sdr"
    r"|(?:aac|e?ac3|ddp?|dts|flac|opus|mp[23])(?:\d| ?(?:[12] ?0|[257] ?1))?|atmos|[26] ?ch"
    r"|proper|repack|rerip|internal|real|full match|multi|dual"
)
_BROADCASTER = re.compile(
    r"bbc(?:\d|one|two|three|four| ?(?:hd|iplayer|red button))?|itv[x\d]?|eurosport\d?|tnt(?: ?sports?)?\d?"
    r"|discovery|wst(?: ?play)?|viaplay|dazn|sky(?: ?sports?)?|cctv\d?|matchroom(?: ?live)?|eng?"
)
_LANGUAGE = re.compile(r"eng?|english|ger(?:man)?|fr(?:ench)?|rus?|russian|ukr|pol(?:ish)?|chi(?:nese)?")
_NOT_A_GROUP = re.compile(
    r"sampl|trailer|teaser|highl|recap|preview|review|interv|sess|frame|day|half|extra|bonus|part|disc|table|video"
    r"|segment|morning|afternoon|evening|night|condensed|clip|promo|intro|analys|comment|centur|final|double|qualif"
    r"|match|complet|wom[ae]n|ladies|senior|junior|first|second|third|fourth|\d(?:st|nd|rd|th|of)"
    r"|^(?:one|two|three|four|mini(?:match)?|[a-z]{0,4}\d+|\d+[a-z]{1,2}\d*)$"
)
_QUALIFYING = {"qualifier", "qualifiers", "qualifying"}


class _Agreement(IntEnum):
    CONTRADICTED = 0
    UNKNOWN = 1
    EXACT = 2


@dataclass(frozen=True)
class _Round:
    """A round by name, by number, or by how many players are left."""

    name: str = ""
    number: int = 0
    left: int = 0

    def __str__(self) -> str:
        return self.name or (f"round {self.number}" if self.number else f"last {self.left}")


@dataclass
class _Word:
    text: str
    meaning: str = ""


@dataclass(frozen=True)
class _Game:
    season: Season
    episode: Episode
    players: tuple[str, str]
    round: _Round | None
    session: int | None

    @property
    def aired(self) -> dt.date | None:
        return self.episode.originally_available


@dataclass(frozen=True)
class _Block:
    """An episode with all the matches of a session or of whole rounds."""

    season: Season
    episode: Episode
    rounds: frozenset[_Round]
    session: int | None

    @property
    def aired(self) -> dt.date | None:
        return self.episode.originally_available


@dataclass(frozen=True)
class _Side:
    """The players that the words beside the separator may mean."""

    players: frozenset[str] = frozenset()
    words: int = 0
    exact: bool = True


@dataclass
class _FileName:
    words: list[_Word]
    dates: set[dt.date]
    years: set[int]
    rounds: set[_Round]
    sessions: list[int]


@dataclass(frozen=True)
class _Unmatched(Exception):
    severity: str
    status: str
    reason: str


def match_tournament_file(
    filename: str,
    sport: SportConfig,
    show: Show | None,
    patterns: list[PatternRuntime],
    *,
    diagnostics: list[tuple[str, str]] | None = None,
    trace: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Match a file name to one match of a tournament, or to a block of matches.

    Args:
        filename: File name without its folder
        sport: The tournament
        show: The tournament's show
        patterns: The sport's patterns, which hold the destination templates
        diagnostics: Optional list to collect the reason why nothing matched
        trace: Optional trace dict for debugging

    Returns:
        Match dict with season, episode, pattern, groups and show, or None
    """
    attempt: dict[str, Any] = {"pattern": f"{sport.name} match", "groups": {}}
    if trace is not None:
        trace.setdefault("attempts", []).append(attempt)

    if show is None or not patterns:
        return None
    try:
        found, groups = _find_episode(filename, sport, show)
    except _Unmatched as unmatched:
        attempt.update(status=unmatched.status, message=unmatched.reason)
        if trace is not None:
            trace["status"] = "unresolved"
        if diagnostics is not None:
            diagnostics.append((unmatched.severity, unmatched.reason))
        return None

    attempt.update(status="matched", groups=groups)
    if trace is not None:
        trace["status"] = "matched"
        trace["result"] = {"season": found.season.title, "episode": found.episode.title}
    return {
        "season": found.season,
        "episode": found.episode,
        "pattern": patterns[0],
        "groups": groups,
        "show": show,
    }


def _find_episode(filename: str, sport: SportConfig, show: Show) -> tuple[_Game | _Block, dict[str, str]]:
    path = Path(filename)
    stem = path.stem if path.suffix.lower() in sport.source_extensions else filename
    name = _read_name(stem, sport)

    names = _tournament_names(sport, show)
    if all(tournament.endswith("qualifiers") for tournament in names):
        names = {tournament.removesuffix("qualifiers") for tournament in names}
        found = _mark_words(name.words, _QUALIFYING, "tournament") and _mark_tournament(name.words, names)
    else:
        found = _mark_tournament(name.words, names)
    if not found:
        raise _Unmatched("ignored", "regex-no-match", f"The name does not say {show.title}")

    episodes = [(season, episode) for season in show.seasons for episode in season.episodes]
    games = [game for season, episode in episodes if (game := _read_game(season, episode))]
    blocks = [block for season, episode in episodes if (block := _read_block(season, episode))]
    separators = [index for index, word in enumerate(name.words) if not word.meaning and word.text in _SEPARATORS]
    if blocks and not separators:
        return _find_block(name, show, blocks)
    if len(separators) != 1:
        raise _Unmatched("ignored", "season-unresolved", f"The name does not say which match of {show.title} it is")

    _mark_rounds_and_sessions(name)
    left, right = _players_beside(name.words, separators[0], games)
    _mark_players(name.words, separators[0], left, right)
    _require_explained(name.words)

    meetings = [
        game
        for game in games
        if any(a in left.players and b in right.players for a, b in (game.players, game.players[::-1]))
    ]
    game = _choose(name, show, meetings, games, exact=left.exact and right.exact)
    groups = {
        "year": str(game.season.display_number),
        "round": str(game.round or ""),
        "players": " vs ".join(game.players),
    }
    return game, {key: value for key, value in groups.items() if value}


def _find_block(name: _FileName, show: Show, blocks: list[_Block]) -> tuple[_Block, dict[str, str]]:
    if any(_NOT_WHOLE.fullmatch(word.text) for word in name.words):
        raise _Unmatched("ignored", "season-unresolved", f"{show.title}: a part or a match is not a whole session")
    _mark_words(name.words, _JOINS, "round")
    _mark_rounds_and_sessions(name)
    _require_explained(name.words)
    block = _choose_block(name, show, blocks)
    groups = {
        "year": str(block.season.display_number),
        "round": " and ".join(sorted(map(str, block.rounds))),
        "session_number": str(block.session or ""),
    }
    return block, {key: value for key, value in groups.items() if value}


def _read_name(stem: str, sport: SportConfig) -> _FileName:
    text = _SITE.sub("", unicodedata.normalize("NFC", stem).translate(_APOSTROPHES), count=1)
    text = _without_release_group(_FRAME_RATE.sub(" ", _CHANNEL_NUMBER.sub(r"\1\2", text)))
    words: list[_Word] = []
    dates: set[dt.date] = set()
    years: set[int] = set()
    end = 0
    for found in _DATE.finditer(text):
        words += _split(text[end : found.start()])
        end = found.end()
        year, month, day = (int(found[key] or found[f"{key}2"]) for key in ("y", "m", "d"))
        if month > 12:
            month, day = day, month
        try:
            dates.add(dt.date(year, month, day))
        except ValueError:
            words.append(_Word(found[0]))
        else:
            words.append(_Word(found[0], "date"))
    words += _split(text[end:])

    family = {word.text for word in _split(sport.tournaments.show_slug.split("{")[0])} if sport.tournaments else set()
    for word in words:
        if word.meaning:
            continue
        if word.text in family or word.text in _FILLERS:
            word.meaning = "sport"
        elif _YEAR.fullmatch(word.text):
            word.meaning = "year"
            years.add(int(word.text))
    return _FileName(words, dates, years, set(), [])


def _without_release_group(text: str) -> str:
    group = _RELEASE_GROUP.search(text)
    if group is None or _NOT_A_GROUP.search(group[1].lower()):
        return text
    before = [word.text for word in _split(text[: group.start()])]
    ends_release = any(
        pattern.fullmatch(" ".join(before[-count:])) for pattern in (_ENCODING, _LANGUAGE) for count in (1, 2, 3)
    )
    return text[: group.start()] if ends_release else text


def _split(text: str) -> list[_Word]:
    return [_Word(_plain(word)) for word in _WORD.findall(text)]


def _plain(word: str) -> str:
    """Return a word in a-z and 0-9, or as it is if that would drop a part of it."""
    if word.isascii() or all(normalize_token(letter) for letter in word):
        return normalize_token(word) or word
    return word.casefold()


def _tournament_names(sport: SportConfig, show: Show) -> set[str]:
    prefix = sport.tournaments.show_slug.split("{")[0] if sport.tournaments else ""
    family = {word.text for word in _split(prefix)} | _FILLERS
    names = (show.key.removeprefix(prefix), show.title)
    return {
        "".join(word.text for word in _split(name.translate(_APOSTROPHES)) if word.text not in family) for name in names
    } - {""}


def _mark_words(words: list[_Word], texts: set[str], meaning: str) -> bool:
    found = [word for word in words if not word.meaning and word.text in texts]
    for word in found:
        word.meaning = meaning
    return bool(found)


def _mark_tournament(words: list[_Word], names: set[str]) -> bool:
    places = [index for index, word in enumerate(words) if word.meaning != "sport"]
    longest = max(map(len, names), default=0) + 1
    marked = False
    for start in range(len(places)):
        joined = ""
        for stop in range(start, len(places)):
            word = words[places[stop]]
            joined += word.text
            if word.meaning or len(joined) > longest:
                break
            if joined in names or joined.removesuffix("s") in names:
                for place in places[start : stop + 1]:
                    words[place].meaning = "tournament"
                marked = True
                break
    return marked


def _mark_rounds_and_sessions(name: _FileName) -> None:
    for start, stop, text in _phrases(name.words, 3):
        if (found := _read_round(text)) is not None:
            name.rounds.add(found)
            meaning = "round"
        elif session := _SESSION.fullmatch(text):
            name.sessions.append(_number(session[1] or session[2]))
            meaning = "session"
        else:
            continue
        for word in name.words[start:stop]:
            word.meaning = meaning


def _phrases(words: list[_Word], longest: int) -> Iterator[tuple[int, int, str]]:
    """Yield runs of words without a meaning yet, the longest first."""
    for count in range(longest, 0, -1):
        for start in range(len(words) - count + 1):
            run = words[start : start + count]
            if not any(word.meaning for word in run):
                yield start, start + count, " ".join(word.text for word in run)


def _number(text: str) -> int:
    return _NUMBERS.get(text) or _ORDINALS.get(text) or int(re.sub(r"\D", "", text))


def _read_round(text: str) -> _Round | None:
    for round_name, pattern in _NAMED_ROUNDS.items():
        if pattern.fullmatch(text):
            return _Round(name=round_name)
    if found := _LAST_ROUND.fullmatch(text):
        return _Round(left=int(found[1]))
    if found := _NUMBERED_ROUND.fullmatch(text):
        number = _number(found[1] or found[2])
        return _Round(number=number) if number < _FEWEST_LEFT else _Round(left=number)
    return None


def _read_game(season: Season, episode: Episode) -> _Game | None:
    *labels, matchup = episode.title.split(" - ")
    players = re.split(r"\s+(?:vs?\.?|@)\s+", matchup.strip(), flags=re.IGNORECASE)
    if len(players) != 2:
        return None
    texts = [" ".join(word.text for word in _split(label)) for label in labels]
    sessions = [_number(found[1] or found[2]) for text in texts if (found := _SESSION.fullmatch(text))]
    return _Game(
        season=season,
        episode=episode,
        players=(players[0], players[1]),
        round=next((found for text in texts if (found := _read_round(text))), None),
        session=sessions[0] if sessions else None,
    )


def _read_block(season: Season, episode: Episode) -> _Block | None:
    title = _FileName(_split(episode.title), set(), set(), set(), [])
    _mark_rounds_and_sessions(title)
    other = {word.text for word in title.words if not word.meaning}
    if other - _WHOLE_ROUNDS or len(title.sessions) + (other == _WHOLE_ROUNDS) != 1:
        return None
    return _Block(season, episode, frozenset(title.rounds), next(iter(title.sessions), None))


def _spellings(player: str) -> frozenset[str]:
    """Return a player's name as one word, in every order and with or without initials."""
    forms: set[str] = set()
    plain = player.translate(_APOSTROPHES)
    for text in (plain, plain.translate(_UMLAUTS)):
        words = [word.text for word in _split(text)]
        for own in (words, [word for word in words if len(word) > 1]):
            forms.update("".join(own[turn:] + own[:turn]) for turn in range(len(own)))
    return frozenset(forms)


def _players_beside(words: list[_Word], separator: int, games: Iterable[_Game]) -> tuple[_Side, _Side]:
    spellings = {player: _spellings(player) for game in games for player in game.players}
    before = list(_names_beside(words[:separator][::-1], reverse=True))
    after = list(_names_beside(words[separator + 1 :], reverse=False))
    left, right = _known_player(before, spellings), _known_player(after, spellings)
    if right.players and not left.players:
        left = _misspelled_player(before, spellings)
    elif left.players and not right.players:
        right = _misspelled_player(after, spellings)
    return left, right


def _names_beside(words: list[_Word], *, reverse: bool) -> Iterator[tuple[int, set[str]]]:
    """Yield what the words nearest the separator spell, the fewest words first."""
    near: list[str] = []
    for word in words[:_MAX_NAME_WORDS]:
        if word.meaning:
            return
        near.append(word.text)
        own = near[::-1] if reverse else near
        yield len(near), {"".join(own), "".join(part for part in own if len(part) > 1 or part.isdigit())} - {""}


def _known_player(names: Iterable[tuple[int, set[str]]], spellings: dict[str, frozenset[str]]) -> _Side:
    for count, forms in names:
        players = frozenset(player for player, own in spellings.items() if own & forms)
        if players:
            return _Side(players, count)
    return _Side()


def _misspelled_player(names: Iterable[tuple[int, set[str]]], spellings: dict[str, frozenset[str]]) -> _Side:
    for count, forms in names:
        long_forms = [form for form in forms if len(form) >= _MIN_MISSPELLED_LENGTH and form.isalpha()]
        players = frozenset(
            player for player, own in spellings.items() if any(tokens_close(a, b) for a in own for b in long_forms)
        )
        if players:
            return _Side(players, count, exact=False)
    return _Side()


def _mark_players(words: list[_Word], separator: int, left: _Side, right: _Side) -> None:
    words[separator].meaning = "player"
    for side, beside in ((left, words[:separator][::-1]), (right, words[separator + 1 :])):
        for word in beside[: side.words or _MAX_NAME_WORDS]:
            if word.meaning or (not side.players and _is_technical(word.text)):
                break
            word.meaning = "player"


def _is_technical(text: str) -> bool:
    return bool(_RESOLUTION.fullmatch(text) or _ENCODING.fullmatch(text))


def _require_explained(words: list[_Word]) -> None:
    unknown = _unexplained(words)
    if unknown:
        raise _Unmatched("ignored", "season-unresolved", f"Not clear what this means in the name: {', '.join(unknown)}")


def _unexplained(words: list[_Word]) -> list[str]:
    """Return the words that may say that the file is something else than the whole match."""
    for start, stop, text in _phrases(words, 3):
        if _is_technical(text) or _BROADCASTER.fullmatch(text):
            for word in words[start:stop]:
                word.meaning = "release"
    technical = next((index for index, word in enumerate(words) if _is_technical(word.text)), len(words))
    for index, word in enumerate(words):
        before_tournament = any(following.meaning == "tournament" for following in words[index + 1 : index + 2])
        if index >= technical - 1 and not word.meaning and not before_tournament and _LANGUAGE.fullmatch(word.text):
            word.meaning = "release"
    return [word.text for word in words if not word.meaning]


def _choose(name: _FileName, show: Show, meetings: list[_Game], games: list[_Game], *, exact: bool) -> _Game:
    def unmatched(reason: str) -> _Unmatched:
        return _Unmatched("warning", "episode-unresolved", f"{show.title}: {reason}")

    if not meetings:
        raise unmatched("no match between these players")
    if len(name.sessions) > 1 or len(name.dates) > 1:
        raise unmatched("the name has more than one session or date")

    date = next(iter(name.dates), None)
    session = next(iter(name.sessions), None)

    fits = [game for game in meetings if date and _played_near(game, date)]
    by_date = bool(fits)
    if by_date:
        fits = [game for game in fits if not name.years or game.season.display_number in name.years]
    else:
        years = name.years | ({date.year} if date else set())
        if len(years) != 1:
            raise unmatched("the name does not say which year")
        fits = [game for game in meetings if game.season.display_number in years]
        if not name.years:
            fits = [game for game in fits if game.aired is None or game.aired.year == date.year]
    if not fits:
        raise unmatched("these players did not meet that year")

    enough = by_date and exact and len(name.rounds) < 2
    needed = _Agreement.UNKNOWN if enough else _Agreement.EXACT
    fits = [game for game in fits if _compare_rounds(name.rounds, game, games) >= needed]
    if not fits:
        if not name.rounds:
            raise unmatched("the name has no round, and no date that fits")
        raise unmatched(f"these players did not meet in the {' and '.join(sorted(map(str, name.rounds)))}")

    if session is None and any(game.session for game in fits):
        raise unmatched("the match has one episode per session, and the name has no session")
    others = [game for game in fits if game.session != session]
    fits = [game for game in fits if game.session == session]
    if not fits:
        raise unmatched(f"session {session} is not an episode of its own")
    if date and any(game.aired == date for game in others) and not any(game.aired == date for game in fits):
        raise unmatched("the date is that of another session")
    if len(fits) > 1:
        raise unmatched(f"{len(fits)} episodes fit")
    return fits[0]


def _choose_block(name: _FileName, show: Show, blocks: list[_Block]) -> _Block:
    def unmatched(reason: str) -> _Unmatched:
        return _Unmatched("warning", "episode-unresolved", f"{show.title}: {reason}")

    if len(name.sessions) > 1 or len(name.dates) > 1:
        raise unmatched("the name has more than one session or date")
    date = next(iter(name.dates), None)
    years = name.years | ({date.year} if date else set())
    if len(years) != 1:
        raise unmatched("the name does not say which year")
    if not name.rounds and not (date and name.sessions):
        raise unmatched("the name does not say which round or session it is")

    season = [block for block in blocks if block.season.display_number in years]
    fits = [
        block
        for block in season
        if block.session == next(iter(name.sessions), None) and (not name.rounds or block.rounds == name.rounds)
    ]
    if date:
        is_known_day = not name.rounds or any(block.aired == date for block in season)
        fits = [block for block in fits if (block.aired == date if is_known_day else _played_near(block, date))]
    if len(fits) != 1:
        raise unmatched(f"{len(fits) or 'no'} episodes hold what the name says")
    return fits[0]


def _played_near(episode: _Game | _Block, date: dt.date) -> bool:
    return episode.aired is not None and dates_within_proximity(date, episode.aired)


def _compare_rounds(named: set[_Round], game: _Game, games: list[_Game]) -> _Agreement:
    own = game.round
    if not named or own is None:
        return _Agreement.UNKNOWN
    season = [other for other in games if other.season is game.season]
    return min(_compare_round(round_, own, season) for round_ in named)


def _compare_round(named: _Round, own: _Round, season: list[_Game]) -> _Agreement:
    if named == own:
        return _Agreement.EXACT
    if named.left or own.left:
        left, own_left = _players_left(named, season), _players_left(own, season)
        if left and left == own_left:
            return _Agreement.EXACT
        return _Agreement.CONTRADICTED if left and 0 < min(left, own_left) <= _FEWEST_LEFT else _Agreement.UNKNOWN
    if named.number and own.number:
        skipped = min(other.round.number for other in season if other.round and other.round.number) - 1
        return _Agreement.UNKNOWN if skipped and named.number == own.number - skipped else _Agreement.CONTRADICTED
    return _Agreement.CONTRADICTED


def _players_left(round_: _Round, season: list[_Game]) -> int:
    if round_.left:
        return round_.left
    if round_.name:
        return _ROUND_SIZES.get(round_.name, 0)
    pairs = {frozenset(game.players) for game in season if game.round == round_}
    return 2 ** len(bin(max(len(pairs) - 1, 0))[2:]) * 2 if len(pairs) > 1 else 0
