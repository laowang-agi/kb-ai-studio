import http from "node:http";
import fs from "node:fs";
import fsp from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import puppeteer from "puppeteer-core";
import pixelmatch from "pixelmatch";
import { PNG } from "pngjs";
import { renderCaptionLayer } from "../src/renderCaptionLayer.mjs";

const packageDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const repoRoot = path.resolve(packageDir, "..");
const playerScript = path.join(packageDir, "node_modules", "@hyperframes", "player", "dist", "hyperframes-player.global.js");
const fontDir = path.join(repoRoot, "backend", "libs", "assets", "font");
const fontPath = path.join(fontDir, "AlibabaPuHuiTi-3-105-Heavy.ttf");
const tmpRoot = await fsp.mkdtemp(path.join(os.tmpdir(), "kb-hf-caption-pixelmatch-"));
const width = 360;
const height = 640;
const fps = 30;
const sampleTimes = [0.35, 0.5, 1.2, 1.7, 1.9, 1.98, 2.1, 2.3, 3.2, 3.8, 4.0];
const semanticTimes = [0.3, 0.34, 0.44, 0.8, 1.4, 1.9, 1.98];
const smokeCase = String(process.env.HF_CAPTION_SMOKE_CASE || "default").trim().toLowerCase();
const comboCases = new Set(["stroke-keyword-bg", "stroke-override-font-size", "stroke-vertical"]);
if (smokeCase !== "default" && !comboCases.has(smokeCase)) throw new Error(`Unknown HF_CAPTION_SMOKE_CASE: ${smokeCase}`);
const exerciseStrokeIntegrity = process.env.HF_CAPTION_SMOKE_STROKE_INTEGRITY === "1" || comboCases.has(smokeCase);
const smokeAnimation = exerciseStrokeIntegrity
  ? "none"
  : String(process.env.HF_CAPTION_SMOKE_ANIMATION || "karaoke").trim().toLowerCase();
const smokeStrokeWidth = comboCases.has(smokeCase)
  ? 15
  : Math.max(0, Number(process.env.HF_CAPTION_SMOKE_STROKE_WIDTH || 3));
const exerciseLiveAnimationSwitch = process.env.HF_CAPTION_SMOKE_LIVE_SWITCH === "1";

function contentType(filePath) {
  if (filePath.endsWith(".html")) return "text/html; charset=utf-8";
  if (filePath.endsWith(".js")) return "text/javascript; charset=utf-8";
  if (filePath.endsWith(".png")) return "image/png";
  if (filePath.endsWith(".ttf")) return "font/ttf";
  return "application/octet-stream";
}

function serveFile(res, filePath) {
  if (!fs.existsSync(filePath) || !fs.statSync(filePath).isFile()) {
    res.writeHead(404);
    res.end("not found");
    return;
  }
  res.writeHead(200, { "content-type": contentType(filePath) });
  fs.createReadStream(filePath).pipe(res);
}

function startStaticServer(compositionDir) {
  const server = http.createServer((req, res) => {
    const url = new URL(req.url || "/", "http://127.0.0.1");
    if (url.pathname === "/favicon.ico") {
      res.writeHead(204);
      res.end();
      return;
    }
    if (url.pathname === "/player.js") {
      serveFile(res, playerScript);
      return;
    }
    if (url.pathname === "/preview.html") {
      res.writeHead(200, { "content-type": "text/html; charset=utf-8" });
      res.end(`<!doctype html>
<html>
<head>
  <meta charset="utf-8" />
  <script src="/player.js"></script>
  <style>
    html, body { margin: 0; width: ${width}px; height: ${height}px; overflow: hidden; background: transparent; }
    hyperframes-player { display: block; width: ${width}px; height: ${height}px; background: transparent; }
  </style>
</head>
<body>
  <hyperframes-player id="player" src="/composition/index.html" width="${width}" height="${height}" muted audio-locked></hyperframes-player>
</body>
</html>`);
      return;
    }
    if (url.pathname.startsWith("/composition/")) {
      const rel = decodeURIComponent(url.pathname.slice("/composition/".length));
      const target = path.resolve(compositionDir, rel || "index.html");
      if (!target.startsWith(path.resolve(compositionDir))) {
        res.writeHead(403);
        res.end("forbidden");
        return;
      }
      serveFile(res, target);
      return;
    }
    res.writeHead(404);
    res.end("not found");
  });
  return new Promise((resolve) => {
    server.listen(0, "127.0.0.1", () => resolve({ server, port: server.address().port }));
  });
}

function readPng(filePath) {
  return PNG.sync.read(fs.readFileSync(filePath));
}

function alphaStats(png) {
  let transparent = 0;
  let translucent = 0;
  let opaque = 0;
  for (let offset = 3; offset < png.data.length; offset += 4) {
    const alpha = png.data[offset];
    if (alpha === 0) transparent += 1;
    else if (alpha === 255) opaque += 1;
    else translucent += 1;
  }
  return { transparent, translucent, opaque };
}

