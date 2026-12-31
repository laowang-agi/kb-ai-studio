import http from "node:http";
import fs from "node:fs";
import fsp from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import puppeteer from "puppeteer-core";
import pixelmatch from "pixelmatch";
import { PNG } from "pngjs";
import { renderCoverSnapshot } from "../src/renderCoverSnapshot.mjs";

const packageDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const playerScript = path.join(packageDir, "node_modules", "@hyperframes", "player", "dist", "hyperframes-player.global.js");
const repoRoot = path.resolve(packageDir, "..");
const fontDir = path.join(repoRoot, "backend", "libs", "assets", "font");
const fontPath = path.resolve(process.env.HF_COVER_SMOKE_FONT || path.join(fontDir, "AlibabaPuHuiTi-3-85-Bold.ttf"));
const referenceFontPath = String(process.env.HF_COVER_SMOKE_REFERENCE_FONT || "").trim()
  ? path.resolve(process.env.HF_COVER_SMOKE_REFERENCE_FONT)
  : "";
const tmpRoot = await fsp.mkdtemp(path.join(os.tmpdir(), "kb-hf-cover-smoke-"));
const baseImagePath = path.join(tmpRoot, "base.png");
// Use the product's minimum real cover resolution. A half-size 360x640 canvas
// overweights unavoidable iframe-versus-page glyph edge rasterization.
const width = 720;
const height = 1280;
const compositionTemplate = String(process.env.HF_COVER_TEMPLATE || "classic-title").trim() || "classic-title";
const safeTemplateName = compositionTemplate.replace(/[^A-Za-z0-9_.-]+/g, "_");
const smokeStrokeWidth = Math.max(0, Number(process.env.HF_COVER_SMOKE_STROKE_WIDTH || 3));
const renderedPath = path.join(tmpRoot, `rendered-${safeTemplateName}.png`);
const referenceRenderedPath = path.join(tmpRoot, `rendered-full-font-reference-${safeTemplateName}.png`);
const previewPath = path.join(tmpRoot, `preview-${safeTemplateName}.png`);
const runtimeRenderedPath = path.join(tmpRoot, `rendered-runtime-${safeTemplateName}.png`);
const runtimePreviewPath = path.join(tmpRoot, `preview-runtime-${safeTemplateName}.png`);
const fallbackRenderedPath = path.join(tmpRoot, `rendered-system-fallback-${safeTemplateName}.png`);
const titleText = "\u5c01\u9762\u6807\u9898\u62d6\u62fd\u7f29\u653e\u5fc5\u987b\u81ea\u52a8\u6362\u884c";
const baseStyle = {
  font_size: 48,
  font_color: "#ffffff",
  stroke_color: "#101010",
  stroke_width: smokeStrokeWidth,
  shadow_color: "#000000",
  shadow_alpha: 55,
  shadow_depth: 5,
  shadow_blur: 0,
  shadow_angle: 315,
  bg_opacity: 25,
  bg_color: "#0f172a",
  bg_radius: 14,
  left_margin: 190,
  align: "middle-center",
  position_x: 0,
  position_y: -180,
  angle: 0,
  letter_spacing: 1,
  bold: true,
  italic: false,
};
const runtimePatch = {
  font_size: 56,
  font_color: "#fff7b2",
  stroke_width: smokeStrokeWidth,
  bg_opacity: 42,
  left_margin: 200,
  position_x: 86,
  position_y: -70,
  angle: 11,
  letter_spacing: 3,
};
const runtimeStyle = { ...baseStyle, ...runtimePatch };

function createBaseImage(filePath) {
  const png = new PNG({ width, height });
  for (let y = 0; y < height; y += 1) {
    for (let x = 0; x < width; x += 1) {
      const idx = (width * y + x) << 2;
      png.data[idx] = Math.round(32 + (x / width) * 120);
      png.data[idx + 1] = Math.round(88 + (y / height) * 110);
      png.data[idx + 2] = Math.round(150 + ((x + y) / (width + height)) * 80);
      png.data[idx + 3] = 255;
    }
  }
  fs.writeFileSync(filePath, PNG.sync.write(png));
}

