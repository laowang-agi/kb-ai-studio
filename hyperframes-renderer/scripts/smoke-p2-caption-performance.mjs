import fsp from "node:fs/promises";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

import puppeteer from "puppeteer-core";

import { buildCaptionCompositionHtml } from "../src/captionComposition.mjs";

const packageDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const repoRoot = path.resolve(packageDir, "..");
const frontendDir = path.join(repoRoot, "frontend-b");
const outputDir = path.resolve(
  process.env.HF_P2_PERFORMANCE_REPORT_DIR
    || path.join(repoRoot, ".tmp", "subtitle-cover-v2", "P2", "performance"),
);
const executablePath = process.env.PUPPETEER_EXECUTABLE_PATH || process.env.CHROME_BIN;
if (!executablePath) {
  throw new Error("Set PUPPETEER_EXECUTABLE_PATH or CHROME_BIN before running the P2.6 performance smoke");
}

const CUE_COUNT = 240;
const DRAG_FRAME_COUNT = 192;
const LONG_FRAME_MS = 33.4;
const TIMER_COMPARISON_EPSILON_MS = 1e-6;
const ALIGNMENT_LIMIT_PX = 0.75;
const CURRENT_CUE_INDEX = 120;
const cues = Array.from({ length: CUE_COUNT }, (_, index) => ({
  text: `performance cue ${String(index + 1).padStart(3, "0")}`,
  start: index,
  end: index + 0.72,
}));
const inlineGsapCode = await fsp.readFile(
  path.join(packageDir, "node_modules", "gsap", "dist", "gsap.min.js"),
  "utf8",
);
const captionHtml = buildCaptionCompositionHtml({
  width: 1080,
  height: 1920,
  duration: CUE_COUNT,
  displayCues: cues,
  style: {
    font_name: "Arial",
    font_size: 72,
    margin_bottom: 0,
    margin_lr: 180,
    font_color: "#ffffff",
    stroke_color: "#111111",
    stroke_width: 8,
    italic: false,
    bold: true,
    underline: false,
    keyword_enable: true,
    keywords: ["performance"],
    keyword_font_color: "#facc15",
    keyword_bg_color: "#7c3aed",
    keyword_bg_opacity: 70,
    keyword_bg_width_offset: 2,
    keyword_bg_height_offset: 1,
    keyword_bg_radius: 8,
    align: "middle-center",
    position_x: 0,
    position_y: 0,
    angle: 0,
    line_spacing: 1.45,
    smart_wrap: true,
    animation: "none",
    title_enable: false,
  },
  inlineGsapCode,
});

await fsp.mkdir(outputDir, { recursive: true });
process.chdir(frontendDir);
const viteModule = path.join(frontendDir, "node_modules", "vite", "dist", "node", "index.js");
const { createServer } = await import(pathToFileURL(viteModule).href);
const vite = await createServer({
  root: frontendDir,
  logLevel: "error",
  define: { __P2_CAPTION_HTML__: JSON.stringify(captionHtml) },
  server: { host: "127.0.0.1", port: 0, strictPort: false },
});