function countApproxColor(png, hexColor, tolerance = 24) {
  const hex = String(hexColor).replace(/^#/, "");
  const expected = [0, 2, 4].map((offset) => Number.parseInt(hex.slice(offset, offset + 2), 16));
  let count = 0;
  for (let offset = 0; offset < png.data.length; offset += 4) {
    if (png.data[offset + 3] < 32) continue;
    if (expected.every((channel, index) => Math.abs(png.data[offset + index] - channel) <= tolerance)) count += 1;
  }
  return count;
}

function measureStrokeIntegrity(strokedPath, baselinePath, configuredWidth) {
  const stroked = readPng(strokedPath);
  const baseline = readPng(baselinePath);
  if (stroked.width !== baseline.width || stroked.height !== baseline.height) {
    throw new Error("Stroke integrity frames must have matching dimensions");
  }
  const pixelCount = baseline.width * baseline.height;
  const baselineMask = new Uint8Array(pixelCount);
  const dilatedMask = new Uint8Array(pixelCount);
  const renderedRadiusPx = configuredWidth * Math.min(width / 1080, height / 1920);
  const innerRingRadiusPx = Math.max(1, Math.floor(renderedRadiusPx + 1e-9));
  let fillPixels = 0;
  let retainedFillPixels = 0;
  let coreFillPixels = 0;
  let exactCoreFillPixels = 0;

  for (let index = 0; index < pixelCount; index += 1) {
    const offset = index * 4;
    const baselineAlpha = baseline.data[offset + 3];
    if (baselineAlpha >= 32) baselineMask[index] = 1;
    if (baselineAlpha < 250) continue;
    fillPixels += 1;
    const alphaRetained = stroked.data[offset + 3] >= baselineAlpha - 20;
    const colorDelta = Math.max(
      Math.abs(stroked.data[offset] - baseline.data[offset]),
      Math.abs(stroked.data[offset + 1] - baseline.data[offset + 1]),
      Math.abs(stroked.data[offset + 2] - baseline.data[offset + 2]),
    );
    if (alphaRetained && colorDelta <= 24) retainedFillPixels += 1;

    const x = index % baseline.width;
    const y = Math.floor(index / baseline.width);
    let isCore = x > 0 && y > 0 && x < baseline.width - 1 && y < baseline.height - 1;
    for (let dy = -1; isCore && dy <= 1; dy += 1) {
      for (let dx = -1; dx <= 1; dx += 1) {
        if (baseline.data[((y + dy) * baseline.width + x + dx) * 4 + 3] < 250) {
          isCore = false;
          break;
        }
      }
    }
    if (isCore) {
      coreFillPixels += 1;
      const exactMatch = stroked.data[offset] === baseline.data[offset]
        && stroked.data[offset + 1] === baseline.data[offset + 1]
        && stroked.data[offset + 2] === baseline.data[offset + 2]
        && stroked.data[offset + 3] === baseline.data[offset + 3];
      if (exactMatch) exactCoreFillPixels += 1;
    }
  }

  for (let y = 0; y < baseline.height; y += 1) {
    for (let x = 0; x < baseline.width; x += 1) {
      const index = y * baseline.width + x;
      if (!baselineMask[index]) continue;
      for (let dy = -innerRingRadiusPx; dy <= innerRingRadiusPx; dy += 1) {
        for (let dx = -innerRingRadiusPx; dx <= innerRingRadiusPx; dx += 1) {
          if (dx * dx + dy * dy > (innerRingRadiusPx + 0.25) ** 2) continue;
          const targetX = x + dx;
          const targetY = y + dy;
          if (targetX < 0 || targetY < 0 || targetX >= baseline.width || targetY >= baseline.height) continue;
          dilatedMask[targetY * baseline.width + targetX] = 1;
        }
      }
    }
  }

  let expectedRingPixels = 0;
  let coveredRingPixels = 0;
  let strokeGrowthPixels = 0;
  for (let index = 0; index < pixelCount; index += 1) {
    const alpha = stroked.data[index * 4 + 3];
    if (!baselineMask[index] && alpha >= 16) strokeGrowthPixels += 1;
    if (!dilatedMask[index] || baselineMask[index]) continue;
    expectedRingPixels += 1;
    if (alpha >= 8) coveredRingPixels += 1;
  }

  const fillRetentionRatio = fillPixels ? retainedFillPixels / fillPixels : 0;
  const exactCoreFillRatio = coreFillPixels ? exactCoreFillPixels / coreFillPixels : 0;
  const innerRingCoverageRatio = expectedRingPixels ? coveredRingPixels / expectedRingPixels : 0;
  const diff = new PNG({ width: stroked.width, height: stroked.height });
  pixelmatch(baseline.data, stroked.data, diff.data, stroked.width, stroked.height, { threshold: 0.1 });
  const diffPath = path.join(tmpRoot, `stroke-integrity-diff-${configuredWidth}.png`);
  fs.writeFileSync(diffPath, PNG.sync.write(diff));
  return {
    ok: fillRetentionRatio >= 0.995
      && exactCoreFillRatio >= 0.995
      && innerRingCoverageRatio >= 0.98
      && strokeGrowthPixels > 100,
    configuredWidth,
    renderedRadiusPx,
    innerRingRadiusPx,
    fillPixels,
    retainedFillPixels,
    fillRetentionRatio,
    coreFillPixels,
    exactCoreFillPixels,
    exactCoreFillRatio,
    expectedRingPixels,
    coveredRingPixels,
    innerRingCoverageRatio,
    strokeGrowthPixels,
    baselinePath,
    strokedPath,
    diffPath,
  };
}

function translatePng(source, dx, dy) {
  const output = new PNG({ width: source.width, height: source.height });
  for (let y = 0; y < source.height; y += 1) {
    for (let x = 0; x < source.width; x += 1) {
      const sourceX = x - dx;
      const sourceY = y - dy;
      if (sourceX < 0 || sourceY < 0 || sourceX >= source.width || sourceY >= source.height) continue;
      const sourceOffset = (sourceY * source.width + sourceX) * 4;
      const outputOffset = (y * source.width + x) * 4;
      output.data.set(source.data.subarray(sourceOffset, sourceOffset + 4), outputOffset);
    }
  }
  return output;
}

function registerPlayerFrame(producer, preview, tolerancePx = 1) {
  let best = null;
  for (let dy = -tolerancePx; dy <= tolerancePx; dy += 1) {
    for (let dx = -tolerancePx; dx <= tolerancePx; dx += 1) {
      const registered = translatePng(preview, dx, dy);
      const mismatched = pixelmatch(producer.data, registered.data, null, producer.width, producer.height, { threshold: 0.1 });
      if (!best || mismatched < best.mismatched) best = { dx, dy, mismatched, registered };
    }
  }
  return best;
}

function validateAnimationStates(animation, states) {
  const failures = [];
  const byTime = new Map(states.map((state) => [state.time, state]));
  const pre = byTime.get(0.3);
  const early = byTime.get(0.34);
  const mid = byTime.get(0.44);
  const settled = byTime.get(0.8);
  const highlighted = byTime.get(1.4);
  const exiting = byTime.get(1.9);
  const killed = byTime.get(1.98);
  const nearly = (left, right, tolerance = 0.02) => Math.abs(Number(left) - Number(right)) <= tolerance;
  const hasTransform = (state) => Boolean(state && state.motionTransform && state.motionTransform !== "none");
  const isIdentityTransform = (value) => {
    if (!value || value === "none") return true;
    const match = String(value).match(/^matrix\(([^)]+)\)$/);
    if (!match) return false;
    const values = match[1].split(",").map(Number);
    return values.length === 6 && values.every((value, index) => nearly(value, [1, 0, 0, 1, 0, 0][index], 0.001));
  };
  const isNeutralFilter = (value) => !value || value === "none" || value === "blur(0px)";

  if (!pre || pre.groupOpacity > 0.01) failures.push("caption must be hidden before its cue window");
  if (!early || early.groupOpacity < 0.99) failures.push("caption group must become visible at cue start");
  if (!settled || settled.motionOpacity < 0.99 || !isIdentityTransform(settled.motionTransform) || !isNeutralFilter(settled.motionFilter)) {
    failures.push("settled caption must have neutral opacity/transform/filter animation state");
  }
  if (!killed || killed.groupOpacity > 0.01) failures.push("caption must be hard-killed after its cue window");

  if (animation === "none") {
    if (!mid || mid.motionOpacity < 0.99 || !isIdentityTransform(mid.motionTransform) || !isNeutralFilter(mid.motionFilter)) {
      failures.push("none animation must remain visually static");
    }
    if (!exiting || exiting.motionOpacity < 0.99) failures.push("none animation must not add an exit fade");
  } else {
    if (!exiting || !(exiting.motionOpacity > 0.01 && exiting.motionOpacity < 0.99)) {
      failures.push("animated caption must have a finite exit transition");
    }
  }

  if (animation === "fade" && (!mid || !(mid.motionOpacity > 0.01 && mid.motionOpacity < 0.99))) {
    failures.push("fade animation has no intermediate opacity state");
  }
  if (["float", "scale", "bounce", "slide"].includes(animation) && !hasTransform(mid)) {
    failures.push(`${animation} animation has no intermediate transform state`);
  }
  if (animation === "blur" && (!mid || mid.motionFilter === "none")) {
    failures.push("blur animation has no intermediate filter state");
  }
  if (animation === "typewriter") {
    const opacities = mid?.wordOpacities || [];
    if (!opacities.some((opacity) => opacity <= 0.05) || !opacities.some((opacity) => opacity >= 0.95)) {
      failures.push("typewriter animation must show completed and pending text units simultaneously");
    }
  }
  if (animation === "karaoke") {
    const opacities = mid?.wordOpacities || [];
    const colors = mid?.wordColors || [];
    if (!opacities.some((opacity) => nearly(opacity, 0.48, 0.08)) || !opacities.some((opacity) => opacity >= 0.85) || colors[0] === colors[1]) {
      failures.push("karaoke animation must distinguish active and pending text units");
    }
    const scales = highlighted?.wordScales || [];
    if (!scales.some((scale) => nearly(scale, 1.08, 0.015)) || !scales.some((scale) => nearly(scale, 1, 0.015))) {
      failures.push("karaoke animation must enlarge active keyword text to highlight_scale while pending text stays at scale 1");
    }
  }

  return { ok: failures.length === 0, failures };
}