function contentType(filePath) {
  if (filePath.endsWith(".html")) return "text/html; charset=utf-8";
  if (filePath.endsWith(".js")) return "text/javascript; charset=utf-8";
  if (filePath.endsWith(".png")) return "image/png";
  if (filePath.endsWith(".ttf")) return "font/ttf";
  if (filePath.endsWith(".woff2")) return "font/woff2";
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
    hyperframes-player { display: block; width: ${width}px; height: ${height}px; }
  </style>
</head>
<body>
  <hyperframes-player id="player" src="/composition/index.html" width="${width}" height="${height}"></hyperframes-player>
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
    server.listen(0, "127.0.0.1", () => {
      const address = server.address();
      resolve({ server, port: address.port });
    });
  });
}

function readPng(filePath) {
  return PNG.sync.read(fs.readFileSync(filePath));
}

function fontAssets(compositionDir) {
  const assetsDir = path.join(compositionDir, "assets");
  if (!fs.existsSync(assetsDir)) return [];
  const fontExtensions = new Set([".ttf", ".ttc", ".otf", ".woff", ".woff2"]);
  return fs.readdirSync(assetsDir)
    .filter((name) => fontExtensions.has(path.extname(name).toLowerCase()))
    .map((name) => path.join(assetsDir, name));
}

function matchingFontAsset(compositionDir, sourcePath) {
  if (!sourcePath || !fs.existsSync(sourcePath)) return null;
  const source = fs.readFileSync(sourcePath);
  return fontAssets(compositionDir).find((candidate) => fs.readFileSync(candidate).equals(source)) || null;
}

createBaseImage(baseImagePath);
const rendererAllowedRoots = [...new Set([
  tmpRoot,
  fontDir,
  path.dirname(fontPath),
  ...(referenceFontPath ? [path.dirname(referenceFontPath)] : []),
])];
const renderResult = await renderCoverSnapshot(
  {
    jobId: "smoke",
    baseImagePath,
    outputPath: renderedPath,
    fontPath,
    width,
    height,
    titleText,
    compositionTemplate,
    overlayText: true,
    imageBlurStrength: 0,
    style: baseStyle,
  },
  { allowedRoots: rendererAllowedRoots, timeoutMs: 120000 },
);

const referenceRenderResult = referenceFontPath
  ? await renderCoverSnapshot(
    {
      jobId: "smoke-full-font-reference",
      baseImagePath,
      outputPath: referenceRenderedPath,
      fontPath: referenceFontPath,
      width,
      height,
      titleText,
      compositionTemplate,
      overlayText: true,
      imageBlurStrength: 0,
      style: baseStyle,
    },
    { allowedRoots: rendererAllowedRoots, timeoutMs: 120000 },
  )
  : null;

const runtimeRenderResult = await renderCoverSnapshot(
  {
    jobId: "smoke-runtime",
    baseImagePath,
    outputPath: runtimeRenderedPath,
    fontPath,
    width,
    height,
    titleText,
    compositionTemplate,
    overlayText: true,
    imageBlurStrength: 0,
    style: runtimeStyle,
  },
  { allowedRoots: rendererAllowedRoots, timeoutMs: 120000 },
);

const fallbackRenderResult = await renderCoverSnapshot(
  {
    jobId: "smoke-system-fallback",
    baseImagePath,
    outputPath: fallbackRenderedPath,
    width,
    height,
    titleText,
    compositionTemplate,
    overlayText: true,
    imageBlurStrength: 0,
    fontFamily: "KBHF Deliberately Missing System Font",
    style: {
      ...baseStyle,
      font_name: "KBHF Deliberately Missing System Font",
    },
  },
  { allowedRoots: rendererAllowedRoots, timeoutMs: 120000 },
);
let missingFontRejected = false;
let missingFontError = "";
try {
  await renderCoverSnapshot(
    {
      jobId: "smoke-missing-font",
      baseImagePath,
      outputPath: path.join(tmpRoot, "missing-font-must-not-render.png"),
      fontPath: path.join(fontDir, "kb-hf-deliberately-missing-font.ttf"),
      width,
      height,
      titleText,
      compositionTemplate,
      overlayText: true,
      style: baseStyle,
    },
    { allowedRoots: rendererAllowedRoots, timeoutMs: 120000 },
  );
} catch (error) {
  missingFontError = error instanceof Error ? error.message : String(error);
  missingFontRejected = /fontPath does not exist or is not a file/.test(missingFontError);
}

