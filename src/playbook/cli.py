from __future__ import annotations

import argparse
import contextlib
import dataclasses
import difflib
import logging
import os
import sys
import traceback
from pathlib import Path

from rich.console import Console
from rich.logging import RichHandler

from .banner import build_banner_info, print_startup_banner
from .command_help import get_command_help
from .config import AppConfig, load_config
from .help_formatter import RichHelpFormatter, render_extended_examples
from .kometa_trigger import build_kometa_trigger
from .processor import Processor, TraceOptions
from .utils import load_yaml_file
from .validation import ValidationIssue, validate_config_data
from .validation_output import ValidationFormatter
from .watcher import FileWatcherLoop, WatchdogUnavailableError

LOGGER = logging.getLogger(__name__)
CONSOLE = Console()
LOG_LEVEL_CHOICES = ["CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG"]
DEFAULT_GUI_PORT = 8765
LOG_RECORD_FORMAT = "%(asctime)s | %(levelname)-8s | %(name)s\n%(message)s\n"
LOG_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"

_TRUE_VALUES = {"1", "true", "yes", "on"}
_FALSE_VALUES = {"0", "false", "no", "off"}


def _default_config_path() -> Path:
    """Resolve default config path with legacy fallback.

    Priority:
    1) CONFIG_PATH env var (if set)
    2) /config/config.yaml
    3) /config/playbook.yaml (legacy)
    """
    env_path = os.getenv("CONFIG_PATH")
    if env_path:
        return Path(env_path)

    default_path = Path("/config/config.yaml")
    legacy_path = Path("/config/playbook.yaml")
    if default_path.exists() or not legacy_path.exists():
        return default_path
    return legacy_path


def _make_help_formatter(command_name: str):
    """
    Create a RichHelpFormatter class with command-specific help content.

    Args:
        command_name: Name of the command to get help content for

    Returns:
        A formatter class that will render examples, environment variables, and tips
    """
    help_content = get_command_help(command_name)

    class CommandHelpFormatter(RichHelpFormatter):
        def format_help(self) -> str:
            # Add the command-specific content before formatting
            # Use brief_examples for --help to keep it concise
            self.add_examples(help_content.brief_examples)
            self.add_environment_variables(help_content.env_vars)
            self.add_tips(help_content.tips)
            return super().format_help()

    return CommandHelpFormatter


def _parse_env_bool(value: str | None) -> bool | None:
    if value is None:
        return None
    lowered = value.strip().lower()
    if lowered in _TRUE_VALUES:
        return True
    if lowered in _FALSE_VALUES:
        return False
    return None


def _env_bool(name: str) -> bool | None:
    return _parse_env_bool(os.getenv(name))


def parse_args(argv: tuple[str, ...] | None = None) -> argparse.Namespace:
    """
    Parse command-line arguments using argparse subparsers.

    Supports three subcommands:
    - run: Main Playbook processing (default)
    - validate-config: Validate configuration file
    - kometa-trigger: Manually trigger Kometa

    For backward compatibility, if no subcommand is specified, 'run' is assumed.
    """
    arguments = list(argv or sys.argv[1:])

    # Create main parser with RichHelpFormatter
    parser = argparse.ArgumentParser(
        prog="playbook",
        description="Playbook - Automated media file organization and metadata management",
        formatter_class=RichHelpFormatter,
    )

    # Create subparsers
    subparsers = parser.add_subparsers(
        dest="command",
        help="Available commands",
    )

    # Add 'run' subcommand
    _add_run_subparser(subparsers)

    # Add 'validate-config' subcommand
    _add_validate_config_subparser(subparsers)

    # Add 'kometa-trigger' subcommand
    _add_kometa_trigger_subparser(subparsers)

    # For backward compatibility: if no arguments or first arg doesn't match a subcommand,
    # treat it as 'run' command
    if not arguments or arguments[0] not in ["validate-config", "kometa-trigger"]:
        # Filter out 'run' if it's the first argument (to handle both cases)
        if arguments and arguments[0] == "run":
            arguments = arguments[1:]
        arguments = ["run"] + arguments

    namespace = parser.parse_args(arguments)

    # Ensure command is set (for backward compatibility)
    if not hasattr(namespace, "command") or namespace.command is None:
        namespace.command = "run"

    # Validate run-specific argument conflicts
    if namespace.command == "run" and getattr(namespace, "watch", False) and getattr(namespace, "no_watch", False):
        parser.error("--watch and --no-watch cannot be used together")
    if namespace.command == "run" and getattr(namespace, "gui", False) and getattr(namespace, "no_gui", False):
        parser.error("--gui and --no-gui cannot be used together")

    return namespace


