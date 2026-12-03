"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";

import { StatusBadge } from "@/components/app/admin-analytics";
import { Card } from "@/components/ui/primitives";
import type { AdminInfra, AdminSpeechSpot } from "@/types/api";

const PHASE_LABEL: Record<string, string> = {
  booting: "Démarrage",
  downloading: "Téléchargement du modèle",
  loading: "Chargement sur le GPU",
  ready: "Modèle prêt",
  error: "Arrêt après erreur",
};

function loading(speech: AdminSpeechSpot): boolean {
  if (speech.load_phase === "booting" || speech.load_phase === "downloading" || speech.load_phase === "loading") {
    return true;
  }
  return speech.status === "starting" && !speech.load_phase;
}

function SpeechSpotWatch({ active }: { active: boolean }) {
  const router = useRouter();
  useEffect(() => {
    if (!active) return;
    const id = window.setInterval(() => router.refresh(), 8000);
    return () => window.clearInterval(id);
  }, [active, router]);
  return null;
}

export function SpeechSpotDetails({ speech }: { speech: AdminSpeechSpot }) {
  const phase = speech.load_phase ?? "";
  const progress = speech.load_progress;
  const showBar = progress !== null && progress !== undefined && (phase === "downloading" || phase === "loading");
  return (
    <>
      <SpeechSpotWatch active={loading(speech)} />
      <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 text-sm">
        <dt className="text-ink-400">Statut</dt>
        <dd>
          <StatusBadge status={speech.status} />
        </dd>
        <dt className="text-ink-400">Host</dt>
        <dd className="font-mono text-xs text-ink-100">{speech.public_hostname ?? "—"}</dd>
        <dt className="text-ink-400">EC2</dt>
        <dd className="font-mono text-xs text-ink-100">{speech.instance_id ?? "—"}</dd>
        {speech.power ? (
          <>
            <dt className="text-ink-400">Power</dt>
            <dd className="font-mono text-xs text-ink-100">{speech.power}</dd>
          </>
        ) : null}
        {phase ? (
          <>
            <dt className="text-ink-400">Chargement</dt>
            <dd className="text-xs text-ink-100">
              {PHASE_LABEL[phase] ?? phase}
              {speech.load_detail ? ` — ${speech.load_detail}` : ""}
            </dd>
          </>
        ) : null}
        {speech.error ? (
          <>
            <dt className="text-ink-400">Erreur</dt>
            <dd className="text-xs text-red-300">{speech.error}</dd>
          </>
        ) : null}
      </dl>
      {showBar ? (
        <div
          className="h-1.5 overflow-hidden rounded-full bg-ink-800"
          role="progressbar"
          aria-valuenow={progress}
          aria-valuemin={0}
          aria-valuemax={100}
          aria-label="Progression du modèle"
        >
          <div className="h-full bg-emerald-400" style={{ width: `${progress}%` }} />
        </div>
      ) : null}
      {speech.log.length > 0 ? (
        <pre
          aria-label="Journal du speech spot"
          className="max-h-48 overflow-auto rounded-md bg-ink-950 p-3 font-mono text-[11px] leading-relaxed text-ink-200"
        >
          {speech.log.join("\n")}
        </pre>
      ) : null}
    </>
  );
}

export function AdminInfraStatus({ infra }: { infra: AdminInfra }) {
  const { speech_spot: speech, edge } = infra;
  return (
    <div className="grid gap-4 sm:grid-cols-2">
      <Card className="space-y-3 p-5">
        <h2 className="text-sm font-medium text-white">Speech spot</h2>
        <SpeechSpotDetails speech={speech} />
      </Card>

      <Card className="space-y-3 p-5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-sm font-medium text-white">Edge</h2>
          <StatusBadge status={edge.status} />
        </div>
        <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 text-sm">
          <dt className="text-ink-400">Host</dt>
          <dd className="font-mono text-xs text-ink-100">{edge.host ?? "—"}</dd>
          <dt className="text-ink-400">RTMP</dt>
          <dd className="font-mono text-xs break-all text-ink-100">{edge.rtmp_url ?? "—"}</dd>
        </dl>
      </Card>
    </div>
  );
}
