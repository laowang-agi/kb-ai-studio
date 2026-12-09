import fs from "node:fs";
import fsp from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { createHash, randomUUID } from "node:crypto";
import { DEFAULT_CONFIG, createRenderJob, executeRenderJob } from "@hyperframes/producer";
import { resolveBrowserExecutable } from "./browserExecutable.mjs";
import { buildCoverCompositionHtml } from "./coverComposition.mjs";

const moduleDir = path.dirname(fileURLToPath(import.meta.url));
const packageDir = path.resolve(moduleDir, "..");
const gsapSourcePath = path.join(packageDir, "node_modules", "gsap", "dist", "gsap.min.js");

function safeName(value, fallback) {
  const raw = String(value || "").trim();
  const safe = raw.replace(/[^A-Za-z0-9_.-]+/g, "_").replace(/^[._-]+|[._-]+$/g, "");
  return safe || fallback;
}

function isInside(root, candidate) {
  const rel = path.relative(path.resolve(root), path.resolve(candidate));
  return rel === "" || (rel && !rel.startsWith("..") && !path.isAbsolute(rel));
}

export function parseAllowedRoots(value) {
  return String(value || "")
    .split(path.delimiter)
    .map((item) => item.trim())
    .filter(Boolean)
    .map((item) => path.resolve(item));
}

export function assertAllowedPath(label, candidate, allowedRoots) {
  const resolved = path.resolve(String(candidate || ""));
  if (!allowedRoots.length || allowedRoots.some((root) => isInside(root, resolved))) {
    return resolved;
  }
  const rootList = allowedRoots.join(", ");
  throw new Error(`${label} is outside allowed renderer roots: ${resolved} not in ${rootList}`);
}

export async function buildCoverCompositionFromInput(input) {
  return buildCoverCompositionHtml({
    width: input.width || 1080,
    height: input.height || 1920,
    baseImageSrc: input.baseImageSrc || input.baseImageUrl || "",
    fontSrc: input.fontSrc || input.fontUrl || "",
    fontFamily: String(input.fontFamily || input.style?.font_name || "Arial"),
    gsapSrc: input.gsapSrc || "./vendor/gsap.min.js",
    inlineGsapCode: input.inlineGsapCode || "",
    titleText: input.titleText || "",
    overlayText: input.overlayText !== false,
    imageBlurStrength: input.imageBlurStrength || 0,
    style: input.style || {},
    compositionTemplate: input.compositionTemplate || input.templateId || input.style?.composition_template || "classic-title",
    textLayers: input.textLayers,
  });
}

export async function buildCoverPreviewComposition(input) {
  return buildCoverCompositionHtml({
    width: input.width || 1080,
    height: input.height || 1920,
    baseImageSrc: input.baseImageSrc || input.baseImageUrl || "",
    fontSrc: input.fontSrc || input.fontUrl || "",
    fontFamily: String(input.fontFamily || input.style?.font_name || "Arial"),
    inlineGsapCode: await fsp.readFile(gsapSourcePath, "utf8"),
    titleText: input.titleText || "",
    overlayText: input.overlayText !== false,
    imageBlurStrength: input.imageBlurStrength || 0,
    style: input.style || {},
    compositionTemplate: input.compositionTemplate || input.templateId || input.style?.composition_template || "classic-title",
    textLayers: input.textLayers,
  });
}

async function copyFileIntoDir(sourcePath, targetDir, fallbackName) {
  const ext = path.extname(sourcePath) || path.extname(fallbackName) || ".bin";
  const targetName = `${safeName(path.basename(sourcePath, ext), path.basename(fallbackName, ext))}${ext}`;
  const targetPath = path.join(targetDir, targetName);
  await fsp.copyFile(sourcePath, targetPath);
  return targetName;
}

async function copyUniqueFontIntoDir(sourcePath, targetDir, fallbackName) {
  const ext = path.extname(sourcePath) || path.extname(fallbackName) || ".bin";
  const stem = safeName(path.basename(sourcePath, ext), path.basename(fallbackName, ext));
  const sourceKey = path.resolve(sourcePath);
  const digest = createHash("sha256").update(sourceKey).digest("hex").slice(0, 12);
  const targetName = `${stem}-${digest}${ext}`;
  await fsp.copyFile(sourcePath, path.join(targetDir, targetName));
  return targetName;
}

function assertFontFile(sourcePath, allowedRoots, label = "fontPath") {
  const resolved = assertAllowedPath(label, sourcePath, allowedRoots);
  if (!fs.existsSync(resolved) || !fs.statSync(resolved).isFile()) {
    throw new Error(`cover snapshot ${label} does not exist or is not a file: ${resolved}`);
  }
  return resolved;
}

function fontSourceKey(sourcePath) {
  const resolved = path.resolve(sourcePath);
  return process.platform === "win32" ? resolved.toLowerCase() : resolved;
}

