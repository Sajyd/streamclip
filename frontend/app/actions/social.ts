"use server";

import { getTranslations } from "next-intl/server";
import { refresh } from "next/cache";

import { api } from "@/lib/api";
import { failure, success, text, type FormState } from "@/lib/form-state";
import { authorized } from "@/lib/mutations";

export type SocialFormState = FormState & { authorizeUrl?: string };

export type TikTokCreatorInfo = {
  nickname: string;
  username: string;
  avatarUrl: string;
  privacyOptions: string[];
  commentDisabled: boolean;
  duetDisabled: boolean;
  stitchDisabled: boolean;
  maxDurationSec: number;
  canPost: boolean;
  blockReason: string | null;
  videoDurationSec: number;
  durationExceedsMax: boolean;
  watermarked: boolean;
  previewUrl: string | null;
  highlightId: string | null;
};

export async function tiktokCreatorInfoAction(
  clipId: string,
): Promise<{ ok: true; info: TikTokCreatorInfo } | { ok: false; message: string }> {
  if (!/^[0-9a-f-]{36}$/i.test(clipId)) {
    const t = await getTranslations("actions");
    return { ok: false, message: t("invalidClip") };
  }
  const result = await authorized((token) =>
    api<{
      nickname: string;
      username: string;
      avatar_url: string;
      privacy_level_options: string[];
      comment_disabled: boolean;
      duet_disabled: boolean;
      stitch_disabled: boolean;
      max_video_post_duration_sec: number;
      can_post: boolean;
      block_reason: string | null;
      video_duration_sec: number;
      duration_exceeds_max: boolean;
      watermarked: boolean;
      preview_url: string | null;
      highlight_id: string | null;
    }>(`/social/tiktok/creator?clip_id=${clipId}`, { token }),
  );
  if (!result.ok) {
    return { ok: false, message: result.error.message };
  }
  const data = result.data;
  return {
    ok: true,
    info: {
      nickname: data.nickname,
      username: data.username,
      avatarUrl: data.avatar_url,
      privacyOptions: data.privacy_level_options,
      commentDisabled: data.comment_disabled,
      duetDisabled: data.duet_disabled,
      stitchDisabled: data.stitch_disabled,
      maxDurationSec: data.max_video_post_duration_sec,
      canPost: data.can_post,
      blockReason: data.block_reason,
      videoDurationSec: data.video_duration_sec,
      durationExceedsMax: data.duration_exceeds_max,
      watermarked: data.watermarked,
      previewUrl: data.preview_url,
      highlightId: data.highlight_id,
    },
  };
}

export async function connectSocialAction(
  _previous: SocialFormState,
  formData: FormData,
): Promise<SocialFormState> {
  const platform = text(formData, "platform");
  const result = await authorized((token) =>
    api<{ authorize_url: string; platform: string }>(`/social/accounts/${platform}/connect`, {
      method: "POST",
      token,
      body: {},
    }),
  );
  if (!result.ok) {
    return failure(result.error);
  }
  const t = await getTranslations("actions");
  return { ...success(t("redirecting")), authorizeUrl: result.data.authorize_url };
}

export async function disconnectSocialAction(
  _previous: SocialFormState,
  formData: FormData,
): Promise<SocialFormState> {
  const accountId = text(formData, "account_id");
  const result = await authorized((token) =>
    api(`/social/accounts/${accountId}`, { method: "DELETE", token }),
  );
  if (!result.ok) {
    return failure(result.error);
  }
  refresh();
  const t = await getTranslations("actions");
  return success(t("accountDisconnected"));
}

export async function updateAutoPublishAction(
  _previous: SocialFormState,
  formData: FormData,
): Promise<SocialFormState> {
  const platforms = formData.getAll("platforms").map(String);
  const result = await authorized((token) =>
    api("/social/auto-publish", {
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

export async function cancelPublicationAction(
  _previous: FormState,
  formData: FormData,
): Promise<FormState> {
  const publicationId = text(formData, "publication_id");
  const result = await authorized((token) =>
    api(`/social/publications/${publicationId}`, { method: "DELETE", token }),
  );
  if (!result.ok) {
    return failure(result.error);
  }
  refresh();
  const t = await getTranslations("actions");
  return success(t("publicationCancelled"));
}
