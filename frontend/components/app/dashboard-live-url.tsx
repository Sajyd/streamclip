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

/** Compact home control: paste URL → Valider, then link + edit. */
export function DashboardLiveUrl({ source }: { source: IngestSource }) {
  const router = useRouter();
  const inputRef = useRef<HTMLInputElement>(null);
  const primary = source.slots[0];
  const savedUrl = slotUrl(primary);
  const [editing, setEditing] = useState(!savedUrl);
  const [value, setValue] = useState(savedUrl);
  const [pending, startTransition] = useTransition();

  useEffect(() => {
    setValue(savedUrl);
    setEditing(!savedUrl);
  }, [savedUrl]);

  useEffect(() => {
    if (editing) inputRef.current?.focus();
  }, [editing]);

  function submit() {
    const trimmed = value.trim();
    if (trimmed.length < 2) {
      toast("Collez l’URL du live ou un pseudo.", "error");
      return;
    }
    const parsed = parseLiveInput(trimmed, primary?.platform ?? "twitch");
    if (!parsed) {
      toast("URL ou nom de live invalide (Twitch, YouTube, Kick, TikTok).", "error");
      return;
    }

    const data = new FormData();
    data.set("slot_count", String(source.slot_count));
    source.slots.forEach((slot, index) => {
      const channel = index === 0 ? trimmed : slot.channel || slot.stream_url || "";
      const platform =
        index === 0
          ? parsed.platform
          : detectPlatformFromInput(channel) ?? slot.platform ?? "twitch";
      data.set(`mode_${index}`, slot.mode || "watch");
      data.set(`platform_${index}`, platform);
      data.set(`channel_${index}`, channel);
    });

    startTransition(async () => {
      const result = await saveIngestSourceAction(idleState, data);
      if (result.status === "error") {
        toast(result.message ?? "Live introuvable.", "error");
        return;
      }
      setEditing(false);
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

  const href = externalHref(savedUrl);
  const platform =
    detectPlatformFromInput(editing ? value : savedUrl) ?? primary?.platform ?? null;

  if (!editing && savedUrl) {
    return (
      <div className="flex flex-wrap items-center gap-2 rounded-2xl border border-white/10 bg-ink-950/60 px-3 py-2.5 sm:px-4">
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
            className="min-w-0 flex-1 truncate text-sm font-medium text-brand-300 hover:text-brand-200 hover:underline"
            title={savedUrl}
          >
            {savedUrl}
          </a>
        ) : (
          <span className="min-w-0 flex-1 truncate text-sm font-medium text-white" title={savedUrl}>
            {savedUrl}
          </span>
        )}
        <button
          type="button"
          className={buttonClasses({ variant: "secondary", size: "sm" })}
          onClick={() => {
            setValue(savedUrl);
            setEditing(true);
          }}
        >
          Modifier
        </button>
      </div>
    );
  }

  return (
    <form
      className="flex flex-col gap-2 sm:flex-row sm:items-center"
      onSubmit={(event) => {
        event.preventDefault();
        submit();
      }}
    >
      <input
        ref={inputRef}
        value={value}
        onChange={(event) => setValue(event.target.value)}
        placeholder={PLATFORM_PLACEHOLDERS.twitch}
        autoComplete="off"
        spellCheck={false}
        disabled={pending}
        aria-label="URL du live"
        className={cx(
          "h-10 min-w-0 flex-1 rounded-xl border border-ink-600 bg-ink-950 px-3 text-sm text-ink-100",
          "placeholder:text-ink-500 focus:border-brand-400 focus:outline-none",
        )}
      />
      <div className="flex shrink-0 gap-2">
        {savedUrl ? (
          <button
            type="button"
            className={buttonClasses({ variant: "ghost", size: "md" })}
            disabled={pending}
            onClick={() => {
              setValue(savedUrl);
              setEditing(false);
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
    </form>
  );
}
