"use client";

import type { CSSProperties, FC } from "react";
import { useLayoutEffect } from "react";
import {
  AbsoluteFill,
  Audio,
  OffthreadVideo,
  Sequence,
  useCurrentFrame,
  useVideoConfig,
} from "remotion";

import {
  BEBAS_FAMILY,
  KOMIKA_FAMILY,
  MONTSERRAT_FAMILY,
  waitForCaptionFonts,
} from "./load-caption-fonts";

export type CaptionWord = {
  text: string;
  start_ms: number;
  end_ms: number;
};

export type CameraFocus = {
  detected: boolean;
  x: number;
  y: number;
};

export type GameplayFit = "height" | "width";
export type LayoutMode = "dual" | "focus" | "full";
export type CaptionFont = "komika" | "impact" | "montserrat" | "bebas" | "system";
export type CaptionAnimation = "none" | "scale" | "bounce" | "fade";
export type CaptionPosition = "center" | "top" | "bottom";

export type ViralHighlightProps = {
  src: string;
  relativeStartMs: number;
  relativeEndMs: number;
  words: CaptionWord[];
  camera: CameraFocus;
  title: string;
  /**
   * Vertical framing:
   * - dual: gameplay + facecam (gaming)
   * - focus: tight crop on speaker (podcast / interview)
   * - full: cover the 9:16 frame (IRL / no cam)
   */
  layoutMode?: LayoutMode;
  /** How the gameplay pane is scaled. Height keeps the frame from cropping top and bottom. */
  gameplayFit?: GameplayFit;
  /** Free accounts only — paid plans render without watermark. */
  showWatermark?: boolean;
  /**
   * Full-frame blurred copy behind the crop. Exports keep it.
   * The in-browser player turns it off: that layer decodes the whole frame
   * again and blurs it at 1080×1920, which is what makes the tab stall.
   */
  blurBackdrop?: boolean;
  font?: CaptionFont;
  captionColor?: string;
  highlightColor?: string;
  captionAnimation?: CaptionAnimation;
  captionPosition?: CaptionPosition;
  gameplayScale?: number;
  gameplayOffsetX?: number;
  gameplayOffsetY?: number;
  cameraScale?: number;
  cameraOffsetX?: number;
  cameraOffsetY?: number;
};

const W = 1080;
const H = 1920;
const SOURCE_W = 1920;
const SOURCE_H = 1080;

const FONT_STACK: Record<CaptionFont, string> = {
  komika: `"${KOMIKA_FAMILY}", Impact, Haettenschweiler, sans-serif`,
  impact: 'Impact, Haettenschweiler, "Arial Black", sans-serif',
  montserrat: `"${MONTSERRAT_FAMILY}", "Segoe UI", Helvetica, Arial, sans-serif`,
  bebas: `"${BEBAS_FAMILY}", "Arial Narrow", Impact, sans-serif`,
  system: 'system-ui, -apple-system, "Segoe UI", sans-serif',
};

const CAPTION_SIZE = 60;
const CAPTION_STROKE = 16;
const CAPTION_WORDS_PER_PAGE = 5;
/** Keep the spoken word lit briefly after its end so tiny ASR gaps do not flicker. */
const CAPTION_HOLD_MS = 280;
/** Horizontal padding on the caption overlay (must match layout width math). */
const CAPTION_PAD_X = 48;
const CAPTION_MAX_WIDTH = W - CAPTION_PAD_X * 2;

const WATERMARK_HOLD_SEC = 2.8;

type WatermarkSlot = "left" | "middle" | "right";

/** Index of the word whose timing window covers timeMs, or -1 when silent. */
function spokenIndex(words: CaptionWord[], timeMs: number): number {
  let current = -1;
  for (let i = 0; i < words.length; i++) {
    const word = words[i]!;
    if (word.start_ms <= timeMs && timeMs < word.end_ms + CAPTION_HOLD_MS) {
      current = i;
    }
  }
  return current;
}

/**
 * True when consecutive words are close enough that captions stay continuous
 * (no blank between them). A larger gap means a new sentence / beat.
 */
function wordsAreClose(prev: CaptionWord, next: CaptionWord): boolean {
  return next.start_ms - prev.end_ms <= CAPTION_HOLD_MS;
}

/**
 * Karaoke page only while a word is in timing; blank otherwise.
 * Pages stay within one close-timing run so a later word after a silence
 * gap is not shown until its own timing window.
 */