def _add_run_subparser(subparsers) -> None:
    """Add the 'run' subcommand parser."""
    run_parser = subparsers.add_parser(
        "run",
        help="Process media files according to configuration",
        description="Playbook - Process media files according to configuration",
        formatter_class=_make_help_formatter("run"),
    )
    run_parser.add_argument(
        "--examples",
        action="store_true",
        help="Show comprehensive cookbook-style examples and exit",
    )
    run_parser.add_argument(
        "--config",
        type=Path,
        default=_default_config_path(),
        help="Path to the YAML configuration file",
    )
    run_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Execute without writing to destination",
    )
    run_parser.add_argument(
        "--verbose",
        action="store_true",
        help="Enable debug logging on the console",
    )
    run_parser.add_argument(
        "--log-level",
        choices=LOG_LEVEL_CHOICES,
        help="Log level for the persistent log file (default INFO, or DEBUG when --verbose)",
    )
    run_parser.add_argument(
        "--console-level",
        choices=LOG_LEVEL_CHOICES,
        help="Log level for console output (defaults to --log-level)",
    )
    run_parser.add_argument(
        "--log-file",
        type=Path,
        help="Path to the persistent log file (default ./playbook.log or $LOG_FILE)",
    )
    run_parser.add_argument(
        "--clear-processed-cache",
        action="store_true",
        help="Clear the processed-file cache before running",
    )
    run_parser.add_argument(
        "--force-reprocess",
        action="store_true",
        help="Bypass the processed-file database check and reprocess all files",
    )
    run_parser.add_argument(
        "--trace-matches",
        "--explain",
        dest="trace_matches",
        action="store_true",
        help="Capture detailed match traces and store JSON artifacts (default directory: cache_dir/traces)",
    )
    run_parser.add_argument(
        "--trace-output",
        type=Path,
        help="Directory where match trace JSON files are written (implies --trace-matches)",
    )
    run_parser.add_argument(
        "--watch",
        action="store_true",
        help="Force filesystem watcher mode",
    )
    run_parser.add_argument(
        "--no-watch",
        action="store_true",
        help="Disable filesystem watcher even if enabled in config",
    )
    run_parser.add_argument(
        "--gui",
        action="store_true",
        help="Enable web GUI (enabled by default unless disabled)",
    )
    run_parser.add_argument(
        "--no-gui",
        action="store_true",
        help="Disable web GUI and run CLI processing only",
    )
    run_parser.add_argument(
        "--gui-port",
        type=int,
        default=int(os.getenv("GUI_PORT", str(DEFAULT_GUI_PORT))),
        help=f"Port for web GUI (default: {DEFAULT_GUI_PORT} or GUI_PORT env var)",
    )
    run_parser.add_argument(
        "--gui-host",
        type=str,
        default=os.getenv("GUI_HOST", "127.0.0.1"),
        help="Host to bind web GUI to (default: 127.0.0.1 or GUI_HOST env var; "
        "use 0.0.0.0 to expose beyond localhost, e.g. in a container)",
    )


def _add_validate_config_subparser(subparsers) -> None:
    """Add the 'validate-config' subcommand parser."""
    validate_parser = subparsers.add_parser(
        "validate-config",
        help="Validate Playbook configuration",
        description="Validate Playbook configuration file for errors",
        formatter_class=_make_help_formatter("validate-config"),
    )
    validate_parser.add_argument(
        "--examples",
        action="store_true",
        help="Show comprehensive cookbook-style examples and exit",
    )
    validate_parser.add_argument(
        "--config",
        type=Path,
        default=_default_config_path(),
        help="Path to the YAML configuration file",
    )
    validate_parser.add_argument(
        "--diff-sample",
        action="store_true",
        help="Display a unified diff against config/config.sample.yaml when available",
    )
    validate_parser.add_argument(
        "--show-trace",
        action="store_true",
        help="Print exception tracebacks when validation fails",
    )
    validate_parser.add_argument(
        "--no-suggestions",
        action="store_true",
        help="Disable fix suggestions in output for cleaner display",
    )


