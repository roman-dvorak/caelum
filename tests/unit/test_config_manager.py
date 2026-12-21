from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
import redis.asyncio as redis
from pydantic import ValidationError

from caelum.config import store_disk, store_redis
from caelum.config.manager import ConfigManager
from caelum.config.schema import AppConfig


async def _manager(tmp_path: Path, redis_url: str, debounce: float = 0.05) -> ConfigManager:
    mgr = ConfigManager(
        disk_path=tmp_path / "config.json",
        default_path=None,
        redis_url=redis_url,
        key_prefix="caelumtest",
        debounce_seconds=debounce,
    )
    await mgr.start()
    return mgr


async def test_start_with_nothing_persisted_uses_defaults(tmp_path, redis_url):
    mgr = await _manager(tmp_path, redis_url)
    try:
        assert mgr.current == AppConfig()
        assert (tmp_path / "config.json").exists(), "startup should persist the resolved config to disk"
    finally:
        await mgr.stop()


async def test_update_applies_immediately_and_flushes_after_debounce(tmp_path, redis_url):
    mgr = await _manager(tmp_path, redis_url, debounce=0.05)
    try:
        updated = await mgr.update({"location": {"lat": 12.34}})
        assert updated.location.lat == 12.34
        assert mgr.current.location.lat == 12.34, "in-memory config must update immediately"

        # Before the debounce window elapses, don't assert on disk state (timing-fragile);
        # after it elapses, disk + Redis must both reflect the change.
        await asyncio.sleep(0.2)

        on_disk = store_disk.read(tmp_path / "config.json")
        assert on_disk is not None
        assert on_disk.location.lat == 12.34

        client = redis.from_url(redis_url, decode_responses=True)
        try:
            in_redis = await store_redis.read(client, "caelumtest")
            assert in_redis is not None
            assert in_redis.location.lat == 12.34
        finally:
            await client.aclose()
    finally:
        await mgr.stop()


async def test_partial_patch_does_not_clobber_sibling_fields(tmp_path, redis_url):
    mgr = await _manager(tmp_path, redis_url)
    try:
        await mgr.update({"location": {"lat": 1.0}})
        updated = await mgr.update({"location": {"lon": 2.0}})
        assert updated.location.lat == 1.0
        assert updated.location.lon == 2.0
    finally:
        await mgr.stop()


async def test_config_version_increments_on_each_update(tmp_path, redis_url):
    mgr = await _manager(tmp_path, redis_url)
    try:
        start_version = mgr.current.config_version
        updated = await mgr.update({"location": {"lat": 5.0}})
        assert updated.config_version == start_version + 1
    finally:
        await mgr.stop()


async def test_startup_reconciliation_disk_wins_when_redis_is_older(tmp_path, redis_url):
    disk_path = tmp_path / "config.json"
    disk_cfg = AppConfig(config_version=5, location={"lat": 9.0})
    store_disk.write(disk_path, disk_cfg)

    client = redis.from_url(redis_url, decode_responses=True)
    try:
        await store_redis.write(client, "caelumtest", AppConfig(config_version=2, location={"lat": 1.0}))
    finally:
        await client.aclose()

    mgr = ConfigManager(disk_path, None, redis_url, key_prefix="caelumtest")
    await mgr.start()
    try:
        assert mgr.current.config_version == 5
        assert mgr.current.location.lat == 9.0
    finally:
        await mgr.stop()


async def test_startup_reconciliation_redis_wins_when_strictly_newer(tmp_path, redis_url):
    disk_path = tmp_path / "config.json"
    store_disk.write(disk_path, AppConfig(config_version=2, location={"lat": 1.0}))

    client = redis.from_url(redis_url, decode_responses=True)
    try:
        await store_redis.write(client, "caelumtest", AppConfig(config_version=7, location={"lat": 42.0}))
    finally:
        await client.aclose()

    mgr = ConfigManager(disk_path, None, redis_url, key_prefix="caelumtest")
    await mgr.start()
    try:
        assert mgr.current.config_version == 7
        assert mgr.current.location.lat == 42.0
        # disk must be rewritten to match after reconciliation
        on_disk = store_disk.read(disk_path)
        assert on_disk is not None
        assert on_disk.config_version == 7
    finally:
        await mgr.stop()


async def test_change_subscribers_are_notified(tmp_path, redis_url):
    mgr = await _manager(tmp_path, redis_url)
    seen: list[AppConfig] = []
    mgr.on_change(seen.append)
    try:
        await mgr.update({"location": {"lat": 3.0}})
        assert len(seen) == 1
        assert seen[0].location.lat == 3.0
    finally:
        await mgr.stop()