function validatePlaneAnimationStates(states) {
  const failures = [];
  let maxRectErrorPx = 0;
  let maxOpacityError = 0;
  let maxScaleError = 0;
  let transformMismatchCount = 0;
  for (const state of states) {
    const sync = state.planeSync;
    if (!sync) {
      failures.push(`missing plane sync sample at ${state.time}s`);
      continue;
    }
    maxRectErrorPx = Math.max(maxRectErrorPx, sync.maxRectErrorPx);
    maxOpacityError = Math.max(maxOpacityError, sync.maxOpacityError);
    maxScaleError = Math.max(maxScaleError, sync.maxScaleError);
    transformMismatchCount += sync.transformMismatchCount;
    if (sync.missingPairCount > 0) failures.push(`${sync.missingPairCount} missing cloned word mappings at ${state.time}s`);
    if (!sync.contractOk) failures.push(`caption plane DOM/accessibility contract failed at ${state.time}s`);
  }
  if (maxRectErrorPx > 0.75) failures.push(`plane rect error ${maxRectErrorPx.toFixed(4)}px exceeds 0.75px`);
  if (maxOpacityError > 0.01) failures.push(`plane opacity error ${maxOpacityError.toFixed(6)} exceeds 0.01`);
  if (maxScaleError > 0.001) failures.push(`plane scale error ${maxScaleError.toFixed(6)} exceeds 0.001`);
  if (transformMismatchCount > 0) failures.push(`${transformMismatchCount} cloned word transforms differ from fill words`);
  return {
    ok: failures.length === 0,
    failures,
    maxRectErrorPx,
    maxOpacityError,
    maxScaleError,
    transformMismatchCount,
  };
}