def _add_kometa_trigger_subparser(subparsers) -> None:
    """Add the 'kometa-trigger' subcommand parser."""
    trigger_parser = subparsers.add_parser(
        "kometa-trigger",
        help="Manually trigger Kometa",
        description="Trigger Kometa manually via Playbook",
        formatter_class=_make_help_formatter("kometa-trigger"),
    )
    trigger_parser.add_argument(
        "--examples",
        action="store_true",
        help="Show comprehensive cookbook-style examples and exit",
    )
    trigger_parser.add_argument(
        "--config",
        type=Path,
        default=_default_config_path(),
        help="Path to the YAML configuration file",
    )
    trigger_parser.add_argument(
        "--mode",
        choices=["docker", "kubernetes"],
        help="Override kometa_trigger.mode for this invocation",
    )
    trigger_parser.add_argument(
        "--verbose",
        action="store_true",
        help="Enable debug logging on the console",
    )
    trigger_parser.add_argument(
        "--log-level",
        choices=LOG_LEVEL_CHOICES,
        help="Log level for the persistent log file (default INFO, or DEBUG when --verbose)",
    )
    trigger_parser.add_argument(
        "--console-level",
        choices=LOG_LEVEL_CHOICES,
        help="Log level for console output (defaults to --log-level)",
    )
    trigger_parser.add_argument(
        "--log-file",
        type=Path,
        help="Path to the persistent log file (default ./playbook.log or $LOG_FILE)",
    )


def _resolve_previous_log_path(log_file: Path) -> Path:
    if log_file.suffix:
        return log_file.with_suffix(f"{log_file.suffix}.previous")
    return log_file.with_name(f"{log_file.name}.previous")


def _resolve_level(name: str) -> int:
    return getattr(logging, name.upper(), logging.INFO)


def configure_logging(log_level_name: str, log_file: Path, console_level_name: str | None = None) -> None:
    log_level = _resolve_level(log_level_name)
    console_level = _resolve_level(console_level_name or log_level_name)

    log_file = log_file.resolve()
    log_file.parent.mkdir(parents=True, exist_ok=True)

    previous_log = _resolve_previous_log_path(log_file)
    if previous_log.exists():
        previous_log.unlink()
    rotated = False
    if log_file.exists():
        log_file.replace(previous_log)
        rotated = True

    root_logger = logging.getLogger()
    for handler in root_logger.handlers[:]:
        root_logger.removeHandler(handler)
        with contextlib.suppress(Exception):  # pragma: no cover - defensive cleanup
            handler.close()

    formatter = logging.Formatter(LOG_RECORD_FORMAT, LOG_DATE_FORMAT)

    file_handler = logging.FileHandler(log_file, mode="w", encoding="utf-8")
    file_handler.setLevel(log_level)
    file_handler.setFormatter(formatter)

    plain_console_env = _env_bool("PLAIN_CONSOLE_LOGS")
    rich_console_env = _env_bool("RICH_CONSOLE_LOGS")
    if plain_console_env is True:
        use_rich_console = False
    elif rich_console_env is True:
        use_rich_console = True
    else:
        use_rich_console = CONSOLE.is_terminal

    if use_rich_console:
        console_handler = RichHandler(console=CONSOLE, rich_tracebacks=True, markup=True)
    else:
        console_handler = logging.StreamHandler()
        console_handler.setFormatter(formatter)
    console_handler.setLevel(console_level)

    root_logger.setLevel(min(log_level, console_level))
    root_logger.addHandler(file_handler)
    root_logger.addHandler(console_handler)

    logging.captureWarnings(True)

    # Clamp third-party loggers so LOG_LEVEL=DEBUG only raises Playbook's own output.
    # urllib3 (behind requests) logs full request URLs at DEBUG, which would write
    # Discord/Slack webhook tokens to the log; watchdog logs every inotify event.
    for name in ("httpx2", "httpcore2", "urllib3", "watchdog"):
        logging.getLogger(name).setLevel(logging.WARNING)

    if rotated:
        LOGGER.debug("Rotated previous log to %s", previous_log)
    LOGGER.info(
        "Logging to %s (file level %s, console level %s, console style %s)",
        log_file,
        logging.getLevelName(log_level),
        logging.getLevelName(console_level),
        "rich" if use_rich_console else "plain",
    )


