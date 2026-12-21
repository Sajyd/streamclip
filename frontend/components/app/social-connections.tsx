"use client";

import { useActionState, useEffect } from "react";
import { useTranslations } from "next-intl";

import {
  connectSocialAction,
  disconnectSocialAction,
  type SocialFormState,
} from "@/app/actions/social";
import { PublicationError } from "@/components/app/publication-error";
import { buttonClasses } from "@/components/ui/button";
import { Badge, Notice } from "@/components/ui/primitives";
import { useActionToast } from "@/components/ui/toast";
import { idleState } from "@/lib/form-state";
import type { SocialAccountList } from "@/types/api";

const PLATFORMS = [
  { id: "youtube", label: "YouTube Shorts" },
  { id: "tiktok", label: "TikTok" },
  { id: "instagram", label: "Instagram Reels" },
] as const;

const INITIAL: SocialFormState = { ...idleState };

export function SocialConnections({
  initial,
  canManage,
}: {
  initial: SocialAccountList;
  canManage: boolean;
}) {
  const t = useTranslations("social");
  const [connectState, connectAction, connecting] = useActionState(connectSocialAction, INITIAL);
  const [disconnectState, disconnectAction, disconnecting] = useActionState(
    disconnectSocialAction,
    INITIAL,
  );
  useActionToast(connectState);
  useActionToast(disconnectState);

  useEffect(() => {
    if (connectState.authorizeUrl) {
      window.location.assign(connectState.authorizeUrl);
    }
  }, [connectState.authorizeUrl]);

  return (
    <div className="space-y-5">
      {!initial.oauth_available ? (
        <Notice tone="warn" title={t("oauthUnavailableTitle")}>
          {t("oauthUnavailableBody")}
        </Notice>
      ) : null}
      {connectState.status === "error" ? (
        <Notice tone="danger" title={t("connectFailed")}>{connectState.message}</Notice>
      ) : null}

      <div className="grid grid-cols-1 items-stretch gap-3 md:grid-cols-3">
        {PLATFORMS.map((platform) => {
          const account = initial.items.find(
            (a) => a.platform === platform.id && a.status !== "revoked",
          );
          const connected = account?.status === "connected";
          const attention = account && (!connected || account.last_error);
          return (
            <div
              key={platform.id}
              id={`social-${platform.id}`}
              className="flex h-full scroll-mt-24 flex-col rounded-2xl border border-white/10 bg-ink-950/60 p-4"
            >
              <div className="flex items-start justify-between gap-3">
                <p className="min-w-0 text-base font-medium leading-snug text-white">
                  {platform.label}
                </p>
                <span className="shrink-0">
                  <Badge tone={attention ? "warn" : connected ? "ok" : "neutral"}>
                    {attention ? t("attention") : connected ? t("connected") : t("available")}
                  </Badge>
                </span>
              </div>
              <p className="mt-2 min-h-10 text-sm leading-5 break-words text-ink-300">
                {account?.display_name || (platform.id === "instagram" ? t("instagramRequirements") : t("authorizePublish"))}
              </p>
              {account?.last_error ? (
                <PublicationError platform={platform.id} message={account.last_error} inSettings />
              ) : null}
              {canManage && initial.oauth_available ? (
                <div className="mt-auto space-y-2 pt-4">
                  <form action={connectAction}>
                    <input type="hidden" name="platform" value={platform.id} />
                    <button
                      type="submit"
                      disabled={connecting || disconnecting}
                      className={buttonClasses({
                        variant: connected && !attention ? "secondary" : "primary",
                        className: "h-11 w-full touch-manipulation",
                      })}
                    >
                      {connecting ? t("redirecting") : account ? t("reconnect") : t("connect")}
                    </button>
                  </form>
                  {account ? (
                    <form action={disconnectAction}>
                      <input type="hidden" name="account_id" value={account.id} />
                      <button
                        type="submit"
                        disabled={connecting || disconnecting}
                        className={buttonClasses({ variant: "ghost", className: "w-full" })}
                      >
                        {disconnecting ? t("disconnecting") : t("disconnect")}
                      </button>
                    </form>
                  ) : null}
                </div>
              ) : null}
            </div>
          );
        })}
      </div>
    </div>
  );
}
