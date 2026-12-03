import { NextResponse } from "next/server";

import { api } from "@/lib/api";
import { accessTokenForMutation } from "@/lib/session";

type WatchSync = {
  live: boolean | null;
  status: string;
  message: string;
};

/** Ping saved watch URLs without booting EC2 unless the platform is live. */
export async function POST() {
  const token = await accessTokenForMutation();
  if (!token) {
    return NextResponse.json(
      { live: null, status: "unauthorized", message: "Session expirée" },
      { status: 401 },
    );
  }
  const result = await api<WatchSync>("/ingest/watch-sync", {
    method: "POST",
    token,
    body: {},
  });
  if (!result.ok) {
    return NextResponse.json(
      {
        live: null,
        status: "error",
        message: result.error.message,
      },
      { status: result.error.status || 503 },
    );
  }
  return NextResponse.json(result.data, {
    headers: { "Cache-Control": "no-store" },
  });
}
