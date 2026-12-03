/**
 * Bundle ViralHighlight and upload that Remotion site to S3.
 *
 *   AWS_PROFILE=streamclip npm run deploy-site
 *
 * Prints the s3:// URL to store in REMOTION_SERVE_URL.
 */
import path from "node:path";
import { fileURLToPath } from "node:url";
import { execFile } from "node:child_process";

import { bundle } from "@remotion/bundler";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");
const ENTRY = path.resolve(ROOT, "frontend/remotion/index.ts");
const PUBLIC_DIR = path.resolve(ROOT, "frontend/public");
const BUCKET = process.env.S3_BUCKET || "stream-clip";
const REGION = process.env.S3_REGION || process.env.AWS_REGION || "eu-north-1";
const PREFIX = process.env.REMOTION_SITE_PREFIX || "tmp/remotion-site/viral-highlight";

const outDir = await bundle({
  entryPoint: ENTRY,
  publicDir: PUBLIC_DIR,
  webpackOverride: (config) => config,
});

await new Promise((resolve, reject) => {
  execFile(
    "aws",
    ["s3", "sync", outDir, `s3://${BUCKET}/${PREFIX}`, "--region", REGION, "--delete"],
    (error, _stdout, stderr) => {
      if (error) reject(new Error(stderr || error.message));
      else resolve();
    },
  );
});

process.stdout.write(`s3://${BUCKET}/${PREFIX}\n`);
