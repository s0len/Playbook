"""Finds seasons and tournaments that TVSportsDB has and the configuration does not list."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import replace

from .config import SportConfig

_PLACEHOLDER_OFFSETS = {"previous_year": -1, "year": 0, "next_year": 1}
_SPELLED = {"uk": "UK", "of": "of"}


def season_year(template: str, slug: str) -> int | None:
    """Return the {year} a show slug has under a template, or None if it does not fit."""
    pattern = re.sub(
        r"\\\{(previous_year|year|next_year)\\\}", lambda found: rf"(?P<{found[1]}>\d{{4}})", re.escape(template)
    )
    match = re.fullmatch(pattern, slug)
    if match is None:
        return None
    year = int(match["year"])
    if any(int(value) != year + _PLACEHOLDER_OFFSETS[name] for name, value in match.groupdict().items()):
        return None
    return year


def tournament_id(template: str, slug: str) -> str | None:
    """Return the {tournament} a show slug has under a template, written as part of a sport id."""
    pattern = re.escape(template).replace(r"\{tournament\}", "(.+)")
    match = re.fullmatch(pattern, slug)
    return match[1].replace("-", "_") if match else None


def add_discovered_seasons(
    sports: Iterable[SportConfig], show_slugs: Iterable[str], switched_off: Iterable[str] = ()
) -> list[SportConfig]:
    """Return the configured sports, each followed by its seasons or tournaments found among the show slugs.

    Seasons from an earlier call are worked out again, so a show that is gone disappears.
    A show that any configured sport uses is left to that sport.

    Args:
        switched_off: Sport ids and show slugs that must not be added
    """
    switched_off = set(switched_off)
    configured = [sport for sport in sports if not sport.discovered]
    configured = [_switch_off_if_taken(sport, configured, switched_off) for sport in configured]
    slugs = sorted(set(show_slugs))
    taken = {sport.id for sport in configured} | {sport.show_slug for sport in configured} | switched_off
    templates = [sport.show_slug_template for sport in configured if sport.show_slug_template]
    made_from = {sport.base_id: sport for sport in configured if sport.season_discovery}
    made_from |= {sport.base_id: sport for sport in reversed(configured) if sport.tournaments}

    result: list[SportConfig] = []
    for sport in configured:
        result.append(sport)
        if made_from.get(sport.base_id) is not sport:
            continue
        if sport.tournaments:
            result.extend(_other_tournaments(sport, slugs, taken))
            continue
        found: list[SportConfig] = []
        for slug in slugs:
            year = season_year(sport.season_discovery.show_slug, slug)
            sport_id = f"{sport.base_id}_{year}"
            if year is None or slug in taken or sport_id in taken:
                continue
            if any(season_year(template, slug) is not None for template in templates):
                continue
            found.append(
                replace(
                    sport,
                    id=sport_id,
                    show_slug=slug,
                    variant_year=year if sport.variant_year is not None else None,
                    discovered=True,
                )
            )
        result.extend(sorted(found, key=lambda season: season.id))
    return result


def _switch_off_if_taken(sport: SportConfig, configured: list[SportConfig], switched_off: set[str]) -> SportConfig:
    """Return a listed tournament switched off if it is unwanted or another sport entry has its show.

    It stays in the list because the other tournaments are made from it.
    """
    if not sport.tournaments:
        return sport
    own = {sport.id, sport.show_slug}
    taken = any(own & {other.id, other.show_slug} for other in configured if not other.tournaments)
    return replace(sport, enabled=False) if taken or own & switched_off else sport


def _other_tournaments(sport: SportConfig, slugs: Iterable[str], taken: set[str]) -> list[SportConfig]:
    found: list[SportConfig] = []
    for slug in slugs:
        tournament = tournament_id(sport.tournaments.show_slug, slug)
        sport_id = f"{sport.base_id}_{tournament}"
        if tournament is None or slug in taken or sport_id in taken:
            continue
        name = " ".join(_SPELLED.get(word, word.capitalize()) for word in slug.split("-"))
        found.append(replace(sport, id=sport_id, name=name, show_slug=slug, enabled=True, discovered=True))
    return found
