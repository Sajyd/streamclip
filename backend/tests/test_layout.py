from app.models.enums import ContentCategory
from app.services.layout import layout_mode_for


def test_gaming_uses_dual_when_camera_detected() -> None:
    assert layout_mode_for(ContentCategory.GAMING, camera_detected=True) == "dual"
    assert layout_mode_for("gaming", camera_detected=False) == "full"


def test_podcast_uses_focus() -> None:
    assert layout_mode_for(ContentCategory.PODCAST, camera_detected=True) == "focus"
    assert layout_mode_for(ContentCategory.INTERVIEW, camera_detected=False) == "full"


def test_irl_prefers_full_without_camera() -> None:
    assert layout_mode_for(ContentCategory.IRL, camera_detected=False) == "full"
    assert layout_mode_for(ContentCategory.IRL, camera_detected=True) == "focus"
