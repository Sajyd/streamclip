"use server";

import { getTranslations } from "next-intl/server";

import { api } from "@/lib/api";
import { failure, success, type FormState } from "@/lib/form-state";
import { authorized } from "@/lib/mutations";
import type { ClipLibrary } from "@/types/api";

export type DownloadState = FormState & { url?: string };

export async function clipDownloadUrlAction(
  _previous: DownloadState,
  formData: FormData,
): Promise<DownloadState> {
  const clipId = String(formData.get("clip_id") ?? "");
  const t = await getTranslations("actions");
  if (!/^[0-9a-f-]{36}$/i.test(clipId)) {
    return { status: "error", message: t("invalidClip") };
  }
  const result = await authorized((token) =>
    api<{ url: string }>(`/clips/${clipId}/download-url`, { token }),
  );
  if (!result.ok) {
    return failure(result.error);
  }
  return { status: "success", message: t("downloadReady"), url: result.data.url };
}

export async function publishClipAction(
  _previous: FormState,
  formData: FormData,
): Promise<FormState> {
  const clipId = String(formData.get("clip_id") ?? "");
  const platform = String(formData.get("platform") ?? "");
  const t = await getTranslations("actions");
  const tc = await getTranslations("clipsUi");
  if (!/^[0-9a-f-]{36}$/i.test(clipId)) {
    return { status: "error", message: t("invalidClip") };
  }
  if (platform !== "youtube" && platform !== "tiktok" && platform !== "instagram") {
    return { status: "error", message: t("invalidNetwork") };
  }
  const scheduledRaw = String(formData.get("scheduled_at") ?? "");
  const scheduledAt = scheduledRaw && !Number.isNaN(Date.parse(scheduledRaw)) ? scheduledRaw : undefined;
  let tiktok: Record<string, unknown> | undefined;
  if (platform === "tiktok") {
    const privacy = String(formData.get("privacy_level") ?? "");
    const disclose = formData.get("disclose_commercial") === "on";
    const brandOrganic = formData.get("brand_organic") === "on";
    const brandContent = formData.get("brand_content") === "on";
    if (!privacy) {
      return { status: "error", message: tc("tiktokPrivacyPlaceholder") };
    }
    if (disclose && !brandOrganic && !brandContent) {
      return { status: "error", message: tc("tiktokNeedDisclosure") };
    }
    if (brandContent && privacy === "SELF_ONLY") {
      return { status: "error", message: tc("tiktokBrandedPrivate") };
    }
    tiktok = {
      title: String(formData.get("title") ?? "").slice(0, 150),
      privacy_level: privacy,
      allow_comment: formData.get("allow_comment") === "on",
      allow_duet: formData.get("allow_duet") === "on",
      allow_stitch: formData.get("allow_stitch") === "on",
      disclose_commercial: disclose,
      brand_organic: disclose && brandOrganic,
      brand_content: disclose && brandContent,
    };
  }
  const result = await authorized((token) =>
    api<{ message: string }>(`/clips/${clipId}/publish`, {
      method: "POST",
      token,
      body: {
        platforms: [platform],
        ...(scheduledAt ? { scheduled_at: scheduledAt } : {}),
        ...(tiktok ? { tiktok } : {}),
      },
    }),
  );
  if (!result.ok) {
    return failure(result.error);
  }
  return success(result.data.message || t("publishStarted"));
}

export type ClipQuery = {
  q?: string;
  live?: string;
  dateFrom?: string;
  dateTo?: string;
  offset?: number;
  limit?: number;
  clip?: string;
};

export async function loadClipsPage(query: ClipQuery = {}): Promise<ClipLibrary> {
  const params = new URLSearchParams();
  if (query.q) params.set("q", query.q);
  if (query.live) params.set("live", query.live);
  if (query.dateFrom) params.set("date_from", query.dateFrom);
  if (query.dateTo) params.set("date_to", query.dateTo);
  params.set("limit", String(query.limit ?? 12));
  params.set("offset", String(query.offset ?? 0));
  if (query.clip && /^[0-9a-f-]{36}$/i.test(query.clip)) params.set("clip", query.clip);
  const empty: ClipLibrary = { items: [], total: 0, next_offset: null, lives: [] };
  const result = await authorized((token) =>
    api<ClipLibrary>(`/clips?${params.toString()}`, { token }),
  );
  if (!result.ok) return empty;
  return {
    items: result.data.items ?? [],
    total: result.data.total ?? result.data.items?.length ?? 0,
    next_offset: result.data.next_offset ?? null,
    lives: result.data.lives ?? [],
  };
}
