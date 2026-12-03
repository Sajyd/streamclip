"use client";

import { useActionState, useEffect, useState } from "react";

import {
  issueIngestKeyAction,
  revokeIngestKeyAction,
  rotateIngestKeyAction,
  saveIngestSourceAction,
  type IssueKeyState,
} from "@/app/actions/ingest";
import { buttonClasses } from "@/components/ui/button";
import { Form, SubmitButton } from "@/components/ui/form";
import { toast, useActionToast } from "@/components/ui/toast";
import { Notice } from "@/components/ui/primitives";
import { idleState, type FormState } from "@/lib/form-state";
import { cx, formatDateTime } from "@/lib/format";
import {
  detectPlatformFromInput,
  PLATFORM_LABELS,
  PLATFORM_PLACEHOLDERS,
} from "@/lib/stream-source";
import type { IngestPlatform, IngestSource, StreamKey } from "@/types/api";

const INITIAL: IssueKeyState = { ...idleState };

/** Full-value copy field — long keys must wrap, never truncate. */
export function CopyField({ label, value }: { label: string; value: string }) {
  return (
    <div className="space-y-1.5">
      <div className="flex items-center justify-between gap-2">
        <p className="text-xs font-medium tracking-wide text-ink-400 uppercase">{label}</p>
        <button
          type="button"
          className="shrink-0 text-xs font-medium text-brand-300 hover:text-brand-200"
          onClick={async () => {
            try {
              await navigator.clipboard.writeText(value);
              toast("Copié.", "success");
            } catch {
              toast("Copie impossible.", "error");
            }
          }}
        >
          Copier
        </button>
      </div>
      <code className="block max-h-40 overflow-y-auto rounded-lg border border-ink-700 bg-ink-950 px-3 py-2 font-mono text-sm leading-relaxed break-all whitespace-pre-wrap text-ink-100 select-all">
        {value}
      </code>
    </div>
  );
}

function PendingButton({
  pending,
  pendingLabel,
  children,
  variant = "primary",
}: {
  pending: boolean;
  pendingLabel: string;
  children: React.ReactNode;
  variant?: "primary" | "secondary" | "danger";
}) {
  return (
    <button type="submit" disabled={pending} className={buttonClasses({ variant })}>
      {pending ? pendingLabel : children}
    </button>
  );
}

function IssueOrRotateForm({
  action,
  submitLabel,
  pendingLabel,
  defaultLabel,
  onIssued,
}: {
  action: (state: IssueKeyState, formData: FormData) => Promise<IssueKeyState>;
  submitLabel: string;
  pendingLabel: string;
  defaultLabel?: string;
  onIssued?: (key: StreamKey) => void;
}) {
  const [state, formAction, pending] = useActionState(action, INITIAL);
  const issued = state.key;
  useActionToast(state);

  useEffect(() => {
    if (issued?.stream_key) {
      onIssued?.(issued);
    }
  }, [issued, onIssued]);

  return (
    <div className="space-y-4">
      <form action={formAction} className="space-y-4">
        <label className="block space-y-1.5 text-sm">
          <span className="font-medium text-ink-200">Libellé (facultatif)</span>
          <input
            name="label"
            maxLength={80}
            defaultValue={defaultLabel ?? state.values?.label ?? ""}
            placeholder="OBS principal"
            className={cx(
              "h-10 w-full rounded-lg border border-ink-700 bg-ink-950 px-3 text-ink-100",
              "placeholder:text-ink-500 focus:border-brand-400 focus:outline-none",
            )}
          />
        </label>
        <PendingButton pending={pending} pendingLabel={pendingLabel}>
          {submitLabel}
        </PendingButton>
      </form>
    </div>
  );
}

const selectClass =
  "mt-1.5 block w-full rounded-lg border border-ink-600 bg-ink-900 px-3 py-2.5 text-sm text-ink-100";

const inputClass =
  "mt-1.5 block w-full rounded-lg border border-ink-600 bg-ink-900 px-3 py-2.5 text-sm text-ink-100 placeholder:text-ink-500";

const PLATFORM_OPTIONS = [
  { id: "twitch", label: "Twitch" },
  { id: "youtube", label: "YouTube" },
  { id: "kick", label: "Kick" },
  { id: "tiktok", label: "TikTok" },
] as const;

function slotInputValue(slot: IngestSource["slots"][number]): string {
  return (slot.stream_url || slot.channel || "").trim();
}

