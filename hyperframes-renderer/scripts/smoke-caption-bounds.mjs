import fs from "node:fs";
import fsp from "node:fs/promises";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import puppeteer from "puppeteer-core";

import { buildCaptionCompositionHtml } from "../src/captionComposition.mjs";

const packageDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const repoRoot = path.resolve(packageDir, "..");
const playerScript = path.join(packageDir, "node_modules", "@hyperframes", "player", "dist", "hyperframes-player.global.js");
const gsapScript = path.join(packageDir, "node_modules", "gsap", "dist", "gsap.min.js");
const fontPath = path.resolve(process.env.HF_CAPTION_BOUNDS_FONT || path.join(repoRoot, "backend", "libs", "assets", "font", "AlibabaPuHuiTi-3-105-Heavy.ttf"));
const executablePath = process.env.PUPPETEER_EXECUTABLE_PATH || process.env.CHROME_BIN;
const width = 360;
const height = 640;
const tmpRoot = await fsp.mkdtemp(path.join(os.tmpdir(), "kb-hf-caption-bounds-"));
const compositionDir = path.join(tmpRoot, "composition");

for (const [label, target] of [["player", playerScript], ["GSAP", gsapScript], ["font", fontPath]]) {
  if (!fs.existsSync(target)) throw new Error(`Missing ${label}: ${target}`);
}
if (!executablePath) throw new Error("Set PUPPETEER_EXECUTABLE_PATH or CHROME_BIN before running smoke:caption:bounds");

await fsp.mkdir(path.join(compositionDir, "vendor"), { recursive: true });
await Promise.all([
  fsp.copyFile(gsapScript, path.join(compositionDir, "vendor", "gsap.min.js")),
  fsp.copyFile(fontPath, path.join(compositionDir, "caption-font.ttf")),
]);

const captionText = "\u4f60\u771f\u7684\u61c2\u5f97\u64cd\u4f5c\u6eda\u7b52\u6d17\u8863\u673a\u5417";
const titleText = "\u957f\u6807\u9898\u4e5f\u5fc5\u987b\u6839\u636e\u771f\u5b9e\u5bbd\u5ea6\u81ea\u52a8\u6362\u884c";
const displayCues = Array.from({ length: 44 }, (_, cueIndex) => ({
  text: captionText,
  start: 0.2 + cueIndex * 3,
  end: 2.6 + cueIndex * 3,
}));
const words = displayCues.flatMap((cue) => Array.from(captionText).map((text, index) => ({
  text,
  start: cue.start + index * 0.12,
  end: cue.start + 0.12 + index * 0.12,
})));
const baseStyle = {
  font_size: 105,
  font_color: "#ffffff",
  stroke_color: "#111111",
  stroke_width: 4,
  bold: true,
  letter_spacing: 3,
  line_spacing: 1.45,
  margin_lr: 150,
  align: "middle-center",
  position_x: 0,
  position_y: 0,
  angle: 0,
  animation: "none",
  title_enable: true,
  title_start_time: 0,
  title_duration: 3,
  title_font_size: 92,
  title_margin_lr: 150,
  title_align: "middle-center",
  title_position_x: 0,
  title_position_y: -520,
  title_angle: 0,
  title_animation: "none",
};
const compositionHtml = buildCaptionCompositionHtml({
  width,
  height,
  duration: displayCues.at(-1).end + 0.2,
  displayCues,
  asrWords: words,
  style: baseStyle,
  titleText,
  fontSources: { main: "caption-font.ttf", title: "caption-font.ttf", keyword: "caption-font.ttf" },
});
await fsp.writeFile(path.join(compositionDir, "index.html"), compositionHtml, "utf8");

