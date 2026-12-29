from __future__ import annotations

import datetime as dt
import re
import shlex
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .pattern_templates import (
    expand_regex_with_tokens,
    get_default_source_globs,
    get_default_source_path_globs,
    load_builtin_pattern_sets,
    load_default_sports,
)
from .utils import load_yaml_file, validate_url


@dataclass
class SeasonSelector:
    mode: str = "round"  # round | key | title | sequential | date | location
    group: str | None = None
    offset: int = 0
    mapping: dict[str, int] = field(default_factory=dict)
    aliases: dict[str, str] = field(default_factory=dict)
    value_template: str | None = None
    fallback_groups: list[str] = field(default_factory=list)  # Try these groups if primary group is None
    places: dict[str, list[str]] = field(default_factory=dict)  # Place name -> words in the titles of its rounds


@dataclass
class EpisodeSelector:
    group: str = "session"
    allow_fallback_to_title: bool = True
    default_value: str | None = None
    truncate_session: bool = False


@dataclass
class TVSportsDBConfig:
    """Configuration for TVSportsDB API cache and timeout settings."""

    base_url: str = "http://localhost:8000"
    ttl_hours: int = 2
    timeout: float = 30.0


@dataclass
class PlexScanOnActivitySettings:
    """Settings for triggering Plex library scans on file activity."""

    enabled: bool = False
    rewrite: list[dict[str, str]] = field(default_factory=list)


@dataclass
class PlexMetadataSyncSettings:
    """Settings for Plex metadata sync (titles, summaries, posters)."""

    enabled: bool = False
    timeout: float = 15.0
    force: bool = False
    dry_run: bool = False
    sports: list[str] = field(default_factory=list)
    scan_wait: float = 5.0  # Seconds to wait after triggering library scan
    lock_poster_fields: bool = False  # Whether to lock poster fields to prevent updates
    fallback_assets_dir: str | None = None  # Local artwork used when TVSportsDB has none


@dataclass
class PlexIntegration:
    """Consolidated Plex integration settings.

    This dataclass holds all Plex-related configuration including:
    - Connection settings (url, token)
    - Library identification (library_id, library_name)
    - Metadata sync settings (for pushing titles/posters from TVSportsDB)
    - Scan on activity settings (for triggering library scans on file changes)
    """

    url: str | None = None
    token: str | None = None
    library_id: str | None = None
    library_name: str | None = None
    metadata_sync: PlexMetadataSyncSettings = field(default_factory=PlexMetadataSyncSettings)
    scan_on_activity: PlexScanOnActivitySettings = field(default_factory=PlexScanOnActivitySettings)


@dataclass
class AutoscanIntegration:
    """Autoscan integration settings.

    Autoscan is a third-party tool that can trigger Plex/Emby/Jellyfin
    library scans more efficiently than direct API calls.
    """

    enabled: bool = False
    url: str | None = None
    trigger: str = "manual"
    username: str | None = None
    password: str | None = None
    verify_ssl: bool = True
    timeout: float = 10.0
    rewrite: list[dict[str, str]] = field(default_factory=list)


@dataclass
class IntegrationsSettings:
    """Container for all external integrations (Plex, Autoscan).

    This separates "integrations" (services that interact with media servers)
    from "notifications" (alerting users about events).
    """

    plex: PlexIntegration = field(default_factory=PlexIntegration)
    autoscan: AutoscanIntegration = field(default_factory=AutoscanIntegration)


@dataclass
class PlexSyncSettings:
    """Legacy Plex sync settings (for backwards compatibility).

    DEPRECATED: Use settings.integrations.plex instead.
    This dataclass is kept for backwards compatibility with configs using
    the old plex_metadata_sync section at the settings root.
    """

    enabled: bool = False
    url: str | None = None
    token: str | None = None
    library_id: str | None = None
    library_name: str | None = None
    timeout: float = 15.0
    force: bool = False
    dry_run: bool = False
    sports: list[str] = field(default_factory=list)
    scan_wait: float = 5.0  # Seconds to wait after triggering library scan
    lock_poster_fields: bool = False  # Whether to lock poster fields to prevent updates
    scan_after_link: bool = False  # Trigger partial scan after linking files


@dataclass
class PatternConfig:
    regex: str
    description: str | None = None
    season_selector: SeasonSelector = field(default_factory=SeasonSelector)
    episode_selector: EpisodeSelector = field(default_factory=EpisodeSelector)
    session_aliases: dict[str, list[str]] = field(default_factory=dict)
    metadata_filters: dict[str, Any] = field(default_factory=dict)
    filename_template: str | None = None
    season_dir_template: str | None = None
    destination_root_template: str | None = None
    priority: int = 100
    match_relative_path: bool = False

    def compiled_regex(self) -> re.Pattern[str]:
        return re.compile(self.regex, re.IGNORECASE)


@dataclass
class MetadataConfig:
    url: str
    show_key: str | None = None
    ttl_hours: int = 2
    headers: dict[str, str] = field(default_factory=dict)
    season_overrides: dict[str, dict[str, Any]] = field(default_factory=dict)


@dataclass
class DestinationTemplates:
    root_template: str = "{show_title}"
    season_dir_template: str = "{season_number:02d} {season_title}"
    episode_template: str = "{show_title} - S{season_number:02d}E{episode_number:02d} - {episode_title}.{extension}"


@dataclass
class QualityScoring:
    """Quality scoring configuration for upgrade decisions.

    Attributes:
        resolution: Mapping of resolution (e.g., "2160p") to score
        source: Mapping of source type (e.g., "webdl") to score
        release_group: Mapping of release group (e.g., "mwr") to score
        frame_rate: Mapping of frame rate (e.g., "60") to score - critical for sports
        codec: Mapping of codec (e.g., "x265") to score
        bit_depth: Mapping of bit depth (e.g., "10") to score
        audio: Mapping of audio format (e.g., "ddp51") to score
        broadcaster: Mapping of broadcaster (e.g., "f1tv") to score
        proper_bonus: Bonus points for PROPER releases
        repack_bonus: Bonus points for REPACK releases
        hdr_bonus: Bonus points for HDR content
    """

    resolution: dict[str, int] = field(
        default_factory=lambda: {
            "2160p": 400,
            "1080p": 300,
            "720p": 200,
            "576p": 150,
            "480p": 100,
        }
    )
    source: dict[str, int] = field(
        default_factory=lambda: {
            "bluray": 100,
            "webdl": 90,
            "webrip": 70,
            "hdtv": 50,
            "sdtv": 30,
            "dvdrip": 40,
        }
    )
    release_group: dict[str, int] = field(default_factory=dict)
    # Frame rate scoring - crucial for sports (higher fps = smoother motion)
    frame_rate: dict[str, int] = field(
        default_factory=lambda: {
            "60": 100,  # Best for fast action
            "50": 75,  # European broadcast standard
            "30": 25,  # US web standard
            "25": 0,  # Baseline PAL
            "24": 0,  # Film standard
        }
    )
    # Codec efficiency scoring
    codec: dict[str, int] = field(
        default_factory=lambda: {
            "x265": 25,
            "h265": 25,
            "x264": 0,
            "h264": 0,
            "xvid": -25,
            "divx": -25,
        }
    )
    # Bit depth scoring (10-bit = better color gradients, less banding)
    bit_depth: dict[str, int] = field(
        default_factory=lambda: {
            "10": 25,
            "8": 0,
        }
    )
    # Audio format scoring
    audio: dict[str, int] = field(
        default_factory=lambda: {
            "atmos": 40,
            "truehd": 35,
            "dtshd": 30,
            "ddp51": 25,
            "dd51": 20,
            "eac3": 20,
            "dts": 15,
            "ac3": 10,
            "aac51": 15,
            "flac": 15,
            "aac": 0,
            "mp3": -10,
        }
    )
    # Broadcaster scoring (official sources preferred)
    broadcaster: dict[str, int] = field(
        default_factory=lambda: {
            # F1 official sources
            "f1tv": 50,
            "skyf1uhd": 50,
            "skyf1": 40,
            # Premium sports networks
            "sky": 30,
            "bt": 30,
            "espn": 30,
            "tnt": 25,
            # US networks
            "nbc": 20,
            "cbs": 20,
            "fox": 20,
            "msg": 20,
            # Streaming services
            "dazn": 25,
            "stan": 20,
            "fubo": 15,
            "nowtv": 15,
            # Regional
            "tsn": 20,
            "sportsnet": 20,
        }
    )
    proper_bonus: int = 50
    repack_bonus: int = 50
    hdr_bonus: int = 50  # Increased - HDR is valuable for sports


