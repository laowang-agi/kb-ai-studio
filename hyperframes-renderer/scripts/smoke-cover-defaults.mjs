import { spawnSync } from "node:child_process";
import fs from "node:fs";
import fsp from "node:fs/promises";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

import pixelmatch from "pixelmatch";
import { PNG } from "pngjs";
import puppeteer from "puppeteer-core";

import { renderCoverSnapshot } from "../src/renderCoverSnapshot.mjs";

const packageDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const repoRoot = path.resolve(packageDir, "..");
const backendDir = path.join(repoRoot, "backend");
const frontendDefaultsPath = path.join(repoRoot, "frontend-b", "src", "api", "cover.ts");
const sharedDefaultsPath = path.join(backendDir, "app", "config", "workflow_step_defaults.v2.json");
const evidenceDir = path.join(repoRoot, ".tmp", "subtitle-cover-v2", "P2", "cover-defaults");
const width = 720;
const height = 1280;

function findExecutable(candidates) {
  return candidates.find((candidate) => candidate && fs.existsSync(candidate)) || "";
}

const chromePath = findExecutable([
  process.env.PUPPETEER_EXECUTABLE_PATH,
  process.env.CHROME_BIN,
  "C:/Program Files/Google/Chrome/Application/chrome.exe",
  "C:/Program Files (x86)/Google/Chrome/Application/chrome.exe",
]);
if (!chromePath) throw new Error("No Chromium/Chrome executable found");
process.env.PUPPETEER_EXECUTABLE_PATH = chromePath;

const pythonPath = findExecutable([
  process.env.PYTHON_EXE,
  path.join(repoRoot, "env", "python.exe"),
  process.platform === "win32" ? "python.exe" : "python3",
]);
if (!pythonPath) throw new Error("No Python executable found for backend schema probe");

function readFrontendDefaults() {
  const source = fs.readFileSync(frontendDefaultsPath, "utf8");
  const start = source.indexOf("export const DEFAULT_COVER_STYLE");
  if (start < 0) throw new Error("DEFAULT_COVER_STYLE was not found in frontend-b/src/api/cover.ts");
  const block = source.slice(start, start + 400);
  if (!/WORKFLOW_COVER_STYLE_DEFAULTS/.test(block)) {
    throw new Error("DEFAULT_COVER_STYLE no longer imports the backend-owned workflow cover defaults");
  }
  const document = JSON.parse(fs.readFileSync(sharedDefaultsPath, "utf8"));
  const coverStyle = document?.steps?.step7_cover?.style;
  if (!coverStyle || typeof coverStyle !== "object") {
    throw new Error(`Missing steps.step7_cover.style in ${sharedDefaultsPath}`);
  }
  return {
    bottom_margin: Number(coverStyle.bottom_margin),
    align: String(coverStyle.align),
    position_y: Number(coverStyle.position_y),
  };
}

function readBackendResolvedStyles(frontendDefaults) {
  const probe = `
import json
import os
import app.api.deps as deps

deps.get_project_service = lambda: object()

from app.api.schemas.cover_schemas import ProjectCoverPreviewRequest
from app.api.routers.cover import _build_cover_style_config

frontend = json.loads(os.environ["KB_FRONTEND_COVER_DEFAULTS"])
omitted = ProjectCoverPreviewRequest(title_text="P2.7 default alignment")
explicit = ProjectCoverPreviewRequest(title_text="P2.7 default alignment", **frontend)

def selected(payload):
    return {
        "bottom_margin": payload.bottom_margin,
        "align": payload.align,
        "position_y": payload.position_y,
    }

print(json.dumps({
    "omittedRequestBody": {},
    "explicitRequestBody": frontend,
    "omittedSchemaDefaults": selected(omitted),
    "explicitSchemaValues": selected(explicit),
    "omittedStyleConfig": _build_cover_style_config(omitted),
    "explicitStyleConfig": _build_cover_style_config(explicit),
}))
`;
  const result = spawnSync(pythonPath, ["-c", probe], {
    cwd: backendDir,
    encoding: "utf8",
    env: {
      ...process.env,
      KB_FRONTEND_COVER_DEFAULTS: JSON.stringify(frontendDefaults),
    },
  });
  if (result.status !== 0) {
    throw new Error(`Backend schema probe failed:\n${result.stderr || result.stdout}`);
  }
  const output = String(result.stdout || "").trim().split(/\r?\n/).filter(Boolean).at(-1);
  return JSON.parse(output);
}

function createBaseImage(filePath) {
  const png = new PNG({ width, height });
  for (let y = 0; y < height; y += 1) {
    for (let x = 0; x < width; x += 1) {
      const index = (y * width + x) << 2;
      png.data[index] = Math.round(24 + 54 * x / width);
      png.data[index + 1] = Math.round(54 + 72 * y / height);
      png.data[index + 2] = Math.round(96 + 60 * (x + y) / (width + height));
      png.data[index + 3] = 255;
    }
  }
  fs.writeFileSync(filePath, PNG.sync.write(png));
}