const input = {
  jobId: "caption-pixelmatch",
  outputDir: tmpRoot,
  width,
  height,
  duration: 4.2,
  fontPaths: { main: fontPath, title: fontPath, keyword: fontPath },
  displayCues: [
    { text: "前后端同一个模板，长句由浏览器统一换行", start: 0.4, end: 1.85 },
    { text: "逐字高亮也必须可以确定性 seek", start: 2.1, end: 3.45 },
  ],
  asrWords: [
    { text: "前后端", start: 0.4, end: 0.72 },
    { text: "同一个模板", start: 0.72, end: 1.08 },
    { text: "长句", start: 1.08, end: 1.28 },
    { text: "由浏览器", start: 1.28, end: 1.55 },
    { text: "统一换行", start: 1.55, end: 1.85 },
    { text: "逐字高亮", start: 2.1, end: 2.52 },
    { text: "也必须", start: 2.52, end: 2.82 },
    { text: "可以", start: 2.82, end: 3.04 },
    { text: "确定性", start: 3.04, end: 3.25 },
    { text: "seek", start: 3.25, end: 3.45 },
  ],
  titleText: "同源字幕",
  captionOverrides: {
    "1:0": { color: "#22d3ee", font_weight: 900 },
  },
  style: {
    font_size: 66,
    font_color: "#ffffff",
    stroke_color: "#111111",
    stroke_width: smokeStrokeWidth,
    bold: true,
    letter_spacing: 2,
    line_spacing: 1.4,
    margin_lr: 180,
    align: "bottom-center",
    position_x: 0,
    position_y: 720,
    animation: smokeAnimation,
    keyword_enable: !exerciseStrokeIntegrity,
    keywords: ["浏览器", "高亮"],
    keyword_font_size: 72,
    keyword_font_color: "#facc15",
    keyword_stroke_color: "#111111",
    keyword_stroke_width: smokeStrokeWidth,
    keyword_bold: true,
    highlight_scale: 1.08,
    shadow_color: "#000000",
    shadow_alpha: 55,
    shadow_depth: exerciseStrokeIntegrity ? 0 : 4,
    shadow_blur: exerciseStrokeIntegrity ? 0 : 1,
    title_enable: !exerciseStrokeIntegrity,
    title_font_size: 82,
    title_font_color: "#22d3ee",
    title_stroke_color: "#082f49",
    title_stroke_width: smokeStrokeWidth,
    title_bold: true,
    title_align: "top-center",
    title_position_x: 0,
    title_position_y: -720,
    title_start_time: 0.25,
    title_duration: 1.4,
    title_animation: "scale",
  },
};

if (smokeCase === "stroke-keyword-bg") {
  input.displayCues = [{ text: "KEYWORD", start: 0.4, end: 1.85 }];
  input.asrWords = [{ text: "KEYWORD", start: 0.4, end: 1.85 }];
  input.captionOverrides = { "0:0": { font_weight: 900 } };
  Object.assign(input.style, {
    keyword_enable: true,
    keywords: ["KEYWORD"],
    keyword_font_size: 84,
    keyword_font_color: "#ffffff",
    keyword_stroke_color: "#ff00ff",
    keyword_stroke_width: 15,
    keyword_bg_color: "#0055ff",
    keyword_bg_opacity: 100,
    keyword_bg_width_offset: 8,
    keyword_bg_height_offset: 5,
    stroke_color: "#ff00ff",
    stroke_width: 15,
    title_enable: false,
  });
}
if (smokeCase === "stroke-override-font-size") {
  input.displayCues = [{ text: "OVERRIDE TEST", start: 0.4, end: 1.85 }];
  input.asrWords = [
    { text: "OVERRIDE ", start: 0.4, end: 1.0 },
    { text: "TEST", start: 1.0, end: 1.85 },
  ];
  input.captionOverrides = { "0:0": { font_size: 120, scale: 1.2 } };
  Object.assign(input.style, {
    keyword_enable: true,
    keywords: ["OVERRIDE"],
    keyword_font_size: 84,
    stroke_width: 15,
    keyword_stroke_width: 15,
    title_enable: false,
  });
}
if (smokeCase === "stroke-vertical") {
  input.displayCues = [{ text: "VERTICAL TEXT", start: 0.4, end: 1.85 }];
  input.asrWords = [
    { text: "VERTICAL ", start: 0.4, end: 1.1 },
    { text: "TEXT", start: 1.1, end: 1.85 },
  ];
  input.captionOverrides = { "0:0": { font_weight: 900 } };
  Object.assign(input.style, {
    keyword_enable: false,
    stroke_width: 15,
    title_enable: false,
    is_vertical: true,
    align: "middle-center",
    position_y: 0,
  });
}
if (comboCases.has(smokeCase)) {
  input.displayCues.push({ text: "NEXT", start: 2.1, end: 3.45 });
  input.asrWords.push({ text: "NEXT", start: 2.1, end: 3.45 });
}

const renderResult = await renderCaptionLayer(input, {
  allowedRoots: [tmpRoot, fontDir],
  timeoutMs: 120000,
});
const strokeBaselineResult = exerciseStrokeIntegrity
  ? await renderCaptionLayer(
    {
      ...input,
      jobId: "caption-pixelmatch-stroke-baseline",
      style: {
        ...input.style,
        stroke_width: 0,
        keyword_stroke_width: 0,
        title_stroke_width: 0,
      },
    },
    { allowedRoots: [tmpRoot, fontDir], timeoutMs: 120000 },
  )
  : null;
