import { execFile } from "node:child_process";
import fs from "node:fs";
import fsp from "node:fs/promises";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import { promisify } from "node:util";
import { fileURLToPath } from "node:url";
import puppeteer from "puppeteer-core";
import pixelmatch from "pixelmatch";
import { PNG } from "pngjs";

const execFileAsync = promisify(execFile);
const packageDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const playerScript = path.join(packageDir, "node_modules", "@hyperframes", "player", "dist", "hyperframes-player.global.js");
function requiredPath(name) {
  const raw = String(process.env[name] || "").trim();
  if (!raw) throw new Error(`Missing required environment variable ${name}`);
  return path.resolve(raw);
}
const compositionDir = requiredPath("HF_E2E_COMPOSITION_DIR");
const sourceVideo = requiredPath("HF_E2E_SOURCE_VIDEO");
const burnedVideo = requiredPath("HF_E2E_BURNED_VIDEO");
const sampleTimes = String(process.env.HF_E2E_SAMPLE_TIMES || "1,3,5,7,11.5,13.4")
  .split(",")
  .map(Number)
  .filter((value) => Number.isFinite(value) && value >= 0);
const ffmpeg = process.env.FFMPEG_PATH || "ffmpeg";
const ffprobe = process.env.FFPROBE_PATH || "ffprobe";
for (const [label, target] of [["composition", compositionDir], ["source", sourceVideo], ["burned", burnedVideo]]) {
  if (!target || !fs.existsSync(target)) throw new Error(`Missing ${label}: ${target}`);
}

const probe = JSON.parse((await execFileAsync(ffprobe, [
  "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height", "-of", "json", burnedVideo,
])).stdout);
const width = Number(probe.streams?.[0]?.width || 0);
const height = Number(probe.streams?.[0]?.height || 0);
if (!width || !height) throw new Error("Unable to probe burned video dimensions");
const fps = 30;
const tmpRoot = await fsp.mkdtemp(path.join(os.tmpdir(), "kb-hf-caption-e2e-"));

