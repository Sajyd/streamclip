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

export const HIGHLIGHT_DEFAULT_STYLE_EVENT = "streamclip-default-style";

function highlightStorageKey(highlightId: string): string {
  return `${STORAGE_PREFIX}.hl.${highlightId}`;
}

function defaultStorageKey(liveId?: string | null): string {
  return liveId ? `${STORAGE_PREFIX}.live.${liveId}` : `${STORAGE_PREFIX}.global`;
}

function readStyle(key: string): HighlightStyle | null {
  if (typeof window === "undefined") return null;
  try {
    const raw = window.localStorage.getItem(key);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<HighlightStyle>;
    return { ...DEFAULT_HIGHLIGHT_STYLE, ...parsed };
  } catch {
    return null;
  }
}

function writeStyle(key: string, style: HighlightStyle): void {
  if (typeof window === "undefined") return;
  window.localStorage.setItem(key, JSON.stringify(style));
}

/** Default style for new highlights (live-scoped, then global). */
export function loadDefaultHighlightStyle(liveId?: string | null): HighlightStyle {
  return (
    (liveId ? readStyle(defaultStorageKey(liveId)) : null) ??
    readStyle(defaultStorageKey(null)) ??
    DEFAULT_HIGHLIGHT_STYLE
  );
}

export function saveDefaultHighlightStyle(
  style: HighlightStyle,
  liveId?: string | null,
): void {
  writeStyle(defaultStorageKey(liveId), style);
  if (liveId) {
    // Also refresh the global fallback so highlights outside this live inherit it.
    writeStyle(defaultStorageKey(null), style);
  }
  if (typeof window !== "undefined") {
    window.dispatchEvent(new Event(HIGHLIGHT_DEFAULT_STYLE_EVENT));
  }
}

/** Per-highlight style, falling back to the saved default. */
export function loadHighlightStyle(
  highlightId: string,
  liveId?: string | null,
): HighlightStyle {
  return readStyle(highlightStorageKey(highlightId)) ?? loadDefaultHighlightStyle(liveId);
}

export function saveHighlightStyle(style: HighlightStyle, highlightId: string): void {
  writeStyle(highlightStorageKey(highlightId), style);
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