const { server, port } = await startStaticServer(renderResult.workspaceDir);
let browser;
const comparisons = [];
const animationStates = [];
let liveSwitchCheck = {
  exercised: false,
  timelineIdentityPreserved: true,
  hookAvailable: true,
  ok: true,
};
let atomicUpdateCheck = {
  hookAvailable: false,
  fullApplyDurationMs: null,
  patchDurationMs: null,
  fullApplyMaxRectErrorPx: null,
  patchMaxRectErrorPx: null,
  fullApplyStyleMismatchCount: null,
  patchStyleMismatchCount: null,
  ok: false,
};
try {
  const executablePath = process.env.PUPPETEER_EXECUTABLE_PATH || process.env.CHROME_BIN;
  if (!executablePath) throw new Error("Set PUPPETEER_EXECUTABLE_PATH or CHROME_BIN before running smoke:caption");
  browser = await puppeteer.launch({
    executablePath,
    headless: true,
    args: [
      "--no-sandbox",
      "--disable-dev-shm-usage",
      "--disable-gpu",
      "--use-gl=angle",
      "--use-angle=swiftshader",
      "--enable-unsafe-swiftshader",
      "--font-render-hinting=none",
      "--force-color-profile=srgb",
    ],
    defaultViewport: { width, height, deviceScaleFactor: 1 },
  });
  const page = await browser.newPage();
  await page.goto(`http://127.0.0.1:${port}/preview.html`, { waitUntil: "networkidle0" });
  await page.waitForFunction(() => customElements.get("hyperframes-player"));
  await page.waitForFunction(() => document.querySelector("hyperframes-player")?.ready === true, { timeout: 15000 });
  await page.evaluate(async () => {
    const player = document.querySelector("hyperframes-player");
    player.pause();
    const iframe = player.iframeElement;
    iframe.style.background = "transparent";
    iframe.setAttribute("allowtransparency", "true");
    await iframe.contentDocument.fonts.ready;
  });
  atomicUpdateCheck = await page.evaluate((finalStyle, renderScale) => {
    const player = document.querySelector("hyperframes-player");
    const frameWindow = player?.iframeElement?.contentWindow;
    const frameDocument = player?.iframeElement?.contentDocument;
    const applyStyle = frameWindow?.__kbApplyCaptionStyle;
    const patchStyle = frameWindow?.__kbPatchCaptionInteraction;
    if (!frameDocument || typeof applyStyle !== "function" || typeof patchStyle !== "function") {
      return { hookAvailable: false, ok: false };
    }
    const rectError = (source, clone) => {
      const left = source.getBoundingClientRect();
      const right = clone.getBoundingClientRect();
      return Math.max(
        Math.abs(left.left - right.left),
        Math.abs(left.top - right.top),
        Math.abs(left.width - right.width),
        Math.abs(left.height - right.height),
      );
    };
    const measure = (groups) => {
      let maxRectErrorPx = 0;
      let styleMismatchCount = 0;
      let missingPlaneCount = 0;
      for (const group of groups) {
        const fill = group?.querySelector(".caption-fill-plane");
        const planes = [
          group?.querySelector(".caption-keyword-bg-plane"),
          group?.querySelector(".caption-stroke-plane"),
        ];
        if (!fill || planes.some((plane) => !plane)) {
          missingPlaneCount += 1;
          continue;
        }
        const sourceNodes = [fill, ...fill.querySelectorAll("*")];
        for (const plane of planes) {
          const targetNodes = [plane, ...plane.querySelectorAll("*")];
          if (sourceNodes.length !== targetNodes.length) {
            styleMismatchCount += Math.abs(sourceNodes.length - targetNodes.length) || 1;
            continue;
          }
          maxRectErrorPx = Math.max(maxRectErrorPx, rectError(fill, plane));
          sourceNodes.forEach((source, index) => {
            const target = targetNodes[index];
            maxRectErrorPx = Math.max(maxRectErrorPx, rectError(source, target));
            if (source.style.cssText !== target.style.cssText) styleMismatchCount += 1;
          });
        }
      }
      return { maxRectErrorPx, styleMismatchCount, missingPlaneCount };
    };
    frameWindow.__timelines?.captions?.seek(1.2);
    const allGroups = Array.from(frameDocument.querySelectorAll(".caption-group"));
    const main = frameDocument.querySelector(".caption-group:not(#caption-title)");
    const mainFill = main.querySelector(".caption-fill-plane");
    const mainStroke = main.querySelector(".caption-stroke-plane");
    const initialFillCss = mainFill.style.cssText;
    const fullStart = performance.now();
    applyStyle({
      font_size: Number(finalStyle.font_size) + 7,
      letter_spacing: Number(finalStyle.letter_spacing) + 3,
      stroke_width: 15,
    });
    const fullApplyDurationMs = performance.now() - fullStart;
    const full = measure(allGroups);
    const fullApplyStyleChanged = mainFill.style.cssText !== initialFillCss;
    const baseColorPollutionCount = Array.from(mainFill.querySelectorAll(".caption-word:not(.keyword)"))
      .filter((word) => Boolean(word.dataset.kbBaseColor)).length;
    const afterFullFillCss = mainFill.style.cssText;
    const afterFullStrokeShadow = frameWindow.getComputedStyle(mainStroke).textShadow;
    const patchStart = performance.now();
    const patchLetterSpacing = Number(finalStyle.letter_spacing) + 6;
    patchStyle({
      position_x: Number(finalStyle.position_x) + 37,
      letter_spacing: patchLetterSpacing,
      stroke_width: 13,
    }, "main");
    const patchDurationMs = performance.now() - patchStart;
    const patch = measure([main]);
    const patchStyleChanged = mainFill.style.cssText !== afterFullFillCss;
    const patchComputedLetterSpacingPx = Number.parseFloat(frameWindow.getComputedStyle(mainFill).letterSpacing);
    const expectedPatchLetterSpacingPx = patchLetterSpacing * renderScale;
    const patchStrokeShadowChanged = frameWindow.getComputedStyle(mainStroke).textShadow !== afterFullStrokeShadow;
    applyStyle(finalStyle);
    return {
      hookAvailable: true,
      fullApplyDurationMs,
      patchDurationMs,
      fullApplyMaxRectErrorPx: full.maxRectErrorPx,
      patchMaxRectErrorPx: patch.maxRectErrorPx,
      fullApplyStyleMismatchCount: full.styleMismatchCount,
      patchStyleMismatchCount: patch.styleMismatchCount,
      fullApplyStyleChanged,
      baseColorPollutionCount,
      patchStyleChanged,
      patchStrokeShadowChanged,
      patchComputedLetterSpacingPx,
      expectedPatchLetterSpacingPx,
      missingPlaneCount: full.missingPlaneCount + patch.missingPlaneCount,
      ok: full.maxRectErrorPx <= 0.75
        && patch.maxRectErrorPx <= 0.75
        && full.styleMismatchCount === 0
        && patch.styleMismatchCount === 0
        && fullApplyStyleChanged
        && baseColorPollutionCount === 0
        && patchStyleChanged
        && patchStrokeShadowChanged
        && Math.abs(patchComputedLetterSpacingPx - expectedPatchLetterSpacingPx) <= 0.01
        && full.missingPlaneCount === 0
        && patch.missingPlaneCount === 0,
    };
  }, input.style, Math.min(width / 1080, height / 1920));
  if (exerciseLiveAnimationSwitch) {
    liveSwitchCheck = await page.evaluate((finalStyle) => {
      const player = document.querySelector("hyperframes-player");
      const frameWindow = player?.iframeElement?.contentWindow;
      const applyStyle = frameWindow?.__kbApplyCaptionStyle;
      const initialTimeline = frameWindow?.__timelines?.captions;
      if (typeof applyStyle !== "function" || !initialTimeline) {
        return {
          exercised: true,
          timelineIdentityPreserved: false,
          hookAvailable: false,
          ok: false,
        };
      }
      const switchFrom = finalStyle.animation === "karaoke" ? "slide" : "karaoke";
      const switchFromTitle = finalStyle.title_animation === "bounce" ? "slide" : "bounce";
      applyStyle({ ...finalStyle, animation: switchFrom, title_animation: switchFromTitle });
      const afterFirstSwitch = frameWindow.__timelines?.captions;
      initialTimeline.seek(0.7);
      applyStyle(finalStyle);
      const afterFinalSwitch = frameWindow.__timelines?.captions;
      const timelineIdentityPreserved = initialTimeline === afterFirstSwitch && initialTimeline === afterFinalSwitch;
      return {
        exercised: true,
        timelineIdentityPreserved,
        hookAvailable: true,
        ok: timelineIdentityPreserved,
      };
    }, input.style);
  }
  const clip = await page.evaluate(() => {
    const rect = document.querySelector("hyperframes-player").iframeElement.getBoundingClientRect();
    return { x: Math.round(rect.left), y: Math.round(rect.top), width: Math.round(rect.width), height: Math.round(rect.height) };
  });
  for (const time of semanticTimes) {
    const state = await page.evaluate(async (seekTime) => {
      const player = document.querySelector("hyperframes-player");
      player.seek(seekTime);
      await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
      const frameDocument = player.iframeElement.contentDocument;
      const group = frameDocument.querySelector(".caption-group:not(#caption-title)");
      const motion = group.querySelector(".caption-motion");
      const words = Array.from(group.querySelectorAll(".caption-fill-plane .caption-word"));
      const fillPlane = group.querySelector(".caption-fill-plane");
      const keywordBackgroundPlane = group.querySelector(".caption-keyword-bg-plane");
      const strokePlane = group.querySelector(".caption-stroke-plane");
      const frameWindow = frameDocument.defaultView;
      const computed = (node) => frameWindow.getComputedStyle(node);
      const rectDelta = (left, right) => {
        const a = left.getBoundingClientRect();
        const b = right.getBoundingClientRect();
        return Math.max(
          Math.abs(a.left - b.left),
          Math.abs(a.top - b.top),
          Math.abs(a.width - b.width),
          Math.abs(a.height - b.height),
        );
      };
      const scaleOf = (node) => {
        const transform = computed(node).transform;
        if (!transform || transform === "none") return 1;
        const matrix = new frameWindow.DOMMatrixReadOnly(transform);
        return Math.hypot(matrix.a, matrix.b);
      };
      const layoutProperties = ["fontFamily", "fontSize", "fontWeight", "fontStyle", "letterSpacing", "lineHeight", "writingMode", "whiteSpace"];
      let maxRectErrorPx = Math.max(
        rectDelta(fillPlane, keywordBackgroundPlane),
        rectDelta(fillPlane, strokePlane),
      );
      let maxOpacityError = 0;
      let maxScaleError = 0;
      let transformMismatchCount = 0;
      let missingPairCount = 0;
      let layoutMismatchCount = 0;
      for (const word of words) {
        const selector = `[data-caption-source-id="${word.id}"]`;
        const backgroundWord = keywordBackgroundPlane.querySelector(selector);
        const strokeWord = strokePlane.querySelector(selector);
        if (!backgroundWord || !strokeWord) {
          missingPairCount += 1;
          continue;
        }
        const fillStyle = computed(word);
        for (const cloneWord of [backgroundWord, strokeWord]) {
          const cloneStyle = computed(cloneWord);
          maxRectErrorPx = Math.max(maxRectErrorPx, rectDelta(word, cloneWord));
          maxOpacityError = Math.max(maxOpacityError, Math.abs(Number(fillStyle.opacity) - Number(cloneStyle.opacity)));
          maxScaleError = Math.max(maxScaleError, Math.abs(scaleOf(word) - scaleOf(cloneWord)));
          if (fillStyle.transform !== cloneStyle.transform) transformMismatchCount += 1;
          if (layoutProperties.some((property) => fillStyle[property] !== cloneStyle[property])) layoutMismatchCount += 1;
        }
      }
      const cloneRoots = [keywordBackgroundPlane, strokePlane];
      const layerZ = {
        background: Number(computed(group.querySelector(".caption-bg")).zIndex),
        keywordBackground: Number(computed(keywordBackgroundPlane).zIndex),
        stroke: Number(computed(strokePlane).zIndex),
        fill: Number(computed(fillPlane).zIndex),
      };
      const contractOk = cloneRoots.every((root) => root
          && root.getAttribute("aria-hidden") === "true"
          && root.getAttribute("role") === "presentation"
          && !root.querySelector("[id]")
          && [root, ...root.querySelectorAll("*")].every((node) => computed(node).pointerEvents === "none"))
        && keywordBackgroundPlane.textContent === fillPlane.textContent
        && strokePlane.textContent === fillPlane.textContent
        && keywordBackgroundPlane.querySelectorAll("*").length === fillPlane.querySelectorAll("*").length
        && strokePlane.querySelectorAll("*").length === fillPlane.querySelectorAll("*").length
        && layerZ.background < layerZ.keywordBackground
        && layerZ.keywordBackground < layerZ.stroke
        && layerZ.stroke < layerZ.fill
        && layoutMismatchCount === 0;
      const fillKeyword = fillPlane.querySelector(".caption-word.keyword");
      const keywordSelector = fillKeyword ? `[data-caption-source-id="${fillKeyword.id}"]` : null;
      const backgroundKeyword = keywordSelector ? keywordBackgroundPlane.querySelector(keywordSelector) : null;
      const strokeKeyword = keywordSelector ? strokePlane.querySelector(keywordSelector) : null;
      const isTransparent = (value) => value === "transparent" || /^rgba\([^)]*,\s*0\)$/.test(value);
      const keywordBackgroundRoleOk = !fillKeyword || (
        isTransparent(computed(fillKeyword).backgroundColor)
        && !isTransparent(computed(backgroundKeyword).backgroundColor)
        && isTransparent(computed(strokeKeyword).backgroundColor)
        && computed(strokeKeyword).textShadow !== "none"
      );
      const groupStyle = getComputedStyle(group);
      const motionStyle = getComputedStyle(motion);
      return {
        time: seekTime,
        groupOpacity: Number(groupStyle.opacity),
        motionOpacity: Number(motionStyle.opacity),
        motionTransform: motionStyle.transform,
        motionFilter: motionStyle.filter,
        wordOpacities: words.map((word) => Number(getComputedStyle(word).opacity)),
        wordColors: words.map((word) => getComputedStyle(word).color),
        wordScales: words.map(scaleOf),
        planeSync: {
          contractOk,
          layerZ,
          maxRectErrorPx,
          maxOpacityError,
          maxScaleError,
          transformMismatchCount,
          missingPairCount,
          layoutMismatchCount,
          fillWordCount: words.length,
          fillFirstWordFontSizePx: Number.parseFloat(computed(words[0]).fontSize),
          fillFirstWordScale: scaleOf(words[0]),
          fillWritingMode: computed(fillPlane).writingMode,
          fillPlaneWidthPx: fillPlane.getBoundingClientRect().width,
          fillPlaneHeightPx: fillPlane.getBoundingClientRect().height,
          keywordBackgroundRoleOk,
          keywordBackgroundColors: fillKeyword ? {
            fill: computed(fillKeyword).backgroundColor,
            backgroundPlane: computed(backgroundKeyword).backgroundColor,
            strokePlane: computed(strokeKeyword).backgroundColor,
          } : null,
        },
      };
    }, time);
    animationStates.push(state);
  }
  for (const requestedTime of sampleTimes) {
    const frameIndex = Math.floor(requestedTime * fps + 1e-9);
    const frameTime = frameIndex / fps;
    const frameNumber = frameIndex + 1;
    const producerPath = path.join(renderResult.framesDir, `frame_${String(frameNumber).padStart(6, "0")}.png`);
    if (!fs.existsSync(producerPath)) throw new Error(`Missing producer frame ${producerPath}`);
    const previewPath = path.join(tmpRoot, `preview-${String(frameNumber).padStart(6, "0")}.png`);
    await page.evaluate((time) => document.querySelector("hyperframes-player").seek(time), frameTime);
    await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    await page.screenshot({ path: previewPath, clip, omitBackground: true });

    const producer = readPng(producerPath);
    const preview = readPng(previewPath);
    if (producer.width !== preview.width || producer.height !== preview.height) {
      throw new Error(`Dimension mismatch producer=${producer.width}x${producer.height} preview=${preview.width}x${preview.height}`);
    }
    const unregisteredMismatched = pixelmatch(producer.data, preview.data, null, producer.width, producer.height, { threshold: 0.1 });
    const registration = registerPlayerFrame(producer, preview, 1);
    const diff = new PNG({ width: producer.width, height: producer.height });
    const mismatched = pixelmatch(producer.data, registration.registered.data, diff.data, producer.width, producer.height, { threshold: 0.1 });
    const mismatchRatio = mismatched / (producer.width * producer.height);
    const unregisteredMismatchRatio = unregisteredMismatched / (producer.width * producer.height);
    const diffPath = path.join(tmpRoot, `diff-${String(frameNumber).padStart(6, "0")}.png`);
    const registeredPreviewPath = path.join(tmpRoot, `preview-registered-${String(frameNumber).padStart(6, "0")}.png`);
    fs.writeFileSync(diffPath, PNG.sync.write(diff));
    fs.writeFileSync(registeredPreviewPath, PNG.sync.write(registration.registered));
    comparisons.push({
      requestedTime,
      frameTime,
      frameNumber,
      mismatchRatio,
      mismatched,
      unregisteredMismatchRatio,
      unregisteredMismatched,
      registrationOffset: { x: registration.dx, y: registration.dy },
      producerPath,
      previewPath,
      registeredPreviewPath,
      diffPath,
      alpha: alphaStats(producer),
    });
  }
} finally {
  if (browser) await browser.close();
  server.close();
}

