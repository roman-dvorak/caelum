from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime

import pytest

from caelum.config.schema import AppConfig, LocationConfig, site_timezone
from caelum.derivatives.overlay import ASTROMETERS_LOGO, OverlaySettings, OverlayWorker
from tests.factories import make_processed_frame


def test_mask_and_label_elements_are_built_with_interpolated_text():
    label_template = "Sky: {sky_state.period} / {exposure_us}us"
    worker = OverlayWorker(
        {
            "elements": [
                {"id": "m1", "kind": "mask", "x": 0.1, "y": 0.1, "w": 0.2, "h": 0.2, "color": "#112233"},
                {"id": "l1", "kind": "label", "x": 0.5, "y": 0.9, "template": label_template},
            ]
        }
    )
    frame = make_processed_frame()
    elements = worker.provide_overlay_elements(frame)

    mask = next(e for e in elements if e.type == "mask")
    assert mask.payload == {"x": 0.1, "y": 0.1, "w": 0.2, "h": 0.2, "color": "#112233", "opacity": 1.0}

    label = next(e for e in elements if e.type == "custom_label")
    assert label.payload["text"] == "Sky: night / 1000000us"


def test_bad_label_template_falls_back_to_raw_template_instead_of_crashing():
    element = {"id": "l1", "kind": "label", "x": 0.5, "y": 0.5, "template": "{no_such_field}"}
    worker = OverlayWorker({"elements": [element]})
    frame = make_processed_frame()

    elements = worker.provide_overlay_elements(frame)

    assert elements[0].payload["text"] == "{no_such_field}"


def test_flat_elements_config_migrates_into_a_default_template():
    settings = OverlaySettings.model_validate(
        {"elements": [{"id": "m1", "kind": "mask", "x": 0.1, "y": 0.1, "w": 0.2, "h": 0.2}]}
    )

    assert settings.active_template == "Default"
    assert [t.name for t in settings.templates] == ["Default"]
    assert len(settings.active_elements()) == 1


def test_only_the_active_template_is_rendered():
    worker = OverlayWorker(
        {
            "templates": [
                {"name": "Night", "elements": [{"id": "n1", "kind": "mask", "x": 0.0, "y": 0.0, "w": 0.1, "h": 0.1}]},
                {"name": "Day", "elements": [{"id": "d1", "kind": "mask", "x": 0.5, "y": 0.5, "w": 0.1, "h": 0.1}]},
            ],
            "active_template": "Day",
        }
    )
    frame = make_processed_frame()

    elements = worker.provide_overlay_elements(frame)

    assert len(elements) == 1
    assert elements[0].payload["x"] == 0.5


def _render(template: str, **frame_kwargs) -> str:
    worker = OverlayWorker({"elements": [{"id": "l1", "kind": "label", "x": 0.0, "y": 0.0, "template": template}]})
    return worker.provide_overlay_elements(make_processed_frame(**frame_kwargs))[0].payload["text"]


def test_label_exposure_in_seconds_with_configurable_decimals():
    assert _render("{exposure_s:.2f}s") == "1.00s"
    assert _render("{exposure_s}") == "1.0"


def test_label_field_can_be_divided():
    assert _render("{exposure_us/1000:.1f} ms") == "1000.0 ms"
    assert _render("{exposure_us/1e6:.3f}") == "1.000"


def test_label_divide_by_zero_falls_back_to_raw_template():
    assert _render("{exposure_us/0}") == "{exposure_us/0}"


def test_label_datetime_with_strftime_format():
    captured_at = datetime(2026, 10, 3, 21, 5, 9, tzinfo=UTC)
    assert _render("{captured_at:%d.%m.%Y %H:%M:%S %Z}", captured_at=captured_at) == "03.10.2026 21:05:09 UTC"


def test_label_bare_datetime_stays_iso_8601():
    captured_at = datetime(2026, 10, 3, 21, 5, 9, tzinfo=UTC)
    assert _render("{captured_at}", captured_at=captured_at) == "2026-10-03T21:05:09+00:00"