def apply_runtime_overrides(config: AppConfig, args: argparse.Namespace) -> None:
    dry_run = args.dry_run or config.settings.dry_run
    env_dry_run = _env_bool("DRY_RUN")
    if env_dry_run is not None:
        dry_run = env_dry_run
    config.settings.dry_run = bool(dry_run)

    source_override = os.getenv("SOURCE_DIR")
    dest_override = os.getenv("DESTINATION_DIR")
    cache_override = os.getenv("CACHE_DIR")
    state_override = os.getenv("STATE_DIR")
    theme_override = os.getenv("GUI_THEME") or os.getenv("PLAYBOOK_THEME")
    if source_override:
        config.settings.source_dir = Path(source_override)
    if dest_override:
        config.settings.destination_dir = Path(dest_override)
    if cache_override:
        config.settings.cache_dir = Path(cache_override)
    if state_override:
        config.settings.state_dir = Path(state_override)
    if theme_override:
        config.settings.theme = theme_override.strip().lower()

    watch_enabled = config.settings.file_watcher.enabled
    if getattr(args, "watch", False):
        watch_enabled = True
    if getattr(args, "no_watch", False):
        watch_enabled = False
    env_watch = _env_bool("WATCH_MODE")
    if env_watch is not None:
        watch_enabled = env_watch
    config.settings.file_watcher.enabled = bool(watch_enabled)

    force_reprocess = getattr(args, "force_reprocess", False)
    env_force_reprocess = _env_bool("FORCE_REPROCESS")
    if env_force_reprocess is not None:
        force_reprocess = env_force_reprocess
    config.settings.force_reprocess = bool(force_reprocess)


def _execute_run(args: argparse.Namespace) -> int:
    env_verbose = _env_bool("VERBOSE")
    verbose = args.verbose
    if not verbose and env_verbose is not None:
        verbose = env_verbose
    if not verbose:
        debug_env = _env_bool("DEBUG")
        if debug_env:
            verbose = debug_env

    log_dir_env = os.getenv("LOG_DIR")
    log_file_env = os.getenv("LOG_FILE")
    if args.log_file:
        log_file = args.log_file
    elif log_dir_env:
        log_file = Path(log_dir_env) / "playbook.log"
    elif log_file_env:
        log_file = Path(log_file_env)
    else:
        log_file = Path("playbook.log")

    log_level_env = os.getenv("LOG_LEVEL")
    console_level_env = os.getenv("CONSOLE_LEVEL")

    resolved_log_level = args.log_level or log_level_env or ("DEBUG" if verbose else "INFO")
    resolved_console_level: str | None
    if args.console_level:
        resolved_console_level = args.console_level
    elif console_level_env:
        resolved_console_level = console_level_env
    elif verbose:
        resolved_console_level = "DEBUG"
    else:
        resolved_console_level = None

    console_level_arg = resolved_console_level.upper() if resolved_console_level else None
    configure_logging(resolved_log_level.upper(), log_file, console_level_arg)

    if not args.config.exists():
        LOGGER.error("Configuration file %s does not exist", args.config)
        return 1

    # GUI defaults to enabled unless explicitly disabled by flag/env.
    env_gui_enabled = _env_bool("GUI_ENABLED")
    if getattr(args, "no_gui", False):
        gui_enabled = False
    elif getattr(args, "gui", False) or env_gui_enabled is None:
        gui_enabled = True
    else:
        gui_enabled = env_gui_enabled

    if gui_enabled:
        return _execute_gui_run(args, verbose)

    try:
        config = load_config(args.config)
    except Exception as exc:  # noqa: BLE001
        LOGGER.exception("Failed to load configuration: %s", exc)
        return 1

    apply_runtime_overrides(config, args)

    env_clear_cache = _env_bool("CLEAR_PROCESSED_CACHE")
    clear_processed_cache = args.clear_processed_cache
    if env_clear_cache is not None:
        clear_processed_cache = env_clear_cache

    trace_enabled = bool(args.trace_matches or args.trace_output)
    trace_options = TraceOptions(enabled=True, output_dir=args.trace_output) if trace_enabled else None

    processor = Processor(
        config,
        enable_notifications=not clear_processed_cache,
        trace_options=trace_options,
    )

    if clear_processed_cache:
        LOGGER.info("Clearing processed file database")
        if processor.notification_service.enabled:
            LOGGER.info("Notifications disabled for this run because the processed cache was cleared")
        processor.clear_processed_cache()

    banner_info = build_banner_info(config, verbose=verbose, trace_matches=trace_enabled)
    print_startup_banner(banner_info, CONSOLE)

    LOGGER.info("Starting Playbook%s", " (dry-run)" if config.settings.dry_run else "")

    watcher_settings = config.settings.file_watcher
    if watcher_settings.enabled:
        try:
            FileWatcherLoop(
                processor,
                watcher_settings,
                include_patterns=config.settings.include_patterns,
                ignore_patterns=config.settings.ignore_patterns,
            ).run_forever()
        except WatchdogUnavailableError as exc:
            LOGGER.error("%s", exc)
            return 1
        except KeyboardInterrupt:
            LOGGER.info("Interrupted by user")
        return 0

    LOGGER.info("Filesystem watcher disabled; running a single processing pass.")
    try:
        processor.process_all()
    except KeyboardInterrupt:
        LOGGER.info("Interrupted by user")
    return 0


