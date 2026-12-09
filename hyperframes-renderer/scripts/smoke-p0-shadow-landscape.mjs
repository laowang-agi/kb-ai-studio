import fs from "node:fs";
import fsp from "node:fs/promises";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

import pixelmatch from "pixelmatch";
import { PNG } from "pngjs";
import puppeteer from "puppeteer-core";

import { renderCaptionLayer } from "../src/renderCaptionLayer.mjs";
import { renderCoverSnapshot } from "../src/renderCoverSnapshot.mjs";

const packageDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const repoRoot = path.resolve(packageDir, "..");
const playerScript = path.join(
  packageDir,
  "node_modules",
  "@hyperframes",
  "player",
  "dist",
  "hyperframes-player.global.js",
);
const fontDir = path.join(repoRoot, "backend", "libs", "assets", "font");
const fontPath = path.resolve(
  process.env.HF_P0_LEGACY_FONT
    || path.join(fontDir, "AlibabaPuHuiTi-3-105-Heavy.ttf"),
);
const landscapeWidth = 1920;
const landscapeHeight = 1080;
const fps = 30;
const sampleTime = 0.5;
const sampleFrameNumber = Math.floor(sampleTime * fps + 1e-9) + 1;
const positionYStart = 0;
const positionYEnd = 200;
const tmpRoot = await fsp.mkdtemp(path.join(os.tmpdir(), "kb-hf-p0-shadow-landscape-"));

function resolveBrowserExecutable() {
  const candidates = [
    process.env.PUPPETEER_EXECUTABLE_PATH,
    process.env.CHROME_BIN,
    process.platform === "win32" ? "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe" : "",
    process.platform === "win32" ? "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe" : "",
    process.platform === "linux" ? "/usr/bin/chromium" : "",
    process.platform === "linux" ? "/usr/bin/chromium-browser" : "",
  ].filter(Boolean);
  return candidates.find((candidate) => fs.existsSync(candidate)) || "";
}

const executablePath = resolveBrowserExecutable();
for (const [label, target] of [["HyperFrames player", playerScript], ["font", fontPath]]) {
  if (!fs.existsSync(target)) throw new Error(`Missing ${label}: ${target}`);
}
if (!executablePath) {
  throw new Error("Set PUPPETEER_EXECUTABLE_PATH or CHROME_BIN to a Chromium-compatible browser");
}
process.env.PUPPETEER_EXECUTABLE_PATH = executablePath;

function readPng(filePath) {
  return PNG.sync.read(fs.readFileSync(filePath));
}

function comparePng(leftPath, rightPath, diffPath) {
  const left = readPng(leftPath);
  const right = readPng(rightPath);
  if (left.width !== right.width || left.height !== right.height) {
    throw new Error(
      `PNG dimension mismatch: ${leftPath}=${left.width}x${left.height}, ${rightPath}=${right.width}x${right.height}`,
    );
  }
  const diff = new PNG({ width: left.width, height: left.height });
  const mismatchedPixels = pixelmatch(
    left.data,
    right.data,
    diff.data,
    left.width,
    left.height,
    { threshold: 0.1 },
  );
  fs.writeFileSync(diffPath, PNG.sync.write(diff));
  return {
    width: left.width,
    height: left.height,
    mismatchedPixels,
    mismatchRatio: mismatchedPixels / (left.width * left.height),
    leftPath,
    rightPath,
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
      const targetOffset = (y * source.width + x) * 4;
      output.data.set(source.data.subarray(sourceOffset, sourceOffset + 4), targetOffset);
    }
  }
  return output;
}

function registerPlayerFrame(producer, player, tolerancePx = 1) {
  let best = null;
  for (let dy = -tolerancePx; dy <= tolerancePx; dy += 1) {
    for (let dx = -tolerancePx; dx <= tolerancePx; dx += 1) {
      const registered = translatePng(player, dx, dy);
      const mismatchedPixels = pixelmatch(
        producer.data,
        registered.data,
        null,
        producer.width,
        producer.height,
        { threshold: 0.1 },
      );
      if (!best || mismatchedPixels < best.mismatchedPixels) {
        best = { dx, dy, mismatchedPixels, registered };
      }
    }
  }
  return best;
}

function contentType(filePath) {
  if (filePath.endsWith(".html")) return "text/html; charset=utf-8";
  if (filePath.endsWith(".js")) return "text/javascript; charset=utf-8";
  if (filePath.endsWith(".ttf")) return "font/ttf";
  if (filePath.endsWith(".otf")) return "font/otf";
  if (filePath.endsWith(".png")) return "image/png";
  return "application/octet-stream";
}