@dataclass
class QualityProfile:
    """Quality profile for controlling file upgrade decisions.

    When enabled, files are scored based on quality attributes (resolution,
    source, release group, etc.) and upgrades are allowed when a higher-scoring
    file is found.

    Attributes:
        enabled: Whether quality-based upgrades are enabled
        scoring: Quality scoring configuration
        cutoff: Score threshold - stop upgrading when this score is reached
            (unless PROPER/REPACK which always upgrade)
        min_score: Minimum score required - reject files below this threshold
    """

    enabled: bool = False
    scoring: QualityScoring = field(default_factory=QualityScoring)
    cutoff: int | None = None
    min_score: int | None = None


@dataclass
class NotificationSettings:
    targets: list[dict[str, Any]] = field(default_factory=list)
    throttle: dict[str, int] = field(default_factory=dict)
    mentions: dict[str, str] = field(default_factory=dict)
    scan_summary: bool = True  # Send a summary notification after each scan


@dataclass
class WatcherSettings:
    enabled: bool = False
    paths: list[str] = field(default_factory=list)
    debounce_seconds: float = 5.0
    reconcile_interval: int = 900


@dataclass
class KometaTriggerSettings:
    enabled: bool = False
    mode: str = "kubernetes"  # kubernetes | docker
    namespace: str = "media"
    cronjob_name: str = "kometa-sport"
    job_name_prefix: str = "kometa-sport-triggered-by-playbook"
    docker_binary: str = "docker"
    docker_image: str = "kometateam/kometa"
    docker_config_path: str | None = None
    docker_config_container_path: str = "/config"
    docker_volume_mode: str = "rw"
    docker_libraries: str | None = None
    docker_extra_args: list[str] = field(default_factory=list)
    docker_env: dict[str, str] = field(default_factory=dict)
    docker_remove_container: bool = True
    docker_interactive: bool = False
    docker_container_name: str | None = None
    docker_exec_python: str = "python3"
    docker_exec_script: str = "/app/kometa/kometa.py"
    docker_exec_command: list[str] | None = None


@dataclass(frozen=True)
class SeasonDiscovery:
    """How a sport's season shows are named on TVSportsDB."""

    show_slug: str  # Contains {year} and optionally {previous_year} or {next_year}
    pin_year: bool = False  # True when the year in a file name is always {year}


@dataclass(frozen=True)
class TournamentShows:
    """How the shows of a sport with one show per tournament are named on TVSportsDB."""

    show_slug: str  # Contains {tournament}


@dataclass
class SportConfig:
    id: str
    name: str
    show_slug: str = ""  # TVSportsDB show slug (e.g., "formula-1-2026") - can be empty if using template
    show_slug_template: str | None = None  # Dynamic slug with {year} placeholder (e.g., "formula-1-{year}")
    enabled: bool = True
    metadata: MetadataConfig | None = None  # Deprecated: kept for backwards compatibility during transition
    patterns: list[PatternConfig] = field(default_factory=list)
    team_alias_map: str | None = None
    destination: DestinationTemplates = field(default_factory=DestinationTemplates)
    source_globs: list[str] = field(default_factory=list)  # Effective globs (computed from defaults + extra - disabled)
    source_path_globs: list[str] = field(default_factory=list)  # Globs matched against relative path from source_dir
    extra_source_globs: list[str] = field(default_factory=list)  # User-added custom globs
    disabled_source_globs: list[str] = field(default_factory=list)  # Globs to exclude (can disable defaults or custom)
    pattern_set_names: list[str] = field(default_factory=list)  # Names of pattern sets used (for GUI to show defaults)
    source_extensions: list[str] = field(default_factory=lambda: [".mkv", ".mp4", ".ts", ".m4v", ".avi"])
    link_mode: str = "hardlink"
    allow_unmatched: bool = False
    season_overrides: dict[str, dict[str, Any]] = field(default_factory=dict)  # Moved from MetadataConfig
    quality_profile: QualityProfile | None = None  # Per-sport quality profile override
    variant_year: int | None = None  # Year from variant expansion (for year-based filtering)
    base_id: str = ""  # Id of the sport entry this variant was expanded from
    season_discovery: SeasonDiscovery | None = None
    tournaments: TournamentShows | None = None  # Set when every tournament is a show and every match an episode
    discovered: bool = False  # True if the season or tournament was found on TVSportsDB instead of in the config

    def resolve_show_slug(self, year: int | None = None) -> str | None:
        """Resolve the show slug, optionally substituting the year into the template.

        Args:
            year: Optional year to substitute into show_slug_template

        Returns:
            Resolved show slug, or None if template requires year but none provided
        """
        if self.show_slug_template and year is not None:
            return self.show_slug_template.format(year=year)
        if self.show_slug:
            return self.show_slug
        return None


@dataclass
class Settings:
    source_dir: Path
    destination_dir: Path
    cache_dir: Path
    state_dir: Path | None = None
    theme: str = "swizzin"
    dry_run: bool = False
    default_destination: DestinationTemplates = field(default_factory=DestinationTemplates)
    link_mode: str = "hardlink"
    notifications: NotificationSettings = field(default_factory=NotificationSettings)
    file_watcher: WatcherSettings = field(default_factory=WatcherSettings)
    kometa_trigger: KometaTriggerSettings = field(default_factory=KometaTriggerSettings)
    plex_sync: PlexSyncSettings = field(default_factory=PlexSyncSettings)  # Legacy, use integrations.plex
    integrations: IntegrationsSettings = field(default_factory=IntegrationsSettings)  # New unified integrations
    tvsportsdb: TVSportsDBConfig = field(default_factory=TVSportsDBConfig)
    quality_profile: QualityProfile = field(default_factory=QualityProfile)  # Global quality profile
    include_patterns: list[str] = field(default_factory=list)  # Only process files matching these globs
    ignore_patterns: list[str] = field(default_factory=list)  # Skip files matching these globs
    disabled_sports: list[str] = field(default_factory=list)  # Sport IDs to exclude from defaults
    use_default_sports: bool = True  # Whether to auto-include default sports
    force_reprocess: bool = False  # Bypass database check for processed files