function contentType(filePath) {
  if (filePath.endsWith(".html")) return "text/html; charset=utf-8";
  if (filePath.endsWith(".js")) return "text/javascript; charset=utf-8";
  if (filePath.endsWith(".ttf")) return "font/ttf";
  if (filePath.endsWith(".png")) return "image/png";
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

function startServer() {
  const server = http.createServer((req, res) => {
    const url = new URL(req.url || "/", "http://127.0.0.1");
    if (url.pathname === "/player.js") return serveFile(res, playerScript);
    if (url.pathname === "/preview.html") {
      res.writeHead(200, { "content-type": "text/html; charset=utf-8" });
      res.end(`<!doctype html>
<html>
<head>
  <meta charset="utf-8" />
  <script src="/player.js"></script>
  <style>
    * { box-sizing: border-box; }
    html, body { margin: 0; width: ${width}px; height: ${height}px; overflow: hidden; background: #00a63c; }
    hyperframes-player { position: absolute; inset: 0; display: block; width: ${width}px; height: ${height}px; background: transparent; }
    #control { position: absolute; z-index: 10; outline: 2px solid #8b5cf6; outline-offset: 0; transform-origin: center center; pointer-events: none; }
    #control::before, #control::after { content: ""; position: absolute; width: 12px; height: 12px; border: 2px solid #8b5cf6; border-radius: 999px; background: white; }
    #control::before { left: -7px; top: -7px; }
    #control::after { right: -7px; bottom: -7px; }
  </style>
</head>
<body>
  <hyperframes-player id="player" src="/composition/index.html" width="${width}" height="${height}" muted audio-locked></hyperframes-player>
  <div id="control"></div>
</body>
</html>`);
      return;
    }
    if (url.pathname.startsWith("/composition/")) {
      const relative = decodeURIComponent(url.pathname.slice("/composition/".length)) || "index.html";
      const target = path.resolve(compositionDir, relative);
      if (!target.startsWith(`${compositionDir}${path.sep}`) && target !== compositionDir) {
        res.writeHead(403);
        res.end("forbidden");
        return;
      }
      return serveFile(res, target);
    }
    res.writeHead(404);
    res.end("not found");
  });
  return new Promise((resolve) => server.listen(0, "127.0.0.1", () => resolve({ server, port: server.address().port })));
}

async function settleFrame(page) {
  await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))));
}

async function readAndDrawBounds(page, layer) {
  return page.evaluate(({ renderWidth, renderHeight, targetLayer }) => {
    const player = document.querySelector("hyperframes-player");
    const frame = player.iframeElement;
    const frameWindow = frame.contentWindow;
    const frameDocument = frame.contentDocument;
    const bounds = frameWindow.__kbGetCaptionBounds();
    const reported = bounds?.[targetLayer];
    if (!reported) throw new Error(`HyperFrames did not report visible ${targetLayer} caption bounds`);
    const group = targetLayer === "title"
      ? frameDocument.getElementById("caption-title")
      : Array.from(frameDocument.querySelectorAll(".caption-group:not(#caption-title)"))
        .find((node) => getComputedStyle(node).visibility !== "hidden" && Number(getComputedStyle(node).opacity) > 0);
    if (!group) throw new Error(`No visible ${targetLayer} caption group found`);
    const stageRect = frameDocument.getElementById("captions-stage").getBoundingClientRect();
    const groupRect = group.getBoundingClientRect();
    const lineNodes = Array.from(group.querySelectorAll(".caption-fill-plane .caption-word"));
    const lineTops = lineNodes
      .filter((node) => {
        return Number(getComputedStyle(node).opacity) > 0;
      })
      .map((node) => node.offsetTop);
    const lineCount = new Set(lineTops).size;
    const text = group.querySelector(".caption-fill-plane");
    const overflowPx = text ? Math.max(0, text.scrollWidth - text.clientWidth) : 0;
    const control = document.getElementById("control");
    control.style.left = `${reported.anchorX / renderWidth * 100}%`;
    control.style.top = `${reported.anchorY / renderHeight * 100}%`;
    control.style.width = `${Math.max(1, reported.layoutWidth) / renderWidth * 100}%`;
    control.style.height = `${Math.max(1, reported.layoutHeight) / renderHeight * 100}%`;
    control.style.transform = `translate(${reported.xShiftPercent}%, ${reported.yShiftPercent}%) rotate(${reported.angle}deg)`;
    return {
      bounds: reported,
      actual: {
        x: groupRect.left - stageRect.left,
        y: groupRect.top - stageRect.top,
        width: groupRect.width,
        height: groupRect.height,
      },
      lineCount,
      overflowPx,
    };
  }, { renderWidth: width, renderHeight: height, targetLayer: layer });
}

async function readControlRect(page) {
  return page.evaluate(() => {
    const rect = document.getElementById("control").getBoundingClientRect();
    return { x: rect.x, y: rect.y, width: rect.width, height: rect.height };
  });
}

function rectError(left, right) {
  return Math.max(...["x", "y", "width", "height"].map((key) => Math.abs(left[key] - right[key])));
}