const overridesOnDisk = JSON.parse(await fsp.readFile(path.join(renderResult.workspaceDir, "caption-overrides.json"), "utf8"));
const maxMismatchRatio = Math.max(...comparisons.map((item) => item.mismatchRatio));
const maxUnregisteredMismatchRatio = Math.max(...comparisons.map((item) => item.unregisteredMismatchRatio));
const hasTransparentLayer = comparisons.some((item) => item.alpha.transparent > width * height * 0.8 && item.alpha.opaque + item.alpha.translucent > 0);
const semanticCheck = validateAnimationStates(smokeAnimation, animationStates);
const planeAnimationSyncCheck = validatePlaneAnimationStates(animationStates);
const integrityFrameNumber = Math.floor(1.2 * fps + 1e-9) + 1;
const strokeIntegrity = strokeBaselineResult
  ? measureStrokeIntegrity(
    path.join(renderResult.framesDir, `frame_${String(integrityFrameNumber).padStart(6, "0")}.png`),
    path.join(strokeBaselineResult.framesDir, `frame_${String(integrityFrameNumber).padStart(6, "0")}.png`),
    smokeStrokeWidth,
  )
  : null;
const keywordStrokePixelCheck = smokeCase === "stroke-keyword-bg" && strokeBaselineResult
  ? (() => {
      const stroked = readPng(path.join(renderResult.framesDir, `frame_${String(integrityFrameNumber).padStart(6, "0")}.png`));
      const baseline = readPng(path.join(strokeBaselineResult.framesDir, `frame_${String(integrityFrameNumber).padStart(6, "0")}.png`));
      const strokedPixels = countApproxColor(stroked, input.style.keyword_stroke_color);
      const baselinePixels = countApproxColor(baseline, input.style.keyword_stroke_color);
      return {
        strokeColor: input.style.keyword_stroke_color,
        strokedPixels,
        baselinePixels,
        addedStrokeColorPixels: strokedPixels - baselinePixels,
        ok: strokedPixels - baselinePixels > 100,
      };
    })()
  : null;