function contentType(filePath) {
  if (filePath.endsWith(".html")) return "text/html; charset=utf-8";
  if (filePath.endsWith(".js")) return "text/javascript; charset=utf-8";
  if (filePath.endsWith(".woff2")) return "font/woff2";
  if (filePath.endsWith(".woff")) return "font/woff";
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
      res.end(`<!doctype html><html><head><meta charset="utf-8"><script src="/player.js"></script><style>html,body{margin:0;width:${width}px;height:${height}px;overflow:hidden;background:transparent}hyperframes-player{display:block;width:${width}px;height:${height}px;background:transparent}</style></head><body><hyperframes-player src="/composition/index.html" width="${width}" height="${height}" muted audio-locked></hyperframes-player></body></html>`);
      return;
    }
    if (url.pathname.startsWith("/composition/")) {
      const relative = decodeURIComponent(url.pathname.slice("/composition/".length)) || "index.html";
      const target = path.resolve(compositionDir, relative);
      if (!target.startsWith(compositionDir + path.sep) && target !== compositionDir) {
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

function readPng(filePath) {
  return PNG.sync.read(fs.readFileSync(filePath));
}

function composite(source, overlay) {
  const output = new PNG({ width: source.width, height: source.height });
  for (let offset = 0; offset < output.data.length; offset += 4) {
    const alpha = overlay.data[offset + 3] / 255;
    for (let channel = 0; channel < 3; channel += 1) {
      output.data[offset + channel] = Math.round(overlay.data[offset + channel] * alpha + source.data[offset + channel] * (1 - alpha));
    }
    output.data[offset + 3] = 255;
  }
  return output;
}

function maskedVideoStats(source, expected, burned, overlay) {
  let masked = 0;
  let maskedMismatch = 0;
  let maskedError = 0;
  let outside = 0;
  let outsideError = 0;
  for (let offset = 0; offset < burned.data.length; offset += 4) {
    const inCaption = overlay.data[offset + 3] > 8;
    let maxError = 0;
    let totalError = 0;
    for (let channel = 0; channel < 3; channel += 1) {
      const expectedError = Math.abs(expected.data[offset + channel] - burned.data[offset + channel]);
      maxError = Math.max(maxError, expectedError);
      totalError += expectedError;
    }
    if (inCaption) {
      masked += 1;
      maskedError += totalError;
      if (maxError > 64) maskedMismatch += 1;
    } else {
      outside += 1;
      for (let channel = 0; channel < 3; channel += 1) {
        outsideError += Math.abs(source.data[offset + channel] - burned.data[offset + channel]);
      }
    }
  }
  return {
    maskedPixels: masked,
    maskedMismatchRatio: masked ? maskedMismatch / masked : 0,
    maskedMae: masked ? maskedError / (masked * 3) : 0,
    outsideMae: outside ? outsideError / (outside * 3) : 0,
  };
}

async function extractFrame(videoPath, time, outputPath) {
  await execFileAsync(ffmpeg, ["-y", "-i", videoPath, "-ss", time.toFixed(6), "-frames:v", "1", "-vf", "format=rgba", outputPath], { maxBuffer: 8 * 1024 * 1024 });
}

const { server, port } = await startServer();
const executablePath = process.env.PUPPETEER_EXECUTABLE_PATH || process.env.CHROME_BIN || "/usr/bin/chromium";
let browser = null;
const comparisons = [];
try {
  browser = await puppeteer.launch({
    executablePath,
    headless: true,
    args: ["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu", "--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--font-render-hinting=none", "--force-color-profile=srgb"],
    defaultViewport: { width, height, deviceScaleFactor: 1 },
  });
  const page = await browser.newPage();
  await page.goto(`http://127.0.0.1:${port}/preview.html`, { waitUntil: "networkidle0" });
  await page.waitForFunction(() => document.querySelector("hyperframes-player")?.ready === true, { timeout: 15000 });
  await page.evaluate(async () => {
    const player = document.querySelector("hyperframes-player");
    player.pause();
    player.iframeElement.style.background = "transparent";
    await player.iframeElement.contentDocument.fonts.ready;
  });
  const clip = await page.evaluate(() => {
    const rect = document.querySelector("hyperframes-player").iframeElement.getBoundingClientRect();
    return { x: Math.round(rect.left), y: Math.round(rect.top), width: Math.round(rect.width), height: Math.round(rect.height) };
  });
  for (const requestedTime of sampleTimes) {
    const frameIndex = Math.floor(requestedTime * fps + 1e-9);
    const frameNumber = frameIndex + 1;
    const frameTime = frameIndex / fps;
    const token = String(frameNumber).padStart(6, "0");
    const layerPath = path.join(compositionDir, "frames", `frame_${token}.png`);
    const previewPath = path.join(tmpRoot, `preview-${token}.png`);
    const sourcePath = path.join(tmpRoot, `source-${token}.png`);
    const burnedPath = path.join(tmpRoot, `burned-${token}.png`);
    const expectedPath = path.join(tmpRoot, `expected-${token}.png`);
    const diffPath = path.join(tmpRoot, `diff-${token}.png`);
    await page.evaluate((time) => document.querySelector("hyperframes-player").seek(time), frameTime);
    await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    await page.screenshot({ path: previewPath, clip, omitBackground: true });
    await Promise.all([extractFrame(sourceVideo, frameTime, sourcePath), extractFrame(burnedVideo, frameTime, burnedPath)]);
    const layer = readPng(layerPath);
    const preview = readPng(previewPath);
    const source = readPng(sourcePath);
    const burned = readPng(burnedPath);
    const layerMismatch = pixelmatch(layer.data, preview.data, null, width, height, { threshold: 0.1 }) / (width * height);
    const expected = composite(source, preview);
    const diff = new PNG({ width, height });
    const fullMismatch = pixelmatch(expected.data, burned.data, diff.data, width, height, { threshold: 0.2 }) / (width * height);
    const videoStats = maskedVideoStats(source, expected, burned, preview);
    fs.writeFileSync(expectedPath, PNG.sync.write(expected));
    fs.writeFileSync(diffPath, PNG.sync.write(diff));
    comparisons.push({ requestedTime, frameTime, frameNumber, layerMismatch, fullMismatch, ...videoStats, layerPath, previewPath, expectedPath, burnedPath, diffPath });
  }
} finally {
  if (browser) await browser.close();
  server.close();
}

const maxLayerMismatch = Math.max(...comparisons.map((item) => item.layerMismatch));
const maxMaskedMismatch = Math.max(...comparisons.map((item) => item.maskedMismatchRatio));
const maxOutsideMae = Math.max(...comparisons.map((item) => item.outsideMae));
const report = {
  ok: maxLayerMismatch <= 0.005 && maxMaskedMismatch <= 0.08 && maxOutsideMae <= 12,
  maxLayerMismatch,
  maxMaskedMismatch,
  maxOutsideMae,
  comparisons,
  sourceVideo,
  burnedVideo,
  compositionDir,
  outputDir: tmpRoot,
};
await fsp.writeFile(path.join(tmpRoot, "report.json"), `${JSON.stringify(report, null, 2)}\n`, "utf8");
console.log(JSON.stringify(report, null, 2));
if (!report.ok) throw new Error("Caption end-to-end smoke failed");