@dataclass
class AppConfig:
    settings: Settings
    sports: list[SportConfig]
    switched_off: frozenset[str] = frozenset()  # Sport ids and show slugs the user has disabled


def _build_season_selector(data: dict[str, Any]) -> SeasonSelector:
    selector = SeasonSelector(
        mode=data.get("mode", "round"),
        group=data.get("group"),
        offset=int(data.get("offset", 0)),
        mapping={str(k): int(v) for k, v in data.get("mapping", {}).items()},
        aliases={str(k): str(v) for k, v in data.get("aliases", {}).items()},
        value_template=str(data["value_template"]).strip() if data.get("value_template") else None,
        fallback_groups=list(data.get("fallback_groups", [])),
        places={str(place): [str(word) for word in words] for place, words in data.get("places", {}).items()},
    )
    return selector


def _build_episode_selector(data: dict[str, Any]) -> EpisodeSelector:
    return EpisodeSelector(
        group=data.get("group", "session"),
        allow_fallback_to_title=bool(data.get("allow_fallback_to_title", True)),
        default_value=(str(data["default_value"]).strip() if data.get("default_value") else None),
        truncate_session=bool(data.get("truncate_session", False)),
    )


def _build_pattern_config(data: dict[str, Any]) -> PatternConfig:
    raw_regex = str(data["regex"])
    pattern = PatternConfig(
        regex=expand_regex_with_tokens(raw_regex),
        description=data.get("description"),
        season_selector=_build_season_selector(data.get("season_selector", {})),
        episode_selector=_build_episode_selector(data.get("episode_selector", {})),
        session_aliases={key: list(value) for key, value in data.get("session_aliases", {}).items()},
        metadata_filters=data.get("metadata_filters", {}),
        filename_template=data.get("filename_template"),
        season_dir_template=data.get("season_dir_template"),
        destination_root_template=data.get("destination_root_template"),
        priority=int(data.get("priority", 100)),
        match_relative_path=bool(data.get("match_relative_path", False)),
    )
    return pattern


def _build_metadata_config(data: dict[str, Any]) -> MetadataConfig:
    return MetadataConfig(
        url=data["url"],
        show_key=data.get("show_key"),
        ttl_hours=int(data.get("ttl_hours", 2)),
        headers={str(k): str(v) for k, v in data.get("headers", {}).items()},
        season_overrides=data.get("season_overrides", {}),
    )


def _build_destination_templates(data: dict[str, Any] | None, defaults: DestinationTemplates) -> DestinationTemplates:
    if not data:
        return defaults

    return DestinationTemplates(
        root_template=data.get("root_template", defaults.root_template),
        season_dir_template=data.get("season_dir_template", defaults.season_dir_template),
        episode_template=data.get("episode_template", defaults.episode_template),
    )


def _build_sport_config(
    data: dict[str, Any],
    defaults: DestinationTemplates,
    global_link_mode: str,
    pattern_sets: dict[str, list[dict[str, Any]]],
) -> SportConfig:
    # Handle show_slug and show_slug_template - one must be present
    show_slug = data.get("show_slug", "")
    show_slug_template = data.get("show_slug_template")
    if not show_slug and not show_slug_template:
        raise ValueError(f"Sport '{data.get('id')}' must have either 'show_slug' or 'show_slug_template'")

    # Build legacy metadata config if present (for backwards compatibility during transition)
    metadata: MetadataConfig | None = None
    if "metadata" in data:
        metadata = _build_metadata_config(data["metadata"])

    destination = _build_destination_templates(data.get("destination"), defaults)
    pattern_definitions: list[dict[str, Any]] = []

    pattern_set_refs = data.get("pattern_sets", []) or []
    if not isinstance(pattern_set_refs, list):
        raise ValueError(f"Sport '{data.get('id')}' must declare 'pattern_sets' as a list when provided")

    for set_name in pattern_set_refs:
        if not isinstance(set_name, str):
            raise ValueError(f"Sport '{data.get('id')}' pattern set names must be strings, got '{set_name}'")
        if set_name not in pattern_sets:
            raise ValueError(f"Unknown pattern set '{set_name}' referenced by sport '{data.get('id')}'")
        pattern_definitions.extend(deepcopy(pattern_sets[set_name]))

    custom_patterns = data.get("file_patterns", []) or []
    pattern_definitions.extend(deepcopy(custom_patterns))

    patterns = sorted((_build_pattern_config(pattern) for pattern in pattern_definitions), key=lambda cfg: cfg.priority)

    # Season overrides can come from the sport config directly or from legacy metadata config
    season_overrides: dict[str, dict[str, Any]] = {}
    if metadata and metadata.season_overrides:
        season_overrides = metadata.season_overrides
    if "season_overrides" in data:
        season_overrides = data["season_overrides"]

    # Parse per-sport quality profile if present
    quality_profile: QualityProfile | None = None
    quality_profile_raw = data.get("quality_profile")
    if quality_profile_raw:
        sport_id = data.get("id", "unknown")
        quality_profile = _build_quality_profile(quality_profile_raw, f"sports[{sport_id}].quality_profile")

    # Source globs: compute effective globs from defaults + extra - disabled
    extra_source_globs = list(data.get("extra_source_globs", []))
    disabled_source_globs = set(data.get("disabled_source_globs", []))
    pattern_set_names = [str(s) for s in pattern_set_refs]

    # If source_globs is explicitly set in config, use it as-is (backwards compatibility)
    # Otherwise, compute effective globs from defaults + extra - disabled
    if "source_globs" in data and data["source_globs"]:
        # Legacy mode: explicit source_globs overrides defaults
        effective_globs = list(data["source_globs"])
    else:
        # New mode: compute from defaults + extra - disabled
        default_globs = get_default_source_globs(pattern_set_names)
        # Merge: defaults + extra, then remove disabled
        seen: set[str] = set()
        effective_globs: list[str] = []
        for glob in default_globs + extra_source_globs:
            if glob not in seen and glob not in disabled_source_globs:
                seen.add(glob)
                effective_globs.append(glob)

    # Source path globs: matched against relative path from source_dir
    source_path_globs = list(data.get("source_path_globs", []))
    if not source_path_globs:
        source_path_globs = get_default_source_path_globs(pattern_set_names)

    # Get variant_year if this sport was expanded from a year-based variant
    variant_year = data.get("variant_year")
    if variant_year is not None:
        variant_year = int(variant_year)

    return SportConfig(
        id=data["id"],
        name=data.get("name", data["id"]),
        show_slug=str(show_slug) if show_slug else "",
        show_slug_template=str(show_slug_template) if show_slug_template else None,
        enabled=bool(data.get("enabled", True)),
        metadata=metadata,
        patterns=patterns,
        team_alias_map=data.get("team_alias_map"),
        destination=destination,
        source_globs=effective_globs,
        source_path_globs=source_path_globs,
        extra_source_globs=extra_source_globs,
        disabled_source_globs=list(disabled_source_globs),
        pattern_set_names=pattern_set_names,
        source_extensions=list(data.get("source_extensions", [".mkv", ".mp4", ".ts", ".m4v", ".avi"])),
        link_mode=str(data.get("link_mode", global_link_mode)),
        allow_unmatched=bool(data.get("allow_unmatched", False)),
        season_overrides=season_overrides,
        quality_profile=quality_profile,
        variant_year=variant_year,
        base_id=str(data.get("base_id") or data["id"]),
        season_discovery=_build_season_discovery(data),
        tournaments=_build_tournaments(data),
    )


