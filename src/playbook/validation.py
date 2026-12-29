from __future__ import annotations

import datetime as dt
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

from jsonschema import Draft7Validator

from .pattern_templates import load_builtin_pattern_sets


@dataclass
class ValidationIssue:
    """Represents a single validation problem."""

    severity: str
    path: str
    message: str
    code: str


@dataclass
class ValidationReport:
    """Aggregates validation warnings and errors."""

    errors: list[ValidationIssue] = field(default_factory=list)
    warnings: list[ValidationIssue] = field(default_factory=list)

    @property
    def is_valid(self) -> bool:
        return not self.errors


_TIME_PATTERN = r"^(?:[01]\d|2[0-3]):[0-5]\d(?::[0-5]\d)?$"
_LINK_MODES = ["hardlink", "copy", "symlink"]

CONFIG_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "settings": {
            "type": "object",
            "properties": {
                "source_dir": {"type": "string"},
                "destination_dir": {"type": "string"},
                "cache_dir": {"type": "string"},
                "state_dir": {"type": "string"},
                "theme": {"type": "string", "enum": ["swizzin", "catppuccin"]},
                "dry_run": {"type": "boolean"},
                "link_mode": {"type": "string", "enum": _LINK_MODES},
                "destination": {
                    "type": "object",
                    "properties": {
                        "root_template": {"type": "string"},
                        "season_dir_template": {"type": "string"},
                        "episode_template": {"type": "string"},
                    },
                    "additionalProperties": True,
                },
                "notifications": {
                    "type": "object",
                    "properties": {
                        "scan_summary": {"type": "boolean"},
                    },
                    "additionalProperties": True,
                },
                "file_watcher": {
                    "type": "object",
                    "properties": {
                        "enabled": {"type": "boolean"},
                        "paths": {
                            "oneOf": [
                                {"type": "array", "items": {"type": "string"}},
                                {"type": "string"},
                            ]
                        },
                        "include": {
                            "oneOf": [
                                {"type": "array", "items": {"type": "string"}},
                                {"type": "string"},
                            ]
                        },
                        "ignore": {
                            "oneOf": [
                                {"type": "array", "items": {"type": "string"}},
                                {"type": "string"},
                            ]
                        },
                        "debounce_seconds": {"type": ["number", "integer"], "minimum": 0},
                        "reconcile_interval": {"type": "integer", "minimum": 0},
                    },
                    "additionalProperties": True,
                },
                "kometa_trigger": {
                    "type": "object",
                    "properties": {
                        "enabled": {"type": "boolean"},
                        "mode": {"type": "string", "enum": ["kubernetes", "docker"]},
                        "namespace": {"type": "string"},
                        "cronjob_name": {"type": "string"},
                        "job_name_prefix": {"type": "string"},
                        "docker": {
                            "type": "object",
                            "properties": {
                                "binary": {"type": "string"},
                                "image": {"type": "string"},
                                "config_path": {"type": "string"},
                                "container_path": {"type": "string"},
                                "volume_mode": {"type": "string"},
                                "libraries": {"type": "string"},
                                "container_name": {"type": "string"},
                                "exec_python": {"type": "string"},
                                "exec_script": {"type": "string"},
                                "exec_command": {
                                    "oneOf": [
                                        {"type": "array", "items": {"type": "string"}},
                                        {"type": "string"},
                                    ]
                                },
                                "extra_args": {
                                    "oneOf": [
                                        {"type": "array", "items": {"type": "string"}},
                                        {"type": "string"},
                                    ]
                                },
                                "env": {
                                    "type": "object",
                                    "additionalProperties": {"type": "string"},
                                },
                                "remove_container": {"type": "boolean"},
                                "interactive": {"type": "boolean"},
                            },
                            "additionalProperties": True,
                        },
                    },
                    "additionalProperties": True,
                },
            },
            "additionalProperties": True,
        },
        "pattern_sets": {
            "type": ["object", "null"],
            "patternProperties": {
                "^[A-Za-z0-9_.-]+$": {
                    "oneOf": [
                        {"type": "array", "items": {"$ref": "#/definitions/pattern_definition"}},
                        {"type": "null"},
                    ]
                }
            },
            "additionalProperties": True,
        },
        "sports": {
            "type": "array",
            "items": {"$ref": "#/definitions/sport"},
        },
    },
    "required": [],  # sports auto-load from pattern_templates.yaml
    "additionalProperties": True,
    "definitions": {
        "season_selector": {
            "type": "object",
            "properties": {
                "mode": {
                    "type": "string",
                    "enum": ["round", "key", "title", "sequential", "date", "location"],
                },
                "group": {"type": ["string", "null"]},
                "offset": {"type": "integer"},
                "mapping": {
                    "type": "object",
                    "additionalProperties": {"type": "integer"},
                },
                "value_template": {"type": ["string", "null"]},
                "places": {
                    "type": "object",
                    "additionalProperties": {"type": "array", "items": {"type": "string"}},
                },
            },
            "additionalProperties": True,
        },
        "episode_selector": {
            "type": "object",
            "properties": {
                "group": {"type": "string"},
                "allow_fallback_to_title": {"type": "boolean"},
                "default_value": {"type": ["string", "null"]},
            },
            "additionalProperties": True,
        },
        "pattern_definition": {
            "type": "object",
            "properties": {
                "regex": {"type": "string", "minLength": 1},
                "description": {"type": ["string", "null"]},
                "season_selector": {"$ref": "#/definitions/season_selector"},
                "episode_selector": {"$ref": "#/definitions/episode_selector"},
                "session_aliases": {
                    "type": "object",
                    "additionalProperties": {
                        "type": "array",
                        "items": {"type": "string"},
                    },
                },
                "metadata_filters": {
                    "type": "object",
                    "additionalProperties": True,
                },
                "filename_template": {"type": ["string", "null"]},
                "season_dir_template": {"type": ["string", "null"]},
                "destination_root_template": {"type": ["string", "null"]},
                "priority": {"type": "integer"},
                "match_relative_path": {"type": "boolean"},
            },
            "required": ["regex"],
            "additionalProperties": True,
        },
        "sport": {
            "type": "object",
            "properties": {
                "id": {"type": "string", "minLength": 1},
                "name": {"type": "string"},
                "enabled": {"type": "boolean"},
                "show_slug": {"type": "string", "minLength": 1},
                "show_slug_template": {"type": "string", "minLength": 1},
                "pattern_sets": {
                    "type": "array",
                    "items": {"type": "string", "minLength": 1},
                },
                "file_patterns": {
                    "type": "array",
                    "items": {"$ref": "#/definitions/pattern_definition"},
                },
                "source_globs": {"type": "array", "items": {"type": "string"}},
                "source_path_globs": {"type": "array", "items": {"type": "string"}},
                "source_extensions": {"type": "array", "items": {"type": "string"}},
                "link_mode": {"type": "string", "enum": _LINK_MODES},
                "allow_unmatched": {"type": "boolean"},
                "season_overrides": {
                    "type": "object",
                    "additionalProperties": {"type": "object"},
                },
                "destination": {
                    "type": "object",
                    "properties": {
                        "root_template": {"type": "string"},
                        "season_dir_template": {"type": "string"},
                        "episode_template": {"type": "string"},
                    },
                    "additionalProperties": True,
                },
                "season_discovery": {
                    "type": "object",
                    "properties": {
                        "show_slug": {"type": "string", "pattern": r"\{year\}"},
                        "pin_year": {"type": "boolean"},
                    },
                    "required": ["show_slug"],
                    "additionalProperties": False,
                },
                "tournaments": {
                    "type": "object",
                    "properties": {"show_slug": {"type": "string", "pattern": r"\{tournament\}"}},
                    "required": ["show_slug"],
                    "additionalProperties": False,
                },
                "variants": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "id": {"type": "string"},
                            "id_suffix": {"type": "string"},
                            "year": {"type": ["integer", "string"]},
                            "name": {"type": "string"},
                            "show_slug": {"type": "string", "minLength": 1},
                        },
                        "additionalProperties": True,
                    },
                },
            },
            "required": ["id"],
            "additionalProperties": True,
        },
    },
}