function captionPage(words: CaptionWord[], timeMs: number): CaptionWord[] {
  if (!words.length) return [];
  const idx = spokenIndex(words, timeMs);
  if (idx < 0) return [];

  let start = idx;
  while (start > 0 && wordsAreClose(words[start - 1]!, words[start]!)) {
    start -= 1;
  }
  let end = idx;
  while (end < words.length - 1 && wordsAreClose(words[end]!, words[end + 1]!)) {
    end += 1;
  }

  const offset = idx - start;
  const page = Math.floor(offset / CAPTION_WORDS_PER_PAGE);
  const pageStart = start + page * CAPTION_WORDS_PER_PAGE;
  const pageEnd = Math.min(pageStart + CAPTION_WORDS_PER_PAGE, end + 1);
  return words.slice(pageStart, pageEnd);
}

function isActiveWord(word: CaptionWord, timeMs: number): boolean {
  return word.start_ms <= timeMs && timeMs < word.end_ms + CAPTION_HOLD_MS;
}

/** Inner size of each pane inside the 1080×1920 frame (padding 8, gap 8). */
function paneBox(dual: boolean, which: "game" | "cam"): { w: number; h: number } {
  if (!dual) return { w: W, h: H };
  const innerH = H - 16 - 8;
  const innerW = W - 16;
  const h = (innerH * (which === "game" ? 1.15 : 0.85)) / 2;
  return { w: innerW, h };
}

/** Crop around the detected facecam so that window fills the lower pane. */
const CAM_CROP_W = 480;
/** Wider crop for podcast / interview single-subject framing. */
const FOCUS_CROP_W = 720;

export function cameraFrame(
  camera: CameraFocus,
  scale = 1,
  offsetX = 0,
  offsetY = 0,
  dual = true,
  cropWidth = CAM_CROP_W,
): CSSProperties {
  const pane = dual ? paneBox(true, "cam") : { w: W, h: H };
  const aspect = pane.w / pane.h;
  let cropW = cropWidth / Math.max(0.6, Math.min(1.8, scale));
  let cropH = cropW / aspect;
  if (cropH > SOURCE_H) {
    cropH = SOURCE_H;
    cropW = cropH * aspect;
  }
  const shiftX = (offsetX / 100) * SOURCE_W;
  const shiftY = (offsetY / 100) * SOURCE_H;
  const left = Math.max(0, Math.min(SOURCE_W - cropW, camera.x - cropW / 2 + shiftX));
  const top = Math.max(0, Math.min(SOURCE_H - cropH, camera.y - cropH / 2 + shiftY));
  return {
    position: "absolute",
    width: `${(SOURCE_W / cropW) * 100}%`,
    height: `${(SOURCE_H / cropH) * 100}%`,
    left: `${-(left / cropW) * 100}%`,
    top: `${-(top / cropH) * 100}%`,
    objectFit: "fill",
    maxWidth: "none",
    maxHeight: "none",
  };
}

function fullCoverStyle(
  scale = 1,
  offsetX = 0,
  offsetY = 0,
): CSSProperties {
  const base = Math.max(W / SOURCE_W, H / SOURCE_H);
  const finalScale = base * Math.max(0.6, Math.min(1.8, scale));
  return {
    position: "absolute",
    left: "50%",
    top: "50%",
    width: SOURCE_W * finalScale,
    height: SOURCE_H * finalScale,
    transform: `translate(calc(-50% + ${offsetX}%), calc(-50% + ${offsetY}%))`,
    objectFit: "cover",
    maxWidth: "none",
    maxHeight: "none",
  };
}

function gameplayStyle(
  fit: GameplayFit,
  dual: boolean,
  scale = 1,
  offsetX = 0,
  offsetY = 0,
): CSSProperties {
  const pane = paneBox(dual, "game");
  const base = fit === "height" ? pane.h / SOURCE_H : pane.w / SOURCE_W;
  const finalScale = base * Math.max(0.6, Math.min(1.8, scale));
  return {
    position: "absolute",
    left: "50%",
    top: "50%",
    width: SOURCE_W * finalScale,
    height: SOURCE_H * finalScale,
    transform: `translate(calc(-50% + ${offsetX}%), calc(-50% + ${offsetY}%))`,
    objectFit: "contain",
    maxWidth: "none",
    maxHeight: "none",
  };
}

function captionLayout(position: CaptionPosition): CSSProperties {
  // Stretch full width so flex-wrap breaks lines the same in Player and Lambda.
  // Center/top/bottom only control vertical placement.
  if (position === "top") {
    return {
      justifyContent: "flex-start",
      alignItems: "stretch",
      paddingTop: 120,
    };
  }
  if (position === "bottom") {
    return {
      justifyContent: "flex-end",
      alignItems: "stretch",
      paddingBottom: 160,
    };
  }
  return { justifyContent: "center", alignItems: "stretch" };
}

