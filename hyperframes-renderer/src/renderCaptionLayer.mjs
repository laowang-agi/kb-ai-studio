import fs from "node:fs";
import fsp from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { randomUUID } from "node:crypto";
import {
  DEFAULT_CONFIG,
  captureFrameToBuffer,
  closeCaptureSession,
  createCaptureSession,
  createFileServer,
  createRenderJob,
  executeRenderJob,
  getCapturePerfSummary,
  getCompositionDuration,
  initializeSession,
} from "@hyperframes/producer";
import { resolveBrowserExecutable } from "./browserExecutable.mjs";
import { buildCaptionCompositionHtml } from "./captionComposition.mjs";
import { assertAllowedPath } from "./renderCoverSnapshot.mjs";

const moduleDir = path.dirname(fileURLToPath(import.meta.url));
const packageDir = path.resolve(moduleDir, "..");
const gsapSourcePath = path.join(packageDir, "node_modules", "gsap", "dist", "gsap.min.js");
const captionBrowserGpuModes = new Set(["software", "auto", "hardware"]);

export function resolveCaptionBrowserGpuMode(value = process.env.HF_CAPTION_BROWSER_GPU_MODE) {
  const mode = String(value || "software").trim().toLowerCase();
  if (!captionBrowserGpuModes.has(mode)) {
    throw new Error(
      `Invalid HF_CAPTION_BROWSER_GPU_MODE=${JSON.stringify(value)}; expected software, auto, or hardware`,
    );
  }
  return mode;
}

function safeName(value, fallback) {
  const raw = String(value || "").trim();
  const safe = raw.replace(/[^A-Za-z0-9_.-]+/g, "_").replace(/^[._-]+|[._-]+$/g, "");
  return safe || fallback;
}

function createAbortSignal(timeoutMs) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  return { signal: controller.signal, cancel: () => clearTimeout(timer) };
}

async function copyAsset(sourcePath, targetDir, fallbackName) {
  const ext = path.extname(sourcePath) || path.extname(fallbackName) || ".bin";
  const targetName = `${safeName(path.basename(fallbackName, path.extname(fallbackName)), path.basename(sourcePath, ext))}${ext}`;
  await fsp.mkdir(targetDir, { recursive: true });
  await fsp.copyFile(sourcePath, path.join(targetDir, targetName));
  return targetName;
}

async function linkOrCopy(sourcePath, targetPath) {
  try {
    await fsp.link(sourcePath, targetPath);
  } catch {
    await fsp.copyFile(sourcePath, targetPath);
  }
}

async function buildGsapCapturePlan(session, fps, totalFrames) {
  const intervals = await session.page.evaluate(() => {
    const timelines = window.__timelines && typeof window.__timelines === "object"
      ? Object.values(window.__timelines)
      : [];
    const result = [];
    for (const timeline of timelines) {
      if (!timeline || typeof timeline.getChildren !== "function") continue;
      const children = timeline.getChildren(true, true, true) || [];
      for (const child of children) {
        const start = typeof child.startTime === "function" ? Number(child.startTime()) : 0;
        const duration = typeof child.totalDuration === "function" ? Number(child.totalDuration()) : 0;
        if (Number.isFinite(start) && Number.isFinite(duration)) {
          result.push({ start: Math.max(0, start), duration: Math.max(0, duration) });
        }
      }
    }
    return result;
  });
  if (!intervals.length) {
    return { freshFrames: new Set(Array.from({ length: totalFrames }, (_, index) => index)), intervalCount: 0 };
  }
  const freshFrames = new Set([0]);
  const addFrame = (frameIndex) => {
    if (frameIndex >= 0 && frameIndex < totalFrames) freshFrames.add(frameIndex);
  };
  for (const interval of intervals) {
    const startFrame = Math.max(0, Math.ceil(interval.start * fps - 1e-6));
    addFrame(startFrame);
    if (interval.duration <= 1e-6) continue;
    const endFrame = Math.min(totalFrames - 1, Math.ceil((interval.start + interval.duration) * fps + 1e-6));
    for (let frameIndex = startFrame; frameIndex <= endFrame; frameIndex += 1) addFrame(frameIndex);
  }
  return { freshFrames, intervalCount: intervals.length };
}

