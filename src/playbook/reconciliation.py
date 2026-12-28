"""Reconciliation between the processed file database and the filesystem.

This module ensures consistency between what the database says exists
and what actually exists on disk. It runs before the main processing
loop to clean up stale records and detect orphan destination files.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .models import SportFileMatch
    from .persistence import ProcessedFileRecord, ProcessedFileStore

LOGGER = logging.getLogger(__name__)


def reconcile_stale_records(processed_store: ProcessedFileStore) -> int:
    """Remove DB records whose destination files no longer exist on disk.

    When a destination file is deleted (manually, by Plex, or by a bug),
    the DB record becomes stale. Removing it allows the source file to
    re-enter the processing pipeline on the next run.

    Returns:
        Number of stale records removed.
    """
    stale_sources: list[str] = []

    for record in processed_store.iter_all():
        if record.status == "error":
            continue
        if not Path(record.destination_path).exists():
            stale_sources.append(record.source_path)

    for source_path in stale_sources:
        processed_store.delete_by_source(source_path)

    if stale_sources:
        LOGGER.info(
            "Reconciliation: removed %d stale record(s) (destination missing on disk)",
            len(stale_sources),
        )
        for source in stale_sources[:5]:
            LOGGER.debug("  Stale: %s", Path(source).name)
        if len(stale_sources) > 5:
            LOGGER.debug("  ... and %d more", len(stale_sources) - 5)

    return len(stale_sources)


def detect_destination_mismatch(
    destination: Path,
    match_episode_index: int,
    match_season_index: int,
    match_show_id: str,
    processed_store: ProcessedFileStore,
) -> tuple[bool, ProcessedFileRecord | None]:
    """Check if the file at a destination was matched to a different episode.

    This detects the case where Source A was wrongly matched to Episode X,
    and now Source B correctly matches Episode X. The existing file at the
    destination belongs to a different episode than what the current match
    expects.

    Args:
        destination: The destination path that already exists.
        match_episode_index: The episode index the current match targets.
        match_season_index: The season index the current match targets.
        match_show_id: The show ID the current match targets.
        processed_store: The persistence store to look up existing records.

    Returns:
        (is_mismatch, existing_record) — True if the occupant was matched
        to a different episode, along with that record.
    """
    existing_record = processed_store.get_by_destination(str(destination))
    if existing_record is None:
        return False, None

    # If the existing record points to the same episode, it's not a mismatch —
    # it's a legitimate duplicate/quality competition handled elsewhere.
    if (
        existing_record.show_id == match_show_id
        and existing_record.season_index == match_season_index
        and existing_record.episode_index == match_episode_index
    ):
        return False, None

    # The file at this destination was matched to a DIFFERENT episode.
    # This is a mismatch that should be corrected.
    return True, existing_record


def renumber_library_files(
    records: Iterable[ProcessedFileRecord],
    match_source: Callable[[ProcessedFileRecord], SportFileMatch | None],
    processed_store: ProcessedFileStore,
    *,
    dry_run: bool,
) -> dict[Path, Path]:
    """Keep library files on their episode after its number changed, when the download is gone.

    A metadata change removes every record of the sport so its sources are processed again. A
    record whose source no longer exists would be lost that way, and its library file would keep
    the old number. Such records are put back. When the source's name now matches another season
    or episode number, the library file is renamed to it. An existing file is never replaced.

    Args:
        records: Records removed because of the metadata change.
        match_source: Matches a record's source name against the current metadata.
        processed_store: The persistence store the records are put back into.
        dry_run: If True, only log what would be renamed.

    Returns:
        Old path -> new path for every renamed file.
    """
    by_destination: dict[Path, list[ProcessedFileRecord]] = defaultdict(list)
    for record in records:
        destination = Path(record.destination_path)
        if destination.is_file() and not Path(record.source_path).exists():
            processed_store.record_processed(record)
            by_destination[destination].append(record)

    pending: dict[Path, SportFileMatch] = {}
    for destination, group in by_destination.items():
        active = next((r for r in group if r.status not in ("skipped", "superseded", "error")), None)
        match = match_source(active) if active else None
        if (
            match is not None
            and match.show.key == active.show_id
            and (match.season.index, match.episode.index) != (active.season_index, active.episode_index)
            and match.destination_path != destination
        ):
            pending[destination] = match

    renamed: dict[Path, Path] = {}
    progress = True
    while pending and progress:
        progress = False
        for old, match in list(pending.items()):
            new = match.destination_path
            if new.exists():
                continue
            del pending[old]
            progress = True
            if dry_run:
                LOGGER.info("Dry-Run: would renumber library file: %s -> %s", old, new)
                continue
            try:
                new.parent.mkdir(parents=True, exist_ok=True)
                old.rename(new)
            except OSError as exc:
                LOGGER.warning("Failed to renumber library file %s -> %s: %s", old, new, exc)
                continue
            for record in by_destination[old]:
                processed_store.record_processed(
                    replace(
                        record,
                        destination_path=str(new),
                        season_index=match.season.index,
                        episode_index=match.episode.index,
                        processed_at=datetime.now(),
                    )
                )
            renamed[old] = new
            LOGGER.info("Renumbered library file: %s -> %s", old.name, new.name)

    for old, match in pending.items():
        LOGGER.warning("Library file not renumbered, %s already exists: %s", match.destination_path, old)

    return renamed
