"use client";

import { useActionState, useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import {
  connectSocialAction,
  disconnectSocialAction,
  type SocialFormState,
} from "@/app/actions/social";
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
  const [accounts, setAccounts] = useState(initial.items);
  const [connectState, connectAction, connecting] = useActionState(connectSocialAction, INITIAL);
  const [disconnectState, disconnectAction, disconnecting] = useActionState(
    disconnectSocialAction,
    INITIAL,
  );
  useActionToast(connectState);
  useActionToast(disconnectState);

  useEffect(() => {
    setAccounts(initial.items);
  }, [initial]);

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

      <div className="grid grid-cols-1 items-stretch gap-3 md:grid-cols-3">
        {PLATFORMS.map((platform) => {
          const linked = accounts.find(
            (a) => a.platform === platform.id && a.status === "connected",
          );
          return (
            <div
              key={platform.id}
              className="flex h-full flex-col rounded-2xl border border-white/10 bg-ink-950/60 p-4"
            >
              <div className="flex items-start justify-between gap-3">
                <p className="min-w-0 text-base font-medium leading-snug text-white">
                  {platform.label}
                </p>
                <span className="shrink-0">
                  <Badge tone={linked ? "ok" : "warn"}>
                    {linked ? t("connected") : t("available")}
                  </Badge>
                </span>
              </div>
              <p className="mt-2 line-clamp-2 min-h-10 text-sm leading-5 text-ink-400">
                {linked ? linked.display_name : t("authorizePublish")}
              </p>
              {canManage && initial.oauth_available ? (
                linked ? (
                  <form action={disconnectAction} className="mt-auto pt-4">
                    <input type="hidden" name="account_id" value={linked.id} />
                    <button
                      type="submit"
                      disabled={disconnecting}
                      className={buttonClasses({
                        variant: "secondary",
                        className: "h-11 w-full touch-manipulation",
                      })}
                    >
                      {disconnecting ? t("disconnecting") : t("disconnect")}
                    </button>
                  </form>
                ) : (
                  <form action={connectAction} className="mt-auto pt-4">
                    <input type="hidden" name="platform" value={platform.id} />
                    <button
                      type="submit"
                      disabled={connecting}
                      className={buttonClasses({ className: "h-11 w-full touch-manipulation" })}
                    >
                      {connecting ? t("redirecting") : t("connect")}
                    </button>
                  </form>
                )
              ) : null}
            </div>
          );
        })}
      </div>
    </div>
  );
}