export async function readBrowserGraphicsInfo(page, requestedMode) {
  try {
    const probe = await page.evaluate(() => {
      const canvas = document.createElement("canvas");
      const gl = canvas.getContext("webgl2") || canvas.getContext("webgl");
      if (!gl) return { available: false, vendor: "", renderer: "", version: "" };
      const extension = gl.getExtension("WEBGL_debug_renderer_info");
      const vendor = extension
        ? gl.getParameter(extension.UNMASKED_VENDOR_WEBGL)
        : gl.getParameter(gl.VENDOR);
      const renderer = extension
        ? gl.getParameter(extension.UNMASKED_RENDERER_WEBGL)
        : gl.getParameter(gl.RENDERER);
      return {
        available: true,
        vendor: String(vendor || ""),
        renderer: String(renderer || ""),
        version: String(gl.getParameter(gl.VERSION) || ""),
      };
    });
    const softwarePattern = /swiftshader|llvmpipe|lavapipe|softpipe|software raster|mesa.*offscreen|basic render/i;
    return {
      requestedMode,
      ...probe,
      hardwareAccelerated: probe.available ? !softwarePattern.test(`${probe.vendor} ${probe.renderer}`) : null,
    };
  } catch (error) {
    return {
      requestedMode,
      available: false,
      vendor: "",
      renderer: "",
      version: "",
      hardwareAccelerated: null,
      note: `WebGL renderer probe failed without affecting capture: ${error instanceof Error ? error.message : String(error)}`,
    };
  }
}

async function renderSparseOfficialSequence({
  workspaceRoot,
  framesDir,
  width,
  height,
  duration,
  fps,
  timeoutMs,
  jobId,
  producerConfig,
  browserGpuMode,
}) {
  const fpsSpec = { num: fps, den: 1 };
  const startedAt = Date.now();
  let server = null;
  let session = null;
  let captureStartedAt = 0;
  let uniqueFrames = 0;
  let reusedFrames = 0;
  try {
    server = await createFileServer({ projectDir: workspaceRoot, fps: fpsSpec });
    session = await createCaptureSession(
      server.url,
      framesDir,
      {
        width,
        height,
        fps: fpsSpec,
        format: "png",
        compositionDurationSeconds: duration,
      },
      null,
      { ...producerConfig, staticFrameDedup: false },
    );
    await initializeSession(session);
    const browserProbeStartedAt = Date.now();
    const browserGraphics = await readBrowserGraphicsInfo(session.page, browserGpuMode);
    const browserProbeMs = Date.now() - browserProbeStartedAt;
    const resolvedDuration = Math.max(duration, Number(await getCompositionDuration(session)) || 0);
    const totalFrames = Math.max(1, Math.ceil(resolvedDuration * fps));
    const capturePlan = await buildGsapCapturePlan(session, fps, totalFrames);
    captureStartedAt = Date.now();
    let previousCanonicalPath = "";
    for (let frameIndex = 0; frameIndex < totalFrames; frameIndex += 1) {
      if (Date.now() - startedAt > timeoutMs) {
        throw new Error(`Caption frame generation timed out after ${timeoutMs}ms`);
      }
      const framePath = path.join(framesDir, `frame_${String(frameIndex + 1).padStart(6, "0")}.png`);
      if (frameIndex > 0 && !capturePlan.freshFrames.has(frameIndex) && previousCanonicalPath) {
        await linkOrCopy(previousCanonicalPath, framePath);
        reusedFrames += 1;
        continue;
      }
      const { buffer } = await captureFrameToBuffer(session, frameIndex, frameIndex / fps);
      await fsp.writeFile(framePath, buffer);
      previousCanonicalPath = framePath;
      uniqueFrames += 1;
    }
    const capturePerf = getCapturePerfSummary(session);
    const totalElapsedMs = Date.now() - startedAt;
    const captureElapsedMs = Date.now() - captureStartedAt;
    return {
      duration: resolvedDuration,
      totalFrames,
      uniqueFrames,
      reusedFrames,
      perfSummary: {
        renderId: jobId,
        totalElapsedMs,
        fps,
        quality: "draft",
        workers: 1,
        chunkedEncode: false,
        chunkSizeFrames: null,
        compositionDurationSeconds: resolvedDuration,
        totalFrames,
        resolution: { width, height },
        videoCount: 0,
        audioCount: 0,
        browserGraphics,
        stages: {
          compileOnlyMs: 0,
          browserProbeMs,
          compileMs: 0,
          videoExtractMs: 0,
          audioProcessMs: 0,
          captureMs: captureElapsedMs,
          captureFrameMs: captureElapsedMs,
          captureSetupMs: Math.max(0, totalElapsedMs - captureElapsedMs - browserProbeMs),
          encodeMs: 0,
        },
        captureAvgMs: capturePerf.avgTotalMs,
        captureP50Ms: capturePerf.p50TotalMs,
        staticDedup: {
          enabled: true,
          armed: true,
          predictedFrames: totalFrames - capturePlan.freshFrames.size,
          reusedFrames,
        },
        sparseCapture: {
          officialProducerApi: true,
          planner: "gsap-timeline",
          timelineIntervals: capturePlan.intervalCount,
          uniqueFrames,
          materializedFrames: totalFrames,
        },
      },
    };
  } finally {
    if (session) await closeCaptureSession(session).catch(() => undefined);
    if (server) {
      try {
        server.close();
      } catch {
        // Cleanup must not hide the render result.
      }
    }
  }
}

