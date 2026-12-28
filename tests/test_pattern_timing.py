"""A file name must never be able to stall the matcher: Python cannot interrupt a slow regex."""

from __future__ import annotations

import re
import signal
from pathlib import Path

import pytest

from playbook.pattern_templates import load_builtin_pattern_sets

ROOT = Path(__file__).resolve().parent.parent
PATTERNS = {
    f"{name}/{index}": pattern["regex"]
    for name, patterns in load_builtin_pattern_sets().items()
    for index, pattern in enumerate(patterns)
}
EXTRA_NAMES = """
MotoGP S2026E01 Round 1 Spain Race - DNU.mkv
NHL RS 2026 Boston Bruins vs Florida Panthers 02 01 1080p WEB.mkv
NHL 02 01 2026 RS Boston Bruins vs Florida Panthers 1080p WEB.mkv
NHL-2026-01-02_BOS@FLA_1080p.mkv
CL Arsenal vs Barcelona 02.01.2026 1080p WEB.mkv
EPL.2026.12.Arsenal.vs.Chelsea.1080p.WEB.mkv
EPL 2026 Arsenal vs Chelsea 02 01 1080p WEB.mkv
EPL 2026 01 02 Arsenal vs Chelsea 1080p WEB.mkv
EPL.Arsenal.vs.Chelsea.02.01.26.1080p.WEB.mkv
ISU Figure Skating Four Continents Championships 2026 Men Short Program 02 01 1080p WEB.mkv
Figure Skating Grand Prix 2026 Men Short Program 02 01 1080p WEB.mkv
NFL 2025-2026 Week 2 Dallas Cowboys vs New York Giants 02 01 1080p WEB.mkv
NFL 02-01-2026 AFC Championship Dallas Cowboys vs New York Giants 1080p WEB.mkv
NFL 2026 01 02 Super Bowl LX Dallas Cowboys vs New York Giants 1080p WEB.mkv
WTA Wimbledon 2026 QF Swiatek vs Gauff 02 01 1080p WEB.mkv
""".strip().splitlines()


def _sample_names() -> list[str]:
    templates = (ROOT / "src/playbook/pattern_templates.yaml").read_text(encoding="utf-8")
    samples = (ROOT / "tests/data/pattern_samples.yaml").read_text(encoding="utf-8")
    quoted = re.findall(r"""["']([^"'\n]+\.(?:mkv|mp4|ts))["']""", samples)
    return sorted({*re.findall(r"# Example: (.+)", templates), *quoted, *EXTRA_NAMES})


NAMES = _sample_names()


def _too_slow(*_: object) -> None:
    raise TimeoutError


@pytest.mark.parametrize("key", PATTERNS)
def test_long_names_do_not_stall_the_pattern(key: str) -> None:
    regex = re.compile(PATTERNS[key])
    matching = [name for name in NAMES if regex.search(name)][:3]
    starts = {name[: cut.end()] for name in matching for cut in re.finditer(r"[ ._-]", name)}

    previous = signal.signal(signal.SIGALRM, _too_slow)
    try:
        for start in starts:
            for filler in (" a", ".a", " 1080p", ".1080p"):
                name = (start + filler * 120)[:240] + "!"
                signal.setitimer(signal.ITIMER_REAL, 3)
                try:
                    regex.search(name)
                except TimeoutError:
                    pytest.fail(f"no answer within 3 seconds for {name[:120]!r}")
                finally:
                    signal.setitimer(signal.ITIMER_REAL, 0)
    finally:
        signal.signal(signal.SIGALRM, previous)