async def test_redis_unreachable_falls_back_to_disk_only(tmp_path):
    mgr = ConfigManager(
        disk_path=tmp_path / "config.json",
        default_path=None,
        redis_url="redis://127.0.0.1:1/0",  # nothing listens on port 1
        key_prefix="caelumtest",
    )
    await mgr.start()
    try:
        assert mgr.current == AppConfig()
        updated = await mgr.update({"location": {"lat": 55.0}})
        assert updated.location.lat == 55.0
    finally:
        await mgr.stop()


def _stored_config_from_a_newer_release(path: Path) -> None:
    data = AppConfig().model_dump(mode="json")
    data["location"]["lat"] = 49.5
    data["location"]["future_key"] = 1
    data["plugins"]["keogram"]["future_flag"] = True
    data["future_section"] = {"enabled": True}
    path.write_text(json.dumps(data))


async def test_start_ignores_settings_from_a_newer_release(tmp_path):
    """After a rollback the older release must still start on the config the
    newer one wrote, which holds settings it does not know."""
    _stored_config_from_a_newer_release(tmp_path / "config.json")
    mgr = ConfigManager(
        disk_path=tmp_path / "config.json",
        default_path=None,
        redis_url="redis://127.0.0.1:1/0",
        key_prefix="caelumtest",
    )
    await mgr.start()
    try:
        assert mgr.current.location.lat == 49.5, "known settings must survive"
        on_disk = json.loads((tmp_path / "config.json").read_text())
        assert "future_section" not in on_disk
        assert "future_key" not in on_disk["location"]
    finally:
        await mgr.stop()


async def test_redis_copy_from_a_newer_release_is_read_too(tmp_path, redis_url):
    data = AppConfig(config_version=50).model_dump(mode="json")
    data["future_section"] = {"enabled": True}
    client = redis.from_url(redis_url, decode_responses=True)
    try:
        await client.set("caelumtest:config", json.dumps(data))
        assert (await store_redis.read(client, "caelumtest")).config_version == 50
    finally:
        await client.delete("caelumtest:config")
        await client.aclose()


def test_stored_config_with_an_invalid_value_is_still_refused(tmp_path):
    data = AppConfig().model_dump(mode="json")
    data["location"]["lat"] = "north"
    (tmp_path / "config.json").write_text(json.dumps(data))
    with pytest.raises(ValidationError):
        store_disk.read(tmp_path / "config.json")


def _stored_by(version: str | None, path: Path) -> dict:
    """A stored config with values only some other release accepts."""
    data = AppConfig().model_dump(mode="json")
    if version is not None:
        data["caelum_version"] = version
    data["location"]["lat"] = 49.5
    data["camera"]["identity"]["name"] = "Lhota 1"
    data["update"]["channel"] = "beta"  # a choice this release does not have
    data["auth"]["session_ttl_hours"] = "forever"  # another type
    data["camera"]["lens"]["fov_deg"] = 400.0  # outside this release's range
    data["location"]["future_key"] = 1
    path.write_text(json.dumps(data))
    return data


def test_downgrade_keeps_every_setting_this_release_accepts(tmp_path, caplog):
    """A config written by a newer release: what this one knows and accepts
    stays; a value it does not accept puts that one setting back at its
    default instead of keeping caelum from starting."""
    _stored_by("999.0.0", tmp_path / "config.json")
    with caplog.at_level("WARNING"):
        config = store_disk.read(tmp_path / "config.json")

    defaults = AppConfig()
    assert config.location.lat == 49.5
    assert config.camera.identity.name == "Lhota 1"
    assert config.update.channel == defaults.update.channel
    assert config.auth.session_ttl_hours == defaults.auth.session_ttl_hours
    assert config.camera.lens.fov_deg == defaults.camera.lens.fov_deg
    # Only the offending settings are touched, not their sections.
    assert config.camera.lens.radius == defaults.camera.lens.radius
    assert config.update.manifest_url == defaults.update.manifest_url
    log = caplog.text
    assert "written by caelum 999.0.0" in log
    for path in ("update.channel", "auth.session_ttl_hours", "camera.lens.fov_deg"):
        assert path in log
    assert "does not know: location.future_key" in log


@pytest.mark.parametrize("written_by", [None, "0.0.1", "not a version"])
def test_invalid_values_are_only_forgiven_on_a_downgrade(tmp_path, written_by):
    """From this release or an older one, the same document is a broken file
    (or a release that cannot read its predecessor's config) — refused."""
    _stored_by(written_by, tmp_path / "config.json")
    with pytest.raises(ValidationError):
        store_disk.read(tmp_path / "config.json")


