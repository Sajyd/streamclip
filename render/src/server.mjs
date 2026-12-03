/**
 * Remotion render site.
 *
 *   RENDER_SECRET=... PORT=8088 npm start
 *
 * POST /renders
 *   Header X-Streamclip-Render-Secret
 *   { composition, clip_id, version_id, input_props, upload_url, content_type, callback_url }
 *
 * Renders ViralHighlight, PUTs the MP4 to upload_url, then POSTs the callback.
 * The first boot downloads Chrome for @remotion/renderer.
 */
import { createServer } from "node:http";
import { mkdtemp, readFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { execFile } from "node:child_process";
import { access } from "node:fs/promises";

import { bundle } from "@remotion/bundler";
import { renderMedia, selectComposition } from "@remotion/renderer";

const PORT = Number(process.env.PORT || 8088);
const SECRET = process.env.RENDER_SECRET || "";
const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");
const ENTRY = path.resolve(ROOT, "frontend/remotion/index.ts");
const PUBLIC_DIR = path.resolve(ROOT, "frontend/public");
const CONFIGURED_SITE = process.env.REMOTION_SERVE_URL || "";

let bundlePromise = null;

function run(cmd, args) {
  return new Promise((resolve, reject) => {
    execFile(cmd, args, (error, stdout, stderr) => {
      if (error) {
        reject(new Error(stderr || error.message));
        return;
      }
      resolve(stdout);
    });
  });
}

async function serveUrl() {
  if (bundlePromise) return bundlePromise;
  bundlePromise = (async () => {
    if (CONFIGURED_SITE.startsWith("s3://")) {
      const dir = path.join(tmpdir(), "streamclip-remotion-site");
      const marker = path.join(dir, "index.html");
      try {
        await access(marker);
      } catch {
        await run("aws", [
          "s3",
          "sync",
          CONFIGURED_SITE,
          dir,
          "--region",
          process.env.AWS_REGION || process.env.S3_REGION || "eu-north-1",
        ]);
      }
      return dir;
    }
    if (CONFIGURED_SITE) return CONFIGURED_SITE;
    return bundle({
      entryPoint: ENTRY,
      publicDir: PUBLIC_DIR,
      webpackOverride: (config) => config,
    });
  })();
  return bundlePromise;
}

function readBody(req) {
  return new Promise((resolve, reject) => {
    const chunks = [];
    req.on("data", (chunk) => chunks.push(chunk));
    req.on("end", () => {
      try {
        resolve(JSON.parse(Buffer.concat(chunks).toString("utf8") || "{}"));
      } catch (error) {
        reject(error);
      }
    });
    req.on("error", reject);
  });
}

async function callback(url, body) {
  await fetch(url, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-Streamclip-Render-Secret": SECRET,
    },
    body: JSON.stringify(body),
  });
}

async function renderJob(job) {
  const dir = await mkdtemp(path.join(tmpdir(), "streamclip-render-"));
  const output = path.join(dir, "clip.mp4");
  try {
    const bundled = await serveUrl();
    const composition = await selectComposition({
      serveUrl: bundled,
      id: job.composition || "ViralHighlight",
      inputProps: job.input_props,
    });
    await renderMedia({
      composition,
      serveUrl: bundled,
      codec: "h264",
      outputLocation: output,
      inputProps: job.input_props,
    });
    const bytes = await readFile(output);
    const uploaded = await fetch(job.upload_url, {
      method: "PUT",
      headers: { "Content-Type": job.content_type || "video/mp4" },
      body: bytes,
    });
    if (!uploaded.ok) {
      throw new Error(`upload ${uploaded.status}`);
    }
    await callback(job.callback_url, {
      clip_id: job.clip_id,
      version_id: job.version_id,
      status: "ready",
      size_bytes: bytes.length,
    });
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error);
    console.error("render_failed", job.clip_id, message);
    try {
      await callback(job.callback_url, {
        clip_id: job.clip_id,
        version_id: job.version_id,
        status: "failed",
        error: message.slice(0, 900),
      });
    } catch (callbackError) {
      console.error("callback_failed", callbackError);
    }
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
}

const server = createServer(async (req, res) => {
  if (req.method === "GET" && req.url === "/health") {
    res.writeHead(200, { "Content-Type": "application/json" });
    res.end(JSON.stringify({ ok: true }));
    return;
  }
  if (req.method !== "POST" || req.url !== "/renders") {
    res.writeHead(404);
    res.end();
    return;
  }
  if (!SECRET || req.headers["x-streamclip-render-secret"] !== SECRET) {
    res.writeHead(401);
    res.end();
    return;
  }
  let job;
  try {
    job = await readBody(req);
  } catch {
    res.writeHead(400);
    res.end();
    return;
  }
  if (!job.upload_url || !job.callback_url || !job.input_props?.src) {
    res.writeHead(400);
    res.end();
    return;
  }
  res.writeHead(202, { "Content-Type": "application/json" });
  res.end(JSON.stringify({ accepted: true }));
  void renderJob(job);
});

server.listen(PORT, () => {
  console.log(`remotion render site listening on :${PORT}`);
});
