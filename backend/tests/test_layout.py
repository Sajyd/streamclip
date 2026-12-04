from app.models.enums import ContentCategory
from app.services.layout import layout_mode_for
from app.services.spike_signals import _parse_camera


def test_gaming_uses_dual_when_camera_detected() -> None:
    assert layout_mode_for(ContentCategory.GAMING, camera_detected=True) == "dual"
    assert layout_mode_for("gaming", camera_detected=False) == "full"


def test_podcast_uses_focus() -> None:
    assert layout_mode_for(ContentCategory.PODCAST, camera_detected=True) == "focus"
    assert layout_mode_for(ContentCategory.INTERVIEW, camera_detected=False) == "full"


def test_irl_prefers_full_without_camera() -> None:
    assert layout_mode_for(ContentCategory.IRL, camera_detected=False) == "full"
    assert layout_mode_for(ContentCategory.IRL, camera_detected=True) == "focus"


def test_parse_camera_rejects_prompt_echo_coords() -> None:
    # Schema samples Luna used to copy into dual-crop (gameplay in cam pane).
    assert _parse_camera({"detected": True, "x": 1400, "y": 480})["detected"] is False
    assert _parse_camera({"detected": True, "x": 1, "y": 1})["detected"] is False
    assert _parse_camera({"detected": True, "x": 1680, "y": 160}) == {
        "detected": True,
        "x": 1680,
        "y": 160,
    }