def _build_season_discovery(sport: dict[str, Any]) -> SeasonDiscovery | None:
    data = sport.get("season_discovery")
    if not data:
        return None
    if not isinstance(data, dict) or "{year}" not in str(data.get("show_slug", "")):
        raise ValueError(f"Sport '{sport['id']}': season_discovery.show_slug must contain {{year}}")
    if sport.get("show_slug_template"):
        raise ValueError(f"Sport '{sport['id']}': use either season_discovery or show_slug_template")
    return SeasonDiscovery(show_slug=str(data["show_slug"]), pin_year=bool(data.get("pin_year", False)))


def _build_tournaments(sport: dict[str, Any]) -> TournamentShows | None:
    data = sport.get("tournaments")
    if not data:
        return None
    if not isinstance(data, dict) or "{tournament}" not in str(data.get("show_slug", "")):
        raise ValueError(f"Sport '{sport['id']}': tournaments.show_slug must contain {{tournament}}")
    if sport.get("show_slug_template") or sport.get("season_discovery"):
        raise ValueError(f"Sport '{sport['id']}': use only one of tournaments, season_discovery and show_slug_template")
    return TournamentShows(show_slug=str(data["show_slug"]))


def _deep_update(target: dict[str, Any], updates: dict[str, Any]) -> dict[str, Any]:
    for key, value in updates.items():
        if isinstance(value, dict):
            existing = target.get(key)
            if isinstance(existing, dict):
                _deep_update(existing, value)
            else:
                target[key] = deepcopy(value)
        elif isinstance(value, list):
            target[key] = deepcopy(value)
        else:
            target[key] = value
    return target


def _expand_sport_variants(sport_data: dict[str, Any]) -> list[dict[str, Any]]:
    variants: list[dict[str, Any]] = sport_data.get("variants", [])

    # If show_slug_template is present and no variants defined, return single dynamic sport
    # (year will be resolved dynamically during matching)
    if not variants:
        return [sport_data]

    base = {key: deepcopy(value) for key, value in sport_data.items() if key != "variants"}
    expanded: list[dict[str, Any]] = []

    base_id = base.get("id")
    if not base_id:
        raise ValueError("Sport entries with variants must define a base 'id'")

    # Check if base has a show_slug_template (for auto-resolving variant slugs)
    base_template = base.get("show_slug_template")

    for variant in variants:
        combined = deepcopy(base)
        _deep_update(combined, {key: value for key, value in variant.items() if key not in {"id_suffix", "year"}})

        variant_id = variant.get("id")
        variant_year = variant.get("year")
        variant_suffix = variant.get("id_suffix") or variant_year

        if variant_id:
            combined_id = variant_id
        elif variant_suffix:
            combined_id = f"{base_id}_{variant_suffix}"
        else:
            raise ValueError(f"Variant for sport '{base_id}' must define 'id', 'id_suffix', or 'year'")

        combined["id"] = combined_id

        if "name" not in combined:
            base_name = base.get("name", base_id)
            if "name" in variant:
                combined["name"] = variant["name"]
            elif variant_year is not None:
                combined["name"] = f"{base_name} {variant_year}"
            elif variant_suffix:
                combined["name"] = f"{base_name} {variant_suffix}"
            else:
                combined["name"] = base_name

        # If variant has year and base has template, auto-resolve show_slug
        if variant_year is not None and base_template and "show_slug" not in variant:
            combined["show_slug"] = base_template.format(year=variant_year)

        # Store variant_year for year-based filtering during matching
        if variant_year is not None:
            combined["variant_year"] = int(variant_year)

        combined["base_id"] = base_id

        combined.pop("year", None)
        combined.pop("id_suffix", None)
        combined.pop("variants", None)

        expanded.append(combined)

    return expanded


def _parse_time_of_day(value: Any, *, field_name: str) -> dt.time:
    if value is None:
        return dt.time(hour=0, minute=0)
    if isinstance(value, dt.time):
        return value
    if not isinstance(value, str):
        raise ValueError(f"'{field_name}' must be provided as HH:MM or HH:MM:SS")

    parts = value.strip().split(":")
    if len(parts) not in {2, 3}:
        raise ValueError(f"'{field_name}' must be formatted as HH:MM or HH:MM:SS")

    try:
        hour = int(parts[0])
        minute = int(parts[1])
        second = int(parts[2]) if len(parts) == 3 else 0
    except ValueError as exc:  # noqa: PERF203
        raise ValueError(f"'{field_name}' components must be integers") from exc

    if not (0 <= hour <= 23 and 0 <= minute <= 59 and 0 <= second <= 59):
        raise ValueError(f"'{field_name}' contains out-of-range values")

    return dt.time(hour=hour, minute=minute, second=second)


def _ensure_string_list(value: Any, *, field_name: str) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        raise ValueError(f"'{field_name}' must be provided as a list of strings")
    result: list[str] = []
    for index, entry in enumerate(value):
        if not isinstance(entry, str):
            raise ValueError(f"'{field_name}[{index}]' must be a string")
        cleaned = entry.strip()
        if cleaned:
            result.append(cleaned)
    return result


def _build_watcher_settings(data: dict[str, Any]) -> tuple[WatcherSettings, list[str], list[str]]:
    """Build watcher settings and extract any legacy include/ignore patterns.

    Returns:
        (settings, migrated_include, migrated_ignore) — legacy patterns that
        should be merged into the top-level include_patterns / ignore_patterns.
    """
    if not data:
        return WatcherSettings(), [], []
    if not isinstance(data, dict):
        raise ValueError("'file_watcher' must be provided as a mapping when specified")

    try:
        debounce = float(data.get("debounce_seconds", 5.0))
    except (TypeError, ValueError) as exc:  # noqa: PERF203
        raise ValueError("'file_watcher.debounce_seconds' must be a number") from exc
    if debounce < 0:
        raise ValueError("'file_watcher.debounce_seconds' must be greater than or equal to 0")

    try:
        reconcile = int(data.get("reconcile_interval", 900))
    except (TypeError, ValueError) as exc:  # noqa: PERF203
        raise ValueError("'file_watcher.reconcile_interval' must be an integer") from exc
    if reconcile < 0:
        raise ValueError("'file_watcher.reconcile_interval' must be greater than or equal to 0")

    # Migrate legacy include/ignore from file_watcher to top-level
    migrated_include = _ensure_string_list(data.get("include"), field_name="file_watcher.include")
    migrated_ignore = _ensure_string_list(data.get("ignore"), field_name="file_watcher.ignore")
    if migrated_include or migrated_ignore:
        _get_logger().warning(
            "file_watcher.include/ignore are deprecated — move them to top-level "
            "include_patterns/ignore_patterns in your config. They have been auto-migrated for this run."
        )

    settings = WatcherSettings(
        enabled=bool(data.get("enabled", False)),
        paths=_ensure_string_list(data.get("paths"), field_name="file_watcher.paths"),
        debounce_seconds=debounce,
        reconcile_interval=reconcile,
    )
    return settings, migrated_include, migrated_ignore