const { server, port } = await startServer();
let browser = null;
const cases = [];
let interactionIsolation = null;
let dragAfterPatch = null;
try {
  browser = await puppeteer.launch({
    executablePath,
    headless: true,
    defaultViewport: { width, height, deviceScaleFactor: 1 },
    args: [
      "--no-sandbox",
      "--disable-dev-shm-usage",
      "--disable-gpu",
      "--font-render-hinting=none",
      "--force-color-profile=srgb",
    ],
  });
  const page = await browser.newPage();
  await page.goto(`http://127.0.0.1:${port}/preview.html`, { waitUntil: "networkidle0" });
  await page.waitForFunction(() => document.querySelector("hyperframes-player")?.ready === true, { timeout: 15000 });
  await page.evaluate(async () => {
    const player = document.querySelector("hyperframes-player");
    player.pause();
    player.seek(1);
    await player.iframeElement.contentDocument.fonts.ready;
  });
  await settleFrame(page);

  interactionIsolation = await page.evaluate(() => {
    const frameWindow = document.querySelector("hyperframes-player").iframeElement.contentWindow;
    const groups = Array.from(frameWindow.document.querySelectorAll(".caption-group:not(#caption-title)"));
    const visible = groups.find((node) => Number.parseFloat(frameWindow.getComputedStyle(node).opacity || "0") > 0);
    const hidden = groups.find((node) => node !== visible);
    const before = { visible: visible?.style.left || "", hidden: hidden?.style.left || "" };

    const patchStarted = performance.now();
    for (let index = 0; index < 120; index += 1) {
      frameWindow.__kbPatchCaptionInteraction({ position_x: index % 2 ? 120 : 80 }, "main");
    }
    const patchMs = performance.now() - patchStarted;
    const during = { visible: visible?.style.left || "", hidden: hidden?.style.left || "" };

    const fullStarted = performance.now();
    for (let index = 0; index < 10; index += 1) {
      frameWindow.__kbApplyCaptionStyle({ position_x: 120 });
    }
    const fullMs = performance.now() - fullStarted;
    const after = { visible: visible?.style.left || "", hidden: hidden?.style.left || "" };
    frameWindow.__kbApplyCaptionStyle({ position_x: 0 });
    return {
      groupCount: groups.length,
      hookAvailable: typeof frameWindow.__kbPatchCaptionInteraction === "function",
      visibleChangedDuringPatch: before.visible !== during.visible,
      hiddenUnchangedDuringPatch: before.hidden === during.hidden,
      hiddenUpdatedAfterFullApply: during.hidden !== after.hidden,
      patchPerCallMs: patchMs / 120,
      fullStylePerCallMs: fullMs / 10,
    };
  });
  await settleFrame(page);

  const dragBaseline = await readAndDrawBounds(page, "main");
  const dragDesignDelta = { x: 40, y: 40 };
  await page.evaluate((patch) => {
    const frameWindow = document.querySelector("hyperframes-player").iframeElement.contentWindow;
    frameWindow.__kbPatchCaptionInteraction(patch, "main");
  }, { position_x: dragDesignDelta.x, position_y: dragDesignDelta.y });
  await settleFrame(page);
  const dragMeasured = await readAndDrawBounds(page, "main");
  await settleFrame(page);
  const dragControl = await readControlRect(page);
  const dragExpectedRenderDelta = {
    x: dragDesignDelta.x * width / 1080,
    y: dragDesignDelta.y * height / 1920,
  };
  const dragActualRenderDelta = {
    x: dragMeasured.bounds.anchorX - dragBaseline.bounds.anchorX,
    y: dragMeasured.bounds.anchorY - dragBaseline.bounds.anchorY,
  };
  dragAfterPatch = {
    designDelta: dragDesignDelta,
    note: "40 design pixels is the required 10-screen-pixel gesture at 25% canvas scale",
    expectedRenderDelta: dragExpectedRenderDelta,
    actualRenderDelta: dragActualRenderDelta,
    renderDeltaMaxErrorPx: Math.max(
      Math.abs(dragActualRenderDelta.x - dragExpectedRenderDelta.x),
      Math.abs(dragActualRenderDelta.y - dragExpectedRenderDelta.y),
    ),
    boundsVsDomMaxErrorPx: rectError(dragMeasured.bounds, dragMeasured.actual),
    controlVsDomMaxErrorPx: rectError(dragControl, dragMeasured.actual),
    bounds: dragMeasured.bounds,
    actual: dragMeasured.actual,
    control: dragControl,
  };
  await page.evaluate(() => {
    const frameWindow = document.querySelector("hyperframes-player").iframeElement.contentWindow;
    frameWindow.__kbApplyCaptionStyle({ position_x: 0, position_y: 0, align: "middle-center" });
  });
  await settleFrame(page);

  for (const testCase of [
    { name: "main-two-line", layer: "main", patch: null },
    {
      name: "main-left-anchor",
      layer: "main",
      patch: { align: "middle-left", margin_lr: 150, position_x: 30, position_y: 0, angle: 0 },
      expectedAnchor: { edge: "left", value: (150 + 30) * width / 1080 },
    },
    {
      name: "main-right-anchor",
      layer: "main",
      patch: { align: "middle-right", margin_lr: 150, position_x: 30, position_y: 0, angle: 0 },
      expectedAnchor: { edge: "right", value: width - 150 * width / 1080 + 30 * width / 1080 },
    },
    { name: "title-two-line", layer: "title", patch: null },
    { name: "title-two-line-rotated", layer: "title", patch: { title_angle: 13, title_position_x: 36, title_position_y: -420, title_margin_lr: 180, title_font_size: 108 } },
  ]) {
    if (testCase.patch) {
      await page.evaluate((patch) => {
        const frameWindow = document.querySelector("hyperframes-player").iframeElement.contentWindow;
        frameWindow.__kbApplyCaptionStyle(patch);
      }, testCase.patch);
      await settleFrame(page);
    }
    const measured = await readAndDrawBounds(page, testCase.layer);
    await settleFrame(page);
    const control = await readControlRect(page);
    const screenshotPath = path.join(tmpRoot, `${testCase.name}.png`);
    await page.screenshot({ path: screenshotPath });
    const actualAnchorEdge = testCase.expectedAnchor?.edge === "right"
      ? measured.actual.x + measured.actual.width
      : measured.actual.x;
    const anchorErrorPx = testCase.expectedAnchor
      ? Math.max(
          Math.abs(measured.bounds.anchorX - testCase.expectedAnchor.value),
          Math.abs(actualAnchorEdge - testCase.expectedAnchor.value),
        )
      : null;
    cases.push({
      name: testCase.name,
      layer: testCase.layer,
      lineCount: measured.lineCount,
      overflowPx: measured.overflowPx,
      boundsVsDomMaxErrorPx: rectError(measured.bounds, measured.actual),
      controlVsDomMaxErrorPx: rectError(control, measured.actual),
      expectedAnchor: testCase.expectedAnchor || null,
      actualAnchorEdge: testCase.expectedAnchor ? actualAnchorEdge : null,
      anchorErrorPx,
      bounds: measured.bounds,
      actual: measured.actual,
      control,
      screenshotPath,
    });
  }
} finally {
  if (browser) await browser.close();
  server.close();
}

