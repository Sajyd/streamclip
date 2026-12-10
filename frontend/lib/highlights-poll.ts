import type { Highlight, HighlightList } from "@/types/api";

/** Browser fetch poll. Null means the request failed; an empty list is a real result. */
export async function fetchHighlights(signal?: AbortSignal): Promise<Highlight[] | null> {
  try {
    const res = await fetch("/api/live/highlights?limit=6&sort=date&order=desc&summary=1", {
      cache: "no-store",
      credentials: "same-origin",
      signal,
    });
    if (!res.ok) return null;
    const data = (await res.json()) as HighlightList;
    return data.items ?? [];
  } catch {
    return null;
  }
}

/** Poll one highlight (clip_status). Null means the request failed. */
export async function fetchHighlight(
  id: string,
  signal?: AbortSignal,
): Promise<Highlight | null> {
  try {
    const res = await fetch(`/api/live/highlights/${id}`, {
      cache: "no-store",
      credentials: "same-origin",
      signal,
    });
    if (!res.ok) return null;
    return (await res.json()) as Highlight;
  } catch {
    return null;
  }
}

export function mostRecentHighlights(items: Highlight[], limit = 6): Highlight[] {
  return [...items]
    .sort((a, b) => (a.created_at < b.created_at ? 1 : a.created_at > b.created_at ? -1 : 0))
    .slice(0, limit);
}