function serveFile(res, filePath) {
  if (!fs.existsSync(filePath) || !fs.statSync(filePath).isFile()) {
    res.writeHead(404);
    res.end("not found");
    return;
  }
  res.writeHead(200, { "content-type": contentType(filePath), "cache-control": "no-store" });
  fs.createReadStream(filePath).pipe(res);
}

function startPlayerServer(compositionDir) {
  const root = path.resolve(compositionDir);
  const server = http.createServer((req, res) => {
    const url = new URL(req.url || "/", "http://127.0.0.1");
    if (url.pathname === "/favicon.ico") {
      res.writeHead(204);
      res.end();
      return;
    }
    if (url.pathname === "/player.js") return serveFile(res, playerScript);
    if (url.pathname === "/preview.html") {
      res.writeHead(200, { "content-type": "text/html; charset=utf-8", "cache-control": "no-store" });
      res.end(`<!doctype html>
<html>
<head>
  <meta charset="utf-8" />
  <script src="/player.js"></script>
  <style>
    html, body { margin: 0; width: ${landscapeWidth}px; height: ${landscapeHeight}px; overflow: hidden; background: transparent; }
    hyperframes-player { display: block; width: ${landscapeWidth}px; height: ${landscapeHeight}px; background: transparent; }
  </style>
</head>
<body>
  <hyperframes-player id="player" src="/composition/index.html" width="${landscapeWidth}" height="${landscapeHeight}" muted audio-locked></hyperframes-player>
</body>
</html>`);
      return;
    }
    if (url.pathname.startsWith("/composition/")) {
      const relative = decodeURIComponent(url.pathname.slice("/composition/".length)) || "index.html";
      const target = path.resolve(root, relative);
      if (target !== root && !target.startsWith(`${root}${path.sep}`)) {
        res.writeHead(403);
        res.end("forbidden");
        return;
      }
      return serveFile(res, target);
    }
    res.writeHead(404);
    res.end("not found");
  });
  return new Promise((resolve) => {
    server.listen(0, "127.0.0.1", () => resolve({ server, port: server.address().port }));
  });
}

function createSolidPng(filePath, width, height, rgba) {
  const png = new PNG({ width, height });
  for (let offset = 0; offset < png.data.length; offset += 4) {
    png.data[offset] = rgba[0];
    png.data[offset + 1] = rgba[1];
    png.data[offset + 2] = rgba[2];
    png.data[offset + 3] = rgba[3];
  }
  fs.writeFileSync(filePath, PNG.sync.write(png));
}

async function settlePlayer(page) {
  await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))));
}

const captionLegacyStyle = {
  font_size: 180,
  font_color: "#ffffff",
  stroke_color: "#000000",
  stroke_width: 0,
  bold: true,
  letter_spacing: 4,
  line_spacing: 1.45,
  margin_lr: 120,
  align: "middle-center",
  position_x: 0,
  position_y: positionYEnd,
  angle: 0,
  animation: "none",
  shadow_color: "#000000",
  shadow_depth: 24,
  shadow_blur: 2,
  shadow_angle: 0,
};
const captionZeroAlphaStyle = { ...captionLegacyStyle, shadow_alpha: 0 };
const captionInput = {
  width: landscapeWidth,
  height: landscapeHeight,
  duration: 1,
  displayCues: [{ text: "横屏字幕位置与旧样式阴影", start: 0.1, end: 0.9 }],
  style: captionLegacyStyle,
  fontPaths: { main: fontPath },
};

const captionLegacy = await renderCaptionLayer({
  ...captionInput,
  jobId: "p0-caption-legacy-shadow",
  outputDir: path.join(tmpRoot, "caption-legacy"),
}, {
  allowedRoots: [tmpRoot, fontDir],
  timeoutMs: 180000,
});
const captionZeroAlpha = await renderCaptionLayer({
  ...captionInput,
  jobId: "p0-caption-zero-alpha",
  outputDir: path.join(tmpRoot, "caption-zero-alpha"),
  style: captionZeroAlphaStyle,
}, {
  allowedRoots: [tmpRoot, fontDir],
  timeoutMs: 180000,
});
const captionLegacyFrame = path.join(
  captionLegacy.framesDir,
  `frame_${String(sampleFrameNumber).padStart(6, "0")}.png`,
);
const captionZeroAlphaFrame = path.join(
  captionZeroAlpha.framesDir,
  `frame_${String(sampleFrameNumber).padStart(6, "0")}.png`,
);
const captionShadowPixels = comparePng(
  captionLegacyFrame,
  captionZeroAlphaFrame,
  path.join(tmpRoot, "caption-shadow-vs-zero-alpha-diff.png"),
);

