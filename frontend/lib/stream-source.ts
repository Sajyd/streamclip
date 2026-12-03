/** Mirror of backend `parse_live_input` — detect platform + handle from a name or URL. */

import type { IngestPlatform } from "@/types/api";

const HOST_PLATFORM: Record<string, IngestPlatform> = {
  "twitch.tv": "twitch",
  "www.twitch.tv": "twitch",
  "m.twitch.tv": "twitch",
  "kick.com": "kick",
  "www.kick.com": "kick",
  "tiktok.com": "tiktok",
  "www.tiktok.com": "tiktok",
  "vm.tiktok.com": "tiktok",
  "youtube.com": "youtube",
  "www.youtube.com": "youtube",
  "m.youtube.com": "youtube",
  "youtu.be": "youtube",
};

const BARE_HOST_PREFIXES = [
  "twitch.tv/",
  "www.twitch.tv/",
  "kick.com/",
  "www.kick.com/",
  "tiktok.com/",
  "www.tiktok.com/",
  "youtube.com/",
  "www.youtube.com/",
  "youtu.be/",
] as const;

export type LiveTarget = {
  platform: IngestPlatform;
  channel: string;
};

function cleanHandle(raw: string): string {
  let text = decodeURIComponent((raw || "").trim()).replace(/^[#@]+/, "");
  if (text.toLowerCase().endsWith("/live")) {
    text = text.slice(0, -"/live".length);
  }
  return text.replace(/^\/+|\/+$/g, "").trim();
}

/** Platform implied by a pasted live URL, or null when input is a bare handle. */
export function detectPlatformFromInput(raw: string): IngestPlatform | null {
  const text = (raw || "").trim();
  if (!text) return null;
  const lower = text.toLowerCase();
  const looksLikeUrl =
    text.includes("://") || BARE_HOST_PREFIXES.some((prefix) => lower.startsWith(prefix));
  if (!looksLikeUrl) return null;

  try {
    const urlText = text.includes("://") ? text : `https://${text}`;
    const host = new URL(urlText).hostname.toLowerCase();
    return HOST_PLATFORM[host] ?? null;
  } catch {
    return null;
  }
}

/** Resolve a handle or URL the same way the API does (platform from host wins). */
export function parseLiveInput(
  raw: string,
  platformHint: IngestPlatform | null = null,
): LiveTarget | null {
  const text = (raw || "").trim();
  if (!text) return null;

  const fromUrl = detectPlatformFromInput(text);
  if (!fromUrl) {
    const platform = platformHint ?? "twitch";
    const channel = cleanHandle(text);
    if (channel.length < 2) return null;
    return {
      platform,
      channel: platform === "twitch" ? channel.toLowerCase() : channel,
    };
  }

  try {
    const urlText = text.includes("://") ? text : `https://${text}`;
    const parsed = new URL(urlText);
    const parts = decodeURIComponent(parsed.pathname || "")
      .replace(/^\/+|\/+$/g, "")
      .split("/")
      .filter(Boolean);

    let channel = "";
    if (fromUrl === "twitch") {
      channel = cleanHandle(parts[0] ?? "").toLowerCase();
    } else if (fromUrl === "kick") {
      if (parts[0] && !["video", "clip", "categories"].includes(parts[0])) {
        channel = cleanHandle(parts[0]);
      }
    } else if (fromUrl === "tiktok") {
      for (const part of parts) {
        if (part.startsWith("@")) {
          channel = cleanHandle(part);
          break;
        }
        if (!["live", "video", "t"].includes(part)) {
          channel = cleanHandle(part);
          break;
        }
      }
    } else if (fromUrl === "youtube") {
      if (parsed.hostname.toLowerCase() === "youtu.be") return null;
      if (parts[0] === "channel" && parts[1]) channel = parts[1];
      else if ((parts[0] === "c" || parts[0] === "user") && parts[1]) {
        channel = cleanHandle(parts[1]);
      } else if (parts[0]?.startsWith("@")) channel = cleanHandle(parts[0]);
      else if (parts[0] === "live" && parts[1]) channel = cleanHandle(parts[1]);
      else if (parts[0] && !["watch", "embed", "shorts", "live"].includes(parts[0])) {
        channel = cleanHandle(parts[0]);
      }
    }

    if (channel.length < 2) return null;
    return { platform: fromUrl, channel };
  } catch {
    return null;
  }
}

export const PLATFORM_LABELS: Record<IngestPlatform, string> = {
  twitch: "Twitch",
  youtube: "YouTube",
  kick: "Kick",
  tiktok: "TikTok",
};

export const PLATFORM_PLACEHOLDERS: Record<IngestPlatform, string> = {
  twitch: "https://www.twitch.tv/…",
  youtube: "https://www.youtube.com/@…",
  kick: "https://kick.com/…",
  tiktok: "https://www.tiktok.com/@…/live",
};
