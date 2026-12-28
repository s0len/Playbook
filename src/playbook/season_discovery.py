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


def add_discovered_seasons(
    sports: Iterable[SportConfig], show_slugs: Iterable[str], switched_off: Iterable[str] = ()
) -> list[SportConfig]:
    """Return the configured sports, each followed by its seasons found among the show slugs.

    Seasons from an earlier call are worked out again, so a show that is gone disappears.
    A show that any configured sport uses is left to that sport.

    Args:
        switched_off: Sport ids and show slugs that must not be added
    """
    configured = [sport for sport in sports if not sport.discovered]
    slugs = sorted(set(show_slugs))
    taken = {sport.id for sport in configured} | {sport.show_slug for sport in configured} | set(switched_off)
    templates = [sport.show_slug_template for sport in configured if sport.show_slug_template]
    newest = {sport.base_id: sport for sport in configured if sport.season_discovery is not None}

    result: list[SportConfig] = []
    for sport in configured:
        result.append(sport)
        if newest.get(sport.base_id) is not sport:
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