const maxErrorPx = Math.max(...cases.flatMap((item) => [item.boundsVsDomMaxErrorPx, item.controlVsDomMaxErrorPx]));
const report = {
  ok: interactionIsolation.groupCount === 44
    && interactionIsolation.hookAvailable
    && interactionIsolation.visibleChangedDuringPatch
    && interactionIsolation.hiddenUnchangedDuringPatch
    && interactionIsolation.hiddenUpdatedAfterFullApply
    && dragAfterPatch.renderDeltaMaxErrorPx <= 0.75
    && dragAfterPatch.boundsVsDomMaxErrorPx <= 0.75
    && dragAfterPatch.controlVsDomMaxErrorPx <= 0.75
    && cases.every((item) => item.lineCount >= 2 && item.overflowPx <= 1)
    && cases.every((item) => item.anchorErrorPx == null || item.anchorErrorPx <= 0.75)
    && maxErrorPx <= 0.75,
  maxErrorPx,
  interactionIsolation,
  dragAfterPatch,
  cases,
  outputDir: tmpRoot,
};
await fsp.writeFile(path.join(tmpRoot, "report.json"), `${JSON.stringify(report, null, 2)}\n`, "utf8");
if (process.env.HF_CAPTION_BOUNDS_REPORT_PATH) {
  const reportPath = path.resolve(process.env.HF_CAPTION_BOUNDS_REPORT_PATH);
  await fsp.mkdir(path.dirname(reportPath), { recursive: true });
  await fsp.writeFile(reportPath, `${JSON.stringify(report, null, 2)}\n`, "utf8");
}
console.log(JSON.stringify(report, null, 2));
if (!report.ok) throw new Error(`Caption bounds smoke failed; max error ${maxErrorPx.toFixed(4)}px`);