function activeWordStyle(
  animation: CaptionAnimation,
  frame: number,
  fps: number,
  active: boolean,
): CSSProperties {
  if (!active || animation === "none") {
    return { transform: "scale(1)", opacity: active ? 1 : 0.92 };
  }
  if (animation === "fade") {
    const pulse = 0.75 + 0.25 * Math.abs(Math.sin((frame / fps) * Math.PI * 2));
    return { transform: "scale(1)", opacity: pulse };
  }
  if (animation === "bounce") {
    const bounce = 1 + 0.12 * Math.abs(Math.sin((frame / fps) * Math.PI * 4));
    return { transform: `scale(${bounce})`, opacity: 1 };
  }
  return { transform: "scale(1.06)", opacity: 1 };
}

/** Deterministic pseudo-random in [0, 1) from integer seed. */
function hash01(n: number): number {
  const x = Math.sin(n * 12.9898 + 78.233) * 43758.5453;
  return x - Math.floor(x);
}

/**
 * Pick a watermark slot for each hold window — hard cuts only, no interpolation.
 * left (haut gauche) → middle → right, order shuffled per window.
 */
function watermarkSlot(frame: number, fps: number, seed: number): WatermarkSlot {
  const holdFrames = Math.max(1, Math.round(WATERMARK_HOLD_SEC * fps));
  const windowIndex = Math.floor(frame / holdFrames);
  const slots: WatermarkSlot[] = ["left", "middle", "right"];
  const a = Math.floor(hash01(seed + windowIndex * 17) * 3);
  const b = Math.floor(hash01(seed + windowIndex * 31 + 1) * 2);
  const order = [...slots];
  const t0 = order[a]!;
  order[a] = order[0]!;
  order[0] = t0;
  const t1 = order[1 + b]!;
  order[1 + b] = order[1]!;
  order[1] = t1;
  return order[0]!;
}

function watermarkStyle(slot: WatermarkSlot): CSSProperties {
  const base: CSSProperties = {
    position: "absolute",
    top: 56,
    zIndex: 20,
    display: "flex",
    alignItems: "center",
    gap: 10,
    padding: "10px 14px",
    borderRadius: 14,
    backgroundColor: "rgba(1, 0, 20, 0.55)",
    border: "1px solid rgba(255,255,255,0.14)",
    transition: "none",
  };
  if (slot === "left") {
    return { ...base, left: 40, right: "auto", transform: "none" };
  }
  if (slot === "right") {
    return { ...base, left: "auto", right: 40, transform: "none" };
  }
  return { ...base, left: "50%", right: "auto", transform: "translateX(-50%)" };
}

function StreamclipWatermark({ frame, fps, seed }: { frame: number; fps: number; seed: number }) {
  const slot = watermarkSlot(frame, fps, seed);
  return (
    <div style={watermarkStyle(slot)}>
      <svg width={28} height={28} viewBox="0 0 32 32" aria-hidden>
        <defs>
          <linearGradient id="sc-wm-grad" x1="0" y1="0" x2="1" y2="1">
            <stop offset="0" stopColor="#0021f3" />
            <stop offset="1" stopColor="#0013de" />
          </linearGradient>
        </defs>
        <rect x="8" y="2" width="16" height="28" rx="5" fill="url(#sc-wm-grad)" />
        <path d="M14 11.5v9l7-4.5z" fill="#010014" />
      </svg>
      <span
        style={{
          color: "#fff",
          fontSize: 22,
          fontWeight: 700,
          letterSpacing: "0.04em",
          fontFamily: "system-ui, sans-serif",
          textTransform: "uppercase",
        }}
      >
        streamclip
      </span>
    </div>
  );
}