def _build_plex_sync_settings(data: dict[str, Any]) -> PlexSyncSettings:
    if not data:
        return PlexSyncSettings()
    if not isinstance(data, dict):
        raise ValueError("'plex_metadata_sync' must be provided as a mapping when specified")

    timeout_raw = data.get("timeout", 15.0)
    try:
        timeout = float(timeout_raw)
    except (TypeError, ValueError) as exc:  # noqa: PERF203
        raise ValueError("'plex_metadata_sync.timeout' must be a number") from exc

    sports = _ensure_string_list(data.get("sports"), field_name="plex_metadata_sync.sports")

    def _clean_str(value: Any) -> str | None:
        if value is None:
            return None
        text = str(value).strip()
        return text or None

    url = _clean_str(data.get("url"))
    enabled = bool(data.get("enabled", False))

    # Validate URL format if provided and enabled
    if url and enabled and not validate_url(url):
        raise ValueError(f"'plex_metadata_sync.url' must be a valid http/https URL, got: {url}")

    scan_wait_raw = data.get("scan_wait", 5.0)
    try:
        scan_wait = float(scan_wait_raw)
    except (TypeError, ValueError):
        scan_wait = 5.0

    return PlexSyncSettings(
        enabled=enabled,
        url=url,
        token=_clean_str(data.get("token")),
        library_id=_clean_str(data.get("library_id")),
        library_name=_clean_str(data.get("library_name")),
        timeout=timeout,
        force=bool(data.get("force", False)),
        dry_run=bool(data.get("dry_run", False)),
        sports=sports,
        scan_wait=scan_wait,
        lock_poster_fields=bool(data.get("lock_poster_fields", False)),
    )


# Container runtimes accepted for the Kometa docker trigger. Restricting the
# binary (by filename) blocks swapping it for an arbitrary interpreter such as
# /bin/sh, which — combined with extra_args/exec_command — would otherwise be
# arbitrary command execution.
_ALLOWED_CONTAINER_BINARIES = frozenset({"docker", "podman", "nerdctl"})


def _validate_container_binary(raw: str) -> str:
    binary = raw.strip() or "docker"
    if Path(binary).name not in _ALLOWED_CONTAINER_BINARIES:
        allowed = ", ".join(sorted(_ALLOWED_CONTAINER_BINARIES))
        raise ValueError(
            f"'kometa_trigger.docker.binary' must be one of: {allowed} (got {binary!r}). "
            "A full path is allowed as long as its filename is one of these."
        )
    return binary


def _build_kometa_trigger_settings(data: dict[str, Any]) -> KometaTriggerSettings:
    if not data:
        return KometaTriggerSettings()
    if not isinstance(data, dict):
        raise ValueError("'kometa_trigger' must be provided as a mapping when specified")

    namespace_raw = str(data.get("namespace", "media")).strip()
    cronjob_raw = str(data.get("cronjob_name", "kometa-sport")).strip()
    mode_raw = str(data.get("mode", "kubernetes")).strip().lower()

    namespace = namespace_raw or "media"
    cronjob_name = cronjob_raw or "kometa-sport"
    default_prefix = f"{cronjob_name}-triggered-by-playbook"

    job_name_prefix = str(data.get("job_name_prefix", default_prefix)).strip() or default_prefix

    docker_raw = data.get("docker", {}) or {}
    if not isinstance(docker_raw, dict):
        raise ValueError("'kometa_trigger.docker' must be provided as a mapping when specified")

    docker_config_path = docker_raw.get("config_path")
    if docker_config_path is not None:
        docker_config_path = str(docker_config_path).strip() or None

    docker_libraries = docker_raw.get("libraries")
    if docker_libraries is not None:
        docker_libraries = str(docker_libraries).strip() or None

    extra_args_raw = docker_raw.get("extra_args", []) or []
    if isinstance(extra_args_raw, str):
        extra_args_raw = [extra_args_raw]
    elif not isinstance(extra_args_raw, list):
        raise ValueError("'kometa_trigger.docker.extra_args' must be provided as a list when specified")
    docker_extra_args = _ensure_string_list(extra_args_raw, field_name="kometa_trigger.docker.extra_args")

    docker_env_raw = docker_raw.get("env", {}) or {}
    if not isinstance(docker_env_raw, dict):
        raise ValueError("'kometa_trigger.docker.env' must be provided as a mapping when specified")
    docker_env: dict[str, str] = {}
    for key, value in docker_env_raw.items():
        docker_env[str(key)] = "" if value is None else str(value)

    volume_mode = str(docker_raw.get("volume_mode", "rw")).strip() or "rw"
    container_path_raw = str(docker_raw.get("container_path", "/config")).strip() or "/config"
    container_name = docker_raw.get("container_name")
    if container_name is not None:
        container_name = str(container_name).strip() or None
    exec_python = str(docker_raw.get("exec_python", "python3")).strip() or "python3"
    exec_script = str(docker_raw.get("exec_script", "/app/kometa/kometa.py")).strip() or "/app/kometa/kometa.py"
    exec_command_raw = docker_raw.get("exec_command")
    docker_exec_command: list[str] | None
    if exec_command_raw is None:
        docker_exec_command = None
    else:
        if isinstance(exec_command_raw, str):
            docker_exec_command = shlex.split(exec_command_raw.strip())
        else:
            docker_exec_command = _ensure_string_list(exec_command_raw, field_name="kometa_trigger.docker.exec_command")
        if not docker_exec_command:
            docker_exec_command = None
    if docker_exec_command and ("exec_python" in docker_raw or "exec_script" in docker_raw):
        raise ValueError(
            "Please specify either 'kometa_trigger.docker.exec_command' or the exec_python/exec_script fields,"
            " not both."
        )

    return KometaTriggerSettings(
        enabled=bool(data.get("enabled", False)),
        mode=mode_raw or "kubernetes",
        namespace=namespace,
        cronjob_name=cronjob_name,
        job_name_prefix=job_name_prefix,
        docker_binary=_validate_container_binary(str(docker_raw.get("binary", "docker"))),
        docker_image=str(docker_raw.get("image", "kometateam/kometa")).strip() or "kometateam/kometa",
        docker_config_path=docker_config_path,
        docker_config_container_path=container_path_raw,
        docker_volume_mode=volume_mode,
        docker_libraries=docker_libraries,
        docker_extra_args=docker_extra_args,
        docker_env=docker_env,
        docker_remove_container=bool(docker_raw.get("remove_container", True)),
        docker_interactive=bool(docker_raw.get("interactive", False)),
        docker_container_name=container_name,
        docker_exec_python=exec_python,
        docker_exec_script=exec_script,
        docker_exec_command=docker_exec_command,
    )


def _build_tvsportsdb_config(data: dict[str, Any]) -> TVSportsDBConfig:
    """Build TVSportsDB API configuration."""
    if not data:
        return TVSportsDBConfig()
    if not isinstance(data, dict):
        raise ValueError("'tvsportsdb' must be provided as a mapping when specified")

    base_url = str(data.get("base_url", TVSportsDBConfig.base_url)).strip()
    if not base_url:
        base_url = TVSportsDBConfig.base_url

    try:
        ttl_hours = int(data.get("ttl_hours", 2))
    except (TypeError, ValueError) as exc:
        raise ValueError("'tvsportsdb.ttl_hours' must be an integer") from exc

    try:
        timeout = float(data.get("timeout", 30.0))
    except (TypeError, ValueError) as exc:
        raise ValueError("'tvsportsdb.timeout' must be a number") from exc

    return TVSportsDBConfig(
        base_url=base_url,
        ttl_hours=ttl_hours,
        timeout=timeout,
    )


