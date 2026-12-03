"""Map content category → Remotion vertical layout mode."""

from __future__ import annotations

from app.models.enums import ContentCategory

# dual  = gameplay + facecam panes (gaming / just chatting)
# focus = single tight crop on speaker (podcast / interview)
# full  = full-frame cover (IRL / events / no camera)
LayoutMode = str


def layout_mode_for(
    category: ContentCategory | str | None,
    *,
    camera_detected: bool,
) -> LayoutMode:
    raw = category.value if isinstance(category, ContentCategory) else (category or "")
    try:
        cat = ContentCategory(raw) if raw else None
    except ValueError:
        cat = None

    if cat in {
        ContentCategory.PODCAST,
        ContentCategory.INTERVIEW,
        ContentCategory.CONFERENCE,
    }:
        return "focus" if camera_detected else "full"

    if cat in {ContentCategory.IRL, ContentCategory.EVENT, ContentCategory.MUSIC}:
        # Prefer the whole scene; only zoom if Luna found a clear subject.
        return "focus" if camera_detected else "full"

    if cat in {
        ContentCategory.GAMING,
        ContentCategory.JUST_CHATTING,
        ContentCategory.OTHER,
        None,
    }:
        return "dual" if camera_detected else "full"

    return "dual" if camera_detected else "full"
