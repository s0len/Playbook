from __future__ import annotations

import logging
import shutil
import time
from collections.abc import Iterable, Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

from rich.progress import Progress

from .config import AppConfig
from .destination_builder import build_destination, build_match_context, format_relative_destination
from .file_discovery import (
    gather_source_files,
    matches_globs,
    matches_include_ignore_patterns,
    should_suppress_sample_ignored,
)
from .kometa_trigger import build_kometa_trigger
from .logging_utils import render_fields_block
from .match_handler import handle_match
from .matcher import PatternRuntime, match_file_to_episode
from .matcher.season_evidence import SeasonFit
from .metadata import MetadataFingerprintStore
from .metadata_loader import DynamicMetadataLoader, SportRuntime, load_sports
from .models import ProcessingStats, SportFileMatch
from .notifications import NotificationEvent, NotificationService
from .persistence import (
    ManualOverrideStore,
    MatchAttempt,
    ProcessedFileRecord,
    ProcessedFileStore,
    UnmatchedFileRecord,
    UnmatchedFileStore,
    classify_file_category,
    get_file_size_safe,
)
from .plex_metadata_sync import PlexMetadataSync, create_plex_sync_from_config
from .post_run_triggers import run_plex_sync_if_needed, trigger_kometa_if_needed
from .processing_state import ProcessingState
from .run_summary import (
    has_activity,
    log_run_recap,
)
from .season_discovery import add_discovered_seasons
from .trace_writer import TraceOptions, persist_trace
from .utils import ensure_directory

LOGGER = logging.getLogger(__name__)


