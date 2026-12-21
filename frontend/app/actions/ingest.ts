"use server";

import { getTranslations } from "next-intl/server";
import { refresh } from "next/cache";

import { api } from "@/lib/api";
import { failure, success, text, type FormState } from "@/lib/form-state";
import { authorized } from "@/lib/mutations";
import type { IngestResolve, IngestSource, StreamKey } from "@/types/api";

export type IssueKeyState = FormState & { key?: StreamKey };
export type ResolveState = FormState & { resolve?: IngestResolve };

const PLATFORMS = new Set(["twitch", "youtube", "kick", "tiktok"]);

function platformOf(raw: string): "twitch" | "youtube" | "kick" | "tiktok" {
  return PLATFORMS.has(raw) ? (raw as "twitch" | "youtube" | "kick" | "tiktok") : "twitch";
}

export async function saveIngestSourceAction(
  _previous: FormState,
  formData: FormData,
): Promise<FormState> {
  const count = Math.max(1, Number(text(formData, "slot_count") || "1"));
  const slots = Array.from({ length: count }, (_, index) => ({
    mode: text(formData, `mode_${index}`) === "rtmp" ? "rtmp" : "watch",
    platform: platformOf(text(formData, `platform_${index}`)),
    channel: text(formData, `channel_${index}`).trim(),
    ...(formData.has(`auto_publish_${index}`)
      ? { auto_publish: text(formData, `auto_publish_${index}`).split(",").filter(Boolean) }
      : {}),
  }));
  const result = await authorized((token) =>
    api<IngestSource>("/ingest/source", {
      method: "PUT",
      token,
      body: { slots },
    }),
  );
  if (!result.ok) {
    const values: Record<string, string> = { slot_count: String(count) };
    for (const [index, slot] of slots.entries()) {
      values[`mode_${index}`] = slot.mode;
      values[`platform_${index}`] = slot.platform;
      values[`channel_${index}`] = slot.channel;
    }
    return failure(result.error, values);
  }
  const t = await getTranslations("actions");
  const saved = result.data.slots
    .map((slot, index) => {
      const video = slot.mode === "watch" ? t("videoUrl") : t("videoRtmp");
      const problem = slot.chat_error ? ` — ${slot.chat_error}` : "";
      return t("sourceSavedSlot", {
        n: index + 1,
        video,
        platform: slot.platform,
        channel: slot.channel,
        problem,
      });
    })
    .join(". ");
  return success(`${saved}.`);
}

/** Arm or clear auto-publish for one live. Does not re-probe the stream URL. */
export async function saveSlotAutoPublishAction(
  index: number,
  platforms: string[],
): Promise<FormState> {
  const result = await authorized((token) =>
    api<IngestSource>(`/ingest/slots/${index}/auto-publish`, {
      method: "PUT",
      token,
      body: { platforms },
    }),
  );
  if (!result.ok) {
    return failure(result.error);
  }
  refresh();
  const t = await getTranslations("actions");
  return success(t("autoPublishSaved"));
}

export async function issueIngestKeyAction(
  _previous: IssueKeyState,
  formData: FormData,
): Promise<IssueKeyState> {
  const label = text(formData, "label");
  const result = await authorized((token) =>
    api<StreamKey>("/ingest/key", {
      method: "POST",
      token,
      body: { label },
    }),
  );
  if (!result.ok) {
    return failure(result.error, { label });
  }
  const t = await getTranslations("actions");
  // Do not refresh here: a remount would drop the one-time clear secret.
  return {
    ...success(result.data.stream_key ? t("keyCreatedCopy") : t("keyCreated")),
    key: result.data,
  };
}

export async function rotateIngestKeyAction(
  _previous: IssueKeyState,
  formData: FormData,
): Promise<IssueKeyState> {
  const label = text(formData, "label");
  const result = await authorized((token) =>
    api<StreamKey>("/ingest/key/rotate", {
      method: "POST",
      token,
      body: { label },
    }),
  );
  if (!result.ok) {
    return failure(result.error, { label });
  }
  // Do not refresh here: a remount would drop the one-time clear secret.
  const t = await getTranslations("actions");
  return {
    ...success(t("keyRotated")),
    key: result.data,
  };
}

export async function revokeIngestKeyAction(): Promise<FormState> {
  const result = await authorized((token) =>
    api("/ingest/key", { method: "DELETE", token }),
  );
  if (!result.ok) {
    return failure(result.error);
  }
  refresh();
  const t = await getTranslations("actions");
  return success(t("keyRevoked"));
}

/** Start dedicated spot for the logged-in org → RTMP URL for OBS. */
export async function resolveIngestAction(
  _previous: ResolveState,
  formData: FormData,
): Promise<ResolveState> {
  const newServer = formData.get("new_server") === "true";
  const result = await authorized((token) =>
    api<IngestResolve>("/ingest/resolve", {
      method: "POST",
      token,
      body: { new_server: newServer },
    }),
  );
  if (!result.ok) {
    return failure(result.error);
  }
  // Cold start: the spot is booting. The client polls until it listens, so this
  // step stays quiet instead of toasting "retry" on every check.
  if (result.data.status === "starting") {
    return { status: "idle", resolve: result.data };
  }
  if (result.data.status !== "ready") {
    return {
      ...failure({
        status: 503,
        code: "ingest_unavailable",
        message: result.data.message,
        fields: {},
      }),
      resolve: result.data,
    };
  }
  return {
    ...success(result.data.message),
    resolve: result.data,
  };
}