def _format_jsonschema_path(path: Sequence[Any]) -> str:
    if not path:
        return "<root>"
    tokens: list[str] = []
    for part in path:
        if isinstance(part, int):
            if tokens:
                tokens[-1] = f"{tokens[-1]}[{part}]"
            else:
                tokens.append(f"[{part}]")
        else:
            tokens.append(str(part))
    return ".".join(tokens) if tokens else "<root>"


def _parse_time(value: str) -> str | None:
    try:
        parts = [int(part) for part in value.split(":")]
    except ValueError:
        return "components must be integers"
    if len(parts) not in {2, 3}:
        return "expected HH:MM or HH:MM:SS"
    hour, minute = parts[0], parts[1]
    second = parts[2] if len(parts) == 3 else 0
    try:
        dt.time(hour=hour, minute=minute, second=second)
    except ValueError as exc:
        return str(exc)
    return None


def _collect_pattern_set_names(data: dict[str, Any]) -> Iterable[str]:
    builtin = set(load_builtin_pattern_sets().keys())
    user_sets = data.get("pattern_sets") or {}
    if isinstance(user_sets, dict):
        return builtin | set(user_sets.keys())
    return builtin


def validate_config_data(data: dict[str, Any]) -> ValidationReport:
    report = ValidationReport()
    validator = Draft7Validator(CONFIG_SCHEMA)

    for error in sorted(validator.iter_errors(data), key=lambda exc: exc.path):
        report.errors.append(
            ValidationIssue(
                severity="error",
                path=_format_jsonschema_path(error.absolute_path),
                message=error.message,
                code="schema",
            )
        )

    _validate_semantics(data, report)
    return report


