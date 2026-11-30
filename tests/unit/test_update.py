"""Release manifest selection and the boot guard's rollback."""

from __future__ import annotations

import os
import subprocess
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
    monkeypatch.setattr(releases, "_run", lambda cmd, _log: commands.append([str(c) for c in cmd]))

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
    monkeypatch.setattr(releases, "_run", lambda cmd, _log: commands.append([str(c) for c in cmd]))
    monkeypatch.setattr(
        releases.importlib.util, "find_spec", lambda name: object() if installed and name == "ids_peak" else None
    )

    releases.install_release(layout, tmp_path / "caelum.whl", lambda _m: None)

    pip = next(c for c in commands if c[0].endswith("/bin/pip"))
    assert pip[-1] == f"{tmp_path / 'caelum.whl'}{suffix}"


def test_the_ids_extra_names_the_bindings():
    names = [r.split(">")[0].split("=")[0].replace("-", "_") for r in releases.extra_requirements("ids")]
    assert names == ["ids_peak", "ids_peak_ipl"]
    assert releases.extra_requirements("no-such-extra") == []


def test_an_extra_is_installed_into_the_running_venv_with_its_pins(tmp_path, monkeypatch):
    venv = tmp_path / "releases" / "0.6.4" / "venv"
    (venv / "bin").mkdir(parents=True)
    (venv / "bin" / "pip").write_text("")
    (venv.parent / "constraints.txt").write_text("numpy==1.24.2\n")
    commands: list[list[str]] = []
    monkeypatch.setattr(releases.sys, "prefix", str(venv))
    monkeypatch.setattr(releases, "_run", lambda cmd, _log: commands.append([str(c) for c in cmd]))
    monkeypatch.setattr(releases, "extra_requirements", lambda _extra: ["ids_peak>=1.17", "ids_peak_ipl>=1.18"])

    releases.install_extra("ids", lambda _m: None)

    (pip,) = commands
    assert pip[:2] == [str(venv / "bin" / "pip"), "install"]
    assert pip[pip.index("-c") + 1] == str(venv.parent / "constraints.txt")
    assert pip[-2:] == ["ids_peak>=1.17", "ids_peak_ipl>=1.18"]

    # Nothing to install on an architecture the extra has no wheels for.
    monkeypatch.setattr(releases, "extra_requirements", lambda _extra: [])
    with pytest.raises(releases.UpdateError, match="architecture"):
        releases.install_extra("ids", lambda _m: None)