const coverWidth = 540;
const coverHeight = 960;
const coverBasePath = path.join(tmpRoot, "cover-base.png");
createSolidPng(coverBasePath, coverWidth, coverHeight, [148, 163, 184, 255]);
const coverLegacyStyle = {
  font_size: 112,
  font_color: "#ffffff",
  stroke_color: "#000000",
  stroke_width: 0,
  bold: true,
  italic: false,
  letter_spacing: 2,
  align: "middle-center",
  position_x: 0,
  position_y: 0,
  angle: 0,
  left_margin: 40,
  bg_opacity: 0,
  shadow_color: "#000000",
  shadow_depth: 22,
  shadow_blur: 2,
  shadow_angle: 0,
};
const coverLegacyPath = path.join(tmpRoot, "cover-legacy-shadow.png");
const coverZeroAlphaPath = path.join(tmpRoot, "cover-zero-alpha.png");
await renderCoverSnapshot({
  jobId: "p0-cover-legacy-shadow",
  outputPath: coverLegacyPath,
  baseImagePath: coverBasePath,
  fontPath,
  width: coverWidth,
  height: coverHeight,
  titleText: "旧样式阴影",
  style: coverLegacyStyle,
}, {
  allowedRoots: [tmpRoot, fontDir],
  timeoutMs: 180000,
});
await renderCoverSnapshot({
  jobId: "p0-cover-zero-alpha",
  outputPath: coverZeroAlphaPath,
  baseImagePath: coverBasePath,
  fontPath,
  width: coverWidth,
  height: coverHeight,
  titleText: "旧样式阴影",
  style: { ...coverLegacyStyle, shadow_alpha: 0 },
}, {
  allowedRoots: [tmpRoot, fontDir],
  timeoutMs: 180000,
});
const coverShadowPixels = comparePng(
  coverLegacyPath,
  coverZeroAlphaPath,
  path.join(tmpRoot, "cover-shadow-vs-zero-alpha-diff.png"),
);

const { server, port } = await startPlayerServer(captionLegacy.workspaceDir);
let browser = null;
let landscapeMeasurement = null;
let producerPlayer = null;
try {
  browser = await puppeteer.launch({
    executablePath,
    headless: true,
    defaultViewport: { width: landscapeWidth, height: landscapeHeight, deviceScaleFactor: 1 },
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
  });
  const page = await browser.newPage();
  await page.goto(`http://127.0.0.1:${port}/preview.html`, { waitUntil: "networkidle0" });
  await page.waitForFunction(
    () => document.querySelector("hyperframes-player")?.ready === true,
    { timeout: 15000 },
  );
  await page.evaluate(async (time) => {
    const player = document.querySelector("hyperframes-player");
    player.pause();
    player.seek(time);
    await player.iframeElement.contentDocument.fonts.ready;
  }, sampleTime);
  await settlePlayer(page);

  const measurePosition = async (positionY) => {
    const measured = await page.evaluate(({ nextPositionY, time }) => {
      const player = document.querySelector("hyperframes-player");
      const frameWindow = player.iframeElement.contentWindow;
      frameWindow.__kbApplyCaptionStyle({ position_y: nextPositionY });
      player.seek(time);
      const bounds = frameWindow.__kbGetCaptionBounds().main;
      const stage = frameWindow.document.getElementById("captions-stage");
      const visible = Array.from(frameWindow.document.querySelectorAll(".caption-group:not(#caption-title)"))
        .find((node) => Number.parseFloat(frameWindow.getComputedStyle(node).opacity || "0") > 0);
      const stageRect = stage.getBoundingClientRect();
      const domRect = visible.getBoundingClientRect();
      return {
        positionY: nextPositionY,
        anchorY: bounds.anchorY,
        boundsCenterY: bounds.y + bounds.height / 2,
        domCenterY: domRect.top - stageRect.top + domRect.height / 2,
        boundsVsDomCenterErrorPx: Math.abs(
          bounds.y + bounds.height / 2 - (domRect.top - stageRect.top + domRect.height / 2),
        ),
      };
    }, { nextPositionY: positionY, time: sampleTime });
    await settlePlayer(page);
    return measured;
  };

  const start = await measurePosition(positionYStart);
  const end = await measurePosition(positionYEnd);
  const requestedStyleDelta = positionYEnd - positionYStart;
  const measuredAnchorDeltaPx = end.anchorY - start.anchorY;
  const measuredDomDeltaPx = end.domCenterY - start.domCenterY;
  const currentFormulaExpectedPx = requestedStyleDelta / 1920 * landscapeHeight;
  const landscapeScaleYSemanticExpectedPx = requestedStyleDelta;
  landscapeMeasurement = {
    resolution: { width: landscapeWidth, height: landscapeHeight },
    start,
    end,
    requestedStyleDelta,
    measuredAnchorDeltaPx,
    measuredDomDeltaPx,
    currentFormulaExpectedPx,
    landscapeScaleYSemanticExpectedPx,
    alternativeSemanticDifferencePx: landscapeScaleYSemanticExpectedPx - measuredAnchorDeltaPx,
    currentFormulaErrorPx: Math.abs(measuredAnchorDeltaPx - currentFormulaExpectedPx),
  };

  await page.evaluate(({ nextPositionY, time }) => {
    const player = document.querySelector("hyperframes-player");
    player.iframeElement.contentWindow.__kbApplyCaptionStyle({ position_y: nextPositionY });
    player.seek(time);
  }, { nextPositionY: positionYEnd, time: sampleTime });
  await settlePlayer(page);
  const playerPath = path.join(tmpRoot, "landscape-player.png");
  await page.screenshot({
    path: playerPath,
    clip: { x: 0, y: 0, width: landscapeWidth, height: landscapeHeight },
    omitBackground: true,
  });
  const producer = readPng(captionLegacyFrame);
  const playerPng = readPng(playerPath);
  const registration = registerPlayerFrame(producer, playerPng, 1);
  const registeredPath = path.join(tmpRoot, "landscape-player-registered.png");
  const diffPath = path.join(tmpRoot, "landscape-producer-player-diff.png");
  fs.writeFileSync(registeredPath, PNG.sync.write(registration.registered));
  const diff = new PNG({ width: producer.width, height: producer.height });
  const mismatchedPixels = pixelmatch(
    producer.data,
    registration.registered.data,
    diff.data,
    producer.width,
    producer.height,
    { threshold: 0.1 },
  );
  fs.writeFileSync(diffPath, PNG.sync.write(diff));
  producerPlayer = {
    sampleTime,
    sampleFrameNumber,
    registration: { dx: registration.dx, dy: registration.dy },
    mismatchedPixels,
    mismatchRatio: mismatchedPixels / (producer.width * producer.height),
    producerPath: captionLegacyFrame,
    playerPath,
    registeredPath,
    diffPath,
  };
} finally {
  if (browser) await browser.close();
  server.close();
}

