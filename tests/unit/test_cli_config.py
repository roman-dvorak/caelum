from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from caelum import cli
from caelum.config import store_disk
from caelum.config.manager import ConfigManager
from caelum.config.schema import AppConfig


@pytest.fixture
def env(tmp_path, redis_url, monkeypatch):
    monkeypatch.setenv("CAELUM_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("CAELUM_REDIS_URL", redis_url)
    store_disk.write(tmp_path / "config.json", AppConfig())
    return tmp_path


def _disk(tmp_path: Path) -> AppConfig:
    cfg = store_disk.read(tmp_path / "config.json")
    assert cfg is not None
    return cfg


def test_set_parses_json_and_strings(env, capsys):
    assert cli.config_command(["set", "location.lat=49.19", "camera.identity.name=Brno roof"]) == 0
    cfg = _disk(env)
    assert cfg.location.lat == 49.19
    assert cfg.camera.identity.name == "Brno roof"
    assert cfg.config_version == AppConfig().config_version + 1
    assert "location.lat: " in capsys.readouterr().out


def test_dry_run_changes_nothing(env):
    assert cli.config_command(["set", "-n", "location.lat=10"]) == 0
    assert _disk(env) == AppConfig()


def test_invalid_value_is_refused_whole(env, capsys):
    assert cli.config_command(["set", "location.lat=10", "location.nope=1"]) == 1
    assert _disk(env) == AppConfig()
    assert "nothing changed" in capsys.readouterr().err


def test_import_skips_non_portable_sections(env, tmp_path, capsys):
    patch = tmp_path / "p.json"
    patch.write_text(json.dumps({"config_version": 999, "location": {"lon": 16.6}}))
    assert cli.config_command(["import", str(patch)]) == 0
    cfg = _disk(env)
    assert cfg.location.lon == 16.6
    assert cfg.config_version == AppConfig().config_version + 1
    assert "config_version" in capsys.readouterr().err


def test_get_prints_subtree(env, capsys):
    assert cli.config_command(["get", "location"]) == 0
    assert json.loads(capsys.readouterr().out) == AppConfig().location.model_dump(mode="json")
    assert cli.config_command(["get", "location.nope"]) == 1


async def test_running_service_takes_the_change_over(env, redis_url):
    mgr = ConfigManager(disk_path=env / "config.json", default_path=None, redis_url=redis_url, key_prefix="caelum")
    await mgr.start()
    try:
        await asyncio.sleep(0.05)  # let the listener subscribe
        assert await asyncio.to_thread(cli.config_command, ["set", "location.lat=-33.5"]) == 0
        for _ in range(50):
            if mgr.current.location.lat == -33.5:
                break
            await asyncio.sleep(0.02)
        assert mgr.current.location.lat == -33.5
    finally:
        await mgr.stop()


async def test_newer_redis_config_is_the_base(env, redis_url):
    """A change made in the UI may not have reached disk yet; the CLI must
    build on it, not on the older config.json."""
    mgr = ConfigManager(
        disk_path=env / "config.json",
        default_path=None,
        redis_url=redis_url,
        key_prefix="caelum",
        debounce_seconds=0.01,
    )
    await mgr.start()
    await mgr.update({"location": {"lon": 1.5}})
    await mgr.stop()
    store_disk.write(env / "config.json", AppConfig())  # disk behind Redis
    assert await asyncio.to_thread(cli.config_command, ["set", "location.lat=2.5"]) == 0
    cfg = _disk(env)
    assert (cfg.location.lat, cfg.location.lon) == (2.5, 1.5)