async function prepareWorkspaceFonts(input, assetsDir, allowedRoots) {
  const copiedBySource = new Map();
  let legacyFontAssetName = "";
  if (input.fontPath) {
    const sourcePath = assertFontFile(input.fontPath, allowedRoots, "fontPath");
    legacyFontAssetName = await copyFileIntoDir(sourcePath, assetsDir, "font.ttf");
    copiedBySource.set(fontSourceKey(sourcePath), legacyFontAssetName);
  }
  if (!Array.isArray(input.textLayers)) {
    return { legacyFontAssetName, textLayers: input.textLayers, copiedBySource };
  }
  const workspaceLayers = [];
  for (let index = 0; index < input.textLayers.length; index += 1) {
    const rawLayer = input.textLayers[index];
    const layer = rawLayer && typeof rawLayer === "object" ? { ...rawLayer } : {};
    const requestedPath = String(layer.fontPath || "").trim();
    if (requestedPath) {
      const sourcePath = assertFontFile(requestedPath, allowedRoots, `textLayers[${index}].fontPath`);
      const sourceKey = fontSourceKey(sourcePath);
      let assetName = copiedBySource.get(sourceKey) || "";
      if (!assetName) {
        assetName = await copyUniqueFontIntoDir(sourcePath, assetsDir, `font-${index + 1}.ttf`);
        copiedBySource.set(sourceKey, assetName);
      }
      layer.fontSrc = `assets/${assetName}`;
      delete layer.fontPath;
    } else if (layer.fontUrl && !layer.fontSrc) {
      layer.fontSrc = layer.fontUrl;
    }
    workspaceLayers.push(layer);
  }
  return { legacyFontAssetName, textLayers: workspaceLayers, copiedBySource };
}

function findFirstPngFrame(framesDir) {
  const frameNames = fs
    .readdirSync(framesDir)
    .filter((name) => /^frame_\d+\.png$/i.test(name))
    .sort();
  if (!frameNames.length) {
    throw new Error(`Cover frame generator did not write PNG frames to ${framesDir}`);
  }
  return path.join(framesDir, frameNames[0]);
}

function createAbortSignal(timeoutMs) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  return { signal: controller.signal, cancel: () => clearTimeout(timer) };
}

export async function renderCoverSnapshot(input, options = {}) {
  const allowedRoots = options.allowedRoots || [];
  const timeoutMs = Number(options.timeoutMs || process.env.HF_RENDER_TIMEOUT_MS || 180000);
  const workers = Math.max(1, Math.min(4, Number(input.workers || process.env.HF_RENDER_WORKERS || 1)));
  const width = Math.max(1, Math.round(Number(input.width || 1080)));
  const height = Math.max(1, Math.round(Number(input.height || 1920)));
  const baseImagePath = assertAllowedPath("baseImagePath", input.baseImagePath, allowedRoots);
  const outputPath = assertAllowedPath("outputPath", input.outputPath, allowedRoots);
  if (path.extname(outputPath).toLowerCase() !== ".png") {
    throw new Error(`cover snapshot outputPath must end with .png, got ${outputPath}`);
  }
  const jobId = safeName(input.jobId, randomUUID());
  const workspaceRoot = input.workspaceDir
    ? assertAllowedPath("workspaceDir", input.workspaceDir, allowedRoots)
    : path.join(path.dirname(outputPath), ".hf_cover", jobId);
  const assetsDir = path.join(workspaceRoot, "assets");
  const vendorDir = path.join(workspaceRoot, "vendor");
  const framesDir = path.join(workspaceRoot, "frames");

  await fsp.rm(framesDir, { recursive: true, force: true });
  await fsp.mkdir(assetsDir, { recursive: true });
  await fsp.mkdir(vendorDir, { recursive: true });
  await fsp.mkdir(path.dirname(outputPath), { recursive: true });
  await fsp.copyFile(gsapSourcePath, path.join(vendorDir, "gsap.min.js"));

  const baseImageName = await copyFileIntoDir(baseImagePath, assetsDir, "base.png");
  const preparedFonts = await prepareWorkspaceFonts(input, assetsDir, allowedRoots);
  const fontAssetName = preparedFonts.legacyFontAssetName;

  const html = buildCoverCompositionHtml({
    width,
    height,
    baseImageSrc: `assets/${baseImageName}`,
    fontSrc: fontAssetName ? `assets/${fontAssetName}` : "",
    fontFamily: fontAssetName ? "KBHF Cover Font" : String(input.fontFamily || input.style?.font_name || "Arial"),
    gsapSrc: "./vendor/gsap.min.js",
    titleText: input.titleText || "",
    overlayText: input.overlayText !== false,
    imageBlurStrength: input.imageBlurStrength || 0,
    style: input.style || {},
    compositionTemplate: input.compositionTemplate || input.templateId || input.style?.composition_template || "classic-title",
    textLayers: preparedFonts.textLayers,
  });
  await fsp.writeFile(path.join(workspaceRoot, "index.html"), html, "utf8");

  const job = createRenderJob({
    entryFile: "index.html",
    fps: 30,
    width,
    height,
    quality: input.quality || "draft",
    format: "png-sequence",
    workers,
    useGpu: false,
    debug: Boolean(input.debug),
    producerConfig: {
      ...DEFAULT_CONFIG,
      chromePath: resolveBrowserExecutable(),
      disableGpu: true,
      browserGpuMode: "software",
      forceScreenshot: true,
    },
  });
  const progress = [];
  const abort = createAbortSignal(timeoutMs);
  const startedAt = Date.now();
  try {
    await executeRenderJob(
      job,
      workspaceRoot,
      framesDir,
      (renderJob, message) => {
        progress.push({
          status: renderJob.status,
          progress: renderJob.progress,
          message,
        });
      },
      abort.signal,
    );
  } finally {
    abort.cancel();
  }

  const selectedFramePath = findFirstPngFrame(framesDir);
  await fsp.copyFile(selectedFramePath, outputPath);
  const stat = await fsp.stat(outputPath);
  return {
    ok: true,
    outputPath,
    compositionDir: workspaceRoot,
    entryFile: "index.html",
    selectedFramePath,
    frameCount: job.totalFrames || 0,
    durationSeconds: job.duration || 0,
    elapsedMs: Date.now() - startedAt,
    bytes: stat.size,
    perfSummary: job.perfSummary || null,
    progress,
  };
}