let browser;
try {
  await vite.listen();
  const address = vite.httpServer.address();
  if (!address || typeof address === "string") throw new Error("Vite performance server did not expose a TCP port");

  browser = await puppeteer.launch({
    executablePath,
    headless: true,
    defaultViewport: { width: 720, height: 640, deviceScaleFactor: 1 },
    args: [
      "--no-sandbox",
      "--disable-dev-shm-usage",
      "--disable-gpu",
      "--font-render-hinting=none",
      "--force-color-profile=srgb",
    ],
  });
  const page = await browser.newPage();
  const errors = [];
  page.on("console", (message) => {
    if (message.type() === "error") errors.push(`console: ${message.text()}`);
  });
  page.on("pageerror", (error) => errors.push(`pageerror: ${error.message}`));

  await page.goto(
    `http://127.0.0.1:${address.port}/scripts/fixtures/p2-caption-performance-harness.html`,
    { waitUntil: "networkidle0", timeout: 30000 },
  );
  await page.waitForFunction(() => (
    document.querySelector("[data-hf-p2-performance-state]")?.dataset.ready === "true"
    && document.querySelector("[data-hf-transform-target]")
  ), { timeout: 30000 });
  await page.$eval("[data-hf-p2-performance-harness]", (node) => node.scrollIntoView({ block: "start" }));
  await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))));

  const initial = await page.evaluate((expectedCueIndex) => {
    const player = document.querySelector("hyperframes-player");
    const frameWindow = player?.iframeElement?.contentWindow;
    const frameDocument = player?.iframeElement?.contentDocument;
    if (!frameWindow || !frameDocument) throw new Error("HyperFrames iframe is unavailable");
    const groups = Array.from(frameDocument.querySelectorAll(".caption-group:not(#caption-title)"));
    const visible = groups.filter((group) => {
      const computed = frameWindow.getComputedStyle(group);
      return computed.visibility !== "hidden" && Number(computed.opacity) > 0;
    });
    return {
      groupCount: groups.length,
      visibleGroupIds: visible.map((group) => group.id),
      expectedVisibleGroupId: `cg-${String(expectedCueIndex).padStart(3, "0")}`,
      planeCounts: visible[0] ? {
        fill: visible[0].querySelectorAll(":scope .caption-fill-plane").length,
        stroke: visible[0].querySelectorAll(":scope .caption-stroke-plane").length,
        halo: visible[0].querySelectorAll(":scope .caption-keyword-bg-plane").length,
      } : null,
    };
  }, CURRENT_CUE_INDEX);

  await page.evaluate(() => {
    const player = document.querySelector("hyperframes-player");
    const frameWindow = player?.iframeElement?.contentWindow;
    const frameDocument = player?.iframeElement?.contentDocument;
    if (!frameWindow || !frameDocument) throw new Error("Cannot install P2.6 iframe probe");
    const stage = frameDocument.getElementById("captions-stage");
    if (!stage) throw new Error("Caption stage is unavailable");

    const calls = [];
    const observer = new frameWindow.MutationObserver(() => {});
    observer.observe(stage, {
      subtree: true,
      attributes: true,
      attributeFilter: ["style", "class"],
    });
    const planeSelectors = {
      fill: ".caption-fill-plane",
      stroke: ".caption-stroke-plane",
      halo: ".caption-keyword-bg-plane",
    };
    const isVisible = (group) => {
      if (!group) return false;
      const computed = frameWindow.getComputedStyle(group);
      return computed.visibility !== "hidden" && Number(computed.opacity) > 0;
    };
    const visibleGroup = () => Array.from(frameDocument.querySelectorAll(".caption-group:not(#caption-title)"))
      .find((group) => isVisible(group)) || null;
    const rect = (element) => {
      const value = element.getBoundingClientRect();
      return { x: value.x, y: value.y, width: value.width, height: value.height };
    };
    const transform = (element) => {
      const value = frameWindow.getComputedStyle(element).transform;
      const matrix = value === "none" ? new frameWindow.DOMMatrixReadOnly() : new frameWindow.DOMMatrixReadOnly(value);
      return { a: matrix.a, b: matrix.b, c: matrix.c, d: matrix.d, e: matrix.e, f: matrix.f };
    };
    const maxDelta = (left, right) => Math.max(...Object.keys(left).map((key) => Math.abs(left[key] - right[key])));
    const planeAlignment = (group) => {
      if (!group) return null;
      const planes = Object.fromEntries(Object.entries(planeSelectors).map(([name, selector]) => {
        const element = group.querySelector(selector);
        return [name, element ? { rect: rect(element), transform: transform(element) } : null];
      }));
      if (!planes.fill || !planes.stroke || !planes.halo) return { missing: true };
      let maxRectDeltaPx = Math.max(
        maxDelta(planes.fill.rect, planes.stroke.rect),
        maxDelta(planes.fill.rect, planes.halo.rect),
      );
      let maxTransformDelta = Math.max(
        maxDelta(planes.fill.transform, planes.stroke.transform),
        maxDelta(planes.fill.transform, planes.halo.transform),
      );
      let comparedWords = 0;
      group.querySelectorAll(".caption-fill-plane .caption-word[id]").forEach((fillWord) => {
        const id = fillWord.id;
        const strokeWord = group.querySelector(`.caption-stroke-plane [data-caption-source-id="${CSS.escape(id)}"]`);
        const haloWord = group.querySelector(`.caption-keyword-bg-plane [data-caption-source-id="${CSS.escape(id)}"]`);
        if (!strokeWord || !haloWord) return;
        comparedWords += 1;
        const fillRect = rect(fillWord);
        const fillTransform = transform(fillWord);
        maxRectDeltaPx = Math.max(maxRectDeltaPx, maxDelta(fillRect, rect(strokeWord)), maxDelta(fillRect, rect(haloWord)));
        maxTransformDelta = Math.max(maxTransformDelta, maxDelta(fillTransform, transform(strokeWord)), maxDelta(fillTransform, transform(haloWord)));
      });
      return { planes, comparedWords, maxRectDeltaPx, maxTransformDelta };
    };
    const mutationSummary = (mutations, visibleId) => {
      const groupIds = new Set();
      const planeRoles = new Set();
      let unmappedMutationCount = 0;
      mutations.forEach((mutation) => {
        const target = mutation.target instanceof frameWindow.Element ? mutation.target : mutation.target.parentElement;
        const group = target?.closest?.(".caption-group");
        if (group?.id) groupIds.add(group.id);
        else unmappedMutationCount += 1;
        if (target?.closest?.(planeSelectors.fill)) planeRoles.add("fill");
        if (target?.closest?.(planeSelectors.stroke)) planeRoles.add("stroke");
        if (target?.closest?.(planeSelectors.halo)) planeRoles.add("halo");
      });
      const ids = Array.from(groupIds);
      return {
        mutationCount: mutations.length,
        groupIds: ids,
        groupCount: ids.length,
        hiddenGroupIds: ids.filter((id) => id !== visibleId),
        planeRoles: Array.from(planeRoles).sort(),
        unmappedMutationCount,
      };
    };
    const wrap = (name, kind) => {
      const original = frameWindow[name];
      if (typeof original !== "function") throw new Error(`${name} is unavailable`);
      frameWindow[name] = function observedCaptionStyleCall(...args) {
        observer.takeRecords();
        const visibleBefore = visibleGroup();
        const started = frameWindow.performance.now();
        const result = original.apply(this, args);
        const durationMs = frameWindow.performance.now() - started;
        const visibleAfter = visibleGroup() || visibleBefore;
        const mutations = observer.takeRecords();
        calls.push({
          kind,
          durationMs,
          visibleGroupId: visibleAfter?.id || null,
          ...mutationSummary(mutations, visibleAfter?.id || visibleBefore?.id || null),
          alignment: planeAlignment(visibleAfter),
        });
        return result;
      };
    };
    wrap("__kbPatchCaptionInteraction", "patch");
    wrap("__kbApplyCaptionStyle", "full");
    window.__p2CaptionProbe = {
      calls,
      stop() {
        observer.disconnect();
        return { calls: calls.slice() };
      },
    };
  });

  const target = await page.$("[data-hf-transform-target]");
  const targetBox = await target?.boundingBox();
  if (!targetBox) throw new Error("Moveable target does not have a measurable bounding box");
  const startX = targetBox.x + targetBox.width / 2;
  const startY = targetBox.y + targetBox.height / 2;
  await page.mouse.move(startX, startY);
  await page.mouse.down();
  await page.evaluate(() => {
    const state = { active: true, intervals: [], last: null };
    window.__p2RafProbe = state;
    const sample = (timestamp) => {
      if (!state.active) return;
      if (state.last !== null) state.intervals.push(timestamp - state.last);
      state.last = timestamp;
      requestAnimationFrame(sample);
    };
    requestAnimationFrame(sample);
  });

  for (let index = 0; index < DRAG_FRAME_COUNT; index += 1) {
    const phase = index % 48;
    const offsetX = phase <= 24 ? phase : 48 - phase;
    const offsetY = Math.sin(index / 12 * Math.PI) * 7;
    await page.mouse.move(startX + offsetX, startY + offsetY);
    await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(resolve)));
  }
  // End away from the initial position so the onEnd full apply must propagate
  // a genuinely new style into all 240 hidden groups (and their cloned planes).
  await page.mouse.move(startX + 18, startY + 4);
  await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(resolve)));
  const rafIntervals = await page.evaluate(() => {
    window.__p2RafProbe.active = false;
    return window.__p2RafProbe.intervals.slice();
  });
  await page.mouse.up();
  await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => requestAnimationFrame(resolve)))));

  const probe = await page.evaluate(() => window.__p2CaptionProbe.stop());
  const harnessEvents = await page.evaluate(() => window.__p2PerformanceHarness.events.slice());
  await page.screenshot({ path: path.join(outputDir, "p2-caption-performance.png"), fullPage: true });

  const percentile = (values, value) => {
    if (!values.length) return null;
    const sorted = [...values].sort((left, right) => left - right);
    return sorted[Math.min(sorted.length - 1, Math.ceil(sorted.length * value) - 1)];
  };
  const stats = (values) => ({
    count: values.length,
    average: values.length ? values.reduce((sum, value) => sum + value, 0) / values.length : null,
    p95: percentile(values, 0.95),
    max: values.length ? Math.max(...values) : null,
  });
  const patchCalls = probe.calls.filter((call) => call.kind === "patch");
  const fullCalls = probe.calls.filter((call) => call.kind === "full");
  const patchDurations = patchCalls.map((call) => call.durationMs);
  const fullDurations = fullCalls.map((call) => call.durationMs);
  const totalRafMs = rafIntervals.reduce((sum, value) => sum + value, 0);
  const rafStats = stats(rafIntervals);
  // Browser timestamps are floating-point values. Ignore representation noise only;
  // the 1e-6 ms epsilon does not materially relax the 33.4 ms product gate.
  const longFrameCount = rafIntervals
    .filter((value) => value - LONG_FRAME_MS > TIMER_COMPARISON_EPSILON_MS)
    .length;
  const actualFps = totalRafMs > 0 ? rafIntervals.length * 1000 / totalRafMs : 0;
  const mutatedPatchPlaneRoles = Array.from(new Set(patchCalls.flatMap((call) => call.planeRoles))).sort();
  const patchHiddenGroupIds = Array.from(new Set(patchCalls.flatMap((call) => call.hiddenGroupIds))).sort();
  const patchVisibleGroupIds = Array.from(new Set(patchCalls.map((call) => call.visibleGroupId).filter(Boolean))).sort();
  const onEndFull = fullCalls.at(-1) || null;
  const alignments = probe.calls.map((call) => call.alignment).filter((value) => value && !value.missing);
  const maxRectDeltaPx = alignments.length ? Math.max(...alignments.map((value) => value.maxRectDeltaPx)) : Infinity;
  const maxTransformDelta = alignments.length ? Math.max(...alignments.map((value) => value.maxTransformDelta)) : Infinity;
  const commitEvents = harnessEvents.filter((event) => event.type === "commit");

  const checks = {
    exactly240ProductionGroups: initial.groupCount === CUE_COUNT,
    expectedSingleVisibleGroup: initial.visibleGroupIds.length === 1
      && initial.visibleGroupIds[0] === initial.expectedVisibleGroupId,
    visibleGroupHasThreePlanes: initial.planeCounts?.fill === 1
      && initial.planeCounts?.stroke === 1
      && initial.planeCounts?.halo === 1,
    atLeast120RafSamples: rafIntervals.length >= 120,
    noIntervalsOver33_4ms: longFrameCount === 0,
    actualFpsAtLeast50: actualFps >= 50,
    atLeast120IncrementalPatches: patchCalls.length >= 120,
    patchOnlyTouchesVisibleGroup: patchHiddenGroupIds.length === 0
      && patchVisibleGroupIds.length === 1
      && patchVisibleGroupIds[0] === initial.expectedVisibleGroupId,
    patchTouchesAllThreePlanes: ["fill", "halo", "stroke"].every((role) => mutatedPatchPlaneRoles.includes(role)),
    onEndRunsFullApply: Boolean(onEndFull),
    onEndTouchesAll240Groups: onEndFull?.groupCount === CUE_COUNT,
    onEndTouchesAllThreePlanes: ["fill", "halo", "stroke"].every((role) => onEndFull?.planeRoles?.includes(role)),
    exactlyOneMoveableCommit: commitEvents.length === 1,
    planeRectAlignmentWithin0_75px: maxRectDeltaPx <= ALIGNMENT_LIMIT_PX,
    planeTransformAlignmentWithin0_75: maxTransformDelta <= ALIGNMENT_LIMIT_PX,
    noBrowserErrors: errors.length === 0,
  };
  const report = {
    generatedAt: new Date().toISOString(),
    runtime: {
      executablePath,
      userAgent: await page.evaluate(() => navigator.userAgent),
      headless: true,
      gpuDisabled: true,
    },
    workload: {
      cueCount: CUE_COUNT,
      visibleCueIndex: CURRENT_CUE_INDEX,
      dragFrameTarget: DRAG_FRAME_COUNT,
      productionEditor: "HyperframesSubtitleEditorLayer",
      interactionKernel: "vanilla Moveable via TextLayerTransformKernel",
      incrementalEntry: "__kbPatchCaptionInteraction",
      fullEntry: "__kbApplyCaptionStyle",
    },
    initial,
    raf: {
      ...rafStats,
      longFrameThresholdMs: LONG_FRAME_MS,
      timerComparisonEpsilonMs: TIMER_COMPARISON_EPSILON_MS,
      intervalsOver33_4ms: longFrameCount,
      actualFps,
      intervalsMs: rafIntervals,
    },
    applyTimingMs: {
      patch: stats(patchDurations),
      full: stats(fullDurations),
    },
    mutationIsolation: {
      patchCallCount: patchCalls.length,
      patchVisibleGroupIds,
      patchHiddenGroupIds,
      patchMutatedPlaneRoles: mutatedPatchPlaneRoles,
      onEndFullCallCount: fullCalls.length,
      onEndGroupCount: onEndFull?.groupCount ?? null,
      onEndGroupIds: onEndFull?.groupIds ?? [],
      onEndMutatedPlaneRoles: onEndFull?.planeRoles ?? [],
      onEndMutationCount: onEndFull?.mutationCount ?? null,
    },
    alignment: {
      limitPx: ALIGNMENT_LIMIT_PX,
      maxRectDeltaPx,
      maxTransformDelta,
      final: onEndFull?.alignment ?? null,
    },
    calls: probe.calls,
    harnessEvents,
    errors,
    checks,
    ok: Object.values(checks).every(Boolean),
  };
  await fsp.writeFile(path.join(outputDir, "report.json"), `${JSON.stringify(report, null, 2)}\n`, "utf8");
  process.stdout.write(`${JSON.stringify({
    outputDir,
    raf: {
      count: report.raf.count,
      average: report.raf.average,
      p95: report.raf.p95,
      max: report.raf.max,
      intervalsOver33_4ms: report.raf.intervalsOver33_4ms,
      actualFps: report.raf.actualFps,
    },
    applyTimingMs: report.applyTimingMs,
    mutationIsolation: {
      patchCallCount: report.mutationIsolation.patchCallCount,
      patchVisibleGroupIds: report.mutationIsolation.patchVisibleGroupIds,
      patchHiddenGroupIds: report.mutationIsolation.patchHiddenGroupIds,
      patchMutatedPlaneRoles: report.mutationIsolation.patchMutatedPlaneRoles,
      onEndGroupCount: report.mutationIsolation.onEndGroupCount,
      onEndMutatedPlaneRoles: report.mutationIsolation.onEndMutatedPlaneRoles,
    },
    alignment: report.alignment,
    checks,
    ok: report.ok,
  }, null, 2)}\n`);
  if (!report.ok) process.exitCode = 1;
} finally {
  await browser?.close();
  await vite.close();
}
