import type { FC } from "react";
import { Composition } from "remotion";
import { getVideoMetadata } from "@remotion/media-utils";

import { COMPOSITION, ViralHighlight, type ViralHighlightProps } from "./ViralHighlight";

const defaultProps: ViralHighlightProps = {
  src: "",
  relativeStartMs: 0,
  relativeEndMs: 1000,
  words: [],
  camera: { detected: false, x: 960, y: 200 },
  title: "",
  layoutMode: "full",
  gameplayFit: "height",
  showWatermark: false,
  font: "komika",
  captionColor: "#FFFFFF",
  highlightColor: "#FFE566",
  captionAnimation: "scale",
  captionPosition: "center",
  gameplayScale: 1,
  gameplayOffsetX: 0,
  gameplayOffsetY: 0,
  cameraScale: 1,
  cameraOffsetX: 0,
  cameraOffsetY: 0,
};

async function playableWindowMs(props: ViralHighlightProps): Promise<number> {
  const requested = Math.max(1000, props.relativeEndMs - props.relativeStartMs);
  if (!props.src) {
    return requested;
  }
  try {
    const meta = await getVideoMetadata(props.src);
    const mediaMs = Math.floor(meta.durationInSeconds * 1000);
    // Past EOF Remotion holds the last frame and Audio goes silent.
    return Math.max(1000, Math.min(requested, mediaMs - props.relativeStartMs));
  } catch {
    return requested;
  }
}

/** Entry composition for the deployed Remotion renderer. */
export const RemotionRoot: FC = () => {
  return (
    <Composition
      id={COMPOSITION.id}
      component={ViralHighlight}
      durationInFrames={COMPOSITION.fps}
      fps={COMPOSITION.fps}
      width={COMPOSITION.width}
      height={COMPOSITION.height}
      defaultProps={defaultProps}
      calculateMetadata={async ({ props }) => {
        const ms = await playableWindowMs(props);
        return {
          durationInFrames: Math.max(1, Math.round((ms / 1000) * COMPOSITION.fps)),
          props: {
            ...props,
            relativeEndMs: props.relativeStartMs + ms,
          },
        };
      }}
    />
  );
};
