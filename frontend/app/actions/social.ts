"use server";

import { getTranslations } from "next-intl/server";
import { refresh } from "next/cache";

import { api } from "@/lib/api";
import { failure, success, text, type FormState } from "@/lib/form-state";
import { authorized } from "@/lib/mutations";

export type SocialFormState = FormState & { authorizeUrl?: string };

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
