import { execFile } from "node:child_process";
import fsp from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { promisify } from "node:util";
import { fileURLToPath, pathToFileURL } from "node:url";

import puppeteer from "puppeteer-core";

import { buildCaptionCompositionHtml } from "../src/captionComposition.mjs";

const execFileAsync = promisify(execFile);
const packageDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const repoRoot = path.resolve(packageDir, "..");
const frontendDir = path.join(repoRoot, "frontend-b");
const outputDir = path.resolve(
  process.env.HF_P3_EDIT_PAUSE_REPORT_DIR
    || await fsp.mkdtemp(path.join(os.tmpdir(), "kb-p3-edit-pause-")),
);
const executablePath = process.env.PUPPETEER_EXECUTABLE_PATH || process.env.CHROME_BIN;
const ffmpegPath = process.env.FFMPEG_PATH || "ffmpeg";
const frameSeconds = 1 / 30;

if (!executablePath) throw new Error("Set PUPPETEER_EXECUTABLE_PATH or CHROME_BIN before running the P3 edit-pause smoke");
await fsp.mkdir(outputDir, { recursive: true });

const videoPath = path.join(outputDir, "p3-edit-pause-30fps.mp4");
await execFileAsync(ffmpegPath, [
  "-hide_banner",
  "-loglevel", "error",
  "-y",
  "-f", "lavfi",
  "-i", "color=c=0x1e293b:s=320x180:r=30:d=4",
  "-an",
  "-c:v", "libx264",
  "-pix_fmt", "yuv420p",
  "-movflags", "+faststart",
  videoPath,
]);
const videoBuffer = await fsp.readFile(videoPath);
const videoSource = `data:video/mp4;base64,${videoBuffer.toString("base64")}`;
const inlineGsapCode = await fsp.readFile(path.join(packageDir, "node_modules", "gsap", "dist", "gsap.min.js"), "utf8");

const style = {
  font_name: "Arial",
  font_size: 88,
  margin_bottom: 0,
  margin_lr: 160,
  font_color: "#ffffff",
  stroke_color: "#111111",
  stroke_width: 4,
  italic: false,
  bold: true,
  keyword_enable: false,
  keywords: [],
  align: "middle-center",
  position_x: 0,
  position_y: 0,
  angle: 0,
  animation: "none",
  title_enable: true,
  title_font_name: "Arial",
  title_font_size: 72,
  title_font_color: "#facc15",
  title_stroke_color: "#111111",
  title_stroke_width: 4,
  title_bold: true,
  title_align: "middle-center",
  title_position_x: 0,
  title_position_y: -300,
  title_angle: 0,
  title_start_time: 0,
  title_duration: 4,
  title_animation: "none",
};
const captionHtml = buildCaptionCompositionHtml({
  width: 1080,
  height: 1920,
  duration: 4,
  displayCues: [{ text: "播放中直接拖动字幕", start: 0, end: 4 }],
  asrWords: Array.from("播放中直接拖动字幕").map((text, index) => ({
    text,
    start: index * 0.18,
    end: index * 0.18 + 0.24,
  })),
  style,
  titleText: "编辑即暂停",
  inlineGsapCode,
});

process.chdir(frontendDir);
const viteModule = path.join(frontendDir, "node_modules", "vite", "dist", "node", "index.js");
const { createServer } = await import(pathToFileURL(viteModule).href);
const vite = await createServer({
  root: frontendDir,
  logLevel: "error",
  define: {
    __P3_CAPTION_HTML__: JSON.stringify(captionHtml),
    __P3_VIDEO_SRC__: JSON.stringify(videoSource),
  },
  // This repository's P2/P3 stages can be audited in parallel. Keep the
  // acceptance page immutable while another audit writes unrelated sources.
  server: {
    host: "127.0.0.1",
    port: 0,
    strictPort: false,
    hmr: false,
    watch: { ignored: ["**/*"] },
  },
});