async def test_stored_config_names_the_release_that_wrote_it(tmp_path):
    from caelum import __version__

    _stored_by("999.0.0", tmp_path / "config.json")
    mgr = ConfigManager(
        disk_path=tmp_path / "config.json",
        default_path=None,
        redis_url="redis://127.0.0.1:1/0",
        key_prefix="caelumtest",
    )
    await mgr.start()
    try:
        # Rewritten at start: from here on it is this release's own document.
        on_disk = json.loads((tmp_path / "config.json").read_text())
        assert on_disk["caelum_version"] == __version__
        assert on_disk["location"]["lat"] == 49.5
        assert on_disk["update"]["channel"] == "stable"
        # The stamp belongs to the stored document, not to the settings.
        assert "caelum_version" not in mgr.current.model_dump()
        assert store_disk.read(tmp_path / "config.json") == mgr.current
    finally:
        await mgr.stop()


def test_downgrade_resets_a_list_whose_item_cannot_be_narrowed_down():
    from caelum.config.schema import _stored_entry

    data = {"section": {"items": [{"a": 1}, "bad"], "keep": 1}}
    # An invalid field of an item: that field.
    assert _stored_entry(data, ("section", "items", 0, "a"))[2] == "section.items.0.a"
    # A scalar item, or an item missing a required key: the list.
    assert _stored_entry(data, ("section", "items", 1))[2] == "section.items"
    assert _stored_entry(data, ("section", "items", 0, "required"))[2] == "section.items"
    # A union branch label is not an entry.
    assert _stored_entry(data, ("section", "keep", "int"))[2] == "section.keep"
    # A required key missing at the top has nothing to fall back to.
    assert _stored_entry(data, ("required",)) is None


async def test_updates_still_refuse_unknown_settings(tmp_path):
    mgr = ConfigManager(
        disk_path=tmp_path / "config.json",
        default_path=None,
        redis_url="redis://127.0.0.1:1/0",
        key_prefix="caelumtest",
    )
    await mgr.start()
    try:
        with pytest.raises(ValidationError):
            await mgr.update({"location": {"future_key": 1}})
    finally:
        await mgr.stop()


def test_camera_identity_is_moved_out_of_the_upload_block_of_older_configs():
    from caelum.config.schema import AppConfig, load_stored

    legacy = json.dumps({"upload": {"camera_name": "Old", "camera_slug": "old0", "owner": "Me", "remote_host": "h"}})
    config = load_stored(legacy)
    assert (config.camera.identity.name, config.camera.identity.slug, config.camera.identity.owner) == (
        "Old", "old0", "Me")
    assert config.upload.remote_host == "h" and not hasattr(config.upload, "camera_name")

    # the new block wins when both are present
    both = AppConfig.model_validate({"upload": {"camera_name": "Old"}, "camera": {"identity": {"name": "New"}}})
    assert both.camera.identity.name == "New"


async def test_updates_refuse_an_unknown_timezone(tmp_path):
    mgr = ConfigManager(
        disk_path=tmp_path / "config.json",
        default_path=None,
        redis_url="redis://127.0.0.1:1/0",
        key_prefix="caelumtest",
    )
    await mgr.start()
    try:
        with pytest.raises(ValidationError, match="not a known IANA timezone"):
            await mgr.update({"location": {"timezone": "Europe/Pragu"}})
        # Latitude and longitude swapped: astropy would refuse it at startup.
        with pytest.raises(ValidationError, match="location.lat"):
            await mgr.update({"location": {"lat": -121.9, "lon": 37.8}})
        assert mgr.current.location.lat == AppConfig().location.lat
        assert mgr.current.location.timezone == "Europe/Prague"
        await mgr.update({"location": {"timezone": "America/Santiago"}})
        assert mgr.current.location.timezone == "America/Santiago"
    finally:
        await mgr.stop()


def test_stored_location_out_of_range_does_not_keep_caelum_from_starting(tmp_path, caplog):
    """Releases up to 0.6.9 stored any number as a coordinate; one that is
    not a place on Earth goes back to the default, loudly, and the rest of
    the location is kept."""
    data = AppConfig().model_dump(mode="json")
    data["location"] = {"lat": -121.9, "lon": 37.8, "elevation_m": 110.0, "timezone": "America/Los_Angels"}
    (tmp_path / "config.json").write_text(json.dumps(data))
    with caplog.at_level("ERROR"):
        config = store_disk.read(tmp_path / "config.json")

    defaults = AppConfig().location
    assert (config.location.lat, config.location.lon) == (defaults.lat, 37.8)
    assert config.location.elevation_m == 110.0
    assert config.location.timezone == defaults.timezone
    assert "location.lat = -121.9 is not valid" in caplog.text
    assert "location.timezone = 'America/Los_Angels' is not valid" in caplog.text