class Processor:
    def __init__(
        self,
        config: AppConfig,
        *,
        enable_notifications: bool = True,
        trace_options: TraceOptions | None = None,
    ) -> None:
        self.config = config
        state_dir = self._resolve_state_dir(self.config)
        if not self.config.settings.dry_run:
            ensure_directory(self.config.settings.destination_dir)
            ensure_directory(self.config.settings.cache_dir)
            ensure_directory(state_dir)
        self.metadata_fingerprints = MetadataFingerprintStore(self.config.settings.cache_dir)
        main_db_path = state_dir / "playbook.db"
        manual_override_db_path = state_dir / "playbook-manual-overrides.db"
        legacy_main_db_path = self.config.settings.cache_dir / "playbook.db"
        self._migrate_state_databases_if_needed(
            legacy_main_db_path=legacy_main_db_path,
            legacy_manual_override_db_path=self.config.settings.cache_dir.parent / "playbook-manual-overrides.db",
            main_db_path=main_db_path,
            manual_override_db_path=manual_override_db_path,
        )
        self.processed_store = ProcessedFileStore(main_db_path)
        self.unmatched_store = UnmatchedFileStore(main_db_path)
        self.manual_override_store = ManualOverrideStore(manual_override_db_path)
        self._migrate_legacy_manual_overrides(legacy_main_db_path)
        self.trace_options = trace_options or TraceOptions()
        settings = self.config.settings
        self.notification_service = NotificationService(
            settings.notifications,
            cache_dir=state_dir,
            destination_dir=settings.destination_dir,
            enabled=enable_notifications,
            integrations=settings.integrations,
        )
        self._kometa_trigger = build_kometa_trigger(settings.kometa_trigger)
        self._plex_sync: PlexMetadataSync | None = create_plex_sync_from_config(config)

        # Dynamic metadata loader for sports with show_slug_template
        self._dynamic_loader = DynamicMetadataLoader(
            settings, settings.cache_dir, metadata_fingerprints=self.metadata_fingerprints
        )

        self._add_seasons(self._dynamic_loader.saved_show_slugs(), config)

        # Mutable processing state (reset between runs)
        self._state = ProcessingState()
        self._enable_notifications = enable_notifications
        self._cancel_requested = False

    def replace_config(self, new_config: AppConfig) -> None:
        """Use a new configuration, with the seasons that are already known."""
        self._add_seasons(self._dynamic_loader.saved_show_slugs(), new_config)
        self.config = new_config

    def reload_services(self, new_config: AppConfig) -> None:
        """Reload services after configuration changes.

        This should be called when settings are modified (e.g., via GUI)
        to rebuild the notification service and other configurable components.

        Args:
            new_config: The updated AppConfig
        """
        self.replace_config(new_config)
        settings = new_config.settings
        state_dir = self._resolve_state_dir(new_config)

        # Rebuild notification service with new settings
        self.notification_service = NotificationService(
            settings.notifications,
            cache_dir=state_dir,
            destination_dir=settings.destination_dir,
            enabled=self._enable_notifications,
            integrations=settings.integrations,
        )

        # Rebuild other configurable services
        self._kometa_trigger = build_kometa_trigger(settings.kometa_trigger)
        self._plex_sync = create_plex_sync_from_config(new_config)

        LOGGER.info("Reloaded processor services after configuration change")

    @staticmethod
    def _resolve_state_dir(config: AppConfig) -> Path:
        state_dir = config.settings.state_dir
        return state_dir if state_dir is not None else config.settings.cache_dir

    def _migrate_state_databases_if_needed(
        self,
        *,
        legacy_main_db_path: Path,
        legacy_manual_override_db_path: Path,
        main_db_path: Path,
        manual_override_db_path: Path,
    ) -> None:
        """Copy legacy state databases into the configured state directory.

        This migration is safe and non-destructive: it only copies when the new
        destination file does not already exist.
        """

        migrations = [
            (legacy_main_db_path, main_db_path, "Processed/Unmatched DB"),
            (legacy_manual_override_db_path, manual_override_db_path, "Manual Overrides DB"),
        ]
        for source, destination, label in migrations:
            if source.resolve() == destination.resolve():
                continue
            if not source.exists() or destination.exists():
                continue
            try:
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, destination)
                LOGGER.info(
                    self._format_log(
                        "State Database Migrated",
                        {
                            "Type": label,
                            "From": source,
                            "To": destination,
                        },
                    )
                )
            except Exception as exc:  # noqa: BLE001
                LOGGER.warning(
                    self._format_log(
                        "State Database Migration Failed",
                        {
                            "Type": label,
                            "From": source,
                            "To": destination,
                            "Reason": str(exc),
                        },
                    )
                )

    def request_cancel(self) -> None:
        """Request cancellation of the current processing run.

        This sets a flag that is checked during the processing loop.
        The current file will complete, but no more files will be processed.
        """
        self._cancel_requested = True
        LOGGER.info("Cancellation requested - stopping after current file")

    def reset_cancel(self) -> None:
        """Reset the cancellation flag for a new run."""
        self._cancel_requested = False

    @property
    def is_cancel_requested(self) -> bool:
        """Check if cancellation has been requested."""
        return self._cancel_requested

    # Backwards-compatible property accessors for tests
    @property
    def _kometa_trigger_fired(self) -> bool:
        return self._state.kometa_trigger_fired

    @_kometa_trigger_fired.setter
    def _kometa_trigger_fired(self, value: bool) -> None:
        self._state.kometa_trigger_fired = value

    @property
    def _kometa_trigger_needed(self) -> bool:
        return self._state.kometa_trigger_needed

    @_kometa_trigger_needed.setter
    def _kometa_trigger_needed(self, value: bool) -> None:
        self._state.kometa_trigger_needed = value

    @staticmethod
    def _format_log(event: str, fields: Mapping[str, object] | None = None) -> str:
        return render_fields_block(event, fields or {}, pad_top=True)

    @staticmethod
    def _format_inline_log(event: str, fields: Mapping[str, object] | None = None) -> str:
        return render_fields_block(event, fields or {}, pad_top=False)

    def _load_sports(self) -> list[SportRuntime]:
        """Load sports metadata in parallel and track changes.

        Delegates to metadata_loader.load_sports() and unpacks results into
        processing state for tracking metadata changes and fetch statistics.

        Returns:
            List of successfully loaded SportRuntime objects
        """
        config = self.config
        client = self._dynamic_loader.client_for(config.settings)
        if any(sport.season_discovery or sport.tournaments for sport in config.sports):
            known = {sport.id for sport in config.sports}
            self._add_seasons(client.list_show_slugs(), config)
            for sport in config.sports:
                if sport.id not in known:
                    event = "New Tournament Found" if sport.tournaments else "New Season Found"
                    LOGGER.info(self._format_log(event, {"Sport": sport.name, "Show": sport.show_slug}))

        sports = config.sports
        result = load_sports(
            sports=sports,
            settings=config.settings,
            metadata_fingerprints=self.metadata_fingerprints,
            client=client,
        )
        loaded = {runtime.sport.id for runtime in result.runtimes}
        self._state.missing_seasons = {}
        for sport in sports:
            if sport.season_discovery and sport.id not in loaded:
                self._state.missing_seasons.setdefault(sport.base_id, []).append(sport.show_slug)

        # Unpack results into processing state
        self._state.metadata_changed_sports = result.changed_sports
        self._state.metadata_change_map = result.change_map
        self._state.metadata_fetch_stats = result.fetch_stats

        return result.runtimes

    @staticmethod
    def _add_seasons(show_slugs: list[str], config: AppConfig) -> None:
        """Add the seasons TVSportsDB has to the configured sports."""
        config.sports = add_discovered_seasons(config.sports, show_slugs, config.switched_off)

    def clear_metadata_cache(self) -> None:
        """Clear the TVSportsDB metadata cache (both in-memory and SQLite)."""
        self._dynamic_loader.invalidate_cache()
        LOGGER.info(self._format_log("Metadata Cache Cleared", {}))

    def clear_processed_cache(self) -> None:
        if self.config.settings.dry_run:
            LOGGER.debug(
                self._format_log(
                    "Dry-Run: Skipping Processed Cache Clear",
                    {"Cache": self.config.settings.cache_dir},
                )
            )
            return

        cleared_count = self.processed_store.clear()
        LOGGER.debug(
            self._format_log(
                "Processed File Cache Cleared",
                {"Database Records": cleared_count},
            )
        )

    def clear_manual_overrides(self) -> None:
        """Clear all persisted manual overrides and GUI manual-match markers."""
        if self.config.settings.dry_run:
            LOGGER.debug(self._format_log("Dry-Run: Skipping Manual Override Clear", {}))
            return

        cleared_overrides = self.manual_override_store.clear()
        cleared_unmatched_flags = self.unmatched_store.clear_manual_matches()
        LOGGER.info(
            self._format_log(
                "Manual Overrides Cleared",
                {
                    "Overrides Deleted": cleared_overrides,
                    "Unmatched Manual Flags Cleared": cleared_unmatched_flags,
                },
            )
        )

    def _migrate_legacy_manual_overrides(self, legacy_db_path: Path) -> None:
        """Migrate manual overrides from the old shared cache database.

        Older versions stored manual overrides in `cache_dir/playbook.db`.
        Newer versions keep overrides in a dedicated database next to cache dir
        so cache clearing does not remove manual match mappings.
        """
        current_count = self.manual_override_store.get_count()
        if current_count > 0:
            return

        try:
            legacy_store = ManualOverrideStore(legacy_db_path)
            legacy_count = legacy_store.get_count()
            if legacy_count == 0:
                return

            migrated = 0
            offset = 0
            batch_size = 500
            while True:
                batch = legacy_store.get_all(limit=batch_size, offset=offset)
                if not batch:
                    break
                for override in batch:
                    self.manual_override_store.add_override(
                        filename=override.filename,
                        sport_id=override.sport_id,
                        show_slug=override.show_slug,
                        season_index=override.season_index,
                        episode_index=override.episode_index,
                        source_path=override.source_path,
                    )
                    migrated += 1
                offset += batch_size

            if migrated:
                LOGGER.info(
                    self._format_log(
                        "Manual Overrides Migrated",
                        {
                            "Legacy DB": legacy_db_path,
                            "Migrated": migrated,
                        },
                    )
                )
        except Exception as exc:  # noqa: BLE001
            LOGGER.warning(
                self._format_log(
                    "Manual Override Migration Skipped",
                    {
                        "Legacy DB": legacy_db_path,
                        "Reason": str(exc),
                    },
                )
            )

    def process_all(self) -> ProcessingStats:
        # Reset state and cancellation flag for new run
        self._state.reset()
        self.reset_cancel()
        # Clear failed slug cache so newly-added metadata on TVSportsDB is discovered
        self._dynamic_loader.clear_failed_slugs()
        runtimes = self._load_sports()

        # Check for metadata changes on dynamic sports (show_slug_template)
        # by comparing stored fingerprints from the previous run
        dynamic_sports = [r.sport for r in runtimes if r.is_dynamic]
        if dynamic_sports:
            dynamic_changes = self._dynamic_loader.check_dynamic_fingerprints(dynamic_sports)
            for sport_id, change in dynamic_changes.items():
                self._state.metadata_change_map[sport_id] = change
                sport_name = next((s.name for s in dynamic_sports if s.id == sport_id), sport_id)
                self._state.metadata_changed_sports.append((sport_id, sport_name))

        if self._state.metadata_changed_sports:
            labels = ", ".join(
                f"{sport_id} ({sport_name})" if sport_name and sport_name != sport_id else sport_id
                for sport_id, sport_name in self._state.metadata_changed_sports
            )
            LOGGER.info(
                self._format_log(
                    "Metadata Updated",
                    {
                        "Sports": labels or "(unknown)",
                    },
                )
            )
            # Remove records for sports with metadata changes so files get re-processed
            removed_records = self.processed_store.remove_by_metadata_changes(self._state.metadata_change_map)
            self._state.stale_destinations = {
                source: Path(record.destination_path) for source, record in removed_records.items()
            }
            self._state.stale_records = removed_records
            self._renumber_library_files(removed_records.values(), runtimes)
        stats = ProcessingStats()
        run_started = time.perf_counter()
        scan_started_at = datetime.now()

        # Layer 1: Reconcile stale DB records (destination deleted from disk)
        from .reconciliation import reconcile_stale_records

        stale_count = reconcile_stale_records(self.processed_store)
        if stale_count:
            stats.extra["reconciled_stale"] = stale_count

        try:
            all_source_files = list(self._gather_source_files(stats))
            filtered_source_files: list[Path] = []
            skipped_by_db = 0
            reprocess_missing_dest = 0

            for source_path in all_source_files:
                # Database check (unless force_reprocess)
                if not self.config.settings.force_reprocess:
                    is_processed, dest_path = self.processed_store.check_processed_with_destination(str(source_path))
                    if is_processed:
                        skipped_by_db += 1
                        LOGGER.debug(
                            self._format_log(
                                "Skipping Via Database",
                                {"Source": source_path, "Destination": dest_path},
                            )
                        )
                        continue
                    elif dest_path is not None:
                        # Destination missing - clean up stale record and re-process
                        reprocess_missing_dest += 1
                        self.processed_store.delete_by_source(str(source_path))
                        LOGGER.info(
                            self._format_log(
                                "Re-processing (destination missing)",
                                {"Source": source_path, "Expected": dest_path},
                            )
                        )

                filtered_source_files.append(source_path)

            file_count = len(filtered_source_files)
            if LOGGER.isEnabledFor(logging.DEBUG):
                LOGGER.debug(
                    self._format_log(
                        "Discovered Candidate Files",
                        {
                            "Total": len(all_source_files),
                            "Skipped (Already Processed)": skipped_by_db,
                            "Re-processing (Missing Dest)": reprocess_missing_dest,
                        },
                    )
                )

            with Progress(disable=not LOGGER.isEnabledFor(logging.INFO)) as progress:
                task_id = progress.add_task("Processing", total=file_count)
                for source_path in filtered_source_files:
                    # Check for cancellation request
                    if self._cancel_requested:
                        LOGGER.info(
                            self._format_log(
                                "Processing Cancelled",
                                {
                                    "Completed": stats.processed,
                                    "Remaining": file_count - stats.processed - stats.skipped - stats.ignored,
                                },
                            )
                        )
                        stats.cancelled = True
                        break

                    # Yield the GIL briefly so other threads (e.g. the GUI
                    # health-check endpoint) can run without being starved.
                    time.sleep(0)

                    # Apply include/ignore patterns BEFORE matching so that
                    # excluded files (e.g. samples) never enter the pipeline.
                    if not matches_include_ignore_patterns(
                        source_path,
                        self.config.settings.include_patterns,
                        self.config.settings.ignore_patterns,
                    ):
                        stats.register_ignored(
                            f"Excluded by include/ignore patterns: {source_path.name}",
                        )
                        progress.advance(task_id, 1)
                        continue

                    is_sample_file = should_suppress_sample_ignored(source_path)
                    if is_sample_file:
                        stats.register_ignored(suppressed_reason="sample")
                        progress.advance(task_id, 1)
                        continue

                    handled, diagnostics, match_attempts = self._process_single_file(
                        source_path,
                        runtimes,
                        stats,
                        is_sample_file=is_sample_file,
                    )
                    if not handled:
                        detail = self._format_ignored_detail(source_path, diagnostics)
                        sport_id = next((sport for _, _, sport in diagnostics if sport), None)
                        stats.register_ignored(detail, sport_id=sport_id)

                        # Record unmatched file for GUI tracking (skip in dry-run mode)
                        if not self.config.settings.dry_run:
                            self._record_unmatched_file(source_path, diagnostics, match_attempts)
                    progress.advance(task_id, 1)

            # Prune unmatched records for files that no longer exist on disk.
            # Any record whose last_seen was not updated during this scan refers
            # to a file that was renamed, moved, or deleted since the last run.
            if not self.config.settings.dry_run and not stats.cancelled:
                pruned = self.unmatched_store.delete_stale(scan_started_at)
                if pruned:
                    LOGGER.info(
                        self._format_log("Unmatched Cleanup", {"Pruned Stale Records": pruned}),
                    )

            summary_counts = (stats.processed, stats.skipped, stats.ignored)
            summary_changed = summary_counts != self._state.previous_summary
            should_log_summary = (LOGGER.isEnabledFor(logging.DEBUG) or has_activity(stats)) and summary_changed
            if should_log_summary:
                LOGGER.info(
                    self._format_inline_log(
                        "Summary",
                        {
                            "Processed": stats.processed,
                            "Skipped": stats.skipped,
                            "Ignored": stats.ignored,
                        },
                    )
                )
            self._state.previous_summary = summary_counts
            if stats.errors:
                for error in stats.errors:
                    LOGGER.error(
                        self._format_log(
                            "Processing Error",
                            {"Detail": error},
                        )
                    )

            self._trigger_post_run_trigger_if_needed(stats)
            # Send summary notification if in summary mode
            self.notification_service.send_summary()
            duration = time.perf_counter() - run_started
            self._log_run_recap(stats, duration)
            return stats
        finally:
            if not self.config.settings.dry_run:
                self.metadata_fingerprints.save()

    def _renumber_library_files(self, records: Iterable[ProcessedFileRecord], runtimes: list[SportRuntime]) -> None:
        """Rename library files whose download is gone and whose episode number changed."""
        from .reconciliation import renumber_library_files

        by_sport = {runtime.sport.id: runtime for runtime in runtimes}

        def match_source(record: ProcessedFileRecord) -> SportFileMatch | None:
            source_path = Path(record.source_path)
            runtime = by_sport.get(record.sport_id)
            if runtime is None or self.manual_override_store.get_override(source_path.name):
                return None
            try:
                return self._match_name(source_path, runtime)
            except Exception as exc:  # noqa: BLE001
                LOGGER.warning(
                    self._format_log("Library File Not Checked", {"Source": source_path.name, "Error": exc}),
                )
                return None

        renamed = renumber_library_files(
            records, match_source, self.processed_store, dry_run=self.config.settings.dry_run
        )
        self._state.touched_destinations.update(self._format_relative_destination(new) for new in renamed.values())

    def _match_name(self, source_path: Path, runtime: SportRuntime) -> SportFileMatch | None:
        """Match a source by its name alone, without linking anything."""
        try:
            relative_path = str(source_path.relative_to(self.config.settings.source_dir))
        except ValueError:
            relative_path = None
        detection = match_file_to_episode(
            source_path.name,
            runtime.sport,
            runtime.show,
            runtime.patterns,
            suppress_warnings=True,
            metadata_loader=self._dynamic_loader.get_show_for_year if runtime.is_dynamic else None,
            relative_path=relative_path,
        )
        if not detection:
            return None
        show = detection.get("show") or runtime.show
        season, episode, pattern = detection["season"], detection["episode"], detection["pattern"]
        context = self._build_context(runtime, source_path, season, episode, detection["groups"], show)
        return SportFileMatch(
            source_path=source_path,
            destination_path=self._build_destination(runtime, pattern, context),
            show=show,
            season=season,
            episode=episode,
            pattern=pattern,
            context=context,
            sport=runtime.sport,
        )

    def _gather_source_files(self, stats: ProcessingStats | None = None) -> Iterable[Path]:
        """Discover and yield source files for processing.

        Delegates to file_discovery.gather_source_files().
        """
        return gather_source_files(self.config.settings.source_dir, stats)

    def _process_single_file(
        self,
        source_path: Path,
        runtimes: list[SportRuntime],
        stats: ProcessingStats,
        *,
        is_sample_file: bool = False,
    ) -> tuple[bool, list[tuple[str, str, str | None]], list[MatchAttempt]]:
        """Process a single file against all matching sports.

        Returns:
            Tuple of (handled, diagnostics, match_attempts):
            - handled: True if the file was successfully matched
            - diagnostics: List of (severity, message, sport_id) tuples
            - match_attempts: Detailed match attempt records for unmatched file tracking
        """
        # Check for manual override before pattern matching
        override = self.manual_override_store.get_override(source_path.name)
        if override:
            result = self._process_override(source_path, override, runtimes, stats)
            if result:
                return True, [], []

        suffix = source_path.suffix.lower()
        matching_runtimes = [runtime for runtime in runtimes if suffix in runtime.extensions]
        ignored_reasons: list[tuple[str, str, str | None]] = []
        match_attempts: list[MatchAttempt] = []
        warnings: list[tuple[str, str]] = []

        if not matching_runtimes:
            message = f"No configured sport accepts extension '{suffix or '<no extension>'}'"
            ignored_reasons.append(("ignored", message, None))
            LOGGER.debug(
                self._format_log(
                    "Ignoring File",
                    {
                        "Source": source_path,
                        "Reason": message,
                    },
                )
            )
            return False, ignored_reasons, match_attempts

        for runtime in matching_runtimes:
            # Always create trace_context for unmatched file tracking
            trace_context: dict[str, Any] = {
                "filename": str(source_path),
                "sport_id": runtime.sport.id,
                "sport_name": runtime.sport.name,
                "source_name": source_path.name,
            }
            if not matches_globs(source_path, runtime.sport, source_dir=self.config.settings.source_dir):
                patterns = runtime.sport.source_globs or ["*"]
                message = f"Excluded by source_globs {patterns}"
                ignored_reasons.append(("ignored", message, runtime.sport.id))
                match_attempts.append(
                    MatchAttempt(
                        sport_id=runtime.sport.id,
                        sport_name=runtime.sport.name,
                        pattern_description=None,
                        status="glob-excluded",
                        failure_reason=message,
                    )
                )
                LOGGER.debug(
                    self._format_log(
                        "Ignoring File For Sport",
                        {
                            "Source": source_path.name,
                            "Sport": runtime.sport.id,
                            "Reason": message,
                        },
                    )
                )
                if self.trace_options.enabled:
                    trace_context.update(
                        {
                            "status": "glob-excluded",
                            "reason": message,
                            "patterns": patterns,
                        }
                    )
                    self._persist_trace(trace_context)
                continue

            detection_messages: list[tuple[str, str]] = []
            try:
                rel_path = str(source_path.relative_to(self.config.settings.source_dir))
            except ValueError:
                rel_path = None
            detection = match_file_to_episode(
                source_path.name,
                runtime.sport,
                runtime.show,
                runtime.patterns,
                diagnostics=detection_messages,
                trace=trace_context,
                suppress_warnings=is_sample_file,
                metadata_loader=self._dynamic_loader.get_show_for_year if runtime.is_dynamic else None,
                relative_path=rel_path,
            )
            if detection:
                conflict = self._season_conflict(source_path.name, runtime, detection, matching_runtimes, rel_path)
                if conflict:
                    detection = None
                    trace_context["status"] = "season-conflict"
                    detection_messages.append(conflict)
            trace_context["diagnostics"] = [
                {"severity": severity, "message": message} for severity, message in detection_messages
            ]
            if detection:
                season = detection["season"]
                episode = detection["episode"]
                pattern = detection["pattern"]
                groups = detection["groups"]
                # For dynamic sports, use the show from detection; otherwise use runtime.show
                effective_show = detection.get("show") or runtime.show

                context = self._build_context(runtime, source_path, season, episode, groups, effective_show)
                try:
                    destination = self._build_destination(runtime, pattern, context)
                except ValueError as exc:
                    message = f"{runtime.sport.id}: Unsafe destination for {source_path.name} - {exc}"
                    LOGGER.error(
                        self._format_log(
                            "Unsafe Destination",
                            {
                                "Source": source_path,
                                "Sport": runtime.sport.id,
                                "Error": exc,
                            },
                        )
                    )
                    stats.register_skipped(message, is_error=True, sport_id=runtime.sport.id)
                    if trace_context is not None:
                        trace_context["status"] = "error"
                        trace_context["error"] = str(exc)
                        trace_context["destination_context"] = context
                        self._persist_trace(trace_context)
                    return False, [("error", message)]

                context["destination_path"] = str(destination)
                context["destination_dir"] = str(destination.parent)
                context["source_path"] = str(source_path)

                match = SportFileMatch(
                    source_path=source_path,
                    destination_path=destination,
                    show=effective_show,
                    season=season,
                    episode=episode,
                    pattern=pattern,
                    context=context,
                    sport=runtime.sport,
                )

                event = self._handle_match(match, stats, captured_groups=groups)
                trace_context.setdefault("status", event.action if event else "matched")
                trace_context["destination"] = str(destination)
                trace_context["context"] = context
                trace_path = self._persist_trace(trace_context) if self.trace_options.enabled else None
                if event:
                    if trace_path is not None:
                        event.trace_path = str(trace_path)
                    self.notification_service.notify(event)
                # Clean up stale unmatched record if file matched (even if skipped for quality)
                if not self.config.settings.dry_run:
                    self.unmatched_store.delete_by_source(str(source_path))
                return True, [], []

            if not detection_messages:
                detection_messages.append(("ignored", "No matching pattern resolved to an episode"))

            # Build detailed match attempt record from trace context
            trace_attempts = trace_context.get("attempts", [])
            for attempt in trace_attempts:
                captured_groups = attempt.get("groups", {})
                # Filter out internal keys
                captured_groups = {k: v for k, v in captured_groups.items() if not k.startswith("_")}
                match_attempts.append(
                    MatchAttempt(
                        sport_id=runtime.sport.id,
                        sport_name=runtime.sport.name,
                        pattern_description=attempt.get("pattern"),
                        status=attempt.get("status", "unknown"),
                        captured_groups=captured_groups,
                        failure_reason=attempt.get("message", ""),
                    )
                )

            # If no attempts were recorded, create one from the diagnostics
            if not trace_attempts and detection_messages:
                match_attempts.append(
                    MatchAttempt(
                        sport_id=runtime.sport.id,
                        sport_name=runtime.sport.name,
                        pattern_description=None,
                        status="no-match",
                        failure_reason=detection_messages[0][1] if detection_messages else "",
                    )
                )

            for severity, message in detection_messages:
                ignored_reasons.append((severity, message, runtime.sport.id))
                LOGGER.debug(
                    self._format_log(
                        "Ignoring Detection",
                        {
                            "Source": source_path.name,
                            "Sport": runtime.sport.id,
                            "Severity": severity,
                            "Reason": message,
                        },
                    )
                )
                if severity == "warning":
                    warnings.append((f"{source_path.name}: {runtime.sport.id}: {message}", runtime.sport.id))
                elif severity == "error":
                    stats.register_error(
                        f"{source_path.name}: {runtime.sport.id}: {message}",
                        sport_id=runtime.sport.id,
                    )
            trace_context.setdefault("status", "ignored")
            if self.trace_options.enabled:
                self._persist_trace(trace_context)

        for warning, sport_id in warnings:
            stats.register_warning(warning, sport_id=sport_id)
        return False, ignored_reasons, match_attempts

    def _season_conflict(
        self,
        filename: str,
        runtime: SportRuntime,
        detection: dict[str, Any],
        runtimes: list[SportRuntime],
        relative_path: str | None,
    ) -> tuple[str, str] | None:
        """Return severity and reason when another season of the sport may own the file."""
        sport = runtime.sport
        fit = detection.get("season_fit")
        if sport.season_discovery is None or fit is None:
            return None

        missing = self._state.missing_seasons.get(sport.base_id)
        if fit < SeasonFit.CONFIRMED and missing:
            return "warning", f"May belong to {', '.join(missing)}, which could not be loaded"

        for other in runtimes:
            if other is runtime or other.sport.base_id != sport.base_id or other.show.key == runtime.show.key:
                continue
            unclear: list[SeasonFit] = []
            rival = match_file_to_episode(
                filename,
                other.sport,
                other.show,
                other.patterns,
                suppress_warnings=True,
                relative_path=relative_path,
                unclear=unclear,
            )
            rival_fit = rival["season_fit"] if rival else max(unclear, default=SeasonFit.CONTRADICTED)
            if rival_fit is SeasonFit.CONTRADICTED or rival_fit < fit:
                continue
            if rival_fit > fit:
                return "ignored", f"Fits {other.show.title} better"
            return "warning", f"Fits both {runtime.show.title} and {other.show.title}"
        return None

    def _process_override(
        self,
        source_path: Path,
        override: Any,
        runtimes: list[SportRuntime],
        stats: ProcessingStats,
    ) -> bool:
        """Process a file using a manual override, bypassing pattern matching.

        Args:
            source_path: Path to the source file
            override: ManualOverride record
            runtimes: Available sport runtimes
            stats: Processing statistics

        Returns:
            True if the override was successfully applied, False to fall through to normal matching.
        """
        # Find matching sport runtime
        runtime = next((r for r in runtimes if r.sport.id == override.sport_id), None)
        if not runtime:
            LOGGER.warning(
                self._format_log(
                    "Manual Override Skipped (sport not configured)",
                    {"Source": source_path.name, "Sport": override.sport_id},
                )
            )
            return False

        # Load show metadata
        show = runtime.show
        if runtime.is_dynamic:
            # For dynamic sports, try to load the show via the dynamic loader
            try:
                dynamic_show = self._dynamic_loader.load_show(override.show_slug, runtime.sport.season_overrides)
                if dynamic_show:
                    show = dynamic_show
            except Exception:
                LOGGER.warning(
                    self._format_log(
                        "Manual Override Skipped (dynamic metadata load failed)",
                        {"Source": source_path.name, "Show": override.show_slug},
                    )
                )
                return False

        if not show:
            LOGGER.warning(
                self._format_log(
                    "Manual Override Skipped (show not found)",
                    {"Source": source_path.name, "Show": override.show_slug},
                )
            )
            return False

        # Look up season and episode by index
        season = next((s for s in show.seasons if s.index == override.season_index), None)
        if not season:
            LOGGER.warning(
                self._format_log(
                    "Manual Override Skipped (season not found)",
                    {"Source": source_path.name, "Season": override.season_index},
                )
            )
            return False

        episode = next((e for e in season.episodes if e.index == override.episode_index), None)
        if not episode:
            LOGGER.warning(
                self._format_log(
                    "Manual Override Skipped (episode not found)",
                    {"Source": source_path.name, "Season": override.season_index, "Episode": override.episode_index},
                )
            )
            return False

        # Use the first available pattern for context/destination building
        if not runtime.patterns:
            LOGGER.warning(
                self._format_log(
                    "Manual Override Skipped (no patterns)",
                    {"Source": source_path.name, "Sport": override.sport_id},
                )
            )
            return False

        pattern = runtime.patterns[0]
        context = self._build_context(runtime, source_path, season, episode, {}, show)

        try:
            destination = self._build_destination(runtime, pattern, context)
        except ValueError as exc:
            LOGGER.warning(
                self._format_log(
                    "Manual Override Skipped (destination error)",
                    {"Source": source_path.name, "Error": str(exc)},
                )
            )
            return False

        context["destination_path"] = str(destination)
        context["destination_dir"] = str(destination.parent)
        context["source_path"] = str(source_path)

        match = SportFileMatch(
            source_path=source_path,
            destination_path=destination,
            show=show,
            season=season,
            episode=episode,
            pattern=pattern,
            context=context,
            sport=runtime.sport,
        )

        event = self._handle_match(match, stats)
        if event:
            self.notification_service.notify(event)

        # Clean up unmatched record
        if not self.config.settings.dry_run:
            self.unmatched_store.delete_by_source(str(source_path))

        LOGGER.info(
            self._format_log(
                "Manual Override Applied",
                {
                    "Source": source_path.name,
                    "Sport": override.sport_id,
                    "Show": show.title,
                    "Season": season.title,
                    "Episode": episode.title,
                },
            )
        )

        return True

    def _persist_trace(self, trace: dict[str, Any] | None) -> Path | None:
        return persist_trace(trace, self.trace_options, self.config.settings.cache_dir)

    def _format_ignored_detail(
        self,
        source_path: Path,
        diagnostics: list[tuple[str, str, str | None]],
    ) -> str:
        if not diagnostics:
            return f"{source_path.name}\n  - [IGNORED] No diagnostics recorded"

        lines = [source_path.name]
        seen: set[str] = set()
        for severity, message, sport_id in diagnostics:
            key = f"{severity}:{sport_id}:{message}"
            if key in seen:
                continue
            seen.add(key)
            prefix = severity.upper()
            if sport_id:
                lines.append(f"  - [{prefix}] {sport_id}: {message}")
            else:
                lines.append(f"  - [{prefix}] {message}")
        return "\n".join(lines)

    def _log_run_recap(self, stats: ProcessingStats, duration: float) -> None:
        """Log run recap with duration, stats, and follow-up actions (delegates to run_summary module)."""
        log_run_recap(
            stats,
            duration,
            touched_destinations=sorted(self._state.touched_destinations),
            plex_sync_enabled=self._plex_sync is not None,
            plex_sync_ran=self._state.plex_sync_ran,
            plex_sync_stats=self._state.plex_sync_stats,
            plex_sync_dry_run=self._plex_sync.dry_run if self._plex_sync else False,
            global_dry_run=self.config.settings.dry_run,
            kometa_enabled=self._kometa_trigger.enabled,
            kometa_fired=self._state.kometa_trigger_fired,
        )

    def _build_context(
        self, runtime: SportRuntime, source_path: Path, season, episode, groups, show=None
    ) -> dict[str, object]:
        return build_match_context(
            runtime=runtime,
            source_path=source_path,
            season=season,
            episode=episode,
            groups=groups,
            source_dir=self.config.settings.source_dir,
            show=show,
        )

    def _build_destination(self, runtime: SportRuntime, pattern: PatternRuntime, context: dict[str, object]) -> Path:
        return build_destination(
            runtime=runtime,
            pattern=pattern,
            context=context,
            settings=self.config.settings,
        )

    def _handle_match(
        self,
        match: SportFileMatch,
        stats: ProcessingStats,
        captured_groups: dict | None = None,
    ) -> NotificationEvent | None:
        """Process a file match: create link, update cache, handle overwrites.

        Delegates to match_handler.handle_match().
        """
        from .quality_scorer import get_effective_quality_profile

        settings = self.config.settings
        link_mode = (match.sport.link_mode or settings.link_mode).lower()

        # Get effective quality profile (sport-specific merged with global)
        quality_profile = get_effective_quality_profile(
            match.sport.quality_profile,
            settings.quality_profile,
        )

        event, kometa_trigger_needed, sport_id, quality_info, quality_score = handle_match(
            match,
            stats,
            stale_destinations=self._state.stale_destinations,
            stale_records=self._state.stale_records,
            dry_run=settings.dry_run,
            link_mode=link_mode,
            format_destination_fn=self._format_relative_destination,
            logger=LOGGER,
            quality_profile=quality_profile,
            processed_store=self.processed_store,
            captured_groups=captured_groups,
        )

        # Update processing state based on results
        if kometa_trigger_needed and not settings.dry_run:
            self._state.kometa_trigger_needed = True

        if sport_id:
            self._record_destination_touch(match.destination_path)
            self._state.sports_with_processed_files.add(sport_id)

            # Record processed file in persistence store (skip in dry-run mode)
            if not settings.dry_run and event:
                self._record_processed_file(match, event, quality_info, quality_score)
                # Remove from unmatched store if it was previously there
                self.unmatched_store.delete_by_source(str(match.source_path))
                # Clean up old records if this was a replacement
                if event.replaced:
                    self.processed_store.delete_old_destination_records(
                        str(match.destination_path), str(match.source_path)
                    )

        return event

    def _record_unmatched_file(
        self,
        source_path: Path,
        diagnostics: list[tuple[str, str, str | None]],
        match_attempts: list[MatchAttempt],
    ) -> None:
        """Record an unmatched file in the persistence store."""
        now = datetime.now()

        # Get attempted sports from match attempts
        attempted_sports = list({attempt.sport_id for attempt in match_attempts})

        # Find the best match (closest to success)
        best_match_sport: str | None = None
        best_match_score: float | None = None
        best_match_attempt: MatchAttempt | None = None
        for attempt in match_attempts:
            # Assign scores based on how far the match progressed
            score_map = {
                "matched": 1.0,  # Shouldn't happen for unmatched
                "episode-unresolved": 0.8,  # Got past season
                "season-unresolved": 0.6,  # Got past regex
                "regex-no-match": 0.2,  # Regex didn't match
                "glob-excluded": 0.1,  # Excluded by glob
                "no-match": 0.2,
            }
            score = score_map.get(attempt.status, 0.3)
            if best_match_score is None or score > best_match_score:
                best_match_score = score
                best_match_sport = attempt.sport_id
                best_match_attempt = attempt

        # Build failure summary from best match attempt (most useful info)
        failure_summary = ""
        if best_match_attempt:
            # Show what went wrong with the closest match
            status_labels = {
                "episode-unresolved": "Episode not found",
                "season-unresolved": "Season not found",
                "regex-no-match": "Pattern didn't match",
                "glob-excluded": "Excluded by file filter",
                "no-match": "No match",
            }
            status_label = status_labels.get(best_match_attempt.status, best_match_attempt.status)
            sport_name = best_match_attempt.sport_name or best_match_attempt.sport_id
            failure_summary = f"{sport_name}: {status_label}"
            # Add specific failure reason if available and informative
            if best_match_attempt.failure_reason and best_match_attempt.status in (
                "episode-unresolved",
                "season-unresolved",
            ):
                # Extract the key part of the failure reason
                reason = best_match_attempt.failure_reason
                # Try to extract the normalized value that failed
                if "normalized=" in reason:
                    # Extract just the normalized value and candidates preview
                    import re

                    norm_match = re.search(r"normalized='([^']*)'", reason)
                    if norm_match:
                        failure_summary += f" (tried: '{norm_match.group(1)}')"

        record = UnmatchedFileRecord(
            source_path=str(source_path),
            filename=source_path.name,
            first_seen=now,
            last_seen=now,
            file_size=get_file_size_safe(source_path),
            file_category=classify_file_category(source_path.name),
            attempted_sports=attempted_sports,
            match_attempts=match_attempts,
            best_match_sport=best_match_sport,
            best_match_score=best_match_score,
            failure_summary=failure_summary[:500],  # Limit length
        )
        self.unmatched_store.record_unmatched(record)

    def _record_processed_file(
        self,
        match: SportFileMatch,
        event: NotificationEvent,
        quality_info=None,
        quality_score=None,
    ) -> None:
        """Record a processed file in the persistence store."""
        import json

        # Map action to ProcessingStatus
        action_to_status = {
            "hardlink": "linked",
            "copy": "copied",
            "symlink": "symlinked",
            "skipped": "skipped",
            "error": "error",
        }
        status = action_to_status.get(event.action, "linked")

        # Serialize quality info if present
        quality_info_json: str | None = None
        quality_score_value: int | None = None
        if quality_info is not None:
            quality_info_json = json.dumps(quality_info.to_dict())
        if quality_score is not None:
            quality_score_value = quality_score.total

        record = ProcessedFileRecord(
            source_path=str(match.source_path),
            destination_path=str(match.destination_path),
            sport_id=match.sport.id,
            show_id=match.show.key,  # Show model uses 'key' not 'id'
            season_index=match.season.index,
            episode_index=match.episode.index,
            processed_at=datetime.now(),
            checksum=None,  # Checksum feature removed in v2.9.0
            status=status,
            error_message=event.skip_reason if status == "error" else None,
            quality_score=quality_score_value,
            quality_info=quality_info_json,
        )
        self.processed_store.record_processed(record)

    def _trigger_post_run_trigger_if_needed(self, stats: ProcessingStats) -> None:
        """Run post-run triggers: Plex sync and Kometa (delegates to post_run_triggers module)."""
        # Run Plex metadata sync if enabled and we processed files
        self._run_plex_sync_if_needed(stats)

        # Run Kometa trigger if enabled (legacy, may be removed)
        self._state.kometa_trigger_fired, self._state.kometa_trigger_needed = trigger_kometa_if_needed(
            self._kometa_trigger,
            self._state.kometa_trigger_fired,
            self._state.kometa_trigger_needed,
            global_dry_run=self.config.settings.dry_run,
            stats=stats,
        )

    def _run_plex_sync_if_needed(self, stats: ProcessingStats) -> None:
        """Run Plex metadata sync after file processing (delegates to post_run_triggers module)."""
        self._state.plex_sync_stats, self._state.plex_sync_ran = run_plex_sync_if_needed(
            self._plex_sync,
            self._state.plex_sync_ran,
            global_dry_run=self.config.settings.dry_run,
            sports_with_processed_files=self._state.sports_with_processed_files,
            metadata_changed_sports=self._state.metadata_changed_sports,
        )

    def _format_relative_destination(self, destination: Path) -> str:
        return format_relative_destination(destination, self.config.settings.destination_dir)

    def _record_destination_touch(self, destination: Path) -> None:
        self._state.touched_destinations.add(self._format_relative_destination(destination))
