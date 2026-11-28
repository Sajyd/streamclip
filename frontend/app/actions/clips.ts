"use server";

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
  if (!/^[0-9a-f-]{36}$/i.test(clipId)) {
    return { status: "error", message: "Clip invalide." };
  }
  const result = await authorized((token) =>
    api<{ url: string }>(`/clips/${clipId}/download-url`, { token }),
  );
  if (!result.ok) {
    return failure(result.error);
  }
  return { status: "success", message: "Téléchargement prêt.", url: result.data.url };
}

export async function publishClipAction(
  _previous: FormState,
  formData: FormData,
): Promise<FormState> {
  const clipId = String(formData.get("clip_id") ?? "");
  const platform = String(formData.get("platform") ?? "");
  if (!/^[0-9a-f-]{36}$/i.test(clipId)) {
    return { status: "error", message: "Clip invalide." };
  }
  if (platform !== "youtube" && platform !== "tiktok" && platform !== "instagram") {
    return { status: "error", message: "Réseau invalide." };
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
  return success(result.data.message || "Publication lancée.");
}
