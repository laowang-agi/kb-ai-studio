import fsp from "node:fs/promises";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

import puppeteer from "puppeteer-core";

const packageDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const repoRoot = path.resolve(packageDir, "..");
const frontendDir = path.join(repoRoot, "frontend-b");
const outputDir = path.resolve(
  process.env.HF_P2_INTERACTION_REPORT_DIR
    || path.join(repoRoot, ".tmp", "subtitle-cover-v2", "P2", "interaction"),
);
const executablePath = process.env.PUPPETEER_EXECUTABLE_PATH || process.env.CHROME_BIN;
if (!executablePath) throw new Error("Set PUPPETEER_EXECUTABLE_PATH or CHROME_BIN before running the P2 interaction smoke");
await fsp.mkdir(outputDir, { recursive: true });

process.chdir(frontendDir);
const viteModule = path.join(frontendDir, "node_modules", "vite", "dist", "node", "index.js");
const { createServer } = await import(pathToFileURL(viteModule).href);
const vite = await createServer({
  root: frontendDir,
  logLevel: "error",
  server: { host: "127.0.0.1", port: 0, strictPort: false },
});
await vite.listen();
const address = vite.httpServer.address();
if (!address || typeof address === "string") throw new Error("Vite acceptance server did not expose a TCP port");

const browser = await puppeteer.launch({
  executablePath,
  headless: true,
  defaultViewport: { width: 1200, height: 900, deviceScaleFactor: 1 },
  args: [
    "--no-sandbox",
    "--disable-dev-shm-usage",
    "--disable-gpu",
    "--font-render-hinting=none",
    "--force-color-profile=srgb",
  ],
});

const entries = ["workflow-subtitle", "template-subtitle", "cover"];
const cases = [];
const errors = [];
const page = await browser.newPage();
page.on("console", (message) => {
  if (message.type() === "error") errors.push(`console: ${message.text()}`);
});
page.on("pageerror", (error) => errors.push(`pageerror: ${error.message}`));

const settle = async () => {
  await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => requestAnimationFrame(resolve)))));
};
const selectorFor = (entry, suffix = "") => `[data-hf-p2-entry="${entry}"]${suffix}`;

function maxRectError(left, right) {
  if (!left || !right) return Number.POSITIVE_INFINITY;
  return Math.max(
    Math.abs(left.x - right.x),
    Math.abs(left.y - right.y),
    Math.abs(left.x + left.width - (right.x + right.width)),
    Math.abs(left.y + left.height - (right.y + right.height)),
  );
}

async function reset(entry) {
  await page.keyboard.up("Shift").catch(() => {});
  await page.evaluate((name) => window.__p2Harness.commands[name].reset(), entry);
  await settle();
}

