"use server";

import { refresh } from "next/cache";

import { api } from "@/lib/api";
import { failure, success, type FormState } from "@/lib/form-state";
import { authorized } from "@/lib/mutations";
import { readSession } from "@/lib/session";
import type { HighlightStyle } from "@/types/api";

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

function parseStyle(raw: string): HighlightStyle | null {
  try {
    const parsed = JSON.parse(raw) as Partial<HighlightStyle>;
    if (!parsed || typeof parsed !== "object") return null;
    return {
      font: parsed.font === "impact" || parsed.font === "montserrat" || parsed.font === "bebas" || parsed.font === "system"
        ? parsed.font
        : "komika",
      caption_color: typeof parsed.caption_color === "string" ? parsed.caption_color : "#FFFFFF",
      highlight_color:
        typeof parsed.highlight_color === "string" ? parsed.highlight_color : "#FFE566",
      caption_animation:
        parsed.caption_animation === "none" ||
        parsed.caption_animation === "bounce" ||
        parsed.caption_animation === "fade"
          ? parsed.caption_animation
          : "scale",
      caption_position:
        parsed.caption_position === "top" || parsed.caption_position === "bottom"
          ? parsed.caption_position
          : "center",
      gameplay_fit: parsed.gameplay_fit === "width" ? "width" : "height",
      gameplay_scale: Number(parsed.gameplay_scale) || 1,
      gameplay_offset_x: Number(parsed.gameplay_offset_x) || 0,
      gameplay_offset_y: Number(parsed.gameplay_offset_y) || 0,
      camera_scale: Number(parsed.camera_scale) || 1,
      camera_offset_x: Number(parsed.camera_offset_x) || 0,
      camera_offset_y: Number(parsed.camera_offset_y) || 0,
    };
  } catch {
    return null;
  }
}

export async function renderHighlightAction(
  _previous: FormState,
  formData: FormData,
): Promise<FormState> {
  const highlightId = String(formData.get("highlight_id") ?? "");
  const fit = String(formData.get("gameplay_fit") ?? "height");
  const style = parseStyle(String(formData.get("style_json") ?? ""));
  if (!/^[0-9a-f-]{36}$/i.test(highlightId)) {
    return { status: "error", message: "Highlight invalide." };
  }
  const result = await authorized((token) =>
    api<{ message: string }>(`/highlights/${highlightId}/render`, {
      method: "POST",
      token,
      body: {
        gameplay_fit: fit === "width" ? "width" : "height",
        ...(style ? { style } : {}),
      },
    }),
  );
  if (!result.ok) {
    return failure(result.error);
  }
  refresh();
  return success(result.data.message || "Rendu lancé. Retrouvez-le dans Clips.");
}
