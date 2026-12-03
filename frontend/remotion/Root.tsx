import type { FC } from "react";
import { Composition } from "remotion";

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
      calculateMetadata={({ props }) => {
        const ms = Math.max(1000, props.relativeEndMs - props.relativeStartMs);
        return {
          durationInFrames: Math.max(1, Math.round((ms / 1000) * COMPOSITION.fps)),
        };
      }}
    />
  );
};