const { server, port } = await startStaticServer(renderResult.compositionDir);
let browser;
let runtimeBoundsStats = null;
try {
  const executablePath = process.env.PUPPETEER_EXECUTABLE_PATH || process.env.CHROME_BIN;
  if (!executablePath) {
    throw new Error("Set PUPPETEER_EXECUTABLE_PATH or CHROME_BIN before running smoke:cover");
  }
  browser = await puppeteer.launch({
    executablePath,
    headless: "new",
    // Match the official producer's software screenshot browser. Font hinting
    // and color-profile differences otherwise measure launch configuration,
    // not Player-versus-Producer composition parity.
    args: [
      "--no-sandbox",
      "--disable-setuid-sandbox",
      "--disable-dev-shm-usage",
      "--enable-webgl",
      "--ignore-gpu-blocklist",
      "--use-gl=angle",
      "--use-angle=swiftshader",
      "--enable-unsafe-swiftshader",
      "--font-render-hinting=none",
      "--force-color-profile=srgb",
      `--window-size=${width},${height}`,
      "--disable-background-timer-throttling",
      "--disable-backgrounding-occluded-windows",
      "--disable-renderer-backgrounding",
      "--disable-gpu",
    ],
    defaultViewport: { width, height, deviceScaleFactor: 1 },
  });
  const page = await browser.newPage();
  await page.goto(`http://127.0.0.1:${port}/preview.html`, { waitUntil: "networkidle0" });
  await page.waitForFunction(() => customElements.get("hyperframes-player"));
  await page.waitForFunction(() => document.querySelector("hyperframes-player")?.ready === true, { timeout: 15000 });
  await page.evaluate(async () => {
    const player = document.querySelector("hyperframes-player");
    player.seek(0);
    await player.iframeElement.contentDocument.fonts.ready;
    await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
  });
  const clip = await page.evaluate(() => {
    const iframe = document.querySelector("hyperframes-player").iframeElement;
    const rect = iframe.getBoundingClientRect();
    return {
      x: Math.round(rect.left),
      y: Math.round(rect.top),
      width: Math.round(rect.width),
      height: Math.round(rect.height),
    };
  });
  await page.screenshot({ path: previewPath, clip, omitBackground: true });
  runtimeBoundsStats = await page.evaluate(async (patch) => {
    const player = document.querySelector("hyperframes-player");
    const frame = player.iframeElement;
    frame.contentWindow.__kbApplyCoverStyle(patch);
    player.seek(0);
    await frame.contentDocument.fonts.ready;
    await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
    const bounds = frame.contentWindow.__kbGetCoverBounds();
    const stageRect = frame.contentDocument.getElementById("stage").getBoundingClientRect();
    const layerRect = frame.contentDocument.getElementById("title-layer").getBoundingClientRect();
    const titleFill = frame.contentDocument.getElementById("title-fill");
    const lineHeight = Number.parseFloat(getComputedStyle(titleFill).lineHeight) || Number.parseFloat(getComputedStyle(titleFill).fontSize) || 1;
    const actual = {
      x: layerRect.left - stageRect.left,
      y: layerRect.top - stageRect.top,
      width: layerRect.width,
      height: layerRect.height,
    };
    const maxBoundsErrorPx = Math.max(...["x", "y", "width", "height"].map((key) => Math.abs(bounds[key] - actual[key])));
    return { bounds, actual, maxBoundsErrorPx, lineCount: Math.max(1, Math.round(titleFill.offsetHeight / lineHeight)) };
  }, runtimePatch);
  await page.screenshot({ path: runtimePreviewPath, clip, omitBackground: true });
} finally {
  if (browser) await browser.close();
  server.close();
}

function comparePair(name, producerPath, playerPath) {
  const rendered = readPng(producerPath);
  const preview = readPng(playerPath);
  if (rendered.width !== preview.width || rendered.height !== preview.height) {
    throw new Error(`Dimension mismatch ${name} rendered=${rendered.width}x${rendered.height} preview=${preview.width}x${preview.height}`);
  }
  const diff = new PNG({ width: rendered.width, height: rendered.height });
  const mismatched = pixelmatch(rendered.data, preview.data, diff.data, rendered.width, rendered.height, { threshold: 0.1 });
  const mismatchRatio = mismatched / (rendered.width * rendered.height);
  const diffPath = path.join(tmpRoot, `diff-${name}.png`);
  fs.writeFileSync(diffPath, PNG.sync.write(diff));
  return {
    name,
    ok: mismatchRatio <= 0.005,
    mismatchRatio,
    mismatched,
    pixels: rendered.width * rendered.height,
    renderedPath: producerPath,
    previewPath: playerPath,
    diffPath,
  };
}

const baseline = comparePair("baseline", renderedPath, previewPath);
const runtimeUpdate = comparePair("runtime-update", runtimeRenderedPath, runtimePreviewPath);
const fontSubsetFidelityPair = referenceRenderResult
  ? comparePair("font-subset-fidelity", renderedPath, referenceRenderedPath)
  : null;
