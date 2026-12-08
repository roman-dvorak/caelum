"""Release manifest selection and the boot guard's rollback."""

from __future__ import annotations

import os
import subprocess
import zipfile
from pathlib import Path

import pytest

from caelum.config.schema import UpdateConfig
from caelum.update import releases
from caelum.update.job import Updater
from caelum.update.manifest import ManifestError, latest_newer, parse_manifest

_SHA = "a" * 64
_LAUNCH = Path(releases.__file__).resolve().parents[1] / "deploy" / "caelum-launch"


def test_manifest_picks_newest_newer_release_and_resolves_wheel_url():
    data = {
        "releases": [
            {"version": "0.2.0", "wheel": "caelum-0.2.0-py3-none-any.whl", "sha256": _SHA},
            {"version": "0.10.0", "wheel": "caelum-0.10.0-py3-none-any.whl", "sha256": _SHA},
            {"version": "0.3.0", "wheel": "https://cdn.example/caelum-0.3.0-py3-none-any.whl", "sha256": _SHA},
        ]
    }
    found = parse_manifest(data, "https://example.org/caelum/stable/manifest.json")
    newest = latest_newer(found, "0.2.0")
    assert newest is not None and newest.version == "0.10.0"
    assert newest.wheel_url == "https://example.org/caelum/stable/caelum-0.10.0-py3-none-any.whl"
    assert latest_newer(found, "0.10.0") is None


def test_manifest_refuses_unverifiable_or_insecure_releases():
    url = "https://example.org/manifest.json"
    with pytest.raises(ManifestError, match="sha256"):
        parse_manifest({"releases": [{"version": "1.0.0", "wheel": "caelum-1.0.0-py3-none-any.whl"}]}, url)
    with pytest.raises(ManifestError, match="https"):
        parse_manifest(
            {"releases": [{"version": "1.0.0", "wheel": "http://evil.example/c.whl", "sha256": _SHA}]}, url
        )
    with pytest.raises(ManifestError, match="https"):
        parse_manifest(
            {"releases": [{"version": "1.0.0", "wheel": "file:///tmp/c.whl", "sha256": _SHA}]}, url
        )


def test_nightly_builds_sort_between_the_stable_releases_around_them():
    """scripts/build-release.sh --channel nightly versions a build as the
    next patch release's .dev<date and time>."""
    nightlies = ["0.6.3.dev202611300217", "0.6.3.dev202612010217"]
    found = parse_manifest(
        {"releases": [{"version": v, "wheel": f"caelum-{v}-py3-none-any.whl", "sha256": _SHA} for v in nightlies]},
        "https://example.org/caelum/nightly/manifest.json",
    )
    assert latest_newer(found, "0.6.2").version == "0.6.3.dev202612010217"
    assert latest_newer(found, "0.6.3.dev202611300217").version == "0.6.3.dev202612010217"
    # A camera on the stable release that follows is not taken back to a nightly.
    assert latest_newer(found, "0.6.3") is None
    # ... and that release is an update for a camera running a nightly.
    stable = parse_manifest(
        {"releases": [{"version": "0.6.3", "wheel": "caelum-0.6.3-py3-none-any.whl", "sha256": _SHA}]},
        "https://example.org/caelum/stable/manifest.json",
    )
    assert latest_newer(stable, "0.6.3.dev202612010217").version == "0.6.3"


def test_channel_selects_the_manifest():
    config = UpdateConfig(
        manifest_url="https://example.org/stable.json", nightly_manifest_url="https://example.org/nightly.json"
    )
    assert config.channel == "stable"
    assert config.active_manifest_url == "https://example.org/stable.json"
    config.channel = "nightly"
    assert config.active_manifest_url == "https://example.org/nightly.json"


def test_a_check_is_forgotten_when_the_camera_follows_another_channel(tmp_path, monkeypatch):
    from caelum.update import manifest

    nightly = manifest.Release("9.9.9.dev1", "https://example.org/n/caelum-9.9.9.dev1-py3-none-any.whl", _SHA, "")
    monkeypatch.setattr(manifest, "fetch_manifest", lambda _url: [nightly])
    updater = Updater(releases.ReleaseLayout(tmp_path), request_restart=lambda: None)
    updater.check("https://example.org/n/manifest.json")
    assert updater.available == nightly

    updater.forget_check_of_other("https://example.org/n/manifest.json")
    assert updater.available == nightly
    # Switched to stable: the nightly found before must not be installable as its update.
    updater.forget_check_of_other("https://example.org/s/manifest.json")
    assert updater.available is None and updater.checked_at is None


def _fake_release(root: Path, version: str, exit_code: int) -> None:
    bin_dir = root / "releases" / version / "venv" / "bin"
    bin_dir.mkdir(parents=True)
    caelum = bin_dir / "caelum"
    caelum.write_text(f"#!/bin/sh\necho {version}\nexit {exit_code}\n")
    caelum.chmod(0o755)


