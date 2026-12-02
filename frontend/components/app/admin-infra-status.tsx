import { StatusBadge } from "@/components/app/admin-analytics";
import { Card } from "@/components/ui/primitives";
import type { AdminInfra } from "@/types/api";

export function AdminInfraStatus({ infra }: { infra: AdminInfra }) {
  const { speech_spot: speech, edge } = infra;
  return (
    <div className="grid gap-4 sm:grid-cols-2">
      <Card className="space-y-3 p-5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-sm font-medium text-white">Speech spot</h2>
          <StatusBadge status={speech.status} />
        </div>
        <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 text-sm">
          <dt className="text-ink-400">Host</dt>
          <dd className="font-mono text-xs text-ink-100">
            {speech.public_hostname ?? "—"}
          </dd>
          <dt className="text-ink-400">EC2</dt>
          <dd className="font-mono text-xs text-ink-100">{speech.instance_id ?? "—"}</dd>
          {speech.power ? (
            <>
              <dt className="text-ink-400">Power</dt>
              <dd className="font-mono text-xs text-ink-100">{speech.power}</dd>
            </>
          ) : null}
          {speech.error ? (
            <>
              <dt className="text-ink-400">Erreur</dt>
              <dd className="text-xs text-red-300">{speech.error}</dd>
            </>
          ) : null}
        </dl>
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