const fontSubsetFidelity = fontSubsetFidelityPair
  ? {
    ok: fontSubsetFidelityPair.ok,
    mismatchRatio: fontSubsetFidelityPair.mismatchRatio,
    mismatched: fontSubsetFidelityPair.mismatched,
    pixels: fontSubsetFidelityPair.pixels,
    subsetFontPath: fontPath,
    fullFontPath: referenceFontPath,
    subsetRenderedPath: renderedPath,
    fullRenderedPath: referenceRenderedPath,
    diffPath: fontSubsetFidelityPair.diffPath,
  }
  : null;
const selectedFont = readPng(renderedPath);
const systemFallback = readPng(fallbackRenderedPath);
const fontDiff = new PNG({ width: selectedFont.width, height: selectedFont.height });
const fontMismatched = pixelmatch(
  selectedFont.data,
  systemFallback.data,
  fontDiff.data,
  selectedFont.width,
  selectedFont.height,
  { threshold: 0.1 },
);
const selectedCopiedFontPath = matchingFontAsset(renderResult.compositionDir, fontPath);
const fallbackFontAssetPaths = fontAssets(fallbackRenderResult.compositionDir);
const fontDifference = {
  ok: fontMismatched / (selectedFont.width * selectedFont.height) > 0.005,
  mismatchRatio: fontMismatched / (selectedFont.width * selectedFont.height),
  mismatched: fontMismatched,
  selectedFontPath: fontPath,
  selectedRenderedPath: renderedPath,
  fallbackRenderedPath,
  diffPath: path.join(tmpRoot, `diff-selected-vs-system-fallback-${safeTemplateName}.png`),
  selectedFontCopied: Boolean(selectedCopiedFontPath),
  selectedCopiedFontPath,
  fallbackFontCopied: fallbackFontAssetPaths.length > 0,
  fallbackFontAssetPaths,
};
fs.writeFileSync(fontDifference.diffPath, PNG.sync.write(fontDiff));
const report = {
  ok: baseline.ok
    && runtimeUpdate.ok
    && fontDifference.ok
    && fontDifference.selectedFontCopied
    && !fontDifference.fallbackFontCopied
    && missingFontRejected
    && (!fontSubsetFidelity || fontSubsetFidelity.ok)
    && runtimeBoundsStats?.lineCount >= 2
    && runtimeBoundsStats?.maxBoundsErrorPx <= 0.75,
  compositionTemplate,
  strokeWidth: smokeStrokeWidth,
  baseline,
  runtimeUpdate,
  fontSubsetFidelity,
  fontDifference,
  missingFontRejected,
  missingFontError,
  runtimeBoundsStats,
  frameCount: renderResult.frameCount,
  elapsedMs: renderResult.elapsedMs,
  compileOnlyMs: renderResult.perfSummary?.stages?.compileOnlyMs ?? null,
  captureMs: renderResult.perfSummary?.stages?.captureMs ?? null,
  runtimeFrameCount: runtimeRenderResult.frameCount,
  runtimeElapsedMs: runtimeRenderResult.elapsedMs,
  runtimeCompileOnlyMs: runtimeRenderResult.perfSummary?.stages?.compileOnlyMs ?? null,
  runtimeCaptureMs: runtimeRenderResult.perfSummary?.stages?.captureMs ?? null,
  referenceElapsedMs: referenceRenderResult?.elapsedMs ?? null,
  referenceCompileOnlyMs: referenceRenderResult?.perfSummary?.stages?.compileOnlyMs ?? null,
  referenceCaptureMs: referenceRenderResult?.perfSummary?.stages?.captureMs ?? null,
  fallbackElapsedMs: fallbackRenderResult.elapsedMs,
};
if (process.env.HF_COVER_SMOKE_REPORT_PATH) {
  const reportPath = path.resolve(process.env.HF_COVER_SMOKE_REPORT_PATH);
  await fsp.mkdir(path.dirname(reportPath), { recursive: true });
  await fsp.writeFile(reportPath, `${JSON.stringify(report, null, 2)}\n`, "utf8");
}
console.log(JSON.stringify(report, null, 2));
if (!report.ok) {
  throw new Error(`Cover runtime smoke failed: baseline=${(baseline.mismatchRatio * 100).toFixed(4)}% runtime=${(runtimeUpdate.mismatchRatio * 100).toFixed(4)}%`);
}