def test_boot_guard_rolls_back_a_release_that_keeps_failing(tmp_path):
    _fake_release(tmp_path, "0.1.0", 0)
    _fake_release(tmp_path, "0.2.0", 1)
    os.symlink("releases/0.1.0", tmp_path / "current")
    layout = releases.ReleaseLayout(tmp_path)
    releases.switch_to(layout, "0.2.0")

    env = {**os.environ, "CAELUM_RELEASES_DIR": str(tmp_path)}
    ran = [subprocess.run([str(_LAUNCH)], env=env, capture_output=True, text=True).stdout.strip() for _ in range(4)]

    # Three tries of the new release, then the guard restores the old one.
    assert ran == ["0.2.0", "0.2.0", "0.2.0", "0.1.0"]
    assert layout.version_of(layout.current) == "0.1.0"
    assert not layout.pending.exists()
    assert releases.read_result(layout)["state"] == "rolled_back"
    assert releases.read_result(layout)["to"] == "0.2.0"


def test_confirm_healthy_keeps_only_current_and_previous(tmp_path):
    for version in ("0.1.0", "0.2.0", "0.3.0"):
        _fake_release(tmp_path, version, 0)
    os.symlink("releases/0.2.0", tmp_path / "current")
    layout = releases.ReleaseLayout(tmp_path)
    releases.switch_to(layout, "0.3.0")

    assert releases.confirm_healthy(layout)
    assert sorted(p.name for p in layout.releases.iterdir()) == ["0.2.0", "0.3.0"]
    result = releases.read_result(layout)
    assert (result["state"], result["from"], result["to"]) == ("success", "0.2.0", "0.3.0")


def test_update_stops_before_installing_when_the_disk_is_too_full(tmp_path, monkeypatch):
    _fake_release(tmp_path, "0.1.0", 0)
    os.symlink("releases/0.1.0", tmp_path / "current")
    layout = releases.ReleaseLayout(tmp_path)
    wheel = tmp_path / "caelum-0.2.0-py3-none-any.whl"
    wheel.write_bytes(b"")
    asked: list[float] = []
    installed: list[Path] = []
    monkeypatch.setattr(releases, "free_space_mb", lambda _path: 50.0)
    monkeypatch.setattr(releases, "install_release", lambda _layout, w, _log: installed.append(w))

    updater = Updater(layout, request_restart=lambda: None, make_room=lambda _path, mb: asked.append(mb))
    updater._run(None, wheel)

    assert asked == [releases.required_space_mb(layout)]
    assert installed == []
    assert updater.state == "failed"
    assert "Not enough disk space" in (updater.error or "")


def test_pip_gets_a_long_timeout_and_many_retries_for_slow_links(tmp_path, monkeypatch):
    from types import SimpleNamespace

    layout = SimpleNamespace(current=tmp_path / "cur", releases=tmp_path / "releases", version_of=lambda _p: "0.5.0")
    commands: list[list[str]] = []
    monkeypatch.setattr(releases, "wheel_version", lambda _w: "0.6.0")
    monkeypatch.setattr(releases, "_read_pyvenv_cfg", lambda _p: {"executable": "/usr/bin/python3"})
    monkeypatch.setattr(releases, "_run", lambda cmd, _log, env=None: commands.append([str(c) for c in cmd]))
    monkeypatch.setattr(releases, "_uv_binary", lambda: None)

    assert releases.install_release(layout, tmp_path / "caelum.whl", lambda _m: None) == "0.6.0"

    pip = next(c for c in commands if c[0].endswith("/bin/pip"))
    assert pip[pip.index("--timeout") + 1] == "120"
    assert pip[pip.index("--retries") + 1] == "10"
    assert "--no-cache-dir" in pip


@pytest.mark.parametrize(("installed", "suffix"), [(True, "[ids]"), (False, "")])
def test_an_update_keeps_the_ids_bindings_the_running_release_has(tmp_path, monkeypatch, installed, suffix):
    """They come from PyPI as an extra of the wheel; a new release built
    without them would leave an IDS camera without its backend."""
    from types import SimpleNamespace

    layout = SimpleNamespace(current=tmp_path / "cur", releases=tmp_path / "releases", version_of=lambda _p: "0.5.0")
    commands: list[list[str]] = []
    monkeypatch.setattr(releases, "wheel_version", lambda _w: "0.6.0")
    monkeypatch.setattr(releases, "_read_pyvenv_cfg", lambda _p: {"executable": "/usr/bin/python3"})
    monkeypatch.setattr(releases, "_run", lambda cmd, _log, env=None: commands.append([str(c) for c in cmd]))
    monkeypatch.setattr(releases, "_uv_binary", lambda: None)
    monkeypatch.setattr(
        releases.importlib.util, "find_spec", lambda name: object() if installed and name == "ids_peak" else None
    )

    releases.install_release(layout, tmp_path / "caelum.whl", lambda _m: None)

    pip = next(c for c in commands if c[0].endswith("/bin/pip"))
    assert pip[-1] == f"{tmp_path / 'caelum.whl'}{suffix}"