export async function buildCaptionPreviewComposition(input = {}) {
  return buildCaptionCompositionHtml({
    ...input,
    fontSources: input.fontSources || (input.fontUrl ? { main: input.fontUrl } : {}),
    inlineGsapCode: await fsp.readFile(gsapSourcePath, "utf8"),
  });
}

export async function renderCaptionLayer(input, options = {}) {
  const allowedRoots = options.allowedRoots || [];
  const timeoutMs = Number(options.timeoutMs || process.env.HF_CAPTION_RENDER_TIMEOUT_MS || process.env.HF_RENDER_TIMEOUT_MS || 600000);
  const workers = Math.max(1, Math.min(4, Number(input.workers || process.env.HF_RENDER_WORKERS || 1)));
  const width = Math.max(1, Math.round(Number(input.width || 1080)));
  const height = Math.max(1, Math.round(Number(input.height || 1920)));
  const fps = 30;
  const outputDir = assertAllowedPath("outputDir", input.outputDir, allowedRoots);
  const requestedFontPaths = input.fontPaths && typeof input.fontPaths === "object" ? { ...input.fontPaths } : {};
  if (input.fontPath && !requestedFontPaths.main) requestedFontPaths.main = input.fontPath;
  const jobId = safeName(input.jobId, randomUUID());
  const workspaceRoot = input.workspaceDir
    ? assertAllowedPath("workspaceDir", input.workspaceDir, allowedRoots)
    : path.join(outputDir, ".hf_caption", jobId);
  const assetsDir = path.join(workspaceRoot, "assets");
  const vendorDir = path.join(workspaceRoot, "vendor");
  const framesDir = path.join(workspaceRoot, "frames");

  await fsp.rm(workspaceRoot, { recursive: true, force: true });
  await fsp.mkdir(assetsDir, { recursive: true });
  await fsp.mkdir(vendorDir, { recursive: true });
  await fsp.mkdir(framesDir, { recursive: true });
  await fsp.copyFile(gsapSourcePath, path.join(vendorDir, "gsap.min.js"));

  const fontSources = {};
  const copiedFontSources = new Map();
  for (const role of ["main", "title", "keyword"]) {
    const requestedPath = String(requestedFontPaths[role] || "").trim();
    if (!requestedPath) continue;
    const fontPath = assertAllowedPath(`fontPaths.${role}`, requestedPath, allowedRoots);
    if (fs.existsSync(fontPath)) {
      let fontAssetName = copiedFontSources.get(fontPath);
      if (!fontAssetName) {
        fontAssetName = await copyAsset(fontPath, assetsDir, `caption-${role}-font${path.extname(fontPath) || ".ttf"}`);
        copiedFontSources.set(fontPath, fontAssetName);
      }
      fontSources[role] = `assets/${fontAssetName}`;
    }
  }
  const html = buildCaptionCompositionHtml({
    ...input,
    width,
    height,
    fontSources,
    gsapSrc: "./vendor/gsap.min.js",
    inlineGsapCode: "",
  });
  await fsp.writeFile(path.join(workspaceRoot, "index.html"), html, "utf8");
  const captionOverrides = input.captionOverrides && typeof input.captionOverrides === "object"
    ? input.captionOverrides
    : {};
  await fsp.writeFile(path.join(workspaceRoot, "caption-overrides.json"), `${JSON.stringify(captionOverrides, null, 2)}\n`, "utf8");

  const browserGpuMode = resolveCaptionBrowserGpuMode();
  const producerConfig = {
    ...DEFAULT_CONFIG,
    chromePath: resolveBrowserExecutable(),
    disableGpu: browserGpuMode === "software",
    browserGpuMode,
    forceScreenshot: true,
    staticFrameDedup: true,
  };
  const useFullSequence = String(process.env.HF_CAPTION_CAPTURE_MODE || "sparse").trim().toLowerCase() === "sequence";
  if (!useFullSequence) {
    const duration = Math.max(1 / fps, Number(input.duration || 0));
    const sparseResult = await renderSparseOfficialSequence({
      workspaceRoot,
      framesDir,
      width,
      height,
      duration,
      fps,
      timeoutMs,
      jobId,
      producerConfig,
      browserGpuMode,
    });
    return {
      ok: true,
      framesDir,
      workspaceDir: workspaceRoot,
      entryFile: "index.html",
      framePattern: path.join(framesDir, "frame_%06d.png"),
      frameCount: sparseResult.totalFrames,
      durationSeconds: sparseResult.duration,
      fps,
      elapsedMs: sparseResult.perfSummary.totalElapsedMs,
      perfSummary: sparseResult.perfSummary,
      progress: [{ status: "complete", progress: 1, message: "Official sparse caption capture complete" }],
    };
  }

  const job = createRenderJob({
    entryFile: "index.html",
    fps,
    width,
    height,
    quality: input.quality || "draft",
    format: "png-sequence",
    workers,
    useGpu: false,
    debug: Boolean(input.debug),
    producerConfig,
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
        progress.push({ status: renderJob.status, progress: renderJob.progress, message });
      },
      abort.signal,
    );
  } finally {
    abort.cancel();
  }
  const frameNames = fs.existsSync(framesDir)
    ? fs.readdirSync(framesDir).filter((name) => /^frame_\d+\.png$/i.test(name)).sort()
    : [];
  if (!frameNames.length) throw new Error(`Caption frame generator did not write PNG frames to ${framesDir}`);
  return {
    ok: true,
    framesDir,
    workspaceDir: workspaceRoot,
    entryFile: "index.html",
    framePattern: path.join(framesDir, "frame_%06d.png"),
    frameCount: frameNames.length,
    durationSeconds: job.duration || Number(input.duration || 0),
    fps,
    elapsedMs: Date.now() - startedAt,
    perfSummary: {
      ...(job.perfSummary || {}),
      browserGraphics: {
        requestedMode: browserGpuMode,
        available: null,
        vendor: "",
        renderer: "",
        version: "",
        hardwareAccelerated: null,
        note: "Full-sequence producer path does not expose its capture page for a WebGL renderer probe",
      },
    },
    progress,
  };
}
