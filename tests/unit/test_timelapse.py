from __future__ import annotations

from datetime import UTC, datetime

from caelum.config.schema import AppConfig, PluginConfig
from caelum.derivatives.base import PeriodWindow
from caelum.derivatives.timelapse import TimelapseWorker, _resolve_frame_paths
from caelum.storage import paths


def _touch(path, content: bytes = b"x") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)


def test_resolve_frame_paths_filters_to_window(tmp_path):
    start = datetime(2026, 9, 20, 18, 0, tzinfo=UTC)
    end = datetime(2026, 9, 20, 20, 0, tzinfo=UTC)
    inside = datetime(2026, 9, 20, 19, 0, tzinfo=UTC)
    before = datetime(2026, 9, 20, 17, 0, tzinfo=UTC)
    after = datetime(2026, 9, 20, 21, 0, tzinfo=UTC)

    for when in (inside, before, after):
        _touch(paths.thumbnail_path(tmp_path, when))

    result = _resolve_frame_paths(tmp_path, start, end)

    assert result == [paths.thumbnail_path(tmp_path, inside)]


def test_resolve_frame_paths_prefers_raw_over_thumbnail(tmp_path):
    start = datetime(2026, 9, 20, 18, 0, tzinfo=UTC)
    end = datetime(2026, 9, 20, 20, 0, tzinfo=UTC)
    when = datetime(2026, 9, 20, 19, 0, tzinfo=UTC)

    fits = paths.raw_path(tmp_path, when).with_suffix(".fits")  # a legacy raw cv2/astropy can decode
    _touch(paths.thumbnail_path(tmp_path, when))
    _touch(fits)

    result = _resolve_frame_paths(tmp_path, start, end)

    assert result == [fits]


def test_resolve_frame_paths_uses_the_thumbnail_for_dng_raws(tmp_path):
    start = datetime(2026, 9, 20, 18, 0, tzinfo=UTC)
    end = datetime(2026, 9, 20, 20, 0, tzinfo=UTC)
    when = datetime(2026, 9, 20, 19, 0, tzinfo=UTC)

    _touch(paths.thumbnail_path(tmp_path, when))
    _touch(paths.raw_path(tmp_path, when))  # .dng: undebayered, not decodable by cv2

    assert _resolve_frame_paths(tmp_path, start, end) == [paths.thumbnail_path(tmp_path, when)]


def test_resolve_frame_paths_spans_a_window_crossing_midnight(tmp_path):
    start = datetime(2026, 9, 20, 23, 0, tzinfo=UTC)
    end = datetime(2026, 9, 21, 1, 0, tzinfo=UTC)
    before_midnight = datetime(2026, 9, 20, 23, 30, tzinfo=UTC)
    after_midnight = datetime(2026, 9, 21, 0, 30, tzinfo=UTC)

    _touch(paths.thumbnail_path(tmp_path, before_midnight))
    _touch(paths.thumbnail_path(tmp_path, after_midnight))

    result = _resolve_frame_paths(tmp_path, start, end)

    assert set(result) == {
        paths.thumbnail_path(tmp_path, before_midnight),
        paths.thumbnail_path(tmp_path, after_midnight),
    }


def test_resolve_frame_paths_ignores_json_sidecars(tmp_path):
    start = datetime(2026, 9, 20, 18, 0, tzinfo=UTC)
    end = datetime(2026, 9, 20, 20, 0, tzinfo=UTC)
    when = datetime(2026, 9, 20, 19, 0, tzinfo=UTC)

    thumb = paths.thumbnail_path(tmp_path, when)
    _touch(thumb)
    paths.sidecar_path(thumb).write_text("{}")

    result = _resolve_frame_paths(tmp_path, start, end)

    assert result == [thumb]


def test_build_skips_encoding_below_min_frames(tmp_path):
    worker = TimelapseWorker({"min_frames": 5})
    worker.data_dir = tmp_path

    start = datetime(2026, 9, 20, 18, 0, tzinfo=UTC)
    end = datetime(2026, 9, 20, 20, 0, tzinfo=UTC)
    _touch(paths.thumbnail_path(tmp_path, start + (end - start) / 2))  # only 1 frame, min_frames=5

    window = PeriodWindow(period="night", start_at=start, end_at=end)
    result = worker._build(window, kind="night")

    assert result == []


def test_frames_reach_the_encoder_one_at_a_time(tmp_path, monkeypatch):
    """A night is thousands of frames — gigabytes once decoded. Each one is
    decoded only when the encoder asks for it and handed over before the
    next, never collected into a list first."""
    import numpy as np

    from caelum.derivatives import timelapse

    start = datetime(2026, 9, 20, 18, 0, tzinfo=UTC)
    end = datetime(2026, 9, 20, 20, 0, tzinfo=UTC)
    for minute in range(6):
        _touch(paths.thumbnail_path(tmp_path, start.replace(minute=minute)))

    decoded: list[str] = []

    def fake_load(path):
        decoded.append(path.name)
        # One unreadable file drops out of the sequence without ending it.
        return None if len(decoded) == 3 else np.zeros((4, 6, 3), dtype=np.uint8)

    decoded_when_asked: list[int] = []

    def fake_encode(frames, fps, out_path, tmp_root):
        assert iter(frames) is frames, "a sequence was passed — every frame is already in memory"
        assert decoded == [], "frames were decoded before the encoder asked for any"
        for _ in frames:
            decoded_when_asked.append(len(decoded))
        return out_path

    monkeypatch.setattr(timelapse, "_load_frame_bgr", fake_load)
    monkeypatch.setattr(timelapse, "encode_timelapse", fake_encode)

    worker = TimelapseWorker({"min_frames": 5})
    worker.data_dir = tmp_path
    (derivative,) = worker._build(PeriodWindow(period="night", start_at=start, end_at=end), kind="night")

    assert decoded_when_asked == [1, 2, 4, 5, 6]
    assert derivative.metadata["frame_count"] == 5


class _StubConfigManager:
    def __init__(self, config: AppConfig) -> None:
        self.current = config


def test_current_overlay_elements_reads_live_config_not_a_cached_copy():
    worker = TimelapseWorker({})
    config = AppConfig()
    config.plugins["overlay"] = PluginConfig(
        enabled=True,
        order=30,
        settings={"templates": [{"name": "Default", "elements": [{"id": "m1", "kind": "mask", "x": 0, "y": 0}]}]},
    )
    stub = _StubConfigManager(config)
    worker.config_manager = stub

    first = worker._current_overlay_elements()
    assert first is not None
    assert len(first) == 1

    # Mutate the stub's live config in place — simulates an admin editing
    # the overlay template between two timelapse generations without the
    # worker being reconstructed.
    config.plugins["overlay"] = PluginConfig(
        enabled=True, order=30, settings={"templates": [], "active_template": None}
    )
    second = worker._current_overlay_elements()
    assert second == []


def test_current_overlay_elements_is_none_when_overlay_plugin_disabled():
    worker = TimelapseWorker({})
    config = AppConfig()
    config.plugins["overlay"] = PluginConfig(enabled=False, order=30, settings={})
    worker.config_manager = _StubConfigManager(config)

    assert worker._current_overlay_elements() is None


def test_current_overlay_elements_is_none_without_config_manager():
    worker = TimelapseWorker({})
    assert worker.config_manager is None
    assert worker._current_overlay_elements() is None