export const ViralHighlight: FC<ViralHighlightProps> = ({
  src,
  relativeStartMs,
  relativeEndMs,
  words,
  camera,
  title,
  layoutMode,
  gameplayFit = "height",
  showWatermark = false,
  blurBackdrop = true,
  font = "komika",
  captionColor = "#FFFFFF",
  highlightColor = "#FFE566",
  captionAnimation = "scale",
  captionPosition = "center",
  gameplayScale = 1,
  gameplayOffsetX = 0,
  gameplayOffsetY = 0,
  cameraScale = 1,
  cameraOffsetX = 0,
  cameraOffsetY = 0,
}) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();

  useLayoutEffect(() => waitForCaptionFonts(), []);

  // Lock caption clock to the same rounded frame the video seeks to.
  const startFrom = Math.round((relativeStartMs / 1000) * fps);
  const endAt = Math.round((relativeEndMs / 1000) * fps);
  const timeMs = ((startFrom + frame) / fps) * 1000;
  const captions = captionPage(words, timeMs);
  const resolvedLayout: LayoutMode =
    layoutMode ?? (camera?.detected ? "dual" : "full");
  const dual = resolvedLayout === "dual";
  const focus = resolvedLayout === "focus";
  const durationFrames = Math.max(1, endAt - startFrom);
  const watermarkSeed = title.length * 97 + Math.round(relativeStartMs);

  return (
    <AbsoluteFill style={{ backgroundColor: "#010014", overflow: "hidden" }}>
      {blurBackdrop ? (
        <OffthreadVideo
          src={src}
          startFrom={startFrom}
          endAt={endAt}
          muted
          pauseWhenBuffering
          style={{
            position: "absolute",
            inset: 0,
            width: "100%",
            height: "100%",
            objectFit: "cover",
            filter: "blur(48px)",
            transform: "scale(1.15)",
          }}
        />
      ) : null}
      <Sequence from={0} durationInFrames={durationFrames}>
        {focus ? (
          <AbsoluteFill style={{ overflow: "hidden" }}>
            <OffthreadVideo
              src={src}
              startFrom={startFrom}
              endAt={endAt}
              muted
              pauseWhenBuffering
              style={cameraFrame(
                camera?.detected ? camera : { detected: true, x: 960, y: 540 },
                cameraScale,
                cameraOffsetX,
                cameraOffsetY,
                false,
                FOCUS_CROP_W,
              )}
            />
          </AbsoluteFill>
        ) : (
          <AbsoluteFill
            style={{
              display: "flex",
              flexDirection: "column",
              gap: dual ? 8 : 0,
              padding: dual ? 8 : 0,
            }}
          >
            <div
              style={{
                flex: dual ? 1.15 : 1,
                position: "relative",
                minHeight: 0,
                overflow: "hidden",
                borderRadius: dual ? 16 : 0,
              }}
            >
              <OffthreadVideo
                src={src}
                startFrom={startFrom}
                endAt={endAt}
                muted
                pauseWhenBuffering
                style={
                  dual
                    ? gameplayStyle(
                        gameplayFit,
                        dual,
                        gameplayScale,
                        gameplayOffsetX,
                        gameplayOffsetY,
                      )
                    : fullCoverStyle(gameplayScale, gameplayOffsetX, gameplayOffsetY)
                }
              />
            </div>
            {dual ? (
              <div
                style={{
                  flex: 0.85,
                  position: "relative",
                  minHeight: 0,
                  overflow: "hidden",
                  borderRadius: 16,
                }}
              >
                <OffthreadVideo
                  src={src}
                  startFrom={startFrom}
                  endAt={endAt}
                  muted
                  pauseWhenBuffering
                  style={cameraFrame(camera, cameraScale, cameraOffsetX, cameraOffsetY)}
                />
              </div>
            ) : null}
          </AbsoluteFill>
        )}
        {/* OffthreadVideo is frame-accurate but silent — keep one audio track. */}
        <Audio src={src} startFrom={startFrom} endAt={endAt} pauseWhenBuffering />
      </Sequence>

      {showWatermark ? <StreamclipWatermark frame={frame} fps={fps} seed={watermarkSeed} /> : null}

      {captions.length > 0 ? (
        <AbsoluteFill
          style={{
            ...captionLayout(captionPosition),
            paddingLeft: CAPTION_PAD_X,
            paddingRight: CAPTION_PAD_X,
            pointerEvents: "none",
            zIndex: 10,
          }}
        >
          <div
            style={{
              width: CAPTION_MAX_WIDTH,
              maxWidth: CAPTION_MAX_WIDTH,
              alignSelf: "center",
              fontSize: CAPTION_SIZE,
              fontWeight: 700,
              lineHeight: 1.2,
              textAlign: "center",
              fontFamily: FONT_STACK[font] ?? FONT_STACK.komika,
              letterSpacing: "0.01em",
              display: "flex",
              flexWrap: "wrap",
              justifyContent: "center",
              alignContent: "center",
              columnGap: "0.28em",
              rowGap: "0.12em",
            }}
          >
            {captions.map((word, index) => {
              const active = isActiveWord(word, timeMs);
              return (
                <span
                  key={`${word.start_ms}-${index}-${word.text}`}
                  style={{
                    color: active ? highlightColor : captionColor,
                    WebkitTextStroke: `${CAPTION_STROKE}px #000`,
                    paintOrder: "stroke fill",
                    display: "inline-block",
                    ...activeWordStyle(captionAnimation, frame, fps, active),
                  }}
                >
                  {word.text}
                </span>
              );
            })}
          </div>
        </AbsoluteFill>
      ) : null}
    </AbsoluteFill>
  );
};

export const COMPOSITION = {
  id: "ViralHighlight",
  width: W,
  height: H,
  fps: 30,
};
