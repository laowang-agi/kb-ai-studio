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

const packageDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const repoRoot = path.resolve(packageDir, "..");
const playerScript = path.join(packageDir, "node_modules", "@hyperframes", "player", "dist", "hyperframes-player.global.js");
const fontDir = path.join(repoRoot, "backend", "libs", "assets", "font");
const fontPath = path.join(fontDir, "AlibabaPuHuiTi-3-105-Heavy.ttf");
const defaultChromePath = "C:/Program Files/Google/Chrome/Application/chrome.exe";
const executablePath = process.env.PUPPETEER_EXECUTABLE_PATH
  || process.env.CHROME_BIN
  || (fs.existsSync(defaultChromePath) ? defaultChromePath : "");
if (!executablePath) throw new Error("Set PUPPETEER_EXECUTABLE_PATH or CHROME_BIN");
process.env.PUPPETEER_EXECUTABLE_PATH = executablePath;

const width = 540;
const height = 960;
const fps = 30;
const sampleTime = 1;
const frameNumber = Math.floor(sampleTime * fps + 1e-9) + 1;
const text = "今天国产手机屏幕又有新突破";
const keyword = "国产手机";
const expectedProtectedPhrases = ["今天", "国产手机", "屏幕", "又", "有", "新", "突破"];
const tmpRoot = await fsp.mkdtemp(path.join(os.tmpdir(), "kb-hf-caption-smart-wrap-"));

const input = {
  jobId: "caption-smart-wrap",
  outputDir: tmpRoot,
  width,
  height,
  duration: 2.2,
  workers: 1,
  fontPaths: { main: fontPath, keyword: fontPath },
  displayCues: [{ text, start: 0.2, end: 1.8 }],
  style: {
    smart_wrap: true,
    font_size: 60,
    font_color: "#ffffff",
    stroke_color: "#111111",
    stroke_width: 3,
    bold: true,
    letter_spacing: 4,
    line_spacing: 1.45,
    margin_lr: 390,
    align: "middle-center",
    position_x: 0,
    position_y: 0,
    animation: "none",
    keyword_enable: true,
    keywords: [keyword],
    keyword_font_size: 60,
    keyword_font_color: "#facc15",
    keyword_stroke_color: "#111111",
    keyword_stroke_width: 3,
    keyword_bold: true,
  },
};

const renderResult = await renderCaptionLayer(input, {
  allowedRoots: [tmpRoot, fontDir],
  timeoutMs: 120000,
});

function contentType(filePath) {
  if (filePath.endsWith(".html")) return "text/html; charset=utf-8";
  if (filePath.endsWith(".js")) return "text/javascript; charset=utf-8";
  if (filePath.endsWith(".ttf")) return "font/ttf";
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

function startServer() {
  const server = http.createServer((req, res) => {
    const url = new URL(req.url || "/", "http://127.0.0.1");
    if (url.pathname === "/player.js") return serveFile(res, playerScript);
    if (url.pathname === "/preview.html") {
      res.writeHead(200, { "content-type": "text/html; charset=utf-8", "cache-control": "no-store" });
      res.end(`<!doctype html><html><head><meta charset="utf-8"><script src="/player.js"></script><style>
        html,body{margin:0;width:${width}px;height:${height}px;overflow:hidden;background:transparent}
        hyperframes-player{display:block;width:${width}px;height:${height}px;background:transparent}
      </style></head><body><hyperframes-player id="player" src="/composition/index.html" width="${width}" height="${height}" muted audio-locked></hyperframes-player></body></html>`);
      return;
    }
    if (url.pathname.startsWith("/composition/")) {
      const relative = decodeURIComponent(url.pathname.slice("/composition/".length)) || "index.html";
      const target = path.resolve(renderResult.workspaceDir, relative);
      if (target !== renderResult.workspaceDir && !target.startsWith(`${renderResult.workspaceDir}${path.sep}`)) {
        res.writeHead(403);
        res.end("forbidden");
        return;
      }
      return serveFile(res, target);
    }
    if (url.pathname === "/favicon.ico") {
      res.writeHead(204);
      res.end();
      return;
    }
    res.writeHead(404);
    res.end("not found");
  });
  return new Promise((resolve) => server.listen(0, "127.0.0.1", () => resolve({ server, port: server.address().port })));
}

function readPng(filePath) {
  return PNG.sync.read(fs.readFileSync(filePath));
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
      source.data.copy(output.data, targetOffset, sourceOffset, sourceOffset + 4);
    }
  }
  return output;
}

