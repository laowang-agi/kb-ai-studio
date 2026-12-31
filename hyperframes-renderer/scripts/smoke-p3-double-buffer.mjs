import fsp from "node:fs/promises";
import { existsSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

import { PNG } from "pngjs";
import puppeteer from "puppeteer-core";

import { buildCaptionCompositionHtml } from "../src/captionComposition.mjs";
import { buildCoverCompositionHtml } from "../src/coverComposition.mjs";

const packageDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const repoRoot = path.resolve(packageDir, "..");
const frontendDir = path.join(repoRoot, "frontend-b");
const outputDir = path.resolve(
  process.env.HF_P3_DOUBLE_BUFFER_REPORT_DIR
    || path.join(repoRoot, ".tmp", "subtitle-cover-v2", "P3", "double-buffer"),
);
const executablePath = process.env.PUPPETEER_EXECUTABLE_PATH
  || process.env.CHROME_BIN
  || [
    "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
    "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe",
  ].find((candidate) => existsSync(candidate));

if (!executablePath) throw new Error("Chrome/Edge executable not found");
await fsp.mkdir(outputDir, { recursive: true });

const inlineGsapCode = await fsp.readFile(
  path.join(packageDir, "node_modules", "gsap", "dist", "gsap.min.js"),
  "utf8",
);
const gateFontBytes = await fsp.readFile(path.join(repoRoot, "backend", "libs", "assets", "font", "arial.ttf"));
const captionStyle = {
  font_name: "Arial",
  font_size: 86,
  margin_bottom: 0,
  margin_lr: 120,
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
  title_enable: false,
  smart_wrap: true,
};
const coverStyle = {
  image_blur_strength: 0,
  font: "arial",
  font_size: 82,
  bottom_margin: 960,
  left_margin: 0,
  align: "middle-center",
  angle: 0,
  letter_spacing: 2,
  is_vertical: false,
  position_x: 0,
  position_y: 0,
  font_color: "#fff4a3",
  stroke_color: "#000000",
  stroke_width: 4,
  shadow_color: "#000000",
  shadow_alpha: 100,
  shadow_depth: 4,
  shadow_blur: 0,
  shadow_angle: 315,
  bg_opacity: 0,
  bg_color: "#000000",
  bg_width_offset: 0,
  bg_height_offset: 0,
  bg_radius: 12,
  italic: false,
  bold: true,
};
const baseImageSrc = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=";

function withMarker(html, marker) {
  return html.replace(/<html([^>]*)>/i, `<html$1 data-p3-marker="${marker}">`);
}

const captionHtmls = [];
const coverHtmls = [];
for (let index = 0; index <= 23; index += 1) {
  const suffix = String(index).padStart(2, "0");
  const captionText = `CAPTION-${suffix}`;
  captionHtmls.push(withMarker(buildCaptionCompositionHtml({
    width: 1080,
    height: 1920,
    duration: 3,
    displayCues: [{ text: captionText, start: 0, end: 3 }],
    asrWords: Array.from(captionText).map((text, wordIndex) => ({
      text,
      start: wordIndex * 0.06,
      end: wordIndex * 0.06 + 0.14,
    })),
    style: captionStyle,
    inlineGsapCode,
  }), captionText));
  const coverText = `COVER-${suffix}`;
  coverHtmls.push(withMarker(buildCoverCompositionHtml({
    width: 1080,
    height: 1920,
    baseImageSrc,
    titleText: coverText,
    overlayText: true,
    style: coverStyle,
    inlineGsapCode,
  }), coverText));
}

process.chdir(frontendDir);
const viteModule = path.join(frontendDir, "node_modules", "vite", "dist", "node", "index.js");
const { createServer } = await import(pathToFileURL(viteModule).href);
const vite = await createServer({
  root: frontendDir,
  logLevel: "error",
  define: {
    __P3_CAPTION_HTMLS__: JSON.stringify(captionHtmls),
    __P3_COVER_HTMLS__: JSON.stringify(coverHtmls),
  },
  plugins: [{
    name: "p3-double-buffer-load-gates",
    configureServer(server) {
      server.middlewares.use((request, response, next) => {
        const url = new URL(request.url || "/", "http://127.0.0.1");
        const delayMs = url.pathname === "/__p3_slow-font.ttf"
          ? 8500
          : url.pathname === "/__p3_timeout-font.ttf"
            ? 3000
            : 0;
        if (!delayMs) return next();
        setTimeout(() => {
          if (response.destroyed || response.writableEnded) return;
          response.statusCode = 200;
          response.setHeader("content-type", "font/ttf");
          response.setHeader("cache-control", "no-store");
          response.end(gateFontBytes);
        }, delayMs);
      });
    },
  }],
  server: { host: "127.0.0.1", port: 0, strictPort: false },
});
await vite.listen();
const address = vite.httpServer.address();
if (!address || typeof address === "string") throw new Error("Vite did not expose a TCP port");

const browser = await puppeteer.launch({
  executablePath,
  headless: true,
  defaultViewport: { width: 680, height: 540, deviceScaleFactor: 1 },
  args: [
    "--no-sandbox",
    "--disable-dev-shm-usage",
    "--disable-gpu",
    "--font-render-hinting=none",
    "--force-color-profile=srgb",
  ],
});
const page = await browser.newPage();
const browserErrors = [];
page.on("console", (message) => {
  if (message.type() === "error") browserErrors.push(`console: ${message.text()}`);
});
page.on("pageerror", (error) => browserErrors.push(`pageerror: ${error.message}`));

const cases = [];
const screenshots = [];
const startedAt = new Date().toISOString();

function record(name, pass, metrics = {}) {
  cases.push({ name, pass, metrics });
  if (!pass) throw new Error(`${name} failed: ${JSON.stringify(metrics)}`);
}

async function settle(frames = 3) {
  await page.evaluate((count) => new Promise((resolve) => {
    let remaining = count;
    const next = () => {
      remaining -= 1;
      if (remaining <= 0) resolve();
      else requestAnimationFrame(next);
    };
    requestAnimationFrame(next);
  }), frames);
}

async function waitForMarkers(captionMarker, coverMarker, timeout = 15000) {
  await page.waitForFunction((expectedCaption, expectedCover) => {
    const marker = (kind) => {
      const root = document.querySelector(`[data-p3-preview="${kind}"]`);
      const active = Array.from(root?.querySelectorAll("hyperframes-player") || [])
        .find((player) => player.dataset.hfBufferRole === "active");
      return active?.iframeElement?.contentDocument?.documentElement.dataset.p3Marker || "";
    };
    return marker("caption") === expectedCaption && marker("cover") === expectedCover;
  }, { timeout }, captionMarker, coverMarker);
  await settle();
}

async function readState() {
  return page.evaluate(() => {
    const read = (kind) => {
      const root = document.querySelector(`[data-p3-preview="${kind}"]`);
      const players = Array.from(root?.querySelectorAll("hyperframes-player") || []);
      const active = players.find((player) => player.dataset.hfBufferRole === "active");
      const frameWindow = active?.iframeElement?.contentWindow;
      const directBounds = kind === "caption"
        ? frameWindow?.__kbGetCaptionBounds?.() ?? null
        : frameWindow?.__kbGetCoverBounds?.() ?? null;
      const timelineTime = kind === "caption" && typeof frameWindow?.__timelines?.captions?.time === "function"
        ? Number(frameWindow.__timelines.captions.time())
        : null;
      return {
        playerCount: players.length,
        iframeCount: players.filter((player) => Boolean(player.iframeElement?.isConnected)).length,
        activeCount: players.filter((player) => player.dataset.hfBufferRole === "active").length,
        candidateCount: players.filter((player) => player.dataset.hfBufferRole === "candidate").length,
        loadListenerCount: players.reduce((sum, player) => sum + Number(player.dataset.hfLoadListenerCount || 0), 0),
        marker: active?.iframeElement?.contentDocument?.documentElement.dataset.p3Marker || "",
        text: active?.iframeElement?.contentDocument?.body?.innerText || "",
        directBounds,
        callbackBounds: window.__p3DoubleBuffer.latestBounds[kind],
        sourceIndex: window.__p3DoubleBuffer.sourceIndices[kind],
        playerTime: kind === "caption" ? Number(active?.currentTime) : null,
        timelineTime,
      };
    };
    return {
      caption: read("caption"),
      cover: read("cover"),
      listenerAdds: window.__p3DoubleBuffer.listenerAdds,
      listenerRemoves: window.__p3DoubleBuffer.listenerRemoves,
      events: [...window.__p3DoubleBuffer.events],
      samples: [...window.__p3DoubleBuffer.rafSamples],
    };
  });
}

function compactState(state) {
  const { samples, events, ...rest } = state;
  return {
    ...rest,
    sampleSummary: summarizeSamples(samples),
    eventCount: events.length,
  };
}

function maxBoundsError(kind, state) {
  const directRoot = state[kind].directBounds;
  const callbackRoot = state[kind].callbackBounds;
  const direct = kind === "caption" ? directRoot?.main : directRoot;
  const callback = kind === "caption" ? callbackRoot?.main : callbackRoot;
  if (!direct || !callback) return Number.POSITIVE_INFINITY;
  return Math.max(...["x", "y", "width", "height", "anchorX", "anchorY"].map((key) => (
    Math.abs(Number(direct[key]) - Number(callback[key]))
  )));
}

function summarizeSamples(samples) {
  const byKind = {};
  for (const kind of ["caption", "cover"]) {
    const subset = samples.filter((sample) => sample.kind === kind);
    byKind[kind] = {
      count: subset.length,
      blankFrames: subset.filter((sample) => sample.blank).length,
      maxPlayers: Math.max(0, ...subset.map((sample) => sample.playerCount)),
      maxIframes: Math.max(0, ...subset.map((sample) => sample.iframeCount)),
      maxCandidates: Math.max(0, ...subset.map((sample) => sample.candidateCount)),
      markers: [...new Set(subset.map((sample) => sample.marker))],
    };
  }
  return byKind;
}

async function capture(name) {
  const imagePath = path.join(outputDir, `${name}.png`);
  await page.screenshot({ path: imagePath });
  const png = PNG.sync.read(await fsp.readFile(imagePath));
  const regions = {
    caption: { x: 24, y: 24, width: 270, height: 480 },
    cover: { x: 322, y: 24, width: 270, height: 480 },
  };
  const brightPixels = {};
  for (const [kind, region] of Object.entries(regions)) {
    let count = 0;
    for (let y = region.y; y < region.y + region.height; y += 1) {
      for (let x = region.x; x < region.x + region.width; x += 1) {
        const offset = (y * png.width + x) * 4;
        if (Math.max(png.data[offset], png.data[offset + 1], png.data[offset + 2]) >= 150) count += 1;
      }
    }
    brightPixels[kind] = count;
  }
  screenshots.push({ name, path: imagePath, brightPixels });
  return brightPixels;
}

let failure = null;
try {
  await page.goto(`http://127.0.0.1:${address.port}/scripts/fixtures/p3-double-buffer-harness.html`, {
    waitUntil: "networkidle0",
    timeout: 30000,
  });
  await page.waitForFunction(() => window.__p3DoubleBuffer?.commands.caption && window.__p3DoubleBuffer?.commands.cover);
  await waitForMarkers("CAPTION-00", "COVER-00");
  let state = await readState();
  record("initial double business ready", state.caption.activeCount === 1
    && state.cover.activeCount === 1
    && state.caption.candidateCount === 0
    && state.cover.candidateCount === 0, compactState(state));
  const initialPixels = await capture("00-initial");
  record("initial true pixels nonblank", initialPixels.caption > 100 && initialPixels.cover > 100, initialPixels);

  await page.evaluate(() => {
    window.__p3DoubleBuffer.events.length = 0;
    window.__p3DoubleBuffer.resetSamples();
  });
  const replacementBounds = [];
  for (let index = 1; index <= 20; index += 1) {
    await page.evaluate((nextIndex) => {
      window.__p3DoubleBuffer.commands.caption.replace(nextIndex);
      window.__p3DoubleBuffer.commands.cover.replace(nextIndex);
    }, index);
    await waitForMarkers(`CAPTION-${String(index).padStart(2, "0")}`, `COVER-${String(index).padStart(2, "0")}`);
    state = await readState();
    replacementBounds.push({
      index,
      caption: maxBoundsError("caption", state),
      cover: maxBoundsError("cover", state),
      captionPlayers: state.caption.playerCount,
      coverPlayers: state.cover.playerCount,
    });
  }
  state = await readState();
  const continuousSummary = summarizeSamples(state.samples);
  const replacementReadyEvents = state.events.filter((event) => event.type === "ready");
  record("20 continuous replacements per business have zero blank rAF", continuousSummary.caption.blankFrames === 0
    && continuousSummary.cover.blankFrames === 0
    && continuousSummary.caption.maxPlayers <= 2
    && continuousSummary.cover.maxPlayers <= 2, continuousSummary);
  record("20 replacements never lower ready", replacementReadyEvents.every((event) => event.value === true), {
    readyEventCount: replacementReadyEvents.length,
    falseReadyEvents: replacementReadyEvents.filter((event) => event.value === false),
  });
  record("20 replacements switch bounds within 0.75px", replacementBounds.every((entry) => entry.caption <= 0.75 && entry.cover <= 0.75), {
    maxCaptionError: Math.max(...replacementBounds.map((entry) => entry.caption)),
    maxCoverError: Math.max(...replacementBounds.map((entry) => entry.cover)),
    replacements: replacementBounds,
  });
  const finalContinuousPixels = await capture("01-after-20-replacements");
  record("20th replacement true pixels nonblank", finalContinuousPixels.caption > 100 && finalContinuousPixels.cover > 100, finalContinuousPixels);

  await page.evaluate(() => {
    window.__p3DoubleBuffer.events.length = 0;
    window.__p3DoubleBuffer.resetSamples();
    window.__p3DoubleBuffer.commands.caption.replace(21, "slow");
    window.__p3DoubleBuffer.commands.cover.replace(21, "slow");
  });
  await page.waitForFunction(() => ["caption", "cover"].every((kind) => {
    const root = document.querySelector(`[data-p3-preview="${kind}"]`);
    return root?.querySelectorAll('[data-hf-buffer-role="candidate"]').length === 1;
  }));
  const slowStarted = performance.now();
  await new Promise((resolve) => setTimeout(resolve, 1000));
  await page.evaluate(() => {
    window.__p3DoubleBuffer.commands.caption.setStyle({ position_x: 80, font_color: "#8ef7ff" });
    window.__p3DoubleBuffer.commands.caption.setCurrentTime(2.375);
    window.__p3DoubleBuffer.commands.cover.setStyle({ position_x: -90, font_color: "#ff9df5" });
  });
  await new Promise((resolve) => setTimeout(resolve, 3000));
  state = await readState();
  const slowMidPixels = await capture("02-slow-candidate-midpoint");
  record("8-10s delayed candidate keeps old active frame", state.caption.marker === "CAPTION-20"
    && state.cover.marker === "COVER-20"
    && state.caption.candidateCount === 1
    && state.cover.candidateCount === 1
    && slowMidPixels.caption > 100
    && slowMidPixels.cover > 100, { state: compactState(state), brightPixels: slowMidPixels });
  await waitForMarkers("CAPTION-21", "COVER-21", 12000);
  const slowElapsedMs = performance.now() - slowStarted;
  state = await readState();
  const slowSummary = summarizeSamples(state.samples);
  const captionAnchor = state.caption.directBounds?.main?.anchorX;
  const coverAnchor = state.cover.directBounds?.anchorX;
  const captionPlayerTimeError = Math.abs(state.caption.playerTime - 2.375);
  const captionTimelineTimeError = Math.abs(state.caption.timelineTime - 2.375);
  record("delayed candidates switch atomically with latest style and seek", slowElapsedMs >= 8000
    && slowSummary.caption.blankFrames === 0
    && slowSummary.cover.blankFrames === 0
    && Math.abs(captionAnchor - 620) <= 0.75
    && Math.abs(coverAnchor - 450) <= 0.75
    && captionPlayerTimeError <= 1 / 30
    && captionTimelineTimeError <= 1 / 30, {
    elapsedMs: slowElapsedMs,
    samples: slowSummary,
    captionAnchor,
    coverAnchor,
    expectedCaptionTime: 2.375,
    captionPlayerTime: state.caption.playerTime,
    captionTimelineTime: state.caption.timelineTime,
    captionPlayerTimeError,
    captionTimelineTimeError,
  });
  record("slow switch bounds within 0.75px", maxBoundsError("caption", state) <= 0.75
    && maxBoundsError("cover", state) <= 0.75, {
    captionError: maxBoundsError("caption", state),
    coverError: maxBoundsError("cover", state),
  });
  const slowAfterPixels = await capture("03-slow-candidate-switched");
  record("slow switched true pixels nonblank", slowAfterPixels.caption > 100 && slowAfterPixels.cover > 100, slowAfterPixels);

  const boundsBeforeFailure = {
    caption: state.caption.callbackBounds,
    cover: state.cover.callbackBounds,
  };
  await page.evaluate(() => {
    window.__p3DoubleBuffer.events.length = 0;
    window.__p3DoubleBuffer.resetSamples();
    window.__p3DoubleBuffer.commands.caption.replace(22, "timeout");
    window.__p3DoubleBuffer.commands.cover.replace(22, "timeout");
  });
  await page.waitForFunction(() => ["caption", "cover"].every((kind) => (
    window.__p3DoubleBuffer.events.filter((event) => event.kind === kind && event.type === "error").length === 1
  )), { timeout: 5000 });
  await new Promise((resolve) => setTimeout(resolve, 2200));
  await settle();
  state = await readState();
  const failureSummary = summarizeSamples(state.samples);
  const errorsByKind = Object.fromEntries(["caption", "cover"].map((kind) => [kind, state.events.filter((event) => event.kind === kind && event.type === "error")]));
  const falseReadyOnFailure = state.events.filter((event) => event.type === "ready" && event.value === false);
  const visibleErrorBadges = await page.evaluate(() => Object.fromEntries(["caption", "cover"].map((kind) => {
    const root = document.querySelector(`[data-p3-preview="${kind}"]`);
    const badge = root?.querySelector('[data-hf-preview-error="true"]');
    const rootRect = root?.getBoundingClientRect();
    const badgeRect = badge?.getBoundingClientRect();
    const visible = Boolean(badge && badgeRect && badgeRect.width > 0 && badgeRect.height > 0
      && getComputedStyle(badge).visibility !== "hidden");
    return [kind, {
      visible,
      text: badge?.textContent || "",
      areaRatio: rootRect && badgeRect ? badgeRect.width * badgeRect.height / (rootRect.width * rootRect.height) : null,
    }];
  })));
  record("timeout reports exactly once per business and preserves active ready", errorsByKind.caption.length === 1
    && errorsByKind.cover.length === 1
    && errorsByKind.caption[0].value?.hasActive === true
    && errorsByKind.cover[0].value?.hasActive === true
    && falseReadyOnFailure.length === 0
    && state.caption.marker === "CAPTION-21"
    && state.cover.marker === "COVER-21"
    && visibleErrorBadges.caption.visible
    && visibleErrorBadges.cover.visible
    && visibleErrorBadges.caption.areaRatio < 0.2
    && visibleErrorBadges.cover.areaRatio < 0.2, {
    errorsByKind,
    falseReadyOnFailure,
    markers: { caption: state.caption.marker, cover: state.cover.marker },
    visibleErrorBadges,
  });
  record("failed replacement consumer keeps source composition and bounds", state.caption.sourceIndex === 22
    && state.cover.sourceIndex === 22
    && JSON.stringify(state.caption.callbackBounds) === JSON.stringify(boundsBeforeFailure.caption)
    && JSON.stringify(state.cover.callbackBounds) === JSON.stringify(boundsBeforeFailure.cover), {
    sourceIndices: { caption: state.caption.sourceIndex, cover: state.cover.sourceIndex },
    boundsBeforeFailure,
    boundsAfterFailure: { caption: state.caption.callbackBounds, cover: state.cover.callbackBounds },
  });
  record("failed and late-ready candidate has zero blank/leak", failureSummary.caption.blankFrames === 0
    && failureSummary.cover.blankFrames === 0
    && state.caption.playerCount === 1
    && state.cover.playerCount === 1
    && state.caption.candidateCount === 0
    && state.cover.candidateCount === 0, { failureSummary, state: compactState(state) });
  const failedPixels = await capture("04-timeout-preserves-old");
  record("timeout fallback true pixels nonblank", failedPixels.caption > 100 && failedPixels.cover > 100, failedPixels);

  await page.evaluate(() => {
    window.__p3DoubleBuffer.resetSamples();
    window.__p3DoubleBuffer.commands.caption.replace(23);
    window.__p3DoubleBuffer.commands.cover.replace(23);
  });
  await waitForMarkers("CAPTION-23", "COVER-23");
  state = await readState();
  const recoverySummary = summarizeSamples(state.samples);
  record("normal replacement recovers after timeout", recoverySummary.caption.blankFrames === 0
    && recoverySummary.cover.blankFrames === 0
    && state.caption.playerCount === 1
    && state.cover.playerCount === 1, { recoverySummary, state: compactState(state) });
  record("all manager load listeners balanced and one iframe remains", state.listenerAdds === state.listenerRemoves
    && state.caption.iframeCount === 1
    && state.cover.iframeCount === 1
    && state.caption.loadListenerCount === 0
    && state.cover.loadListenerCount === 0, {
    listenerAdds: state.listenerAdds,
    listenerRemoves: state.listenerRemoves,
    caption: state.caption,
    cover: state.cover,
  });
  const recoveredPixels = await capture("05-recovered");
  record("recovered true pixels nonblank", recoveredPixels.caption > 100 && recoveredPixels.cover > 100, recoveredPixels);
  record("Chrome console and page errors are zero", browserErrors.length === 0, { browserErrors });
} catch (error) {
  failure = error;
} finally {
  const report = {
    startedAt,
    finishedAt: new Date().toISOString(),
    browser: await browser.version().catch(() => "unknown"),
    overallPass: !failure && cases.every((entry) => entry.pass) && browserErrors.length === 0,
    cases,
    screenshots,
    browserErrors,
    failure: failure instanceof Error ? { message: failure.message, stack: failure.stack } : failure,
  };
  await fsp.writeFile(path.join(outputDir, "report.json"), `${JSON.stringify(report, null, 2)}\n`, "utf8");
  await browser.close();
  await vite.close();
}

if (failure) throw failure;
console.log(JSON.stringify({ outputDir, cases: cases.length, overallPass: true }, null, 2));