def _parse_scoring_dict(data: dict[str, Any], field_name: str, field_prefix: str) -> dict[str, int]:
    """Parse a scoring dictionary from YAML data."""
    raw = data.get(field_name, {}) or {}
    if not isinstance(raw, dict):
        raise ValueError(f"'{field_prefix}.{field_name}' must be a mapping")
    result: dict[str, int] = {}
    for key, value in raw.items():
        try:
            result[str(key).lower()] = int(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"'{field_prefix}.{field_name}.{key}' must be an integer") from exc
    return result


def _build_quality_scoring(data: dict[str, Any], field_prefix: str = "quality_profile.scoring") -> QualityScoring:
    """Build quality scoring configuration from YAML data."""
    if not data:
        return QualityScoring()
    if not isinstance(data, dict):
        raise ValueError(f"'{field_prefix}' must be provided as a mapping when specified")

    # Parse all scoring dictionaries
    resolution = _parse_scoring_dict(data, "resolution", field_prefix)
    source = _parse_scoring_dict(data, "source", field_prefix)
    release_group = _parse_scoring_dict(data, "release_group", field_prefix)
    frame_rate = _parse_scoring_dict(data, "frame_rate", field_prefix)
    codec = _parse_scoring_dict(data, "codec", field_prefix)
    bit_depth = _parse_scoring_dict(data, "bit_depth", field_prefix)
    audio = _parse_scoring_dict(data, "audio", field_prefix)
    broadcaster = _parse_scoring_dict(data, "broadcaster", field_prefix)

    # Parse bonus values
    try:
        proper_bonus = int(data.get("proper_bonus", 50))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"'{field_prefix}.proper_bonus' must be an integer") from exc

    try:
        repack_bonus = int(data.get("repack_bonus", 50))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"'{field_prefix}.repack_bonus' must be an integer") from exc

    try:
        hdr_bonus = int(data.get("hdr_bonus", 50))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"'{field_prefix}.hdr_bonus' must be an integer") from exc

    # Use defaults for any missing mappings
    default_scoring = QualityScoring()
    if not resolution:
        resolution = default_scoring.resolution
    if not source:
        source = default_scoring.source
    if not frame_rate:
        frame_rate = default_scoring.frame_rate
    if not codec:
        codec = default_scoring.codec
    if not bit_depth:
        bit_depth = default_scoring.bit_depth
    if not audio:
        audio = default_scoring.audio
    if not broadcaster:
        broadcaster = default_scoring.broadcaster

    return QualityScoring(
        resolution=resolution,
        source=source,
        release_group=release_group,
        frame_rate=frame_rate,
        codec=codec,
        bit_depth=bit_depth,
        audio=audio,
        broadcaster=broadcaster,
        proper_bonus=proper_bonus,
        repack_bonus=repack_bonus,
        hdr_bonus=hdr_bonus,
    )


def _build_quality_profile(data: dict[str, Any], field_prefix: str = "quality_profile") -> QualityProfile:
    """Build quality profile configuration from YAML data."""
    if not data:
        return QualityProfile()
    if not isinstance(data, dict):
        raise ValueError(f"'{field_prefix}' must be provided as a mapping when specified")

    enabled = bool(data.get("enabled", False))

    scoring = _build_quality_scoring(data.get("scoring", {}), f"{field_prefix}.scoring")

    cutoff: int | None = None
    cutoff_raw = data.get("cutoff")
    if cutoff_raw is not None:
        try:
            cutoff = int(cutoff_raw)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"'{field_prefix}.cutoff' must be an integer") from exc

    min_score: int | None = None
    min_score_raw = data.get("min_score")
    if min_score_raw is not None:
        try:
            min_score = int(min_score_raw)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"'{field_prefix}.min_score' must be an integer") from exc

    return QualityProfile(
        enabled=enabled,
        scoring=scoring,
        cutoff=cutoff,
        min_score=min_score,
    )


def _merge_quality_profile(
    base: QualityProfile,
    override: QualityProfile | None,
) -> QualityProfile:
    """Merge a sport-specific quality profile with the global profile.

    The sport-specific profile's scoring values override the global ones,
    while non-specified values inherit from the global profile.
    """
    if override is None:
        return base

    # Merge scoring dictionaries
    merged_resolution = {**base.scoring.resolution, **override.scoring.resolution}
    merged_source = {**base.scoring.source, **override.scoring.source}
    merged_release_group = {**base.scoring.release_group, **override.scoring.release_group}
    merged_frame_rate = {**base.scoring.frame_rate, **override.scoring.frame_rate}
    merged_codec = {**base.scoring.codec, **override.scoring.codec}
    merged_bit_depth = {**base.scoring.bit_depth, **override.scoring.bit_depth}
    merged_audio = {**base.scoring.audio, **override.scoring.audio}
    merged_broadcaster = {**base.scoring.broadcaster, **override.scoring.broadcaster}

    merged_scoring = QualityScoring(
        resolution=merged_resolution,
        source=merged_source,
        release_group=merged_release_group,
        frame_rate=merged_frame_rate,
        codec=merged_codec,
        bit_depth=merged_bit_depth,
        audio=merged_audio,
        broadcaster=merged_broadcaster,
        proper_bonus=override.scoring.proper_bonus
        if override.scoring.proper_bonus != 50
        else base.scoring.proper_bonus,
        repack_bonus=override.scoring.repack_bonus
        if override.scoring.repack_bonus != 50
        else base.scoring.repack_bonus,
        hdr_bonus=override.scoring.hdr_bonus if override.scoring.hdr_bonus != 50 else base.scoring.hdr_bonus,
    )

    return QualityProfile(
        enabled=override.enabled if override.enabled else base.enabled,
        scoring=merged_scoring,
        cutoff=override.cutoff if override.cutoff is not None else base.cutoff,
        min_score=override.min_score if override.min_score is not None else base.min_score,
    )


LOGGER = None  # Lazy-loaded to avoid circular imports


def _get_logger():
    """Get logger instance (lazy-loaded to avoid circular imports)."""
    global LOGGER
    if LOGGER is None:
        import logging

        LOGGER = logging.getLogger(__name__)
    return LOGGER


def _build_rewrite_list(value: Any, field_name: str) -> list[dict[str, str]]:
    """Parse a rewrite list from config data."""
    if not value:
        return []
    entries = value
    if isinstance(entries, dict):
        entries = [entries]
    if not isinstance(entries, list):
        raise ValueError(f"'{field_name}' must be a list of {{from: ..., to: ...}} mappings")
    result: list[dict[str, str]] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        from_value = str(entry.get("from") or "").strip()
        to_value = str(entry.get("to") or "").strip()
        if from_value and to_value:
            result.append({"from": from_value, "to": to_value})
    return result


def _build_plex_scan_on_activity(data: dict[str, Any]) -> PlexScanOnActivitySettings:
    """Build Plex scan-on-activity settings."""
    if not data:
        return PlexScanOnActivitySettings()
    if not isinstance(data, dict):
        raise ValueError("'integrations.plex.scan_on_activity' must be a mapping when specified")

    return PlexScanOnActivitySettings(
        enabled=bool(data.get("enabled", False)),
        rewrite=_build_rewrite_list(data.get("rewrite"), "integrations.plex.scan_on_activity.rewrite"),
    )