def get_section_display_name(section: str, config_data: dict[str, Any] | None = None) -> str:
    """Convert a section path to a human-readable display name.

    Args:
        section: Section path like "settings", "sports[0]", "pattern_sets"
        config_data: Optional configuration data for extracting display names
            (e.g., sport names from sports array).

    Returns:
        Human-readable display name for the section.
    """
    if not section:
        return "Configuration"

    # Handle indexed sections like "sports[0]"
    import re

    array_match = re.match(r"^(\w+)\[(\d+)\]$", section)
    if array_match:
        base_name = array_match.group(1)
        index = int(array_match.group(2))

        # For sports, try to get the actual sport name from config_data
        if base_name == "sports" and config_data:
            sports = config_data.get("sports", [])
            if isinstance(sports, list) and index < len(sports):
                sport = sports[index]
                if isinstance(sport, dict):
                    sport_name = sport.get("name") or sport.get("id")
                    if sport_name:
                        return str(sport_name)

        # Fallback: return "Sports[0]" style
        return f"{base_name.replace('_', ' ').title()}[{index}]"

    # Simple section names - convert to title case
    # Map common section names to display names
    display_names = {
        "settings": "Settings",
        "sports": "Sports",
        "pattern_sets": "Pattern Sets",
        "file_watcher": "File Watcher",
        "kometa_trigger": "Kometa Trigger",
        "notifications": "Notifications",
        "destination": "Destination",
        "metadata": "Metadata",
        "variants": "Variants",
        "file_patterns": "File Patterns",
        "docker": "Docker",
    }

    if section in display_names:
        return display_names[section]

    # Default: replace underscores with spaces and title case
    return section.replace("_", " ").title()


def group_validation_issues(
    issues: list[ValidationIssue],
) -> dict[str, dict[str, list[ValidationIssue]]]:
    """Group validation issues by root section and sub-section.

    Args:
        issues: List of ValidationIssue objects to group.

    Returns:
        Nested dictionary mapping root_section -> sub_section -> list of issues.
        Example: {"settings": {"notifications": [issue1, issue2]}}
    """
    from collections import defaultdict

    result: dict[str, dict[str, list[ValidationIssue]]] = defaultdict(lambda: defaultdict(list))

    for issue in issues:
        path = issue.path

        # Handle root-level issues
        if not path or path == "<root>":
            result["<root>"]["<root>"].append(issue)
            continue

        # Parse the path to extract root and sub-section
        # Paths look like: "settings.notifications.flush_time", "sports[0].metadata.url"
        parts = path.split(".")

        if not parts:
            result["<root>"]["<root>"].append(issue)
            continue

        root_section = parts[0]

        # Determine sub-section (second level, or root if only one level)
        sub_section = parts[1] if len(parts) >= 2 else root_section

        result[root_section][sub_section].append(issue)

    # Convert defaultdicts to regular dicts for cleaner return type
    return {root: dict(sub_sections) for root, sub_sections in result.items()}


