import { registerRoot } from "remotion";

import { captionFontsReady } from "./load-caption-fonts";
import { RemotionRoot } from "./Root";

// Kick off font loads as soon as the Remotion bundle boots.
void captionFontsReady;

registerRoot(RemotionRoot);
