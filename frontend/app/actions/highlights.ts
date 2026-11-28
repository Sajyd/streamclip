"use server";

import { refresh } from "next/cache";

import { api } from "@/lib/api";
import { failure, success, type FormState } from "@/lib/form-state";
import { authorized } from "@/lib/mutations";
import { readSession } from "@/lib/session";

export async function highlightMediaUrlAction(
  highlightId: string,
): Promise<{ url?: string; error?: string }> {
  const { access } = await readSession();
  if (!access) {
    return { error: "Session expirée" };
  }
  const result = await api<{ url: string }>(`/highlights/${highlightId}/media-url`, {
    token: access,
  });
  if (!result.ok) {
    return { error: result.error.message || "Extrait indisponible" };
  }
  return { url: result.data.url };
}

export async function renderHighlightAction(
  _previous: FormState,
  formData: FormData,
): Promise<FormState> {
  const highlightId = String(formData.get("highlight_id") ?? "");
  const fit = String(formData.get("gameplay_fit") ?? "height");
  if (!/^[0-9a-f-]{36}$/i.test(highlightId)) {
    return { status: "error", message: "Highlight invalide." };
  }
  const result = await authorized((token) =>
    api<{ message: string }>(`/highlights/${highlightId}/render`, {
      method: "POST",
      token,
      body: { gameplay_fit: fit === "width" ? "width" : "height" },
    }),
  );
  if (!result.ok) {
    return failure(result.error);
  }
  refresh();
  return success(result.data.message || "Rendu lancé. Retrouvez-le dans Clips.");
}