def _build_plex_metadata_sync_settings(data: dict[str, Any]) -> PlexMetadataSyncSettings:
    """Build Plex metadata sync settings from new integrations.plex.metadata_sync section."""
    if not data:
        return PlexMetadataSyncSettings()
    if not isinstance(data, dict):
        raise ValueError("'integrations.plex.metadata_sync' must be a mapping when specified")

    timeout_raw = data.get("timeout", 15.0)
    try:
        timeout = float(timeout_raw)
    except (TypeError, ValueError) as exc:
        raise ValueError("'integrations.plex.metadata_sync.timeout' must be a number") from exc

    scan_wait_raw = data.get("scan_wait", 5.0)
    try:
        scan_wait = float(scan_wait_raw)
    except (TypeError, ValueError):
        scan_wait = 5.0

    sports = _ensure_string_list(data.get("sports"), field_name="integrations.plex.metadata_sync.sports")

    fallback_assets_dir_raw = data.get("fallback_assets_dir")
    if fallback_assets_dir_raw is not None and not isinstance(fallback_assets_dir_raw, str):
        raise ValueError("'integrations.plex.metadata_sync.fallback_assets_dir' must be a string path")
    fallback_assets_dir = fallback_assets_dir_raw or None

    return PlexMetadataSyncSettings(
        enabled=bool(data.get("enabled", False)),
        timeout=timeout,
        force=bool(data.get("force", False)),
        dry_run=bool(data.get("dry_run", False)),
        sports=sports,
        scan_wait=scan_wait,
        lock_poster_fields=bool(data.get("lock_poster_fields", False)),
        fallback_assets_dir=fallback_assets_dir,
    )


def _build_plex_integration(data: dict[str, Any], legacy_plex_sync: dict[str, Any] | None = None) -> PlexIntegration:
    """Build Plex integration settings.

    Supports both:
    - New structure: integrations.plex with metadata_sync and scan_on_activity
    - Legacy structure: plex_metadata_sync at settings root (backwards compat)
    """
    if not data and not legacy_plex_sync:
        return PlexIntegration()

    logger = _get_logger()

    # Use new integrations.plex data if present
    plex_raw = data or {}
    if not isinstance(plex_raw, dict):
        raise ValueError("'integrations.plex' must be a mapping when specified")

    # Check for legacy plex_metadata_sync config
    if legacy_plex_sync and not plex_raw:
        logger.warning(
            "DEPRECATED: 'settings.plex_metadata_sync' is deprecated. "
            "Please move to 'settings.integrations.plex'. See documentation for migration guide."
        )
        # Convert legacy format to new structure
        url = legacy_plex_sync.get("url")
        token = legacy_plex_sync.get("token")
        library_id = legacy_plex_sync.get("library_id")
        library_name = legacy_plex_sync.get("library_name")

        return PlexIntegration(
            url=str(url).strip() if url else None,
            token=str(token).strip() if token else None,
            library_id=str(library_id).strip() if library_id else None,
            library_name=str(library_name).strip() if library_name else None,
            metadata_sync=PlexMetadataSyncSettings(
                enabled=bool(legacy_plex_sync.get("enabled", False)),
                timeout=float(legacy_plex_sync.get("timeout", 15.0)),
                force=bool(legacy_plex_sync.get("force", False)),
                dry_run=bool(legacy_plex_sync.get("dry_run", False)),
                sports=_ensure_string_list(legacy_plex_sync.get("sports"), field_name="plex_metadata_sync.sports"),
                scan_wait=float(legacy_plex_sync.get("scan_wait", 5.0)),
                lock_poster_fields=bool(legacy_plex_sync.get("lock_poster_fields", False)),
            ),
            scan_on_activity=PlexScanOnActivitySettings(enabled=False),
        )

    # Helper to clean string values
    def _clean_str(value: Any) -> str | None:
        if value is None:
            return None
        text = str(value).strip()
        return text or None

    url = _clean_str(plex_raw.get("url"))
    token = _clean_str(plex_raw.get("token"))
    library_id = _clean_str(plex_raw.get("library_id"))
    library_name = _clean_str(plex_raw.get("library_name"))

    # Validate URL if provided (skip if it looks like an unexpanded env var)
    if url and not url.startswith("${") and not validate_url(url):
        raise ValueError(f"'integrations.plex.url' must be a valid http/https URL, got: {url}")

    metadata_sync = _build_plex_metadata_sync_settings(plex_raw.get("metadata_sync", {}) or {})
    scan_on_activity = _build_plex_scan_on_activity(plex_raw.get("scan_on_activity", {}) or {})

    return PlexIntegration(
        url=url,
        token=token,
        library_id=library_id,
        library_name=library_name,
        metadata_sync=metadata_sync,
        scan_on_activity=scan_on_activity,
    )


def _build_autoscan_integration(data: dict[str, Any]) -> AutoscanIntegration:
    """Build Autoscan integration settings."""
    if not data:
        return AutoscanIntegration()
    if not isinstance(data, dict):
        raise ValueError("'integrations.autoscan' must be a mapping when specified")

    url = data.get("url")
    if url:
        url = str(url).strip() or None

    timeout_raw = data.get("timeout", 10.0)
    try:
        timeout = float(timeout_raw)
    except (TypeError, ValueError):
        timeout = 10.0

    return AutoscanIntegration(
        enabled=bool(data.get("enabled", False)),
        url=url,
        trigger=str(data.get("trigger", "manual")).strip() or "manual",
        username=str(data.get("username")).strip() if data.get("username") else None,
        password=str(data.get("password")).strip() if data.get("password") else None,
        verify_ssl=bool(data.get("verify_ssl", True)),
        timeout=timeout,
        rewrite=_build_rewrite_list(data.get("rewrite"), "integrations.autoscan.rewrite"),
    )


def _build_integrations(data: dict[str, Any], legacy_plex_sync: dict[str, Any] | None = None) -> IntegrationsSettings:
    """Build integrations settings from config data.

    Args:
        data: The integrations section from config
        legacy_plex_sync: Legacy plex_metadata_sync section (for backwards compat)
    """
    if not data and not legacy_plex_sync:
        return IntegrationsSettings()

    integrations_raw = data or {}
    if not isinstance(integrations_raw, dict):
        raise ValueError("'integrations' must be a mapping when specified")

    plex = _build_plex_integration(integrations_raw.get("plex", {}) or {}, legacy_plex_sync)
    autoscan = _build_autoscan_integration(integrations_raw.get("autoscan", {}) or {})

    return IntegrationsSettings(plex=plex, autoscan=autoscan)