def _execute_gui_run(args: argparse.Namespace, verbose: bool) -> int:
    """Execute Playbook with the GUI enabled.

    Args:
        args: Parsed command-line arguments
        verbose: Whether verbose logging is enabled

    Returns:
        Exit code (0 for success)
    """
    try:
        from .gui import run_with_gui
    except ImportError as exc:
        LOGGER.error(
            "GUI dependencies not installed. Install with: pip install playbook[gui]\nError: %s",
            exc,
        )
        return 1

    gui_port = getattr(args, "gui_port", DEFAULT_GUI_PORT)
    gui_host = getattr(args, "gui_host", "127.0.0.1")

    LOGGER.info("Starting Playbook with GUI on http://%s:%d", gui_host, gui_port)

    try:
        run_with_gui(
            config_path=args.config,
            port=gui_port,
            host=gui_host,
            dry_run=args.dry_run,
            verbose=verbose,
            watch_mode=not getattr(args, "no_watch", False),
        )
    except KeyboardInterrupt:
        LOGGER.info("Interrupted by user")
    except Exception as exc:  # noqa: BLE001
        LOGGER.exception("GUI error: %s", exc)
        return 1

    return 0


def run_kometa_trigger(args: argparse.Namespace) -> int:
    if not args.config.exists():
        LOGGER.error("Configuration file %s does not exist", args.config)
        return 1

    log_dir_env = os.getenv("LOG_DIR")
    log_file_env = os.getenv("LOG_FILE")
    if args.log_file:
        log_file = args.log_file
    elif log_dir_env:
        log_file = Path(log_dir_env) / "playbook.log"
    elif log_file_env:
        log_file = Path(log_file_env)
    else:
        log_file = Path("playbook.log")

    log_level_env = os.getenv("LOG_LEVEL")
    console_level_env = os.getenv("CONSOLE_LEVEL")
    resolved_log_level = (args.log_level or log_level_env or ("DEBUG" if args.verbose else "INFO")).upper()
    if args.console_level:
        resolved_console_level = args.console_level.upper()
    elif console_level_env:
        resolved_console_level = console_level_env.upper()
    elif args.verbose:
        resolved_console_level = "DEBUG"
    else:
        resolved_console_level = None

    configure_logging(resolved_log_level, log_file, resolved_console_level)

    try:
        config = load_config(args.config)
    except Exception as exc:  # noqa: BLE001
        LOGGER.exception("Failed to load configuration: %s", exc)
        return 1

    banner_info = build_banner_info(config, verbose=args.verbose, trace_matches=False)
    print_startup_banner(banner_info, CONSOLE)

    trigger_settings = dataclasses.replace(config.settings.kometa_trigger)
    if args.mode:
        trigger_settings.mode = args.mode
        trigger_settings.enabled = True

    if not trigger_settings.enabled:
        LOGGER.error("Kometa trigger is disabled in the configuration. Enable it or supply --mode to force a trigger.")
        return 1

    trigger = build_kometa_trigger(trigger_settings)
    if not trigger.enabled:
        LOGGER.error(
            "Kometa trigger mode '%s' is not available or misconfigured. Check your settings.", trigger_settings.mode
        )
        return 1

    LOGGER.info("Triggering Kometa manually using mode '%s'", trigger_settings.mode or "(unspecified)")
    success = trigger.trigger()
    if success:
        LOGGER.info("Kometa trigger completed successfully")
        return 0
    LOGGER.error("Kometa trigger failed; see logs above for details")
    return 2