def _validate_semantics(data: dict[str, Any], report: ValidationReport) -> None:
    sports = data.get("sports") or []
    seen_ids: dict[str, int] = {}
    for index, sport in enumerate(sports):
        if not isinstance(sport, dict):
            continue
        sport_id = sport.get("id")
        if isinstance(sport_id, str):
            if sport_id in seen_ids:
                report.errors.append(
                    ValidationIssue(
                        severity="error",
                        path=f"sports[{index}].id",
                        message=f"Duplicate sport id '{sport_id}' also defined at index {seen_ids[sport_id]}",
                        code="duplicate-id",
                    )
                )
            else:
                seen_ids[sport_id] = index
        show_slug = sport.get("show_slug")
        show_slug_template = sport.get("show_slug_template")
        variants = sport.get("variants") or []

        # Sport must have show_slug, show_slug_template, or variants with show_slug
        if not show_slug and not show_slug_template and not variants:
            report.errors.append(
                ValidationIssue(
                    severity="error",
                    path=f"sports[{index}].show_slug",
                    message="Sport must define show_slug, show_slug_template, or variants with show_slug",
                    code="show-slug-missing",
                )
            )
        elif show_slug and isinstance(show_slug, str) and not show_slug.strip():
            report.errors.append(
                ValidationIssue(
                    severity="error",
                    path=f"sports[{index}].show_slug",
                    message="show_slug must not be blank",
                    code="show-slug-blank",
                )
            )
        elif show_slug_template and isinstance(show_slug_template, str) and not show_slug_template.strip():
            report.errors.append(
                ValidationIssue(
                    severity="error",
                    path=f"sports[{index}].show_slug_template",
                    message="show_slug_template must not be blank",
                    code="show-slug-blank",
                )
            )

        if variants:
            for variant_index, variant in enumerate(variants):
                if not isinstance(variant, dict):
                    report.errors.append(
                        ValidationIssue(
                            severity="error",
                            path=f"sports[{index}].variants[{variant_index}]",
                            message="Variant entries must be mappings",
                            code="variant-structure",
                        )
                    )
                    continue
                variant_show_slug = variant.get("show_slug")
                # Variants need show_slug unless base sport has show_slug_template
                if not variant_show_slug and not show_slug_template:
                    report.errors.append(
                        ValidationIssue(
                            severity="error",
                            path=f"sports[{index}].variants[{variant_index}].show_slug",
                            message="Variant must provide a show_slug (or base sport must have show_slug_template)",
                            code="show-slug-missing",
                        )
                    )
                elif variant_show_slug and isinstance(variant_show_slug, str) and not variant_show_slug.strip():
                    report.errors.append(
                        ValidationIssue(
                            severity="error",
                            path=f"sports[{index}].variants[{variant_index}].show_slug",
                            message="show_slug must not be blank",
                            code="show-slug-blank",
                        )
                    )

    known_sets = _collect_pattern_set_names(data)
    for index, sport in enumerate(sports):
        if not isinstance(sport, dict):
            continue
        requested_sets = sport.get("pattern_sets") or []
        for name in requested_sets:
            if name not in known_sets:
                report.errors.append(
                    ValidationIssue(
                        severity="error",
                        path=f"sports[{index}].pattern_sets",
                        message=f"Unknown pattern set '{name}'",
                        code="pattern-set",
                    )
                )


__all__ = [
    "ValidationIssue",
    "ValidationReport",
    "validate_config_data",
    "CONFIG_SCHEMA",
    "get_section_display_name",
    "group_validation_issues",
]
