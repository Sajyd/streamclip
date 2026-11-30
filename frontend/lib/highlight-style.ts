import type { HighlightStyle } from "@/types/api";
import type {
  CaptionAnimation,
  CaptionFont,
  CaptionPosition,
  GameplayFit,
  ViralHighlightProps,
} from "@/remotion/ViralHighlight";

export const DEFAULT_HIGHLIGHT_STYLE: HighlightStyle = {
  font: "komika",
  caption_color: "#FFFFFF",
  highlight_color: "#FFE566",
  caption_animation: "scale",
  caption_position: "center",
  gameplay_fit: "height",
  gameplay_scale: 1,
  gameplay_offset_x: 0,
  gameplay_offset_y: 0,
  camera_scale: 1,
  camera_offset_x: 0,
  camera_offset_y: 0,
};

const STORAGE_PREFIX = "streamclip.highlightStyle.v1";

export function styleStorageKey(liveId?: string | null): string {
  return liveId ? `${STORAGE_PREFIX}.live.${liveId}` : `${STORAGE_PREFIX}.global`;
}

export function loadHighlightStyle(liveId?: string | null): HighlightStyle {
  if (typeof window === "undefined") return DEFAULT_HIGHLIGHT_STYLE;
  try {
    const raw =
      window.localStorage.getItem(styleStorageKey(liveId)) ??
      (liveId ? window.localStorage.getItem(styleStorageKey(null)) : null);
    if (!raw) return DEFAULT_HIGHLIGHT_STYLE;
    const parsed = JSON.parse(raw) as Partial<HighlightStyle>;
    return { ...DEFAULT_HIGHLIGHT_STYLE, ...parsed };
  } catch {
    return DEFAULT_HIGHLIGHT_STYLE;
  }
}

export function saveHighlightStyle(style: HighlightStyle, liveId?: string | null): void {
  if (typeof window === "undefined") return;
  window.localStorage.setItem(styleStorageKey(liveId), JSON.stringify(style));
}

export function styleToPlayerProps(style: HighlightStyle): Partial<ViralHighlightProps> {
  return {
    font: style.font as CaptionFont,
    captionColor: style.caption_color,
    highlightColor: style.highlight_color,
    captionAnimation: style.caption_animation as CaptionAnimation,
    captionPosition: style.caption_position as CaptionPosition,
    gameplayFit: style.gameplay_fit as GameplayFit,
    gameplayScale: style.gameplay_scale,
    gameplayOffsetX: style.gameplay_offset_x,
    gameplayOffsetY: style.gameplay_offset_y,
    cameraScale: style.camera_scale,
    cameraOffsetX: style.camera_offset_x,
    cameraOffsetY: style.camera_offset_y,
  };
}