async function readState(entry) {
  return page.evaluate((name) => {
    const section = document.querySelector(`[data-hf-p2-entry="${name}"]`);
    const output = section.querySelector(`[data-hf-p2-state="${name}"]`);
    const target = section.querySelector("[data-hf-transform-target]");
    const visible = section.querySelector(`[data-hf-p2-visible="${name}"]`);
    const canvas = section.querySelector(`[data-hf-p2-canvas="${name}"]`);
    const kernel = section.querySelector("[data-hf-transform-kernel]");
    const tooltip = section.querySelector("[data-hf-transform-tooltip]");
    const eastHandle = section.querySelector('.moveable-control[data-direction="e"]');
    const westHandle = section.querySelector('.moveable-control[data-direction="w"]');
    const rect = (node) => {
      if (!node) return null;
      const value = node.getBoundingClientRect();
      return { x: value.x, y: value.y, width: value.width, height: value.height };
    };
    const canvasRect = rect(canvas);
    const eastRect = rect(eastHandle);
    const westRect = rect(westHandle);
    const scale = Number(kernel.dataset.hfCanvasScale);
    const bounds = {
      x: Number(output.dataset.boundX),
      y: Number(output.dataset.boundY),
      width: Number(output.dataset.boundWidth),
      height: Number(output.dataset.boundHeight),
    };
    const expectedBoundsRect = {
      x: canvasRect.x + bounds.x * scale,
      y: canvasRect.y + bounds.y * scale,
      width: bounds.width * scale,
      height: bounds.height * scale,
    };
    const tooltipStyle = tooltip ? getComputedStyle(tooltip) : null;
    return {
      values: {
        position_x: Number(output.dataset.positionX),
        position_y: Number(output.dataset.positionY),
        angle: Number(output.dataset.angle),
        font_size: Number(output.dataset.fontSize),
        margin_lr: Number(output.dataset.marginLr),
      },
      bounds,
      canvasScale: scale,
      target: rect(target),
      visible: rect(visible),
      expectedBoundsRect,
      lineWidth: Number(kernel.dataset.hfLineWidth),
      lineHandleSpanPx: eastRect && westRect
        ? Math.abs((eastRect.x + eastRect.width / 2) - (westRect.x + westRect.width / 2))
        : null,
      tooltip: {
        exists: Boolean(tooltip),
        visible: tooltip?.dataset.hfTooltipVisible ?? null,
        kind: tooltip?.dataset.hfTooltipKind ?? null,
        value: tooltip?.dataset.hfTooltipValue ?? null,
        positionX: tooltip?.dataset.hfTooltipPositionX ?? null,
        positionY: tooltip?.dataset.hfTooltipPositionY ?? null,
        fontSize: tooltip?.dataset.hfTooltipFontSize ?? null,
        angle: tooltip?.dataset.hfTooltipAngle ?? null,
        lineWidth: tooltip?.dataset.hfTooltipLineWidth ?? null,
        text: tooltip?.textContent ?? null,
        pointerEvents: tooltipStyle?.pointerEvents ?? null,
        visibility: tooltipStyle?.visibility ?? null,
        rect: rect(tooltip),
      },
      events: window.__p2Harness.events.filter((event) => event.entry === name),
    };
  }, entry);
}

async function centerOf(selector) {
  return page.$eval(selector, (node) => {
    const value = node.getBoundingClientRect();
    return { x: value.x + value.width / 2, y: value.y + value.height / 2 };
  });
}

function geometryEvidence(state) {
  return {
    targetVsVisibleMaxErrorPx: maxRectError(state.target, state.visible),
    targetVsTrueBoundsMaxErrorPx: maxRectError(state.target, state.expectedBoundsRect),
  };
}

function keepsLegacyCleanVisual(state) {
  return state.tooltip.exists === false;
}

function endedCorrectly(state, commitKey) {
  const commit = state.events.findLast((event) => event.type === "commit");
  return {
    ok: keepsLegacyCleanVisual(state)
      && Object.keys(commit?.patch || {}).join(",") === commitKey
      && Object.entries(commit?.patch || {}).every(([key, value]) => state.values[key] === value),
    commit,
  };
}

async function screenshotInteraction(name) {
  await page.screenshot({ path: path.join(outputDir, `${name}-legacy-clean.png`), fullPage: true });
}

async function runDrag(entry) {
  await reset(entry);
  const start = await centerOf(`${selectorFor(entry)} [data-hf-transform-target]`);
  await page.mouse.move(start.x, start.y);
  await page.mouse.down();
  await page.mouse.move(start.x + 10, start.y + 6, { steps: 8 });
  await settle();
  const active = await readState(entry);
  if (entry === "workflow-subtitle") await screenshotInteraction("drag");
  await page.mouse.up();
  await settle();
  const ended = await readState(entry);
  const end = endedCorrectly(ended, "position_x,position_y");
  const geometry = geometryEvidence(active);
  cases.push({
    name: `${entry}-drag-with-legacy-clean-visual`,
    ok: Math.abs(active.values.position_x - 40) <= 1
      && Math.abs(active.values.position_y - 24) <= 1
      && keepsLegacyCleanVisual(active)
      && geometry.targetVsVisibleMaxErrorPx <= 0.75
      && geometry.targetVsTrueBoundsMaxErrorPx <= 0.75
      && end.ok,
    screenDeltaPx: { x: 10, y: 6 },
    expectedDesignDelta: { x: 40, y: 24 },
    actualValues: active.values,
    tooltip: active.tooltip,
    geometry,
    endedTooltip: ended.tooltip,
    commit: end.commit,
  });
}

