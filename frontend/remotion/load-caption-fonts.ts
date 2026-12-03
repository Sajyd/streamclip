/**
 * Load caption fonts for both the Next.js Player preview and Lambda renders.
 * Call `waitForCaptionFonts()` inside the composition so Remotion delays frames
 * until faces are ready — preview and MP4 then share the same metrics.
 */
import { continueRender, delayRender, staticFile } from "remotion";

export const KOMIKA_FAMILY = "Komika Axis";
export const MONTSERRAT_FAMILY = "Montserrat";
export const BEBAS_FAMILY = "Bebas Neue";

type FontSpec = {
  family: string;
  /** Local public/ file or absolute https URL. */
  src: string;
  weight: string;
};

/** Latin woff2 faces from fonts.gstatic.com (stable Google Fonts static URLs). */
const FONTS: FontSpec[] = [
  {
    family: KOMIKA_FAMILY,
    src: staticFile("fonts/KomikaAxis.ttf"),
    weight: "400",
  },
  {
    family: MONTSERRAT_FAMILY,
    src: "https://fonts.gstatic.com/s/montserrat/v31/JTUHjIg1_i6t8kCHKm4532VJOt5-QNFgpCuM73w5aXo.woff2",
    weight: "700",
  },
  {
    family: BEBAS_FAMILY,
    src: "https://fonts.gstatic.com/s/bebasneue/v16/JTUSjIg69CK48gW7PXoo9Wlhyw.woff2",
    weight: "400",
  },
];

function loadOne({ family, src, weight }: FontSpec): Promise<void> {
  if (typeof document === "undefined" || !("fonts" in document)) {
    return Promise.resolve();
  }
  const face = new FontFace(family, `url('${src}')`, {
    weight,
    style: "normal",
    display: "block",
  });
  return face
    .load()
    .then((loaded) => {
      document.fonts.add(loaded);
    })
    .catch((error) => {
      console.warn("caption_font_load_failed", family, error);
    });
}

let pending: Promise<void> | null = null;

function ensureFonts(): Promise<void> {
  if (!pending) {
    pending = Promise.all(FONTS.map(loadOne)).then(() => undefined);
  }
  return pending;
}

/** Kick off downloads early (safe during module init / SSR). */
export const captionFontsReady = ensureFonts();

/**
 * Block the current Remotion render/player until caption fonts are available.
 * Call once from the composition (e.g. in useLayoutEffect).
 */
export function waitForCaptionFonts(): () => void {
  const handle = delayRender("streamclip-caption-fonts");
  let done = false;
  const finish = () => {
    if (done) return;
    done = true;
    continueRender(handle);
  };
  void ensureFonts().finally(finish);
  return finish;
}