function registerFrames(producer, preview) {
  let best = null;
  for (let dy = -1; dy <= 1; dy += 1) {
    for (let dx = -1; dx <= 1; dx += 1) {
      const registered = translatePng(preview, dx, dy);
      const mismatched = pixelmatch(producer.data, registered.data, null, producer.width, producer.height, { threshold: 0.1 });
      if (!best || mismatched < best.mismatched) best = { dx, dy, mismatched, registered };
    }
  }
  return best;
}

const { server, port } = await startServer();
let browser = null;
let dom = null;
let comparison = null;
let togglePixelDiff = null;
let toggleScreenshots = null;
try {
  browser = await puppeteer.launch({
    executablePath,
    headless: true,
    defaultViewport: { width, height, deviceScaleFactor: 1 },
    args: ["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu", "--font-render-hinting=none", "--force-color-profile=srgb"],
  });
  const page = await browser.newPage();
  await page.goto(`http://127.0.0.1:${port}/preview.html`, { waitUntil: "networkidle0" });
  await page.waitForFunction(() => document.querySelector("hyperframes-player")?.ready === true, { timeout: 15000 });
  await page.evaluate(async (time) => {
    const player = document.querySelector("hyperframes-player");
    player.pause();
    player.seek(time);
    await player.iframeElement.contentDocument.fonts.ready;
  }, sampleTime);
  await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))));

  dom = await page.evaluate(() => {
    const player = document.querySelector("hyperframes-player");
    const frameWindow = player.iframeElement.contentWindow;
    const frameDocument = player.iframeElement.contentDocument;
    const read = () => {
      const group = frameDocument.getElementById("cg-000");
      const fill = group.querySelector(".caption-fill-plane");
      const stroke = group.querySelector(".caption-stroke-plane");
      const background = group.querySelector(".caption-keyword-bg-plane");
      const words = Array.from(fill.querySelectorAll(".caption-word"));
      const keywordWords = words.filter((node) => node.classList.contains("keyword"));
      const stageRect = frameDocument.getElementById("captions-stage").getBoundingClientRect();
      const groupRect = group.getBoundingClientRect();
      const bounds = frameWindow.__kbGetCaptionBounds().main;
      const actual = {
        x: groupRect.left - stageRect.left,
        y: groupRect.top - stageRect.top,
        width: groupRect.width,
        height: groupRect.height,
      };
      const boundsError = Math.max(...["x", "y", "width", "height"].map((key) => Math.abs(bounds[key] - actual[key])));
      const fillPhrases = Array.from(fill.querySelectorAll(".caption-phrase"));
      const clonePhraseRects = [background, stroke].flatMap((plane) => {
        const phrases = Array.from(plane.querySelectorAll(".caption-phrase"));
        return phrases.map((phrase, index) => {
          const sourceRect = fillPhrases[index].getBoundingClientRect();
          const targetRect = phrase.getBoundingClientRect();
          return Math.max(...["x", "y", "width", "height"].map((key) => Math.abs(sourceRect[key] - targetRect[key])));
        });
      });
      return {
        enabled: group.classList.contains("smart-wrap-enabled"),
        fillDisplay: frameWindow.getComputedStyle(fill).display,
        wbrDisplay: frameWindow.getComputedStyle(fill.querySelector("wbr")).display,
        phraseCount: fillPhrases.length,
        phraseTexts: fillPhrases.map((node) => node.textContent),
        wbrCount: fill.querySelectorAll("wbr").length,
        strokePhraseCount: stroke.querySelectorAll(".caption-phrase").length,
        strokeWbrCount: stroke.querySelectorAll("wbr").length,
        backgroundPhraseCount: background.querySelectorAll(".caption-phrase").length,
        backgroundWbrCount: background.querySelectorAll("wbr").length,
        keywordLineCount: new Set(keywordWords.map((node) => node.offsetTop)).size,
        keywordPhraseCount: new Set(keywordWords.map((node) => node.closest(".caption-phrase")?.dataset.captionPhrase)).size,
        lineCount: new Set(words.map((node) => node.offsetTop)).size,
        layerOrder: Array.from(group.querySelector(".caption-motion").children).map((node) => node.className),
        clonesAccessible: [background, stroke].every((node) => node.getAttribute("aria-hidden") === "true"
          && node.getAttribute("role") === "presentation"
          && frameWindow.getComputedStyle(node).pointerEvents === "none"),
        maxPlanePhraseRectErrorPx: Math.max(0, ...clonePhraseRects),
        boundsErrorPx: boundsError,
      };
    };

    const on = read();
    frameWindow.__kbApplyCaptionStyle({ smart_wrap: false });
    const off = read();
    frameWindow.__kbApplyCaptionStyle({ smart_wrap: true });
    const onAgain = read();

    frameWindow.__kbApplyCaptionStyle({ smart_wrap: true, is_vertical: false, margin_lr: 0 });
    const fill = frameDocument.querySelector("#cg-000 .caption-fill-plane");
    const words = Array.from(fill.querySelectorAll(".caption-word"));
    const gaps = words.slice(0, -1).map((node, index) => {
      const next = words[index + 1];
      const left = node.getBoundingClientRect();
      const right = next.getBoundingClientRect();
      return {
        phraseBoundary: node.closest(".caption-phrase") !== next.closest(".caption-phrase"),
        gapPx: right.left - left.right,
      };
    });
    const boundaryGaps = gaps.filter((item) => item.phraseBoundary).map((item) => item.gapPx);
    const internalGaps = gaps.filter((item) => !item.phraseBoundary).map((item) => item.gapPx);
    const letterSpacing = frameWindow.getComputedStyle(fill).letterSpacing;

    frameWindow.__kbApplyCaptionStyle({ smart_wrap: true, is_vertical: true, margin_lr: 390 });
    const vertical = {
      writingMode: frameWindow.getComputedStyle(fill).writingMode,
      maxInlineSize: fill.style.maxInlineSize,
      wbrDisplay: frameWindow.getComputedStyle(fill.querySelector("wbr")).display,
    };
    frameWindow.__kbApplyCaptionStyle({ smart_wrap: true, is_vertical: false, margin_lr: 390 });
    frameWindow.__timelines.captions.seek(1);
    return { on, off, onAgain, boundaryGaps, internalGaps, letterSpacing, vertical };
  });

  const smartOnPath = path.join(tmpRoot, "preview-smart-on.png");
  await page.screenshot({ path: smartOnPath, clip: { x: 0, y: 0, width, height }, omitBackground: true });
  await page.evaluate(() => {
    const frameWindow = document.querySelector("hyperframes-player").iframeElement.contentWindow;
    frameWindow.__kbApplyCaptionStyle({ smart_wrap: false });
    frameWindow.__timelines.captions.seek(1);
  });
  await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))));
  const smartOffPath = path.join(tmpRoot, "preview-smart-off.png");
  await page.screenshot({ path: smartOffPath, clip: { x: 0, y: 0, width, height }, omitBackground: true });
  toggleScreenshots = { smartOnPath, smartOffPath };
  const smartOn = readPng(smartOnPath);
  const smartOff = readPng(smartOffPath);
  togglePixelDiff = pixelmatch(smartOn.data, smartOff.data, null, width, height, { threshold: 0.1 });

  await page.evaluate(() => {
    const frameWindow = document.querySelector("hyperframes-player").iframeElement.contentWindow;
    frameWindow.__kbApplyCaptionStyle({ smart_wrap: true });
    frameWindow.__timelines.captions.seek(1);
  });
  await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))));
  const previewPath = path.join(tmpRoot, `preview-frame_${String(frameNumber).padStart(6, "0")}.png`);
  await page.screenshot({ path: previewPath, clip: { x: 0, y: 0, width, height }, omitBackground: true });
  const producerPath = path.join(renderResult.framesDir, `frame_${String(frameNumber).padStart(6, "0")}.png`);
  const producer = readPng(producerPath);
  const preview = readPng(previewPath);
  const registration = registerFrames(producer, preview);
  comparison = {
    producerPath,
    previewPath,
    mismatchPixels: registration.mismatched,
    mismatchRatio: registration.mismatched / (width * height),
    registrationOffset: { x: registration.dx, y: registration.dy },
  };
} finally {
  if (browser) await browser.close();
  server.close();
}

