import "server-only";

import { cacheLife } from "next/cache";

import { api } from "@/lib/api";

export type DemoMedia = {
  streamUrl: string;
  highlightUrl: string;
};

/**
 * Presigned landing demos from the private stream-clip bucket.
 * Null when storage/API is unreachable (never cache failures).
 */
export async function getDemoMedia(): Promise<DemoMedia | null> {
  try {
    return await fetchDemoMedia();
  } catch {
    return null;
  }
}

async function fetchDemoMedia(): Promise<DemoMedia> {
  "use cache";
  cacheLife("minutes");
  const result = await api<{ stream_url: string; highlight_url: string }>(
    "/marketing/demo-media",
    { forwardClient: false, locale: "fr" },
  );
  if (!result.ok) {
    throw new Error("Demo media unavailable");
  }
  return {
    streamUrl: result.data.stream_url,
    highlightUrl: result.data.highlight_url,
  };
}