def test_label_align_and_multiline_text_reach_the_payload():
    template = "Exp: {exposure_s:.1f}s\nSky: {sky_state.period}"
    worker = OverlayWorker(
        {"elements": [{"id": "l1", "kind": "label", "x": 0.0, "y": 0.0, "template": template, "align": "left"}]}
    )
    payload = worker.provide_overlay_elements(make_processed_frame())[0].payload
    assert payload["align"] == "left"
    assert payload["text"] == "Exp: 1.0s\nSky: night"


def test_label_align_defaults_to_center():
    payload = (
        OverlayWorker({"elements": [{"id": "l1", "kind": "label", "x": 0.0, "y": 0.0, "template": "x"}]})
        .provide_overlay_elements(make_processed_frame())[0]
        .payload
    )
    assert payload["align"] == "center"


def _with_provenance(**provenance):
    frame = make_processed_frame()
    return replace(frame, metadata=frame.metadata.model_copy(update={"provenance": provenance}))


def test_provenance_placeholders():
    frame = _with_provenance(caelum_version="0.4.0", camera_model="imx477", camera_name="Ondřejov")
    worker = OverlayWorker({"elements": [
        {"id": "l1", "kind": "label", "x": 0, "y": 0, "template": "{software} | {camera_model} | {camera_name}"},
    ]})
    assert worker.provide_overlay_elements(frame)[0].payload["text"] == "caelum 0.4.0 | imx477 | Ondřejov"


def test_provenance_placeholders_degrade_gracefully():
    assert _render("[{camera_model}][{camera_name}] {software}") == "[][] caelum"
    frame = _with_provenance(camera_backend="MockCameraBackend")
    worker = OverlayWorker({"elements": [{"id": "l1", "kind": "label", "x": 0, "y": 0, "template": "{camera_model}"}]})
    assert worker.provide_overlay_elements(frame)[0].payload["text"] == "MockCameraBackend"


def test_formatted_exposure_placeholder():
    assert _render("{exposure}") == "1.00s"


def test_default_settings_are_the_default_template():
    elements = OverlaySettings().active_elements()
    assert {e.id for e in elements} == {"time", "station", "logo", "software", "camera"}
    logo = next(e for e in elements if e.id == "logo")
    assert logo.asset == ASTROMETERS_LOGO


def test_the_old_shipped_empty_default_gets_the_default_template():
    old = {"templates": [{"name": "Default", "elements": []}], "active_template": "Default"}
    assert len(OverlaySettings.model_validate(old).active_elements()) == 5


def test_a_template_someone_edited_is_left_alone():
    edited = {"templates": [{"name": "Mine", "elements": []}], "active_template": "Mine"}
    assert OverlaySettings.model_validate(edited).active_elements() == []


class _SiteConfig:
    """Just enough of a `ConfigManager` for the worker to find the site's timezone."""

    def __init__(self, timezone: str) -> None:
        self.current = AppConfig(location=LocationConfig(timezone=timezone))


def test_label_local_time_is_the_sites_timezone_not_the_systems():
    template = "{captured_at:%H:%M:%S} UTC · {captured_at_local:%H:%M:%S %Z}"
    worker = OverlayWorker({"elements": [{"id": "l1", "kind": "label", "x": 0.0, "y": 0.0, "template": template}]})
    worker.config_manager = _SiteConfig("Europe/Prague")
    frame = make_processed_frame(captured_at=datetime(2026, 10, 3, 21, 5, 9, tzinfo=UTC))
    assert worker.provide_overlay_elements(frame)[0].payload["text"] == "21:05:09 UTC · 23:05:09 CEST"

    worker.config_manager = _SiteConfig("America/Santiago")
    assert worker.provide_overlay_elements(frame)[0].payload["text"] == "21:05:09 UTC · 18:05:09 -03"


def test_unknown_site_timezone_falls_back_to_utc():
    assert LocationConfig(timezone="Mars/Olympus").tzinfo is UTC
    with pytest.raises(ValueError, match="not a known IANA timezone"):
        site_timezone("Mars/Olympus")
