"use client";

import { useRouter } from "next/navigation";
import { useEffect, useRef, useState, useTransition } from "react";

import { saveIngestSourceAction } from "@/app/actions/ingest";
import { buttonClasses } from "@/components/ui/button";
import { toast } from "@/components/ui/toast";
import { idleState } from "@/lib/form-state";
import { cx } from "@/lib/format";
import {
  detectPlatformFromInput,
  parseLiveInput,
  PLATFORM_LABELS,
  PLATFORM_PLACEHOLDERS,
} from "@/lib/stream-source";
import type { IngestSource } from "@/types/api";

function slotUrl(slot: IngestSource["slots"][number] | undefined): string {
  if (!slot) return "";
  return (slot.stream_url || slot.channel || "").trim();
}

function externalHref(url: string): string | null {
  const text = url.trim();
  if (!text) return null;
  if (/^https?:\/\//i.test(text)) return text;
  const detected = detectPlatformFromInput(text);
  if (detected || /^[\w.-]+\.[a-z]{2,}\//i.test(text)) {
    return `https://${text.replace(/^\/+/, "")}`;
  }
  return null;
}

/** Home control: every plan live stacked — paste URL → Valider, then large link + edit. */
export function DashboardLiveUrl({ source }: { source: IngestSource }) {
  const router = useRouter();
  const inputRefs = useRef<Array<HTMLInputElement | null>>([]);
  const savedUrls = source.slots.map((slot) => slotUrl(slot));
  const [values, setValues] = useState(savedUrls);
  const [editing, setEditing] = useState(() => savedUrls.map((url) => !url));
  const [pending, startTransition] = useTransition();
  const multi = source.slot_count > 1;

  useEffect(() => {
    setValues(savedUrls);
    setEditing(savedUrls.map((url) => !url));
    // eslint-disable-next-line react-hooks/exhaustive-deps -- reset when server slots change
  }, [savedUrls.join("\0")]);

  useEffect(() => {
    const index = editing.findIndex(Boolean);
    if (index >= 0) inputRefs.current[index]?.focus();
  }, [editing]);

  function submit() {
    const trimmed = values.map((value) => value.trim());
    for (let index = 0; index < source.slot_count; index += 1) {
      if (trimmed[index]!.length < 2) {
        toast(
          multi
            ? `Live ${index + 1} : collez l’URL du live ou un pseudo.`
            : "Collez l’URL du live ou un pseudo.",
          "error",
        );
        setEditing((current) => current.map((_, i) => i === index || current[i]!));
        return;
      }
    }

    const parsedSlots = trimmed.map((value, index) => {
      const fallback = source.slots[index]?.platform ?? "twitch";
      return parseLiveInput(value, fallback);
    });
    const invalid = parsedSlots.findIndex((parsed) => !parsed);
    if (invalid >= 0) {
      toast(
        multi
          ? `Live ${invalid + 1} : URL ou nom invalide (Twitch, YouTube, Kick, TikTok).`
          : "URL ou nom de live invalide (Twitch, YouTube, Kick, TikTok).",
        "error",
      );
      return;
    }

    const data = new FormData();
    data.set("slot_count", String(source.slot_count));
    parsedSlots.forEach((parsed, index) => {
      const slot = source.slots[index];
      data.set(`mode_${index}`, slot?.mode || "watch");
      data.set(`platform_${index}`, parsed!.platform);
      data.set(`channel_${index}`, trimmed[index]!);
    });

    startTransition(async () => {
      const result = await saveIngestSourceAction(idleState, data);
      if (result.status === "error") {
        toast(result.message ?? "Live introuvable.", "error");
        return;
      }
      setEditing(trimmed.map(() => false));
      try {
        const response = await fetch("/api/live/watch-sync", {
          method: "POST",
          cache: "no-store",
          credentials: "same-origin",
        });
        const payload = (await response.json().catch(() => null)) as {
          live?: boolean | null;
          message?: string;
        } | null;
        if (payload?.live === true) {
          toast(payload.message || "Live détecté — démarrage du suivi.", "success");
        } else if (payload?.live === false) {
          toast(
            payload.message ||
              "URL enregistrée. Pas de live pour l’instant — détection automatique active.",
            "success",
          );
        } else {
          toast(result.message ?? "Live enregistré.", "success");
        }
      } catch {
        toast(result.message ?? "Live enregistré.", "success");
      }
      router.refresh();
    });
  }

  return (
    <div className="space-y-3">
      {source.slots.map((slot, index) => {
        const savedUrl = savedUrls[index] ?? "";
        const value = values[index] ?? "";
        const isEditing = editing[index] ?? !savedUrl;
        const href = externalHref(savedUrl);
        const platform =
          detectPlatformFromInput(isEditing ? value : savedUrl) ?? slot.platform ?? null;

        if (!isEditing && savedUrl) {
          return (
            <div
              key={index}
              className="flex flex-wrap items-center gap-3 rounded-2xl border border-white/10 bg-ink-950/60 px-4 py-3 sm:px-5"
            >
              <div className="flex min-w-0 flex-1 flex-wrap items-center gap-2.5">
                {multi ? (
                  <span className="shrink-0 text-xs font-medium tracking-[0.14em] text-ink-400 uppercase">
                    Live {index + 1}
                  </span>
                ) : null}
                {platform ? (
                  <span className="shrink-0 rounded-lg bg-white/5 px-2 py-1 text-xs font-medium text-ink-300">
                    {PLATFORM_LABELS[platform]}
                  </span>
                ) : null}
                {href ? (
                  <a
                    href={href}
                    target="_blank"
                    rel="noreferrer"
                    className="min-w-0 flex-1 truncate text-2xl font-semibold tracking-tight text-brand-300 hover:text-brand-200 hover:underline"
                    title={savedUrl}
                  >
                    {savedUrl}
                  </a>
                ) : (
                  <span
                    className="min-w-0 flex-1 truncate text-2xl font-semibold tracking-tight text-white"
                    title={savedUrl}
                  >
                    {savedUrl}
                  </span>
                )}
              </div>
              <button
                type="button"
                className={buttonClasses({ variant: "secondary", size: "sm" })}
                onClick={() => {
                  setValues((current) =>
                    current.map((item, i) => (i === index ? savedUrl : item)),
                  );
                  setEditing((current) => current.map((item, i) => (i === index ? true : item)));
                }}
              >
                Modifier
              </button>
            </div>
          );
        }

        return (
          <form
            key={index}
            className="rounded-2xl border border-white/10 bg-ink-950/60 px-4 py-3 sm:px-5"
            onSubmit={(event) => {
              event.preventDefault();
              submit();
            }}
          >
            {multi ? (
              <p className="mb-2 text-xs font-medium tracking-[0.14em] text-ink-400 uppercase">
                Live {index + 1}
              </p>
            ) : null}
            <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
              <input
                ref={(node) => {
                  inputRefs.current[index] = node;
                }}
                value={value}
                onChange={(event) => {
                  const next = event.target.value;
                  setValues((current) => current.map((item, i) => (i === index ? next : item)));
                }}
                placeholder={PLATFORM_PLACEHOLDERS.twitch}
                autoComplete="off"
                spellCheck={false}
                disabled={pending}
                aria-label={multi ? `URL du live ${index + 1}` : "URL du live"}
                className={cx(
                  "h-12 min-w-0 flex-1 rounded-xl border border-ink-600 bg-ink-950 px-3 text-2xl font-semibold tracking-tight text-ink-100",
                  "placeholder:text-base placeholder:font-normal placeholder:tracking-normal placeholder:text-ink-500",
                  "focus:border-brand-400 focus:outline-none",
                )}
              />
              <div className="flex shrink-0 gap-2">
                {savedUrl ? (
                  <button
                    type="button"
                    className={buttonClasses({ variant: "ghost", size: "md" })}
                    disabled={pending}
                    onClick={() => {
                      setValues((current) =>
                        current.map((item, i) => (i === index ? savedUrl : item)),
                      );
                      setEditing((current) =>
                        current.map((item, i) => (i === index ? false : item)),
                      );
                    }}
                  >
                    Annuler
                  </button>
                ) : null}
                <button
                  type="submit"
                  className={buttonClasses({ variant: "primary", size: "md" })}
                  disabled={pending}
                >
                  {pending ? "Vérification…" : "Valider"}
                </button>
              </div>
            </div>
          </form>
        );
      })}
    </div>
  );
}