const maxBoundaryGapPx = Math.max(0, ...dom.boundaryGaps.map((value) => Math.abs(value)));
const maxInternalGapPx = Math.max(0, ...dom.internalGaps.map((value) => Math.abs(value)));
const report = {
  ok: dom.on.enabled
    && dom.on.fillDisplay === "block"
    && dom.on.wbrDisplay === "inline"
    && dom.on.phraseCount > 1
    && JSON.stringify(dom.on.phraseTexts) === JSON.stringify(expectedProtectedPhrases)
    && dom.on.wbrCount === dom.on.phraseCount - 1
    && dom.on.keywordLineCount === 1
    && dom.on.keywordPhraseCount === 1
    && dom.on.strokePhraseCount === dom.on.phraseCount
    && dom.on.strokeWbrCount === dom.on.wbrCount
    && dom.on.backgroundPhraseCount === dom.on.phraseCount
    && dom.on.backgroundWbrCount === dom.on.wbrCount
    && dom.on.clonesAccessible
    && JSON.stringify(dom.on.layerOrder) === JSON.stringify([
      "caption-bg",
      "caption-text caption-plane-clone caption-keyword-bg-plane",
      "caption-text caption-plane-clone caption-stroke-plane",
      "caption-text caption-fill-plane",
    ])
    && dom.on.maxPlanePhraseRectErrorPx <= 0.75
    && dom.on.boundsErrorPx <= 0.75
    && !dom.off.enabled
    && dom.off.fillDisplay === "flex"
    && dom.off.wbrDisplay === "none"
    && dom.off.keywordLineCount > 1
    && dom.onAgain.keywordLineCount === 1
    && maxBoundaryGapPx <= 0.25
    && Math.abs(maxBoundaryGapPx - maxInternalGapPx) <= 0.25
    && dom.letterSpacing === "2px"
    && dom.vertical.writingMode === "vertical-rl"
    && dom.vertical.wbrDisplay === "inline"
    && Number.parseFloat(dom.vertical.maxInlineSize) > 0
    && togglePixelDiff > 100
    && comparison.mismatchRatio <= 0.005,
  sentence: text,
  protectedKeyword: keyword,
  dom,
  maxBoundaryGapPx,
  maxInternalGapPx,
  togglePixelDiff,
  producerPlayer: comparison,
  renderMetrics: renderResult.metrics,
  outputDir: tmpRoot,
};
if (process.env.HF_CAPTION_SMART_WRAP_REPORT_PATH) {
  const reportPath = path.resolve(process.env.HF_CAPTION_SMART_WRAP_REPORT_PATH);
  await fsp.mkdir(path.dirname(reportPath), { recursive: true });
  const evidenceDir = path.join(path.dirname(reportPath), "images");
  await fsp.mkdir(evidenceDir, { recursive: true });
  const evidenceSources = {
    smartOn: toggleScreenshots.smartOnPath,
    smartOff: toggleScreenshots.smartOffPath,
    producer: comparison.producerPath,
    player: comparison.previewPath,
  };
  report.evidenceFiles = {};
  for (const [name, sourcePath] of Object.entries(evidenceSources)) {
    const targetPath = path.join(evidenceDir, `${name}.png`);
    await fsp.copyFile(sourcePath, targetPath);
    report.evidenceFiles[name] = targetPath;
  }
  await fsp.writeFile(reportPath, `${JSON.stringify(report, null, 2)}\n`, "utf8");
}
await fsp.writeFile(path.join(tmpRoot, "report.json"), `${JSON.stringify(report, null, 2)}\n`, "utf8");
console.log(JSON.stringify(report, null, 2));
if (!report.ok) throw new Error("Caption smart-wrap smoke failed");