def _build_settings(data: dict[str, Any]) -> Settings:
    destination_defaults = DestinationTemplates(
        root_template=data.get("destination", {}).get("root_template", "{show_title}"),
        season_dir_template=data.get("destination", {}).get(
            "season_dir_template", "{season_number:02d} {season_title}"
        ),
        episode_template=data.get("destination", {}).get(
            "episode_template",
            "{show_title} - S{season_number:02d}E{episode_number:02d} - {episode_title}.{extension}",
        ),
    )

    if "discord_webhook_url" in data:
        raise ValueError(
            "'settings.discord_webhook_url' has been removed. "
            "Please configure Discord webhooks under 'settings.notifications.targets' instead."
        )

    notifications_raw = data.get("notifications", {}) or {}
    if not isinstance(notifications_raw, dict):
        raise ValueError("'notifications' must be provided as a mapping when specified")

    targets_raw = notifications_raw.get("targets", []) or []
    if not isinstance(targets_raw, list):
        raise ValueError("'notifications.targets' must be provided as a list when specified")
    targets: list[dict[str, Any]] = []
    for entry in targets_raw:
        if not isinstance(entry, dict):
            raise ValueError("Each entry in 'notifications.targets' must be a mapping")
        target_type = entry.get("type")
        if not isinstance(target_type, str):
            raise ValueError("Notification target entries must include a string 'type'")
        normalized_entry: dict[str, Any] = {str(k): v for k, v in entry.items()}
        normalized_entry["type"] = target_type.strip().lower()
        targets.append(normalized_entry)

    throttle_raw = notifications_raw.get("throttle", {}) or {}
    if not isinstance(throttle_raw, dict):
        raise ValueError("'notifications.throttle' must be provided as a mapping when specified")
    throttle: dict[str, int] = {}
    for key, value in throttle_raw.items():
        try:
            throttle[str(key)] = int(value)
        except (TypeError, ValueError) as exc:  # noqa: PERF203
            raise ValueError(f"'notifications.throttle[{key}]' must be an integer") from exc

    mentions_raw = notifications_raw.get("mentions", {}) or {}
    if not isinstance(mentions_raw, dict):
        raise ValueError("'notifications.mentions' must be provided as a mapping when specified")
    mentions: dict[str, str] = {}
    for key, value in mentions_raw.items():
        if value is None:
            continue
        mention = str(value).strip()
        if not mention:
            continue
        key_str = str(key).strip()
        if not key_str:
            continue
        # Auto-wrap bare Discord snowflake IDs as role mentions
        if mention.isdigit():
            mention = f"<@&{mention}>"
        mentions[key_str] = mention

    notifications = NotificationSettings(
        targets=targets,
        throttle=throttle,
        mentions=mentions,
        scan_summary=bool(notifications_raw.get("scan_summary", True)),
    )

    source_dir = Path(data.get("source_dir", "/data/source")).expanduser()
    destination_dir = Path(data.get("destination_dir", "/data/destination")).expanduser()
    cache_dir = Path(data.get("cache_dir", "/data/cache")).expanduser()
    state_dir_raw = data.get("state_dir")
    state_dir = Path(state_dir_raw).expanduser() if state_dir_raw else cache_dir
    theme = str(data.get("theme", "swizzin")).strip().lower() or "swizzin"
    if theme not in {"swizzin", "catppuccin"}:
        theme = "swizzin"
    watcher_settings, migrated_include, migrated_ignore = _build_watcher_settings(data.get("file_watcher", {}) or {})
    kometa_trigger = _build_kometa_trigger_settings(data.get("kometa_trigger", {}) or {})

    # Parse legacy plex_metadata_sync (for backwards compatibility)
    legacy_plex_sync_raw = data.get("plex_metadata_sync", {}) or {}
    plex_sync = _build_plex_sync_settings(legacy_plex_sync_raw)

    # Parse new integrations section (with legacy fallback)
    integrations = _build_integrations(
        data.get("integrations", {}) or {},
        legacy_plex_sync=legacy_plex_sync_raw if legacy_plex_sync_raw else None,
    )

    tvsportsdb = _build_tvsportsdb_config(data.get("tvsportsdb", {}) or {})
    quality_profile = _build_quality_profile(data.get("quality_profile", {}) or {})

    # Parse top-level include/ignore patterns, merging any auto-migrated legacy ones
    include_patterns = _ensure_string_list(data.get("include_patterns"), field_name="include_patterns")
    ignore_patterns = _ensure_string_list(data.get("ignore_patterns"), field_name="ignore_patterns")
    for pat in migrated_include:
        if pat not in include_patterns:
            include_patterns.append(pat)
    for pat in migrated_ignore:
        if pat not in ignore_patterns:
            ignore_patterns.append(pat)

    # Parse disabled_sports list
    disabled_sports_raw = data.get("disabled_sports", []) or []
    if not isinstance(disabled_sports_raw, list):
        raise ValueError("'disabled_sports' must be provided as a list of sport IDs")
    disabled_sports = [str(s).strip() for s in disabled_sports_raw if s]

    # Parse use_default_sports toggle
    use_default_sports = bool(data.get("use_default_sports", True))

    return Settings(
        source_dir=source_dir,
        destination_dir=destination_dir,
        cache_dir=cache_dir,
        state_dir=state_dir,
        theme=theme,
        dry_run=bool(data.get("dry_run", False)),
        default_destination=destination_defaults,
        link_mode=data.get("link_mode", "hardlink"),
        notifications=notifications,
        file_watcher=watcher_settings,
        kometa_trigger=kometa_trigger,
        plex_sync=plex_sync,
        integrations=integrations,
        tvsportsdb=tvsportsdb,
        quality_profile=quality_profile,
        include_patterns=include_patterns,
        ignore_patterns=ignore_patterns,
        disabled_sports=disabled_sports,
        use_default_sports=use_default_sports,
    )


def load_config(path: Path) -> AppConfig:
    data = load_yaml_file(path)

    builtin_pattern_sets = {name: deepcopy(patterns) for name, patterns in load_builtin_pattern_sets().items()}
    user_pattern_sets = data.get("pattern_sets", {}) or {}
    if not isinstance(user_pattern_sets, dict):
        raise ValueError("'pattern_sets' must be defined as a mapping of name -> list of patterns")

    for name, patterns in user_pattern_sets.items():
        if patterns is None:
            builtin_pattern_sets[name] = []
            continue
        if not isinstance(patterns, list):
            raise ValueError(f"Pattern set '{name}' must be a list of pattern definitions")
        builtin_pattern_sets[name] = deepcopy(patterns)

    settings = _build_settings(data.get("settings", {}))
    defaults = settings.default_destination
    user_sports_raw: list[dict[str, Any]] = list(data.get("sports", []) or [])

    # Get base IDs from user-defined sports (before variant expansion)
    user_sport_base_ids: set[str] = set()
    for sport_data in user_sports_raw:
        base_id = sport_data.get("id")
        if base_id:
            user_sport_base_ids.add(str(base_id))

    # Build expanded sports list, starting with defaults if enabled
    expanded_sports: list[dict[str, Any]] = []

    if settings.use_default_sports:
        # Load default sports from pattern_templates.yaml
        default_sports_raw = load_default_sports()
        disabled_set = set(settings.disabled_sports)

        for default_sport in default_sports_raw:
            base_id = default_sport.get("id")
            if not base_id:
                continue

            # Skip if user has defined this sport (user config wins)
            if base_id in user_sport_base_ids:
                continue

            # Skip if explicitly disabled
            if base_id in disabled_set:
                continue

            # Expand variants and add to sports list
            for variant_data in _expand_sport_variants(deepcopy(default_sport)):
                expanded_sports.append(variant_data)

    # Expand user-defined sports (these override defaults)
    for sport_data in user_sports_raw:
        for variant_data in _expand_sport_variants(sport_data):
            expanded_sports.append(variant_data)

    sports = []
    switched_off = set(settings.disabled_sports)
    for sport_data in expanded_sports:
        # Skip sports with enabled: false
        if not sport_data.get("enabled", True):
            switched_off.update(str(sport_data[key]) for key in ("id", "show_slug") if sport_data.get(key))
            continue
        sports.append(_build_sport_config(sport_data, defaults, settings.link_mode, builtin_pattern_sets))

    return AppConfig(settings=settings, sports=sports, switched_off=frozenset(switched_off))
