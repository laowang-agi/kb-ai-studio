import fs from "node:fs";
import fsp from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { DEFAULT_CONFIG, createRenderJob, executeRenderJob } from "@hyperframes/producer";
import { PNG } from "pngjs";

const packageDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const fixturePath = path.resolve(String(process.env.HF_QUIET_CAPTIONS_PATH || ""));
if (!process.env.HF_QUIET_CAPTIONS_PATH || !fs.existsSync(fixturePath)) {
  throw new Error("Set HF_QUIET_CAPTIONS_PATH to hyperframes-launches/frame-md-launch-storyboard/compositions/quiet-captions.html");
}
const gsapPath = path.join(packageDir, "node_modules", "gsap", "dist", "gsap.min.js");
const root = await fsp.mkdtemp(path.join(os.tmpdir(), "kb-hf-quiet-captions-"));
const compositionDir = path.join(root, "composition");
const framesDir = path.join(root, "frames");
await fsp.mkdir(path.join(compositionDir, "compositions"), { recursive: true });
await fsp.mkdir(path.join(compositionDir, "vendor"), { recursive: true });

const upstreamHtml = await fsp.readFile(fixturePath, "utf8");
const offlineHtml = upstreamHtml.replace(
  "https://cdn.jsdelivr.net/npm/gsap@3.14.2/dist/gsap.min.js",
  "../vendor/gsap.min.js",
);
await fsp.writeFile(path.join(compositionDir, "compositions", "quiet-captions.html"), offlineHtml, "utf8");
await fsp.copyFile(gsapPath, path.join(compositionDir, "vendor", "gsap.min.js"));
await fsp.writeFile(path.join(compositionDir, "caption-overrides.json"), "{}\n", "utf8");
await fsp.writeFile(path.join(compositionDir, "index.html"), `<!doctype html>
<html>
<head>
  <meta charset="utf-8" />
  <meta data-composition-id="quiet-smoke" data-width="1920" data-height="1080" data-duration="4.5" data-fps="30" />
  <style>* { box-sizing: border-box; margin: 0; } html, body { width: 1920px; height: 1080px; overflow: hidden; background: transparent; }</style>
</head>
<body>
  <div data-composition-id="quiet-smoke" data-width="1920" data-height="1080" data-duration="4.5" data-no-timeline="true">
    <div id="quiet-captions" data-composition-id="quiet-captions" data-composition-src="compositions/quiet-captions.html" data-start="0" data-width="1920" data-height="1080" data-duration="4.5" data-track-index="1"></div>
  </div>
</body>
</html>`, "utf8");

const job = createRenderJob({
  entryFile: "index.html",
  fps: 30,
  width: 1920,
  height: 1080,
  quality: "draft",
  format: "png-sequence",
  workers: 1,
  useGpu: false,
  producerConfig: {
    ...DEFAULT_CONFIG,
    chromePath: process.env.PUPPETEER_EXECUTABLE_PATH || process.env.CHROME_BIN || "/usr/bin/chromium",
    disableGpu: true,
    browserGpuMode: "software",
    forceScreenshot: true,
    staticFrameDedup: true,
  },
});
const startedAt = Date.now();
await executeRenderJob(job, compositionDir, framesDir);

function alphaStats(filePath) {
  const png = PNG.sync.read(fs.readFileSync(filePath));
  let visible = 0;
  let transparent = 0;
  for (let offset = 3; offset < png.data.length; offset += 4) {
    if (png.data[offset] === 0) transparent += 1;
    else visible += 1;
  }
  return { width: png.width, height: png.height, visible, transparent };
}

const blankFrame = path.join(framesDir, "frame_000001.png");
const captionFrame = path.join(framesDir, "frame_000124.png");
const blank = alphaStats(blankFrame);
const caption = alphaStats(captionFrame);
const report = {
  ok: blank.visible === 0 && caption.visible > 1000 && caption.transparent > caption.visible,
  sourceFixture: fixturePath,
  blankFrame,
  captionFrame,
  blank,
  caption,
  elapsedMs: Date.now() - startedAt,
  perfSummary: job.perfSummary,
  outputDir: root,
};
await fsp.writeFile(path.join(root, "report.json"), `${JSON.stringify(report, null, 2)}\n`, "utf8");
console.log(JSON.stringify(report, null, 2));
if (!report.ok) throw new Error("launches quiet-captions fixture did not render a transparent caption layer");