let browser;
const errors = [];
const cases = [];
try {
  await vite.listen();
  const address = vite.httpServer.address();
  if (!address || typeof address === "string") throw new Error("Vite acceptance server did not expose a TCP port");

  browser = await puppeteer.launch({
    executablePath,
    headless: true,
    defaultViewport: { width: 900, height: 680, deviceScaleFactor: 1 },
    args: [
      "--no-sandbox",
      "--disable-dev-shm-usage",
      "--disable-gpu",
      "--autoplay-policy=no-user-gesture-required",
      "--font-render-hinting=none",
      "--force-color-profile=srgb",
    ],
  });
  const page = await browser.newPage();
  page.on("console", (message) => {
    if (message.type() === "error") errors.push(`console: ${message.text()}`);
  });
  page.on("pageerror", (error) => errors.push(`pageerror: ${error.message}`));

  const baseUrl = `http://127.0.0.1:${address.port}`;
  await page.goto(`${baseUrl}/scripts/fixtures/p3-edit-pause-harness.html`, { waitUntil: "networkidle0" });
  await page.waitForFunction(() => {
    const owners = [...document.querySelectorAll("[data-p3-edit-pause-owner]")];
    return owners.length === 2 && owners.every((owner) => {
      const output = owner.querySelector("[data-p3-state]");
      const video = owner.querySelector("video");
      return output?.dataset.ready === "true" && video?.readyState >= 2;
    });
  }, { timeout: 20000 });

  const settle = () => page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => requestAnimationFrame(resolve)))));

  for (const entry of ["workflow-subtitle", "template-subtitle"]) {
    await page.evaluate(async (name) => {
      window.__p3EditPauseHarness.reset(name);
      await new Promise((resolve) => setTimeout(resolve, 100));
      window.__p3EditPauseHarness.events = window.__p3EditPauseHarness.events.filter((event) => event.entry !== name);
      await window.__p3EditPauseHarness.play(name);
    }, entry);
    await page.waitForFunction((name) => {
      const video = document.querySelector(`[data-p3-video="${name}"]`);
      return video && !video.paused && video.currentTime >= 0.75;
    }, { timeout: 10000 }, entry);

    const target = await page.$(`[data-p3-edit-pause-owner="${entry}"] [data-hf-transform-target]`);
    if (!target) throw new Error(`Moveable target missing for ${entry}`);
    const rect = await target.boundingBox();
    if (!rect) throw new Error(`Moveable target has no rect for ${entry}`);
    const point = { x: rect.x + rect.width / 2, y: rect.y + rect.height / 2 };

    await page.mouse.move(point.x, point.y);
    await page.mouse.down();
    const downState = await page.evaluate((name) => {
      const owner = document.querySelector(`[data-p3-edit-pause-owner="${name}"]`);
      const video = owner.querySelector("video");
      const player = owner.querySelector("hyperframes-player");
      return {
        paused: video.paused,
        videoTime: video.currentTime,
        playerTime: Number(player.currentTime),
        events: window.__p3EditPauseHarness.events.filter((event) => event.entry === name),
      };
    }, entry);
    await page.mouse.move(point.x + 18, point.y + 8, { steps: 4 });
    await page.mouse.up();
    await settle();

    const finalState = await page.evaluate((name) => {
      const owner = document.querySelector(`[data-p3-edit-pause-owner="${name}"]`);
      const output = owner.querySelector(`[data-p3-state="${name}"]`);
      const video = owner.querySelector("video");
      const player = owner.querySelector("hyperframes-player");
      const timeline = player?.iframeElement?.contentWindow?.__timelines?.captions;
      return {
        paused: video.paused,
        playingState: output?.dataset.playing,
        videoTime: video.currentTime,
        playerTime: Number(player.currentTime),
        timelineTime: typeof timeline?.time === "function" ? Number(timeline.time()) : null,
        positionX: Number(output?.dataset.positionX),
        events: window.__p3EditPauseHarness.events.filter((event) => event.entry === name),
      };
    }, entry);

    const pointerEvents = finalState.events.filter((event) => event.type === "pointerdown");
    const pauseEvents = finalState.events.filter((event) => event.type === "pause");
    const commitEvents = finalState.events.filter((event) => event.type === "commit");
    const pointerTime = pointerEvents.at(-1)?.videoTime ?? Number.NaN;
    const pauseTime = pauseEvents.at(-1)?.videoTime ?? Number.NaN;
    const pauseDriftSeconds = Math.abs(pauseTime - pointerTime);
    const gestureTimeDriftSeconds = Math.abs(finalState.videoTime - pointerTime);
    const playerSyncErrorSeconds = Math.abs(finalState.playerTime - finalState.videoTime);
    const timelineSyncErrorSeconds = Math.abs(Number(finalState.timelineTime) - finalState.videoTime);
    const result = {
      name: `${entry}: playing pointerdown pauses and preserves gesture`,
      entry,
      thresholdSeconds: frameSeconds,
      downState,
      finalState,
      metrics: {
        pointerTime,
        pauseTime,
        pauseDriftSeconds,
        gestureTimeDriftSeconds,
        playerSyncErrorSeconds,
        timelineSyncErrorSeconds,
        commitCount: commitEvents.length,
        committedPatch: commitEvents[0]?.patch ?? null,
      },
      passed: downState.paused === true
        && finalState.paused === true
        && finalState.playingState === "false"
        && pauseEvents.length === 1
        && commitEvents.length === 1
        && Number.isFinite(pointerTime)
        && pauseDriftSeconds <= frameSeconds
        && gestureTimeDriftSeconds <= frameSeconds
        && playerSyncErrorSeconds <= frameSeconds
        && timelineSyncErrorSeconds <= frameSeconds
        && Math.abs(finalState.positionX) > 0,
    };
    cases.push(result);
  }

  await page.screenshot({ path: path.join(outputDir, "edit-pause-workflow-template.png"), fullPage: true });

} finally {
  if (browser) await browser.close();
  await vite.close();
}

const report = {
  generatedAt: new Date().toISOString(),
  source: {
    component: "HyperframesSubtitleEditorLayer",
    entries: ["workflow-subtitle", "template-subtitle"],
    media: { fps: 30, durationSeconds: 4, path: videoPath },
  },
  gate: {
    pausedSynchronouslyOnPointerDown: true,
    maximumTimeDriftSeconds: frameSeconds,
    maximumHyperframesSyncErrorSeconds: frameSeconds,
    commitsPerGesture: 1,
  },
  cases,
  errors,
  passed: cases.length === 2 && cases.every((entry) => entry.passed) && errors.length === 0,
};
await fsp.writeFile(path.join(outputDir, "report.json"), `${JSON.stringify(report, null, 2)}\n`);
console.log(JSON.stringify(report, null, 2));
if (!report.passed) process.exitCode = 1;