const failures = [];
if (Object.prototype.hasOwnProperty.call(captionLegacyStyle, "shadow_alpha")) {
  failures.push("caption legacy fixture unexpectedly contains shadow_alpha");
}
if (Object.prototype.hasOwnProperty.call(coverLegacyStyle, "shadow_alpha")) {
  failures.push("cover legacy fixture unexpectedly contains shadow_alpha");
}
if (captionShadowPixels.mismatchedPixels <= 100) {
  failures.push("caption legacy shadow produced no measurable pixels versus shadow_alpha=0");
}
if (coverShadowPixels.mismatchedPixels <= 100) {
  failures.push("cover legacy shadow produced no measurable pixels versus shadow_alpha=0");
}
if (!landscapeMeasurement || landscapeMeasurement.currentFormulaErrorPx > 0.75) {
  failures.push("landscape position_y DOM displacement did not match the current /1920 formula");
}
if (!landscapeMeasurement
  || Math.abs(landscapeMeasurement.measuredAnchorDeltaPx - landscapeMeasurement.measuredDomDeltaPx) > 0.75) {
  failures.push("landscape position_y bounds and visible DOM displacement diverged");
}
if (!producerPlayer || producerPlayer.mismatchRatio >= 0.005) {
  failures.push("landscape producer/player pixel mismatch is >= 0.5%");
}

const report = {
  ok: failures.length === 0,
  failures,
  browserExecutable: executablePath,
  legacyShadow: {
    caption: {
      inputHasShadowAlpha: Object.prototype.hasOwnProperty.call(captionLegacyStyle, "shadow_alpha"),
      comparisonAgainstExplicitZeroAlpha: captionShadowPixels,
    },
    cover: {
      inputHasShadowAlpha: Object.prototype.hasOwnProperty.call(coverLegacyStyle, "shadow_alpha"),
      comparisonAgainstExplicitZeroAlpha: coverShadowPixels,
    },
  },
  landscapePositionY: landscapeMeasurement,
  landscapeProducerPlayer: producerPlayer,
  outputDir: tmpRoot,
};
const reportPath = path.join(tmpRoot, "report.json");
await fsp.writeFile(reportPath, `${JSON.stringify(report, null, 2)}\n`, "utf8");
if (process.env.HF_P0_SHADOW_LANDSCAPE_REPORT_PATH) {
  const requestedPath = path.resolve(process.env.HF_P0_SHADOW_LANDSCAPE_REPORT_PATH);
  await fsp.mkdir(path.dirname(requestedPath), { recursive: true });
  await fsp.writeFile(requestedPath, `${JSON.stringify(report, null, 2)}\n`, "utf8");
}
console.log(JSON.stringify({ ...report, reportPath }, null, 2));
if (!report.ok) throw new Error(`P0 shadow/landscape smoke failed: ${failures.join("; ")}`);
