"""The notification limits list each sport once, however many seasons or tournaments it has."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

pytest.importorskip("nicegui")

from playbook.config import load_config
from playbook.gui.pages.settings import notifications
from playbook.season_discovery import add_discovered_seasons


def test_tournaments_share_one_limit(tmp_path, monkeypatch) -> None:
    path = tmp_path / "playbook.yaml"
    path.write_text("sports: []\n", encoding="utf-8")
    sports = add_discovered_seasons(load_config(path).sports, ["snooker-masters", "snooker-uk-championship"])
    monkeypatch.setattr(notifications, "gui_state", SimpleNamespace(config=SimpleNamespace(sports=sports)))

    ids = notifications._get_sport_ids()

    assert [sport_id for sport_id in ids if sport_id.startswith("snooker")] == ["snooker"]
    assert notifications._get_sport_name("snooker") == "Snooker"
    assert ids.count("ufc") == 1