def run_validate_config(args: argparse.Namespace) -> int:
    config_path: Path = args.config
    if not config_path.exists():
        CONSOLE.print(f"[bold red]Configuration file not found: {config_path}[/bold red]")
        return 1

    try:
        data = load_yaml_file(config_path)
    except Exception as exc:  # noqa: BLE001
        CONSOLE.print(f"[bold red]Failed to load configuration: {exc}[/bold red]")
        if getattr(args, "show_trace", False):
            CONSOLE.print(traceback.format_exc(), style="dim")
        return 1

    # Validate configuration
    report = validate_config_data(data)

    if report.is_valid:
        try:
            load_config(config_path)
        except Exception as exc:  # noqa: BLE001
            report.errors.append(
                ValidationIssue(
                    severity="error",
                    path="<load_config>",
                    message=f"{type(exc).__name__}: {exc}",
                    code="load-config",
                )
            )
            if getattr(args, "show_trace", False):
                CONSOLE.print(traceback.format_exc(), style="dim")

    # Use ValidationFormatter to display the report
    show_suggestions = not getattr(args, "no_suggestions", False)
    formatter = ValidationFormatter(console=CONSOLE, show_suggestions=show_suggestions, config_data=data)
    formatter.format_report(report)

    if getattr(args, "diff_sample", False):
        sample_path = _resolve_sample_config_path()
        if sample_path:
            _print_sample_diff(sample_path, config_path)
        else:
            CONSOLE.print(
                "[yellow]Sample configuration file config/config.sample.yaml not found; skipping diff.[/yellow]"
            )

    return 0 if report.is_valid else 1


def _resolve_sample_config_path() -> Path | None:
    root = Path(__file__).resolve().parents[2]
    sample_path = root / "config" / "config.sample.yaml"
    if sample_path.exists():
        return sample_path
    return None


def _print_sample_diff(sample_path: Path, target_path: Path) -> None:
    try:
        sample_lines = sample_path.read_text(encoding="utf-8").splitlines()
        target_lines = target_path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        CONSOLE.print(f"[yellow]Unable to compute diff: {exc}[/yellow]")
        return

    diff_lines = list(
        difflib.unified_diff(
            sample_lines,
            target_lines,
            fromfile=str(sample_path),
            tofile=str(target_path),
            lineterm="",
        )
    )

    if not diff_lines:
        CONSOLE.print("\n[cyan]No differences from sample configuration.[/cyan]")
        return

    CONSOLE.print("\n[cyan]Unified diff against sample configuration:[/cyan]")
    for line in diff_lines:
        style: str | None
        if line.startswith("---") or line.startswith("+++"):
            style = "bold"
        elif line.startswith("@@"):
            style = "yellow"
        elif line.startswith("+"):
            style = "green"
        elif line.startswith("-"):
            style = "red"
        else:
            style = None
        CONSOLE.print(line, style=style)


def main(argv: tuple[str, ...] | None = None) -> int:
    args = parse_args(argv)

    # Handle --examples flag for all commands
    if getattr(args, "examples", False):
        command_name = getattr(args, "command", "run")
        help_content = get_command_help(command_name)
        render_extended_examples(command_name, help_content.extended_examples, CONSOLE)
        return 0

    if getattr(args, "command", "run") == "validate-config":
        return run_validate_config(args)
    if getattr(args, "command", "run") == "kometa-trigger":
        return run_kometa_trigger(args)
    return _execute_run(args)


if __name__ == "__main__":
    sys.exit(main())