async function inspectBounds(browser, compositionDir) {
  const page = await browser.newPage();
  try {
    await page.setViewport({ width, height, deviceScaleFactor: 1 });
    await page.goto(pathToFileURL(path.join(compositionDir, "index.html")).href, { waitUntil: "load" });
    await page.waitForFunction(() => typeof window.__kbGetCoverBounds === "function");
    return await page.evaluate(async () => {
      await document.fonts.ready;
      await Promise.all(Array.from(document.images).map((image) => image.complete
        ? Promise.resolve()
        : new Promise((resolve) => {
          image.addEventListener("load", resolve, { once: true });
          image.addEventListener("error", resolve, { once: true });
        })));
      await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
      const bounds = window.__kbGetCoverBounds();
      const stageRect = document.getElementById("stage").getBoundingClientRect();
      const layerRect = document.getElementById("title-layer").getBoundingClientRect();
      const actual = {
        x: layerRect.left - stageRect.left,
        y: layerRect.top - stageRect.top,
        width: layerRect.width,
        height: layerRect.height,
      };
      const maxBoundsErrorPx = Math.max(
        ...["x", "y", "width", "height"].map((key) => Math.abs(bounds[key] - actual[key])),
      );
      const centerErrorPx = {
        x: Math.abs(bounds.x + bounds.width / 2 - bounds.anchorX),
        y: Math.abs(bounds.y + bounds.height / 2 - bounds.anchorY),
      };
      return {
        bounds,
        actual,
        maxBoundsErrorPx,
        centerErrorPx,
        computed: {
          left: getComputedStyle(document.getElementById("title-layer")).left,
          top: getComputedStyle(document.getElementById("title-layer")).top,
          transform: getComputedStyle(document.getElementById("title-layer")).transform,
          textAlign: getComputedStyle(document.getElementById("title-fill")).textAlign,
        },
      };
    });
  } finally {
    await page.close();
  }
}

await fsp.rm(evidenceDir, { recursive: true, force: true });
await fsp.mkdir(evidenceDir, { recursive: true });

const frontendDefaults = readFrontendDefaults();
const backend = readBackendResolvedStyles(frontendDefaults);
const baseImagePath = path.join(evidenceDir, "base.png");
const omittedPath = path.join(evidenceDir, "omitted-defaults.png");
const explicitPath = path.join(evidenceDir, "explicit-frontend-defaults.png");
createBaseImage(baseImagePath);

const commonInput = {
  baseImagePath,
  width,
  height,
  titleText: "P2.7 DEFAULT ALIGNMENT",
  overlayText: true,
  imageBlurStrength: 0,
  fontFamily: "Arial",
  compositionTemplate: "classic-title",
  quality: "draft",
};
const omittedRender = await renderCoverSnapshot(
  {
    ...commonInput,
    jobId: "p2-cover-defaults-omitted",
    outputPath: omittedPath,
    style: backend.omittedStyleConfig,
  },
  { allowedRoots: [evidenceDir], timeoutMs: 120000 },
);
const explicitRender = await renderCoverSnapshot(
  {
    ...commonInput,
    jobId: "p2-cover-defaults-explicit",
    outputPath: explicitPath,
    style: backend.explicitStyleConfig,
  },
  { allowedRoots: [evidenceDir], timeoutMs: 120000 },
);

const omittedPng = PNG.sync.read(fs.readFileSync(omittedPath));
const explicitPng = PNG.sync.read(fs.readFileSync(explicitPath));
const diffPng = new PNG({ width, height });
const mismatchedPixels = pixelmatch(
  omittedPng.data,
  explicitPng.data,
  diffPng.data,
  width,
  height,
  { threshold: 0.1 },
);
const diffPath = path.join(evidenceDir, "omitted-vs-explicit-diff.png");
fs.writeFileSync(diffPath, PNG.sync.write(diffPng));

const browser = await puppeteer.launch({
  executablePath: chromePath,
  headless: "new",
  args: [
    "--no-sandbox",
    "--disable-setuid-sandbox",
    "--disable-dev-shm-usage",
    "--disable-gpu",
    "--use-angle=swiftshader",
    "--font-render-hinting=none",
    "--force-color-profile=srgb",
  ],
});
let omittedBounds;
let explicitBounds;
try {
  omittedBounds = await inspectBounds(browser, omittedRender.compositionDir);
  explicitBounds = await inspectBounds(browser, explicitRender.compositionDir);
} finally {
  await browser.close();
}

const schemaMatchesFrontend = JSON.stringify(backend.omittedSchemaDefaults) === JSON.stringify(frontendDefaults)
  && JSON.stringify(backend.explicitSchemaValues) === JSON.stringify(frontendDefaults);
const styleConfigsMatch = JSON.stringify(backend.omittedStyleConfig) === JSON.stringify(backend.explicitStyleConfig);
const report = {
  ok: schemaMatchesFrontend
    && styleConfigsMatch
    && mismatchedPixels === 0
    && omittedBounds.maxBoundsErrorPx <= 0.75
    && explicitBounds.maxBoundsErrorPx <= 0.75
    && Math.max(omittedBounds.centerErrorPx.x, omittedBounds.centerErrorPx.y) <= 0.75
    && Math.max(explicitBounds.centerErrorPx.x, explicitBounds.centerErrorPx.y) <= 0.75,
  frontendDefaults,
  backend,
  schemaMatchesFrontend,
  styleConfigsMatch,
  productionRender: {
    dimensions: { width, height },
    mismatchedPixels,
    mismatchRatio: mismatchedPixels / (width * height),
    omitted: {
      outputPath: omittedPath,
      compositionDir: omittedRender.compositionDir,
      elapsedMs: omittedRender.elapsedMs,
      frameCount: omittedRender.frameCount,
      bounds: omittedBounds,
    },
    explicit: {
      outputPath: explicitPath,
      compositionDir: explicitRender.compositionDir,
      elapsedMs: explicitRender.elapsedMs,
      frameCount: explicitRender.frameCount,
      bounds: explicitBounds,
    },
    diffPath,
  },
};

const reportPath = path.join(evidenceDir, "report.json");
await fsp.writeFile(reportPath, `${JSON.stringify(report, null, 2)}\n`, "utf8");
console.log(JSON.stringify(report, null, 2));
if (!report.ok) throw new Error(`P2.7 cover default smoke failed; see ${reportPath}`);