async function runCornerResize(entry) {
  await reset(entry);
  const start = await centerOf(`${selectorFor(entry)} .moveable-control[data-direction="se"]`);
  await page.mouse.move(start.x, start.y);
  await page.mouse.down();
  await page.mouse.move(start.x + 12, start.y + 12, { steps: 8 });
  await settle();
  const active = await readState(entry);
  if (entry === "workflow-subtitle") await screenshotInteraction("font-size");
  await page.mouse.up();
  await settle();
  const ended = await readState(entry);
  const end = endedCorrectly(ended, "font_size");
  const geometry = geometryEvidence(active);
  cases.push({
    name: `${entry}-corner-resize-with-legacy-clean-visual`,
    ok: active.values.font_size > 60
      && Number.isInteger(active.values.font_size)
      && keepsLegacyCleanVisual(active)
      && geometry.targetVsVisibleMaxErrorPx <= 0.75
      && geometry.targetVsTrueBoundsMaxErrorPx <= 0.75
      && end.ok,
    initialFontSize: 60,
    actualFontSize: active.values.font_size,
    tooltip: active.tooltip,
    geometry,
    endedTooltip: ended.tooltip,
    commit: end.commit,
  });
}

async function runSideResize(entry) {
  await reset(entry);
  const start = await centerOf(`${selectorFor(entry)} .moveable-control[data-direction="e"]`);
  await page.mouse.move(start.x, start.y);
  await page.mouse.down();
  await page.mouse.move(start.x + 10, start.y, { steps: 8 });
  await settle();
  const active = await readState(entry);
  if (entry === "workflow-subtitle") await screenshotInteraction("line-width");
  await page.mouse.up();
  await settle();
  const ended = await readState(entry);
  const end = endedCorrectly(ended, "margin_lr");
  const geometry = geometryEvidence(active);
  const lineHandleSpanErrorPx = Math.abs(active.lineHandleSpanPx - active.lineWidth * active.canvasScale);
  cases.push({
    name: `${entry}-side-resize-with-legacy-clean-visual`,
    ok: Math.abs(active.values.margin_lr - 176) <= 1
      && keepsLegacyCleanVisual(active)
      && lineHandleSpanErrorPx <= 0.75
      && geometry.targetVsVisibleMaxErrorPx <= 0.75
      && geometry.targetVsTrueBoundsMaxErrorPx <= 0.75
      && end.ok,
    initialMarginLr: 216,
    actualMarginLr: active.values.margin_lr,
    actualLineWidth: active.lineWidth,
    lineHandleSpanPx: active.lineHandleSpanPx,
    lineHandleSpanErrorPx,
    tooltip: active.tooltip,
    geometry,
    endedTooltip: ended.tooltip,
    commit: end.commit,
  });
}

async function runRotate(entry) {
  await reset(entry);
  const pointerGeometry = await page.evaluate((name) => {
    const section = document.querySelector(`[data-hf-p2-entry="${name}"]`);
    const targetRect = section.querySelector("[data-hf-transform-target]").getBoundingClientRect();
    const handleRect = section.querySelector(".moveable-rotation-control").getBoundingClientRect();
    return {
      center: { x: targetRect.x + targetRect.width / 2, y: targetRect.y + targetRect.height / 2 },
      start: { x: handleRect.x + handleRect.width / 2, y: handleRect.y + handleRect.height / 2 },
    };
  }, entry);
  const radius = Math.hypot(pointerGeometry.start.x - pointerGeometry.center.x, pointerGeometry.start.y - pointerGeometry.center.y);
  const startAngle = Math.atan2(pointerGeometry.start.y - pointerGeometry.center.y, pointerGeometry.start.x - pointerGeometry.center.x);
  const expectedAngle = 35;
  const endAngle = startAngle + expectedAngle * Math.PI / 180;
  await page.mouse.move(pointerGeometry.start.x, pointerGeometry.start.y);
  await page.mouse.down();
  await page.mouse.move(
    pointerGeometry.center.x + Math.cos(endAngle) * radius,
    pointerGeometry.center.y + Math.sin(endAngle) * radius,
    { steps: 10 },
  );
  await settle();
  const active = await readState(entry);
  if (entry === "workflow-subtitle") await screenshotInteraction("angle");
  await page.mouse.up();
  await settle();
  const ended = await readState(entry);
  const end = endedCorrectly(ended, "angle");
  const geometry = geometryEvidence(active);
  cases.push({
    name: `${entry}-rotate-with-legacy-clean-visual`,
    ok: Math.abs(active.values.angle - expectedAngle) <= 1
      && keepsLegacyCleanVisual(active)
      && geometry.targetVsVisibleMaxErrorPx <= 0.75
      && geometry.targetVsTrueBoundsMaxErrorPx <= 0.75
      && end.ok,
    expectedAngle,
    actualAngle: active.values.angle,
    tooltip: active.tooltip,
    geometry,
    endedTooltip: ended.tooltip,
    commit: end.commit,
  });
}