const stablePlaneState = animationStates.find((state) => state.time === 0.8)?.planeSync;
const expectedOverrideFontSizePx = 120 * Math.min(width / 1080, height / 1920);
const comboCaseCheck = (() => {
  if (smokeCase === "stroke-keyword-bg") {
    return {
      ok: Boolean(stablePlaneState?.keywordBackgroundRoleOk && keywordStrokePixelCheck?.ok),
      keywordBackgroundRoleOk: stablePlaneState?.keywordBackgroundRoleOk ?? false,
      keywordStrokePixelCheck,
    };
  }
  if (smokeCase === "stroke-override-font-size") {
    const measuredFontSizePx = stablePlaneState?.fillFirstWordFontSizePx ?? 0;
    const measuredScale = stablePlaneState?.fillFirstWordScale ?? 0;
    return {
      ok: Math.abs(measuredFontSizePx - expectedOverrideFontSizePx) <= 0.05
        && Math.abs(measuredScale - 1.2) <= 0.01
        && strokeIntegrity?.fillRetentionRatio === 1
        && strokeIntegrity?.exactCoreFillRatio === 1,
      expectedFontSizePx: expectedOverrideFontSizePx,
      measuredFontSizePx,
      expectedScale: 1.2,
      measuredScale,
      fillRetentionRatio: strokeIntegrity?.fillRetentionRatio ?? 0,
      exactCoreFillRatio: strokeIntegrity?.exactCoreFillRatio ?? 0,
    };
  }
  if (smokeCase === "stroke-vertical") {
    const fillPlaneWidthPx = stablePlaneState?.fillPlaneWidthPx ?? 0;
    const fillPlaneHeightPx = stablePlaneState?.fillPlaneHeightPx ?? 0;
    return {
      ok: stablePlaneState?.fillWritingMode === "vertical-rl"
        && fillPlaneHeightPx > fillPlaneWidthPx * 1.5
        && strokeIntegrity?.fillRetentionRatio === 1
        && strokeIntegrity?.exactCoreFillRatio === 1,
      fillWritingMode: stablePlaneState?.fillWritingMode ?? null,
      fillPlaneWidthPx,
      fillPlaneHeightPx,
      fillRetentionRatio: strokeIntegrity?.fillRetentionRatio ?? 0,
      exactCoreFillRatio: strokeIntegrity?.exactCoreFillRatio ?? 0,
    };
  }
  return { ok: true };
})();
const report = {
  ok: maxMismatchRatio <= 0.005
    && maxUnregisteredMismatchRatio <= 0.005
    && hasTransparentLayer
    && Object.keys(overridesOnDisk).length === 1
    && semanticCheck.ok
    && planeAnimationSyncCheck.ok
    && atomicUpdateCheck.ok
    && liveSwitchCheck.ok
    && (!strokeIntegrity || smokeCase === "stroke-keyword-bg" || strokeIntegrity.ok)
    && comboCaseCheck.ok,
  smokeCase,
  animation: smokeAnimation,
  strokeWidth: smokeStrokeWidth,
  strokeIntegrity,
  comboCaseCheck,
  maxMismatchRatio,
  maxUnregisteredMismatchRatio,
  registrationTolerancePx: 1,
  comparisons,
  frameCount: renderResult.frameCount,
  elapsedMs: renderResult.elapsedMs,
  perfSummary: renderResult.perfSummary,
  hasTransparentLayer,
  animationStates,
  semanticCheck,
  planeAnimationSyncCheck,
  liveSwitchCheck,
  atomicUpdateCheck,
  overridesOnDisk,
  outputDir: tmpRoot,
};
await fsp.writeFile(path.join(tmpRoot, "report.json"), `${JSON.stringify(report, null, 2)}\n`, "utf8");
if (process.env.HF_CAPTION_SMOKE_REPORT_PATH) {
  const requestedReportPath = path.resolve(process.env.HF_CAPTION_SMOKE_REPORT_PATH);
  await fsp.mkdir(path.dirname(requestedReportPath), { recursive: true });
  await fsp.writeFile(requestedReportPath, `${JSON.stringify(report, null, 2)}\n`, "utf8");
}
console.log(JSON.stringify(report, null, 2));
if (!report.ok) throw new Error(`Caption smoke failed; max mismatch ${(maxMismatchRatio * 100).toFixed(4)}%; semantic failures: ${semanticCheck.failures.join("; ") || "none"}`);
