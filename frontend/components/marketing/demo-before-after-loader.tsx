import { connection } from "next/server";

import { ClipIllustration } from "@/components/marketing/clip-illustration";
import { DemoBeforeAfter } from "@/components/marketing/demo-before-after";
import { getDemoMedia } from "@/lib/demo-media";

/** Loads private-bucket demo URLs at request time; falls back to the schematic. */
export async function DemoBeforeAfterLoader() {
  await connection();
  const media = await getDemoMedia();
  if (!media) {
    return <ClipIllustration />;
  }
  return <DemoBeforeAfter streamUrl={media.streamUrl} highlightUrl={media.highlightUrl} />;
}
