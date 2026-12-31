import fs from "node:fs";
import fsp from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import pixelmatch from "pixelmatch";
import { PNG } from "pngjs";

import { renderCaptionLayer } from "../src/renderCaptionLayer.mjs";

const packageDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const repoRoot = path.resolve(packageDir, "..");
const fontDir = path.resolve(process.env.HF_CAPTION_FONT_DIR || path.join(repoRoot, "backend", "libs", "assets", "font"));
const regularId = String(process.env.HF_CAPTION_REGULAR_FONT_ID || "AlibabaPuHuiTi-3-55-Regular");
const blackId = String(process.env.HF_CAPTION_BLACK_FONT_ID || "AlibabaPuHuiTi-3-115-Black");
const regularPath = path.join(fontDir, `${regularId}.ttf`);
const blackPath = path.join(fontDir, `${blackId}.ttf`);
const tmpRoot = await fsp.mkdtemp(path.join(os.tmpdir(), "kb-hf-caption-font-files-"));
const width = 360;
const height = 640;
const fps = 30;
const sampleFrame = 31;

for (const [label, target] of [["regular font", regularPath], ["black font", blackPath]]) {
  if (!fs.existsSync(target)) throw new Error(`Missing ${label}: ${target}`);
}

const text = "\u5b57\u4f53\u6587\u4ef6\u9009\u62e9\u5fc5\u987b\u660e\u663e\u4e0d\u540c";
const words = Array.from(text).map((word, index) => ({
  text: word,
  start: 0.2 + index * 0.1,
  end: 0.3 + index * 0.1,
}));

async function renderFont(fontId, fontPath) {
  const result = await renderCaptionLayer({
    jobId: `caption-font-${fontId}`,
    outputDir: tmpRoot,
    width,
    height,
    fps,
    duration: 2.2,
    displayCues: [{ text, start: 0.2, end: 1.8 }],
    asrWords: words,
    fontPaths: { main: fontPath, title: fontPath, keyword: fontPath },
    style: {
      font_size: 105,
      font_color: "#ffffff",
      stroke_color: "#111111",
      stroke_width: 3,
      letter_spacing: 2,
      line_spacing: 1.45,
      margin_lr: 120,
      align: "middle-center",
      position_x: 0,
      position_y: 0,
      animation: "none",
    },
  }, {
    allowedRoots: [tmpRoot, fontDir],
    timeoutMs: 120000,
  });
  const framePath = path.join(result.framesDir, `frame_${String(sampleFrame).padStart(6, "0")}.png`);
  if (!fs.existsSync(framePath)) throw new Error(`Missing rendered frame: ${framePath}`);
  const savedPath = path.join(tmpRoot, `${fontId}.png`);
  await fsp.copyFile(framePath, savedPath);
  return { result, framePath: savedPath, png: PNG.sync.read(await fsp.readFile(framePath)) };
}

function visiblePixels(png) {
  let count = 0;
  for (let offset = 3; offset < png.data.length; offset += 4) {
    if (png.data[offset] > 0) count += 1;
  }
  return count;
}

const regular = await renderFont(regularId, regularPath);
const black = await renderFont(blackId, blackPath);
if (regular.png.width !== black.png.width || regular.png.height !== black.png.height) {
  throw new Error("Rendered font comparison dimensions differ");
}
const diff = new PNG({ width: regular.png.width, height: regular.png.height });
const mismatched = pixelmatch(
  regular.png.data,
  black.png.data,
  diff.data,
  regular.png.width,
  regular.png.height,
  { threshold: 0.1 },
);
const mismatchRatio = mismatched / (regular.png.width * regular.png.height);
const diffPath = path.join(tmpRoot, "regular-vs-black-diff.png");
await fsp.writeFile(diffPath, PNG.sync.write(diff));

const report = {
  ok: mismatchRatio >= 0.005 && visiblePixels(regular.png) > 100 && visiblePixels(black.png) > 100,
  regular: {
    id: regularId,
    path: regularPath,
    framePath: regular.framePath,
    visiblePixels: visiblePixels(regular.png),
  },
  black: {
    id: blackId,
    path: blackPath,
    framePath: black.framePath,
    visiblePixels: visiblePixels(black.png),
  },
  mismatched,
  mismatchRatio,
  diffPath,
  outputDir: tmpRoot,
};
await fsp.writeFile(path.join(tmpRoot, "report.json"), `${JSON.stringify(report, null, 2)}\n`, "utf8");
console.log(JSON.stringify(report, null, 2));
if (!report.ok) throw new Error(`Explicit font files did not render distinctly; mismatch ${(mismatchRatio * 100).toFixed(4)}%`);
