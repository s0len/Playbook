"""Finds seasons of a sport that TVSportsDB has and the configuration does not list."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import replace

from .config import SportConfig

_PLACEHOLDER_OFFSETS = {"previous_year": -1, "year": 0, "next_year": 1}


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


def add_discovered_seasons(sports: Iterable[SportConfig], show_slugs: Iterable[str]) -> list[SportConfig]:
    """Return the configured sports, each followed by its seasons found among the show slugs.

    Seasons from an earlier call are worked out again, so a show that is gone disappears.
    """
    configured = [sport for sport in sports if not sport.discovered]
    slugs = sorted(set(show_slugs))
    known_ids = {sport.id for sport in configured}
    newest = {sport.base_id: sport for sport in configured if sport.season_discovery is not None}

    result: list[SportConfig] = []
    for sport in configured:
        result.append(sport)
        if newest.get(sport.base_id) is not sport:
            continue
        listed = {other.show_slug for other in configured if other.base_id == sport.base_id}
        found: list[SportConfig] = []
        for slug in slugs:
            year = season_year(sport.season_discovery.show_slug, slug)
            sport_id = f"{sport.base_id}_{year}"
            if year is None or slug in listed or sport_id in known_ids:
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