async function runEscape(entry) {
  await reset(entry);
  const before = await readState(entry);
  const start = await centerOf(`${selectorFor(entry)} [data-hf-transform-target]`);
  await page.mouse.move(start.x, start.y);
  await page.mouse.down();
  await page.mouse.move(start.x + 10, start.y + 6, { steps: 8 });
  await settle();
  const active = await readState(entry);
  await page.keyboard.press("Escape");
  await page.mouse.up();
  await settle();
  const ended = await readState(entry);
  cases.push({
    name: `${entry}-escape-restores-with-legacy-clean-visual`,
    ok: keepsLegacyCleanVisual(active)
      && keepsLegacyCleanVisual(ended)
      && ended.values.position_x === before.values.position_x
      && ended.values.position_y === before.values.position_y
      && ended.events.filter((event) => event.type === "cancel").length === 1
      && ended.events.filter((event) => event.type === "commit").length === 0,
    activeTooltip: active.tooltip,
    endedTooltip: ended.tooltip,
    beforeValues: before.values,
    endedValues: ended.values,
    cancelCount: ended.events.filter((event) => event.type === "cancel").length,
    commitCount: ended.events.filter((event) => event.type === "commit").length,
  });
}

try {
  await page.goto(`http://127.0.0.1:${address.port}/scripts/fixtures/p2-interaction-harness.html`, { waitUntil: "networkidle0" });
  await page.waitForFunction(() => document.querySelectorAll("[data-hf-transform-kernel]").length === 3);
  await settle();
  for (const entry of entries) {
    await runDrag(entry);
    await runCornerResize(entry);
    await runSideResize(entry);
    await runRotate(entry);
    await runEscape(entry);
  }
  await page.screenshot({ path: path.join(outputDir, "p2-legacy-clean-final.png"), fullPage: true });
} finally {
  await browser.close();
  await vite.close();
}

const failedCases = cases.filter((item) => !item.ok);
const report = {
  ok: failedCases.length === 0 && errors.length === 0,
  errors,
  summary: {
    passed: cases.length - failedCases.length,
    failed: failedCases.length,
    total: cases.length,
    entries,
    canvasScale: 0.25,
    boundsThresholdPx: 0.75,
  },
  coverage: {
    scope: "P2 interaction values with the pre-P1 clean visual shell",
    actualChromePointerEvents: true,
    actualVanillaMoveable: true,
    interactions: ["drag", "corner-resize", "side-resize", "rotate"],
    legacyVisualTooltipAbsent: true,
    endAndEscapeCleanup: true,
    numericAlignment: ["style", "DOM", "true-bounds", "commit"],
  },
  cases,
  outputDir,
};
await fsp.writeFile(path.join(outputDir, "report.json"), `${JSON.stringify(report, null, 2)}\n`, "utf8");
console.log(JSON.stringify(report, null, 2));
if (!report.ok) {
  throw new Error(`P2 interaction smoke failed: ${failedCases.map((item) => item.name).join(", ") || errors.join("; ")}`);
}
