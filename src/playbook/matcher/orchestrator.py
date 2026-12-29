"""Main matcher orchestration - compiles patterns and coordinates matching.

This module provides the main entry points for the matcher package:
- compile_patterns: Compile pattern configs into PatternRuntime objects
- match_file_to_episode: Match a filename to an episode

For sports with show_slug_template (dynamic year support), the show parameter
can be None and a metadata_loader callback is used to fetch metadata on-demand
when a year is captured from the filename.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from ..config import SportConfig
from ..models import Episode, Season, Show
from ..session_index import SessionLookupIndex
from ..team_aliases import get_team_alias_map
from ..utils import normalize_token
from .core import PatternRuntime
from .episode_selector import find_episode_across_seasons, select_episode
from .season_evidence import SeasonFit, judge
from .season_selector import select_season
from .session_resolver import build_session_lookup
from .structured import structured_match
from .team_resolver import build_team_alias_lookup
from .tournament import match_tournament_file

if TYPE_CHECKING:
    # Type alias for the dynamic metadata loader callback
    # Takes (sport, year) and returns Show or None
    MetadataLoaderCallback = Callable[[SportConfig, int], Show | None]

LOGGER = logging.getLogger(__name__)


def compile_patterns(sport: SportConfig) -> list[PatternRuntime]:
    """Compile pattern configurations into runtime objects.

    Creates PatternRuntime objects with compiled regex patterns.
    Session lookup indices are built lazily when needed for each season.

    Args:
        sport: Sport configuration containing pattern definitions

    Returns:
        List of PatternRuntime objects ready for matching
    """
    compiled: list[PatternRuntime] = []
    for pattern in sport.patterns:
        compiled.append(
            PatternRuntime(
                config=pattern,
                regex=pattern.compiled_regex(),
                session_lookup=SessionLookupIndex(),
            )
        )
    return compiled


def match_file_to_episode(
    filename: str,
    sport: SportConfig,
    show: Show | None,
    patterns: list[PatternRuntime],
    *,
    diagnostics: list[tuple[str, str]] | None = None,
    trace: dict[str, Any] | None = None,
    suppress_warnings: bool = False,
    metadata_loader: MetadataLoaderCallback | None = None,
    relative_path: str | None = None,
    unclear: list[SeasonFit] | None = None,
) -> dict[str, object] | None:
    """Match a filename to an episode in a show.

    Tries structured matching first (for team sports), then pattern-based
    matching with various fallback strategies.

    Args:
        filename: Filename to match (without path)
        sport: Sport configuration
        show: Show to match against (can be None for dynamic sports)
        patterns: List of compiled PatternRuntime objects
        diagnostics: Optional list to collect diagnostic messages
        trace: Optional trace dict for debugging
        suppress_warnings: If True, suppress warning-level logs
        metadata_loader: Optional callback to load metadata for dynamic sports.
            Takes (sport, year) and returns Show or None.
        unclear: Optional list to collect how well games fit that could not be told apart

    Returns:
        Match dict with season, episode, pattern, groups - or None if no match
    """
    if sport.tournaments is not None:
        return match_tournament_file(filename, sport, show, patterns, diagnostics=diagnostics, trace=trace)

    matched_patterns = 0
    failed_resolutions: list[str] = []
    trace_attempts: list[dict[str, Any]] | None = None

    if trace is not None:
        trace_attempts = trace.setdefault("attempts", [])
        trace.setdefault("messages", [])
        trace["matched_patterns"] = 0

    def record(severity: str, message: str) -> None:
        if diagnostics is not None:
            diagnostics.append((severity, message))
        if trace is not None:
            trace["messages"].append({"severity": severity, "message": message})

    def summarize_groups(groups: dict[str, str]) -> str:
        if not groups:
            return "none"
        parts = [f"{key}={value!r}" for key, value in sorted(groups.items()) if not key.startswith("_")]
        return ", ".join(parts)

    def summarize_episode_candidates(season: Season, *, limit: int = 5) -> str:
        titles = [episode.title for episode in season.episodes[:limit]]
        if len(season.episodes) > limit:
            titles.append("...")
        return ", ".join(titles) if titles else "none"

    # Track if we're in dynamic mode (show loaded on-demand)
    effective_show = show
    is_dynamic = show is None and sport.show_slug_template is not None

    # A sport with several season shows only accepts a match that fits the file name
    checks_season = sport.season_discovery is not None
    rejected: list[str] = []
    named_season: Season | None = None
    fit = SeasonFit.CONFIRMED
    alias_lookups: dict[str | None, dict[str, str]] = {}
    home_first = any(p.config.metadata_filters.get("home_team_first") for p in patterns)

    def accept(
        season: Season, episode: Episode, groups: dict[str, Any], alias_map: str | None
    ) -> tuple[Season, Episode] | None:
        nonlocal fit
        if alias_map not in alias_lookups:
            alias_lookups[alias_map] = build_team_alias_lookup(effective_show, get_team_alias_map(alias_map))
        verdict = judge(
            filename,
            sport,
            effective_show,
            season,
            episode,
            groups,
            alias_lookups[alias_map],
            named_season=named_season,
            home_first=home_first,
        )
        if verdict.episode is None:
            rejected.append(verdict.reason)
            if unclear is not None and verdict.fit is not SeasonFit.CONTRADICTED:
                unclear.append(verdict.fit)
            return None
        fit = verdict.fit
        return verdict.season, verdict.episode

    def accept_from_pattern(season: Season, episode: Episode, groups: dict[str, Any]) -> tuple[Season, Episode] | None:
        alias_map = pattern_runtime.config.metadata_filters.get("team_alias_map") or sport.team_alias_map
        return accept(season, episode, groups, alias_map)

    # Try structured matching first (for team sports) - skip if no show loaded yet
    if effective_show is not None:
        tied: list[dict[str, Any]] = []
        structured_result = structured_match(
            filename,
            sport,
            effective_show,
            diagnostics=diagnostics,
            trace=trace,
            tied=tied,
        )
        if checks_season and (structured_result or tied):
            named_by = next(((p, found) for p in patterns if (found := p.regex.search(filename))), None)
            named = {key: value for key, value in named_by[1].groupdict().items() if value} if named_by else {}
            if named_by:
                named_season = select_season(effective_show, named_by[0].config.season_selector, named)
            result = structured_result or tied[0]
            alias_maps = (p.config.metadata_filters.get("team_alias_map") for p in patterns)
            alias_map = sport.team_alias_map or next(filter(None, alias_maps), None)
            accepted = accept(result["season"], result["episode"], {**named, **result["groups"]}, alias_map)
            structured_result = None
            if accepted:
                structured_result = {**result, "season": accepted[0], "episode": accepted[1], "season_fit": fit}
        if structured_result:
            return structured_result

    # Pattern-based matching
    for pattern_runtime in patterns:
        descriptor = pattern_runtime.config.description or pattern_runtime.config.regex
        match_target = relative_path if (pattern_runtime.config.match_relative_path and relative_path) else filename
        match = pattern_runtime.regex.search(match_target)
        if not match:
            if trace_attempts is not None:
                trace_attempts.append(
                    {
                        "pattern": descriptor,
                        "regex": pattern_runtime.config.regex,
                        "status": "regex-no-match",
                    }
                )
            continue

        matched_patterns += 1
        if trace is not None:
            trace["matched_patterns"] = matched_patterns

        groups = {key: value for key, value in match.groupdict().items() if value is not None}

        # For static sports: check if captured year matches sport's variant year
        # This prevents a 2026 file from being matched by a 2025 sport variant
        if sport.variant_year is not None and "year" in groups:
            try:
                captured_year = int(groups["year"])
                if captured_year != sport.variant_year:
                    if trace_attempts is not None:
                        trace_attempts.append(
                            {
                                "pattern": descriptor,
                                "regex": pattern_runtime.config.regex,
                                "status": "year-mismatch",
                                "captured_year": captured_year,
                                "variant_year": sport.variant_year,
                            }
                        )
                    continue  # Skip this sport variant, let another variant handle it
            except (ValueError, TypeError):
                pass  # Non-numeric year, proceed normally

        # For dynamic sports: load metadata using captured year
        if is_dynamic and "year" in groups and metadata_loader is not None:
            try:
                captured_year = int(groups["year"])
                effective_show = metadata_loader(sport, captured_year)
                if effective_show is None:
                    if trace_attempts is not None:
                        trace_attempts.append(
                            {
                                "pattern": descriptor,
                                "regex": pattern_runtime.config.regex,
                                "status": "metadata-not-found",
                                "captured_year": captured_year,
                                "show_slug": sport.resolve_show_slug(captured_year),
                            }
                        )
                    continue  # Metadata not available for this year
                if trace is not None:
                    trace["dynamic_year"] = captured_year
                    trace["resolved_show_slug"] = sport.resolve_show_slug(captured_year)
            except (ValueError, TypeError):
                # Non-numeric year, can't load dynamically
                if trace_attempts is not None:
                    trace_attempts.append(
                        {
                            "pattern": descriptor,
                            "regex": pattern_runtime.config.regex,
                            "status": "invalid-year",
                            "captured_value": groups.get("year"),
                        }
                    )
                continue

        # If we still don't have a show at this point, we can't continue
        if effective_show is None:
            if trace_attempts is not None:
                trace_attempts.append(
                    {
                        "pattern": descriptor,
                        "regex": pattern_runtime.config.regex,
                        "status": "no-metadata",
                        "reason": "No show metadata available and no year captured for dynamic loading",
                    }
                )
            continue

        # Ensure date_year is set if we have year/month/day groups
        if "date_year" not in groups and {"year", "month", "day"}.issubset(groups.keys()):
            groups["date_year"] = groups["year"]

        fallback_by_matchup = bool(pattern_runtime.config.metadata_filters.get("fallback_matchup_season"))
        season = named_season = select_season(effective_show, pattern_runtime.config.season_selector, groups)
        episode: Episode | None = None
        episode_trace: dict[str, Any] | None = None

        # Cross-season matchup fallback if season selection failed
        if not season and fallback_by_matchup:
            fallback = find_episode_across_seasons(
                pattern_runtime.config,
                effective_show,
                groups,
                accept=accept_from_pattern,
                trace_enabled=trace is not None,
            )
            if fallback:
                season, episode, groups, pattern_runtime.session_lookup, episode_trace = fallback

        if not season:
            selector = pattern_runtime.config.season_selector
            selector_group = selector.group or selector.mode or "season"
            candidate_value = groups.get(selector.group or selector.mode or "season")
            message = (
                f"{descriptor}: season not resolved "
                f"(selector mode={selector.mode!r}, group={selector_group!r}, "
                f"value={candidate_value!r}, groups={summarize_groups(groups)})"
            )
            LOGGER.debug("Season not resolved for file %s with pattern %s", filename, pattern_runtime.config.regex)
            failed_resolutions.append(message)
            severity = "ignored" if (sport.allow_unmatched or suppress_warnings) else "warning"
            record(severity, message)
            if trace_attempts is not None:
                trace_attempts.append(
                    {
                        "pattern": descriptor,
                        "regex": pattern_runtime.config.regex,
                        "status": "season-unresolved",
                        "season_selector": {
                            "mode": selector.mode,
                            "group": selector.group,
                            "value": candidate_value,
                        },
                        "groups": dict(groups),
                        "message": message,
                    }
                )
            continue

        # Episode selection
        if episode is None:
            pattern_runtime.session_lookup = build_session_lookup(pattern_runtime.config, season)
            episode_trace = {}
            episode = select_episode(
                pattern_runtime.config,
                season,
                pattern_runtime.session_lookup,
                groups,
                trace=episode_trace,
            )
            if episode is not None:
                accepted = accept_from_pattern(season, episode, groups)
                season, episode = accepted or (season, None)

        # Cross-season matchup fallback if episode selection failed
        if not episode and fallback_by_matchup:
            fallback = find_episode_across_seasons(
                pattern_runtime.config,
                effective_show,
                groups,
                exclude_season=season,
                accept=accept_from_pattern,
                trace_enabled=trace is not None,
            )
            if fallback:
                season, episode, groups, pattern_runtime.session_lookup, episode_trace = fallback

        if not episode:
            selector = pattern_runtime.config.episode_selector
            raw_value = groups.get(selector.group)
            normalized_value = normalize_token(raw_value) if raw_value else None
            attempted_tokens = groups.pop("_attempted_session_tokens", None)
            attempted_display = ""
            if attempted_tokens:
                max_items = 5
                display_items = list(attempted_tokens[:max_items])
                if len(attempted_tokens) > max_items:
                    display_items.append("...")
                attempted_display = f", attempted={'; '.join(display_items)}"
            message = (
                f"{descriptor}: episode not resolved "
                f"(group={selector.group!r}, raw_value={raw_value!r}, normalized={normalized_value!r}, "
                f"season='{season.title}', candidates={summarize_episode_candidates(season)}, "
                f"groups={summarize_groups(groups)}{attempted_display})"
            )
            if rejected:
                message += f" - {'; '.join(dict.fromkeys(rejected))}"
            LOGGER.debug(
                "Episode not resolved for file %s in season %s using pattern %s",
                filename,
                season.title,
                pattern_runtime.config.regex,
            )
            failed_resolutions.append(message)
            severity = "ignored" if (sport.allow_unmatched or suppress_warnings) else "warning"
            record(severity, message)
            if trace_attempts is not None:
                trace_entry = {
                    "pattern": descriptor,
                    "regex": pattern_runtime.config.regex,
                    "status": "episode-unresolved",
                    "season": {
                        "title": season.title,
                        "round_number": season.round_number,
                        "display_number": season.display_number,
                    },
                    "episode_selector": {
                        "group": selector.group,
                        "allow_fallback_to_title": selector.allow_fallback_to_title,
                    },
                    "groups": dict(groups),
                    "message": message,
                }
                if episode_trace:
                    trace_entry["episode_trace"] = episode_trace
                trace_attempts.append(trace_entry)
            continue

        # Success! We have a match
        groups_for_trace = dict(groups)
        result = {
            "season": season,
            "episode": episode,
            "pattern": pattern_runtime,
            "groups": groups,
            "show": effective_show,  # Include show for dynamic sports
        }
        if checks_season:
            result["season_fit"] = fit

        if trace_attempts is not None:
            trace_entry = {
                "pattern": descriptor,
                "regex": pattern_runtime.config.regex,
                "status": "matched",
                "groups": groups_for_trace,
                "season": {
                    "title": season.title,
                    "round_number": season.round_number,
                    "display_number": season.display_number,
                },
                "episode": {
                    "title": episode.title,
                    "index": episode.index,
                    "display_number": episode.display_number,
                },
            }
            if episode_trace:
                trace_entry["episode_trace"] = episode_trace
            trace_attempts.append(trace_entry)
            trace["status"] = "matched"
            trace["result"] = {
                "season": trace_entry["season"],
                "episode": trace_entry["episode"],
                "pattern": descriptor,
            }

        return result

    # No match found
    if failed_resolutions:
        is_variant = sport.variant_year is not None
        quiet = sport.allow_unmatched or suppress_warnings or is_variant or checks_season
        log_fn = LOGGER.debug if quiet else LOGGER.warning
        log_fn(
            "File %s matched %d pattern(s) but could not resolve:%s%s",
            filename,
            matched_patterns,
            "\n  - " if len(failed_resolutions) > 1 else " ",
            "\n  - ".join(failed_resolutions) if len(failed_resolutions) > 1 else failed_resolutions[0],
        )
        message = f"Matched {matched_patterns} pattern(s) but could not resolve: {'; '.join(failed_resolutions)}"
        is_variant = sport.variant_year is not None
        severity = "ignored" if (sport.allow_unmatched or suppress_warnings or is_variant) else "warning"
        record(severity, message)
        if trace is not None:
            trace["status"] = "unresolved"
    elif matched_patterns == 0:
        LOGGER.debug("File %s did not match any configured patterns", filename)
        record("ignored", "Did not match any configured patterns")
        if trace is not None:
            trace["status"] = "no-match"

    return None
