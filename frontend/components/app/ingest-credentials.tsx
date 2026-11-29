"use client";

import { useActionState, useEffect, useRef, useState } from "react";

import {
  issueIngestKeyAction,
  resolveIngestAction,
  revokeIngestKeyAction,
  rotateIngestKeyAction,
  saveIngestSourceAction,
  type IssueKeyState,
  type ResolveState,
} from "@/app/actions/ingest";
import { buttonClasses } from "@/components/ui/button";
import { Field, Form, SubmitButton } from "@/components/ui/form";
import { toast, useActionToast } from "@/components/ui/toast";
import { Notice } from "@/components/ui/primitives";
import { idleState, type FormState } from "@/lib/form-state";
import { cx, formatDateTime } from "@/lib/format";
import type { IngestSource, StreamKey } from "@/types/api";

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

/** Channel name and video source for each live the plan allows. */
export function IngestSourceForm({ source }: { source: IngestSource }) {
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

  return (
    <Form action={saveIngestSourceAction} className="space-y-4">
      <input type="hidden" name="slot_count" value={source.slot_count} />
      <p className="text-sm text-ink-400">
        Le chat, la parole et le volume décident du clip sur chaque live. Seule la vidéo
        change : OBS en RTMP, ou streamlink si ce n&apos;est pas votre live. Aucun compte
        Twitch à connecter. Un nom introuvable ou un chat muet s&apos;affiche ici pour que
        vous corrigiez.
        {source.slot_count > 1
          ? ` Votre offre a ${source.slot_count} lives : chacun a son nom et sa source. Le second ouvre un second serveur RTMP, ou un second streamlink.`
          : " Pris en compte au prochain démarrage du serveur."}
      </p>
      {source.slots.map((slot, index) => (
        <fieldset key={index} className="space-y-3 rounded-2xl border border-white/10 p-4">
          <legend className="px-1 text-sm font-medium text-white">
            {source.slot_count > 1 ? `Live ${index + 1}` : "Ce live"}
          </legend>
          <label className="block text-sm font-medium text-ink-200">
            Vidéo
            <select name={`mode_${index}`} defaultValue={slot.mode} className={selectClass}>
              <option value="rtmp">Mon live — vidéo OBS (RTMP)</option>
              <option value="watch">Pas mon live — vidéo streamlink</option>
            </select>
          </label>
          <Field
            name={`channel_${index}`}
            label="Nom de chaîne Twitch"
            defaultValue={slot.channel}
            placeholder="xqc"
            autoComplete="off"
            spellCheck={false}
            required
          />
        </fieldset>
      ))}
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
  rtmpUrl: _rtmpUrl,
  existingKey,
  timeZone,
  defaultLabel,
  onIssued,
  onServer,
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
  /** Called once the dedicated instance is listening, with its RTMP URL. */
  onServer?: (url: string) => void;
  /** Shorter copy for onboarding. */
  compact?: boolean;
  /** Settings and live page: one channel per simultaneous live. */
  showSource?: boolean;
  source?: IngestSource;
}) {
  const [freshKey, setFreshKey] = useState<StreamKey | null>(null);
  const [resolveState, resolveAction, resolvePending] = useActionState(
    resolveIngestAction,
    { ...idleState } satisfies ResolveState,
  );
  useActionToast(resolveState);
  const resolveStatus = resolveState.resolve?.status ?? null;
  const spotUrl =
    resolveStatus === "ready" ? (resolveState.resolve?.rtmp_url ?? null) : null;
  const activeMeta = freshKey ?? existingKey;
  const clearSecret = freshKey?.stream_key ?? null;
  const [gaveUp, setGaveUp] = useState(false);
  const waiting = !gaveUp && (resolveStatus === "starting" || resolvePending);
  const pollServer = useRef("false");
  const polls = useRef(0);
  const onServerRef = useRef(onServer);
  onServerRef.current = onServer;

  useEffect(() => {
    if (spotUrl) onServerRef.current?.(spotUrl);
  }, [spotUrl]);

  useEffect(() => {
    if (resolveStatus !== "starting") {
      polls.current = 0;
      setGaveUp(false);
      return;
    }
    if (polls.current >= 48) {
      setGaveUp(true);
      toast("Le serveur met trop de temps à répondre. Relancez-le.", "error");
      return;
    }
    const timer = window.setTimeout(() => {
      polls.current += 1;
      const data = new FormData();
      data.set("new_server", pollServer.current);
      resolveAction(data);
    }, 5000);
    return () => window.clearTimeout(timer);
  }, [resolveStatus, resolveState, resolveAction]);

  function handleIssued(key: StreamKey) {
    setFreshKey(key);
    onIssued?.(key);
  }

  return (
    <div className="space-y-4">
      {!compact ? (
        <Notice tone="neutral" title="Connexion OBS / Streamlabs">
          Le serveur est éteint tant que personne n&apos;est en live. Démarrez-le ici : il
          s&apos;allume, puis l&apos;adresse de cette instance apparaît. Collez-la dans OBS avec
          la clé. Un second live ouvre une autre instance.
        </Notice>
      ) : null}

      {!ingestOnline ? (
        <Notice tone="warn" title="Serveur hors ligne">
          Vous pouvez créer votre clé ; la connexion OBS sera possible dès le retour en ligne.
        </Notice>
      ) : null}

      {waiting ? (
        <Notice tone="warn" title="Démarrage du serveur">
          {resolveState.resolve?.message ||
            "Instance éteinte. Elle démarre — l'adresse OBS s'affiche dès qu'elle écoute."}
        </Notice>
      ) : null}

      {spotUrl ? (
        <div className="rounded-2xl border border-white/10 bg-ink-950/70 p-4">
          <CopyField label="Serveur OBS / Streamlabs" value={spotUrl} />
          <p className="mt-2 text-xs text-ink-400">
            Service = Personnalisé. Cette adresse est celle de l&apos;instance qui vient de
            démarrer. Elle ne sert qu&apos;à ce live.
          </p>
        </div>
      ) : null}

      {activeMeta || canManage ? (
        <form
          action={resolveAction}
          className="flex flex-wrap gap-2"
          onSubmit={(event) => {
            const submitter = (event.nativeEvent as SubmitEvent).submitter;
            pollServer.current = submitter?.getAttribute("value") === "true" ? "true" : "false";
            polls.current = 0;
            setGaveUp(false);
          }}
        >
          <button
            type="submit"
            name="new_server"
            value="false"
            disabled={waiting}
            className={buttonClasses({ variant: "secondary" })}
          >
            {waiting ? "Démarrage…" : spotUrl ? "Rafraîchir le serveur" : "Démarrer le serveur de ce live"}
          </button>
          {spotUrl ? (
            <button
              type="submit"
              name="new_server"
              value="true"
              disabled={waiting}
              className={buttonClasses({ variant: "secondary" })}
            >
              Autre live (nouvelle IP)
            </button>
          ) : null}
        </form>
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
              {spotUrl ? <CopyField label="Serveur" value={spotUrl} /> : null}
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