def _uv_layout(tmp_path, monkeypatch, run):
    from types import SimpleNamespace

    layout = SimpleNamespace(current=tmp_path / "cur", releases=tmp_path / "releases", version_of=lambda _p: "0.5.0")
    monkeypatch.setattr(releases, "wheel_version", lambda _w: "0.6.0")
    monkeypatch.setattr(
        releases, "_read_pyvenv_cfg",
        lambda _p: {"executable": "/usr/bin/python3", "include-system-site-packages": "true"},
    )
    monkeypatch.setattr(releases, "_uv_binary", lambda: "/opt/uv")
    monkeypatch.setattr(releases, "_run", run)
    monkeypatch.setattr(releases.importlib.util, "find_spec", lambda _name: None)
    wheel = tmp_path / "caelum.whl"
    with zipfile.ZipFile(wheel, "w") as zf:
        zf.writestr("caelum/constraints-rpi.txt", "numpy==1.24.2\n")
    return layout, wheel


def test_update_builds_the_venv_with_uv_and_a_shared_cache(tmp_path, monkeypatch):
    calls: list[tuple[list[str], dict | None]] = []
    layout, wheel = _uv_layout(tmp_path, monkeypatch, lambda cmd, _log, env=None: calls.append((list(cmd), env)))

    assert releases.install_release(layout, wheel, lambda _m: None) == "0.6.0"

    venv_cmd, env = calls[0]
    assert venv_cmd[:3] == ["/opt/uv", "venv", "--seed"]
    assert "--system-site-packages" in venv_cmd and "/usr/bin/python3" in venv_cmd
    assert env["UV_CACHE_DIR"] == str(tmp_path / "uv-cache")
    assert env["UV_HTTP_TIMEOUT"] == "120" and env["UV_PYTHON_DOWNLOADS"] == "never"
    install, _ = calls[1]
    assert install[:3] == ["/opt/uv", "pip", "install"]
    constraints = install[install.index("-c") + 1]
    assert open(constraints).read() == "numpy==1.24.2\n"
    assert install[-1] == str(wheel)
    assert not any(c[0].endswith("/bin/pip") for c, _ in calls)


def test_update_falls_back_to_pip_when_uv_fails(tmp_path, monkeypatch):
    calls: list[list[str]] = []

    def run(cmd, _log, env=None):
        calls.append(list(cmd))
        if cmd[:3] == ["/opt/uv", "pip", "install"]:
            raise releases.UpdateError("uv exited with status 2")

    layout, wheel = _uv_layout(tmp_path, monkeypatch, run)

    assert releases.install_release(layout, wheel, lambda _m: None) == "0.6.0"
    pip = next(c for c in calls if c[0].endswith("/bin/pip"))
    # The constraints were written again for the fresh attempt.
    assert open(pip[pip.index("-c") + 1]).read() == "numpy==1.24.2\n"
    assert calls[-1][-1] == "import caelum.main"


def test_uv_cache_is_emptied_only_when_stale_files_pile_up(tmp_path, monkeypatch):
    cache = tmp_path / "uv-cache"
    cache.mkdir()
    linked = cache / "linked.bin"
    linked.write_bytes(b"x" * 1024)
    os.link(linked, tmp_path / "in-a-venv.bin")
    (cache / "stale.bin").write_bytes(b"y" * 2048)
    assert releases.stale_cache_mb(cache) == 2048 / (1024 * 1024)

    calls: list[list[str]] = []
    monkeypatch.setattr(releases, "_run", lambda cmd, _log, env=None: calls.append(list(cmd)))
    releases.trim_uv_cache("/opt/uv", cache, lambda _m: None)
    assert calls == [["/opt/uv", "cache", "prune"]]

    monkeypatch.setattr(releases, "_UV_CACHE_STALE_MB", 0.001)
    calls.clear()
    releases.trim_uv_cache("/opt/uv", cache, lambda _m: None)
    assert calls == [["/opt/uv", "cache", "prune"], ["/opt/uv", "cache", "clean"]]


def test_failed_check_keeps_the_release_found_earlier(tmp_path, monkeypatch):
    from caelum.update import manifest
    from caelum.update.job import Updater

    release = manifest.Release(version="9.9.9", wheel_url="https://x/y.whl", sha256=_SHA, notes="")
    updater = Updater(releases.ReleaseLayout(tmp_path), request_restart=lambda: None)
    monkeypatch.setattr(manifest, "fetch_manifest", lambda _url: [release])
    updater.check("https://x/manifest.json")
    assert updater.available is not None

    def offline(_url):
        raise manifest.ManifestError("Cannot fetch")

    monkeypatch.setattr(manifest, "fetch_manifest", offline)
    updater.check("https://x/manifest.json")
    assert updater.available is not None
    assert updater.check_error == "Cannot fetch"


def test_background_check_is_due_after_the_interval(tmp_path):
    from datetime import UTC, datetime, timedelta

    from caelum.main import _check_due

    updater = Updater(releases.ReleaseLayout(tmp_path), request_restart=lambda: None)
    assert _check_due(updater, 24)
    updater.checked_at = (datetime.now(UTC) - timedelta(hours=1)).isoformat(timespec="seconds")
    assert not _check_due(updater, 24)
    assert _check_due(updater, 0.5)
