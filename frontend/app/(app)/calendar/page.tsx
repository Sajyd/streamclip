import type { Metadata } from "next";
import { Suspense } from "react";

import { CancelPublicationButton } from "@/components/app/cancel-publication-button";
import { ButtonLink } from "@/components/ui/button";
import { Badge, Card, CardDescription, CardTitle, Skeleton } from "@/components/ui/primitives";
import { getSocialPublications, requireSession } from "@/lib/dal";
import { formatDateTime } from "@/lib/format";

export const metadata: Metadata = { title: "Calendrier" };

const PATH = "/calendar";

const PLATFORM_LABELS: Record<string, string> = {
  youtube: "YouTube",
  tiktok: "TikTok",
  instagram: "Instagram",
};

const STATUS_LABELS: Record<string, string> = {
  draft: "Brouillon",
  scheduled: "Programmée",
  queued: "En file",
  uploading: "Envoi…",
  processing: "Traitement",
  published: "Publiée",
  failed: "Échec",
  canceled: "Annulée",
  manual_required: "Action manuelle",
};

const STATUS_TONE: Record<string, "ok" | "warn" | "danger" | "neutral"> = {
  scheduled: "ok",
  queued: "neutral",
  uploading: "neutral",
  processing: "neutral",
  published: "ok",
  failed: "danger",
  canceled: "neutral",
  manual_required: "warn",
  draft: "neutral",
};

async function Calendar() {
  const { token, me } = await requireSession(PATH);
  const publications = await getSocialPublications(token, PATH, { limit: 50 });
  const timeZone = me.user.timezone || "Europe/Paris";

  return (
    <div className="space-y-8">
      <div>
        <p className="text-xs font-medium tracking-[0.16em] text-ink-400 uppercase">Calendrier</p>
        <h1 className="mt-2 text-3xl font-semibold tracking-tight text-white">
          Publications programmées
        </h1>
        <p className="mt-1.5 max-w-2xl text-sm text-ink-300">
          Suivez chaque publication planifiée ou envoyée : plateforme, statut, date et lien
          externe. Annulez une entrée tant qu’elle n’est pas partie.
        </p>
      </div>

      {publications.items.length === 0 ? (
        <Card>
          <CardTitle>Aucune publication pour l’instant</CardTitle>
          <CardDescription className="mt-2 max-w-xl leading-relaxed">
            Dès qu’un clip est publié ou programmé depuis la bibliothèque, ou via la publication
            automatique dans Paramètres, il apparaît ici.
          </CardDescription>
          <div className="mt-6 flex flex-wrap gap-2">
            <ButtonLink href="/clips" size="sm">
              Voir les clips
            </ButtonLink>
            <ButtonLink href="/settings" variant="secondary" size="sm">
              Paramètres sociaux
            </ButtonLink>
          </div>
        </Card>
      ) : (
        <ul className="space-y-3">
          {publications.items.map((item) => {
            const when = item.scheduled_at || item.published_at || item.created_at;
            const canCancel = ["draft", "scheduled", "queued", "failed", "manual_required"].includes(
              item.status,
            );
            return (
              <li key={item.id} className="surface p-5 sm:p-6">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="min-w-0 space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <h2 className="truncate font-semibold text-white">
                        {item.title || "Clip sans titre"}
                      </h2>
                      <Badge tone={STATUS_TONE[item.status] ?? "neutral"}>
                        {STATUS_LABELS[item.status] ?? item.status}
                      </Badge>
                      <Badge tone="neutral">
                        {PLATFORM_LABELS[item.platform] ?? item.platform}
                      </Badge>
                    </div>
                    <p className="text-sm text-ink-400">{formatDateTime(when, timeZone)}</p>
                    {item.last_error ? (
                      <p className="text-sm text-warn-300">{item.last_error}</p>
                    ) : null}
                    {item.external_url ? (
                      <a
                        href={item.external_url}
                        target="_blank"
                        rel="noreferrer"
                        className="text-sm text-brand-300 hover:underline"
                      >
                        Ouvrir la publication
                      </a>
                    ) : null}
                  </div>
                  <div className="flex flex-wrap gap-2">
                    {item.clip_id ? (
                      <ButtonLink href="/clips" variant="secondary" size="sm">
                        Clips
                      </ButtonLink>
                    ) : null}
                    {canCancel ? <CancelPublicationButton publicationId={item.id} /> : null}
                  </div>
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}

export default function CalendarPage() {
  return (
    <Suspense fallback={<Skeleton className="h-64 w-full" />}>
      <Calendar />
    </Suspense>
  );
}
