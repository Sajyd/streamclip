"use server";

import { getTranslations } from "next-intl/server";
import { refresh } from "next/cache";

import { api } from "@/lib/api";
import { failure, success, type FormState } from "@/lib/form-state";
import { authorized } from "@/lib/mutations";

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
  if (!/^[0-9a-f-]{36}$/i.test(clipId)) {
    return { status: "error", message: t("invalidClip") };
  }
  if (platform !== "youtube" && platform !== "tiktok" && platform !== "instagram") {
    return { status: "error", message: t("invalidNetwork") };
  }
  const result = await authorized((token) =>
    api<{ message: string }>(`/clips/${clipId}/publish`, {
      method: "POST",
      token,
      body: { platforms: [platform] },
    }),
  );
  if (!result.ok) {
    return failure(result.error);
  }
  refresh();
  return success(result.data.message || t("publishStarted"));
}