/** Channel name and video source for each live the plan allows. */
export function IngestSourceForm({ source }: { source: IngestSource }) {
  const [channels, setChannels] = useState(() =>
    source.slots.map((slot) => slotInputValue(slot)),
  );
  const [platforms, setPlatforms] = useState<IngestPlatform[]>(() =>
    source.slots.map((slot) => slot.platform || "twitch"),
  );

  const problems = source.slots.flatMap((slot, index) => {
    const prefix = source.slot_count > 1 ? `Live ${index + 1} : ` : "";
    return [slot.channel_error, slot.chat_error]
      .filter(Boolean)
      .map((line) => `${prefix}${line}`);
  });
  const problemKey = problems.join("\n");

  useEffect(() => {
    if (!problemKey) return;
    const timer = window.setTimeout(() => {
      for (const line of problemKey.split("\n")) toast(line, "error");
    }, 0);
    return () => window.clearTimeout(timer);
  }, [problemKey]);

  function onChannelChange(index: number, value: string) {
    setChannels((current) => current.map((item, i) => (i === index ? value : item)));
    const detected = detectPlatformFromInput(value);
    if (detected) {
      setPlatforms((current) => current.map((item, i) => (i === index ? detected : item)));
    }
  }

  return (
    <Form action={saveIngestSourceAction} className="space-y-4">
      <input type="hidden" name="slot_count" value={source.slot_count} />
      <p className="text-sm text-ink-400">
        Collez l&apos;URL complète du live (ex. https://www.twitch.tv/…) — la plateforme
        est détectée automatiquement. Un pseudo seul fonctionne aussi. On tire la
        vidéo depuis l&apos;URL (Twitch, YouTube, Kick, TikTok). Quand un replay du live
        existe, on repart du début, on rattrape, puis on suit le direct. RTMP / OBS reste
        disponible en option.
        {source.slot_count > 1
          ? ` Votre offre a ${source.slot_count} lives : chacun a sa plateforme et son URL.`
          : " Pris en compte au prochain démarrage du serveur."}
      </p>
      {source.slots.map((slot, index) => {
        const platform = platforms[index] ?? "twitch";
        const fromUrl = Boolean(detectPlatformFromInput(channels[index] ?? ""));
        return (
          <fieldset key={index} className="space-y-3 rounded-2xl border border-white/10 p-4">
            <legend className="px-1 text-sm font-medium text-white">
              {source.slot_count > 1 ? `Live ${index + 1}` : "Ce live"}
            </legend>
            <label className="block text-sm font-medium text-ink-200">
              URL ou nom du live
              <input
                name={`channel_${index}`}
                value={channels[index] ?? ""}
                onChange={(event) => onChannelChange(index, event.target.value)}
                placeholder={PLATFORM_PLACEHOLDERS[platform]}
                autoComplete="off"
                spellCheck={false}
                required
                className={inputClass}
              />
            </label>
            <label className="block text-sm font-medium text-ink-200">
              Plateforme
              {fromUrl ? <input type="hidden" name={`platform_${index}`} value={platform} /> : null}
              <select
                name={fromUrl ? undefined : `platform_${index}`}
                value={platform}
                onChange={(event) => {
                  const value = event.target.value as IngestPlatform;
                  setPlatforms((current) =>
                    current.map((item, i) => (i === index ? value : item)),
                  );
                }}
                disabled={fromUrl}
                className={cx(selectClass, fromUrl && "opacity-80")}
              >
                {PLATFORM_OPTIONS.map((option) => (
                  <option key={option.id} value={option.id}>
                    {option.label}
                  </option>
                ))}
              </select>
              {fromUrl ? (
                <span className="mt-1.5 block text-xs text-ink-400">
                  Détectée via l&apos;URL : {PLATFORM_LABELS[platform]}
                </span>
              ) : (
                <span className="mt-1.5 block text-xs text-ink-400">
                  Choisissez la plateforme si vous entrez seulement un pseudo.
                </span>
              )}
            </label>
            <label className="block text-sm font-medium text-ink-200">
              Source vidéo
              <select name={`mode_${index}`} defaultValue={slot.mode || "watch"} className={selectClass}>
                <option value="watch">Suivi par URL (recommandé)</option>
                <option value="rtmp">OBS / Streamlabs (RTMP)</option>
              </select>
            </label>
          </fieldset>
        );
      })}
      <SubmitButton pendingLabel="Vérification…" variant="secondary">
        Enregistrer
      </SubmitButton>
    </Form>
  );
}

/** Create / rotate / revoke — one RTMP URL + stream key for OBS. */
export function StreamKeyManager({
  canManage,
  ingestOnline,
  rtmpUrl,
  existingKey,
  timeZone,
  defaultLabel,
  onIssued,
  compact = false,
  showSource = false,
  source,
}: {
  canManage: boolean;
  ingestOnline: boolean;
  rtmpUrl: string | null;
  existingKey: StreamKey | null;
  timeZone?: string;
  defaultLabel?: string;
  onIssued?: (key: StreamKey) => void;
  /** Shorter copy for onboarding. */
  compact?: boolean;
  /** Settings and live page: one channel per simultaneous live. */
  showSource?: boolean;
  source?: IngestSource;
}) {
  const [freshKey, setFreshKey] = useState<StreamKey | null>(null);
  const activeMeta = freshKey ?? existingKey;
  const clearSecret = freshKey?.stream_key ?? null;
  const serverUrl = freshKey?.rtmps_url ?? existingKey?.rtmps_url ?? rtmpUrl;

  function handleIssued(key: StreamKey) {
    setFreshKey(key);
    onIssued?.(key);
  }

  return (
    <div className="space-y-4">
      {!compact ? (
        <Notice tone="neutral" title="Connexion OBS / Streamlabs">
          Collez ce serveur et la clé. Chaque direct détecté démarre sa propre instance,
          dans la limite de votre offre, puis elle s&apos;éteint quand le direct s&apos;arrête.
          {source && source.slot_count > 1
            ? ` Live 2 : la même clé suivie de /1.`
            : ""}
        </Notice>
      ) : null}

      {!ingestOnline ? (
        <Notice tone="warn" title="Serveur hors ligne">
          Vous pouvez créer votre clé ; la connexion OBS sera possible dès le retour en ligne.
        </Notice>
      ) : null}

      {serverUrl ? (
        <div className="rounded-2xl border border-white/10 bg-ink-950/70 p-4">
          <CopyField label="Serveur OBS / Streamlabs" value={serverUrl} />
          <p className="mt-2 text-xs text-ink-400">
            Service = Personnalisé. Cette adresse ne change pas. Le direct la réveille.
          </p>
        </div>
      ) : null}

      {activeMeta || clearSecret ? (
        <div className="space-y-3 rounded-2xl border border-white/10 bg-ink-950/70 p-4">
          <p className="text-sm font-medium text-white">
            {compact ? "Votre clé STREAMCLIP" : "Clé active"}
            {!compact && activeMeta?.label ? (
              <span className="ml-2 font-normal text-ink-400">· {activeMeta.label}</span>
            ) : null}
          </p>
          {clearSecret ? (
            <>
              <Notice tone="warn" title="Copiez la clé maintenant">
                Elle ne sera plus réaffichée après avoir quitté cette page. L&apos;ancienne clé ne
                fonctionne plus.
              </Notice>
              {serverUrl ? <CopyField label="Serveur" value={serverUrl} /> : null}
              <CopyField label="Clé secrète" value={clearSecret} />
            </>
          ) : (
            <p className="text-sm leading-relaxed text-ink-400">
              {compact
                ? "Le secret n’est plus visible. Régénérez pour l’afficher, puis collez-le dans votre logiciel."
                : timeZone && activeMeta
                  ? `Créée le ${formatDateTime(activeMeta.created_at, timeZone)}${
                      activeMeta.last_used_at
                        ? ` · dernière utilisation ${formatDateTime(activeMeta.last_used_at, timeZone)}`
                        : ""
                    }. Le secret n’est plus affiché — régénérez-le pour en obtenir un nouveau.`
                  : "Le secret n’est plus affiché — régénérez-le pour en obtenir un nouveau."}
            </p>
          )}
        </div>
      ) : null}

      {canManage ? (
        !existingKey && !freshKey ? (
          <IssueOrRotateForm
            action={issueIngestKeyAction}
            submitLabel="Créer ma clé"
            pendingLabel="Création…"
            defaultLabel={defaultLabel}
            onIssued={handleIssued}
          />
        ) : (
          <div className="space-y-4">
            <IssueOrRotateForm
              action={rotateIngestKeyAction}
              submitLabel={compact ? "Régénérer pour afficher le secret" : "Régénérer la clé"}
              pendingLabel="Régénération…"
              defaultLabel={activeMeta?.label || defaultLabel}
              onIssued={handleIssued}
            />
            {!compact ? (
              <Form
                action={revokeIngestKeyAction as (state: FormState) => Promise<FormState>}
                className="space-y-2"
              >
                <SubmitButton variant="danger" pendingLabel="Révocation…">
                  Révoquer la clé
                </SubmitButton>
              </Form>
            ) : null}
          </div>
        )
      ) : (
        <p className="text-sm text-ink-400">
          Seul un administrateur de l&apos;espace peut créer ou régénérer la clé.
        </p>
      )}

      {showSource && canManage && source ? <IngestSourceForm source={source} /> : null}
    </div>
  );
}
