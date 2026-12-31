import fsp from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

import puppeteer from "puppeteer-core";

import { buildCaptionCompositionHtml } from "../src/captionComposition.mjs";
import { buildCoverCompositionHtml } from "../src/coverComposition.mjs";

const packageDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const repoRoot = path.resolve(packageDir, "..");
const frontendDir = path.join(repoRoot, "frontend-b");
const gsapPath = path.join(packageDir, "node_modules", "gsap", "dist", "gsap.min.js");
const executablePath = process.env.PUPPETEER_EXECUTABLE_PATH || process.env.CHROME_BIN;
const outputDir = path.resolve(
  process.env.HF_P1_INTERACTION_REPORT_DIR
    || await fsp.mkdtemp(path.join(os.tmpdir(), "kb-p1-interaction-")),
);
if (!executablePath) throw new Error("Set PUPPETEER_EXECUTABLE_PATH or CHROME_BIN before running the P1 interaction smoke");
await fsp.mkdir(outputDir, { recursive: true });
const inlineGsapCode = await fsp.readFile(gsapPath, "utf8");
const selectionStyle = {
  font_name: "Arial",
  font_size: 96,
  margin_bottom: 0,
  margin_lr: 216,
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
  title_font_size: 84,
  title_font_color: "#facc15",
  title_stroke_color: "#111111",
  title_stroke_width: 4,
  title_bold: true,
  title_align: "middle-center",
  title_position_x: 0,
  title_position_y: 0,
  title_angle: 0,
  title_start_time: 0,
  title_duration: 3,
  title_animation: "none",
};
const selectionCaptionHtml = buildCaptionCompositionHtml({
  width: 1080,
  height: 1920,
  duration: 3,
  displayCues: [{ text: "主字幕重叠测试", start: 0, end: 3 }],
  asrWords: Array.from("主字幕重叠测试").map((text, index) => ({
    text,
    start: index * 0.12,
    end: index * 0.12 + 0.18,
  })),
  style: selectionStyle,
  titleText: "标题重叠",
  inlineGsapCode,
});
const coverStyle = {
  image_blur_strength: 0,
  font: "arial",
  font_size: 80,
  bottom_margin: 960,
  left_margin: 0,
  align: "middle-center",
  angle: 0,
  letter_spacing: 2,
  is_vertical: false,
  position_x: 0,
  position_y: 0,
  font_color: "#ffd200",
  stroke_color: "#000000",
  stroke_width: 3,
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
const selectionCoverHtml = buildCoverCompositionHtml({
  width: 1080,
  height: 1920,
  baseImageSrc: "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=",
  titleText: "这是一个用于封面行宽交互验收的很长标题文字必须自动换行并占满可用宽度",
  overlayText: true,
  style: coverStyle,
  inlineGsapCode,
});
process.chdir(frontendDir);

const viteModule = path.join(frontendDir, "node_modules", "vite", "dist", "node", "index.js");
const { createServer } = await import(pathToFileURL(viteModule).href);
const vite = await createServer({
  root: frontendDir,
  logLevel: "error",
  define: {
    __P1_CAPTION_HTML__: JSON.stringify(selectionCaptionHtml),
    __P1_COVER_HTML__: JSON.stringify(selectionCoverHtml),
  },
  server: { host: "127.0.0.1", port: 0, strictPort: false },
});
await vite.listen();
const address = vite.httpServer.address();
if (!address || typeof address === "string") throw new Error("Vite acceptance server did not expose a TCP port");

const browser = await puppeteer.launch({
  executablePath,
  headless: true,
  defaultViewport: { width: 1024, height: 720, deviceScaleFactor: 1 },
  args: [
    "--no-sandbox",
    "--disable-dev-shm-usage",
    "--disable-gpu",
    "--font-render-hinting=none",
    "--force-color-profile=srgb",
  ],
});

const entries = ["workflow-subtitle", "template-subtitle", "cover"];
const realCoverOnly = process.env.HF_P1_REAL_COVER_ONLY === "1";
const errors = [];
const cases = [];
const page = await browser.newPage();
page.on("console", (message) => {
  if (message.type() === "error") errors.push(`console: ${message.text()}`);
});
page.on("pageerror", (error) => errors.push(`pageerror: ${error.message}`));

const settle = async () => {
  // The kernel intentionally reconciles Moveable on the second frame after
  // interaction end. Wait one additional frame so the assertion cannot race
  // a callback registered later in the same second-frame queue.
  await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => requestAnimationFrame(resolve)))));
};

const selectorFor = (entry, suffix = "") => `[data-hf-harness-entry="${entry}"]${suffix}`;

async function reset(entry) {
  await page.$eval(selectorFor(entry), (node) => node.scrollIntoView({ block: "center", inline: "nearest" }));
  await page.evaluate((name) => {
    window.__p1Harness.events.length = 0;
    window.__p1Harness.commands[name].reset();
  }, entry);
  await settle();
}

async function clearEvents() {
  await page.evaluate(() => { window.__p1Harness.events.length = 0; });
}

async function readState(entry) {
  return page.evaluate((name) => {
    const section = document.querySelector(`[data-hf-harness-entry="${name}"]`);
    const output = section.querySelector(`[data-hf-style-state="${name}"]`);
    const target = section.querySelector("[data-hf-transform-target]");
    const canvas = section.querySelector("[data-hf-harness-canvas]");
    const visible = section.querySelector(`[data-hf-visible-layer="${name}"]`);
    const control = section.querySelector(".moveable-control-box");
    const handle = section.querySelector('.moveable-control[data-direction="se"]');
    const eastHandle = section.querySelector('.moveable-control[data-direction="e"]');
    const westHandle = section.querySelector('.moveable-control[data-direction="w"]');
    const rotationHandle = section.querySelector(".moveable-rotation-control");
    const rect = (node) => {
      if (!node) return null;
      const value = node.getBoundingClientRect();
      return { x: value.x, y: value.y, width: value.width, height: value.height };
    };
    const handleStyle = (node) => {
      if (!node) return null;
      const computed = getComputedStyle(node);
      return {
        rect: rect(node),
        inlineStyle: node.getAttribute("style"),
        left: computed.left,
        top: computed.top,
        marginLeft: computed.marginLeft,
        marginTop: computed.marginTop,
        transform: computed.transform,
        translate: computed.translate,
      };
    };
    const transform = target ? getComputedStyle(target).transform : "none";
    const matrix = transform === "none" ? null : new DOMMatrixReadOnly(transform);
    const hitAt = (node) => {
      const value = node?.getBoundingClientRect();
      if (!value) return null;
      const hit = document.elementFromPoint(value.x + value.width / 2, value.y + value.height / 2);
      return hit ? { tag: hit.tagName, className: String(hit.className || ""), direction: hit.getAttribute("data-direction") } : null;
    };
    return {
      values: {
        position_x: Number(output.dataset.positionX),
        position_y: Number(output.dataset.positionY),
        angle: Number(output.dataset.angle),
        font_size: Number(output.dataset.fontSize),
        margin_lr: output.dataset.marginLr === "" ? null : Number(output.dataset.marginLr),
      },
      activeLayer: output.dataset.activeLayer,
      canvasScale: Number(section.querySelector("[data-hf-transform-kernel]")?.dataset.hfCanvasScale),
      canvas: rect(canvas),
      canvasComputed: canvas ? {
        width: getComputedStyle(canvas).width,
        height: getComputedStyle(canvas).height,
        transform: getComputedStyle(canvas).transform,
      } : null,
      target: rect(target),
      targetCenterHit: hitAt(target),
      targetCenterHit: hitAt(target),
      visible: rect(visible),
      control: rect(control),
      southeastHandle: rect(handle),
      southeastHandleHit: hitAt(handle),
      eastHandle: rect(eastHandle),
      westHandle: rect(westHandle),
      rotationHandle: rect(rotationHandle),
      rotationHandleHit: hitAt(rotationHandle),
      targetTransform: transform,
      targetTransformScale: matrix ? Math.hypot(matrix.a, matrix.b) : 1,
      controlCount: section.querySelectorAll(".moveable-control-box").length,
      events: window.__p1Harness.events.filter((event) => event.entry === name),
    };
  }, entry);
}

async function resetSelection(entry) {
  await page.evaluate((name) => {
    window.__p1Harness.events.length = 0;
    window.__p1Harness.selection.setEntry(name);
  }, entry);
  await page.waitForFunction((name) => {
    const output = document.querySelector("[data-hf-selection-state]");
    const root = document.querySelector("[data-hf-caption-editor-layer]");
    return output?.dataset.entry === name
      && output?.dataset.ready === "true"
      && root?.dataset.hfSelectedLayer === "main";
  }, { timeout: 15000 }, entry);
  await page.$eval("[data-hf-selection-harness]", (node) => node.scrollIntoView({ block: "center", inline: "nearest" }));
  await settle();
}

async function waitForSelection(layer) {
  try {
    await page.waitForFunction((name) => document.querySelector("[data-hf-caption-editor-layer]")?.dataset.hfSelectedLayer === name,
      { timeout: 5000 }, layer);
  } catch (error) {
    const state = await readSelectionState();
    throw new Error(`selection did not become ${layer}: ${JSON.stringify(state)}`);
  }
  await settle();
}

async function readSelectionState() {
  return page.evaluate(() => {
    const section = document.querySelector("[data-hf-selection-harness]");
    const root = section.querySelector("[data-hf-caption-editor-layer]");
    const output = section.querySelector("[data-hf-selection-state]");
    const player = root.querySelector("hyperframes-player");
    const frameWindow = player?.iframeElement?.contentWindow;
    const hfBounds = frameWindow?.__kbGetCaptionBounds?.() ?? null;
    const kernel = root.querySelector("[data-hf-transform-kernel]");
    const rect = (node) => {
      if (!node) return null;
      const value = node.getBoundingClientRect();
      return { x: value.x, y: value.y, width: value.width, height: value.height };
    };
    const handleStyle = (node) => {
      if (!node) return null;
      const computed = getComputedStyle(node);
      return {
        rect: rect(node),
        inlineStyle: node.getAttribute("style"),
        left: computed.left,
        top: computed.top,
        marginLeft: computed.marginLeft,
        marginTop: computed.marginTop,
        transform: computed.transform,
        translate: computed.translate,
      };
    };
    const rootRect = rect(root);
    const toScreen = (bounds) => bounds && rootRect ? {
      x: rootRect.x + bounds.x / 1080 * rootRect.width,
      y: rootRect.y + bounds.y / 1920 * rootRect.height,
      width: bounds.width / 1080 * rootRect.width,
      height: bounds.height / 1920 * rootRect.height,
    } : null;
    const main = toScreen(hfBounds?.main);
    const title = toScreen(hfBounds?.title);
    const overlap = main && title ? {
      left: Math.max(main.x, title.x),
      top: Math.max(main.y, title.y),
      right: Math.min(main.x + main.width, title.x + title.width),
      bottom: Math.min(main.y + main.height, title.y + title.height),
    } : null;
    const target = root.querySelector("[data-hf-transform-target]");
    const lineRects = Array.from(root.querySelectorAll(".moveable-line")).map((node) => ({
      className: String(node.className || ""),
      rect: rect(node),
    }));
    const outlineLines = lineRects.filter((item) => !item.className.includes("moveable-rotation-line") && item.rect);
    const controlOutline = outlineLines.length ? {
      x: Math.min(...outlineLines.map((item) => item.rect.x)),
      y: Math.min(...outlineLines.map((item) => item.rect.y)),
      width: Math.max(...outlineLines.map((item) => item.rect.x + item.rect.width)) - Math.min(...outlineLines.map((item) => item.rect.x)),
      height: Math.max(...outlineLines.map((item) => item.rect.y + item.rect.height)) - Math.min(...outlineLines.map((item) => item.rect.y)),
    } : null;
    const parseOffset = (value) => {
      const [x, y] = String(value || "0,0").split(",").map(Number);
      return { x, y };
    };
    const kernelDebug = kernel ? {
      activeLayer: kernel.dataset.hfActiveLayer ?? null,
      marginLr: Number(kernel.dataset.hfMarginLr),
      lineWidth: Number(kernel.dataset.hfLineWidth),
      westOffset: parseOffset(kernel.dataset.hfLineWestOffset),
      eastOffset: parseOffset(kernel.dataset.hfLineEastOffset),
    } : null;
    const mainBounds = hfBounds?.main;
    const expectedSideBoundaryX = (direction) => {
      if (!rootRect || !mainBounds || !kernelDebug) return null;
      const percentage = direction === "w" ? mainBounds.xShiftPercent : mainBounds.xShiftPercent + 100;
      return rootRect.x + (mainBounds.anchorX + kernelDebug.lineWidth * percentage / 100) / 1080 * rootRect.width;
    };
    const eastStyle = handleStyle(root.querySelector('.moveable-control[data-direction="e"]'));
    const westStyle = handleStyle(root.querySelector('.moveable-control[data-direction="w"]'));
    const sideBoundaryError = (direction, handle) => {
      const expectedX = expectedSideBoundaryX(direction);
      if (expectedX == null || !handle?.rect) return null;
      return Math.abs(handle.rect.x + handle.rect.width / 2 - expectedX);
    };
    return {
      entry: output.dataset.entry,
      ready: output.dataset.ready === "true",
      activeLayer: output.dataset.activeLayer,
      selectedLayer: root.dataset.hfSelectedLayer,
      selectedLayerReported: output.dataset.selectedLayer,
      style: {
        position_x: Number(output.dataset.positionX),
        position_y: Number(output.dataset.positionY),
        title_position_x: Number(output.dataset.titlePositionX),
        title_position_y: Number(output.dataset.titlePositionY),
        margin_lr: Number(output.dataset.marginLr),
        font_size: Number(output.dataset.fontSize),
      },
      root: rootRect,
      kernelDebug,
      activeElementIsRoot: document.activeElement === root,
      hfBounds,
      hfScreenBounds: { main, title },
      overlap,
      target: rect(target),
      targetLayer: target?.dataset.hfSelectedLayer ?? null,
      controlCount: root.querySelectorAll(".moveable-control-box").length,
      hitProxyLayers: Array.from(root.querySelectorAll("[data-hf-caption-hit-layer]")).map((node) => node.dataset.hfCaptionHitLayer),
      sideHandles: {
        e: eastStyle,
        w: westStyle,
      },
      sideBoundaryErrors: {
        e: sideBoundaryError("e", eastStyle),
        w: sideBoundaryError("w", westStyle),
      },
      lineRects,
      controlOutline,
      events: window.__p1Harness.events.filter((event) => event.entry === `selection-${output.dataset.entry}`),
    };
  });
}

async function dragSelectedLayer(dx, dy) {
  const selector = "[data-hf-selection-harness] [data-hf-transform-target]";
  const rect = await page.$eval(selector, (node) => {
    const value = node.getBoundingClientRect();
    return { x: value.x, y: value.y, width: value.width, height: value.height };
  });
  const start = { x: rect.x + rect.width / 2, y: rect.y + rect.height / 2 };
  await page.mouse.move(start.x, start.y);
  await page.mouse.down();
  await page.mouse.move(start.x + dx / 2, start.y + dy / 2, { steps: 3 });
  await settle();
  const mid = await readSelectionState();
  await page.mouse.move(start.x + dx, start.y + dy, { steps: 3 });
  await page.mouse.up();
  await settle();
  const after = await readSelectionState();
  return { start, pointerEnd: { x: start.x + dx, y: start.y + dy }, mid, after };
}

async function resetCanonicalVariant(id) {
  await page.$eval(`[data-hf-canonical-variant="${id}"] .canonical-canvas`, (node) => node.scrollIntoView({ block: "center", inline: "center" }));
  await page.evaluate((name) => {
    window.__p1Harness.events.length = 0;
    window.__p1Harness.variants[name].reset();
  }, id);
  await settle();
}

async function readCanonicalVariant(id) {
  return page.evaluate((name) => {
    const section = document.querySelector(`[data-hf-canonical-variant="${name}"]`);
    const output = section.querySelector(`[data-hf-canonical-state="${name}"]`);
    const rect = (node) => {
      if (!node) return null;
      const value = node.getBoundingClientRect();
      return { x: value.x, y: value.y, width: value.width, height: value.height };
    };
    return {
      position_x: Number(output.dataset.positionX),
      position_y: Number(output.dataset.positionY),
      margin_lr: Number(output.dataset.marginLr),
      font_size: Number(output.dataset.fontSize),
      canvasScale: Number(section.querySelector("[data-hf-transform-kernel]")?.dataset.hfCanvasScale),
      canvas: rect(section.querySelector(".canonical-canvas")),
      target: rect(section.querySelector("[data-hf-transform-target]")),
      eastHandle: rect(section.querySelector('.moveable-control[data-direction="e"]')),
      westHandle: rect(section.querySelector('.moveable-control[data-direction="w"]')),
      events: window.__p1Harness.events.filter((event) => event.entry === name),
    };
  }, id);
}

async function resetCoverOwner() {
  await page.$eval("[data-hf-cover-owner-harness]", (node) => node.scrollIntoView({ block: "center", inline: "nearest" }));
  await page.evaluate(() => {
    window.__p1Harness.events.length = 0;
    window.__p1Harness.coverOwner.reset();
  });
  await page.waitForFunction(() => document.querySelector("[data-hf-cover-owner-state]")?.dataset.ready === "true"
    && document.querySelectorAll("[data-hf-cover-owner-harness] .moveable-control-box").length === 1,
  { timeout: 15000 });
  await settle();
}

async function readCoverOwnerState() {
  return page.evaluate(() => {
    const section = document.querySelector("[data-hf-cover-owner-harness]");
    const root = section.querySelector("[data-hf-cover-editor-canvas]");
    const output = section.querySelector("[data-hf-cover-owner-state]");
    const player = root.querySelector("hyperframes-player");
    const hfBounds = player?.iframeElement?.contentWindow?.__kbGetCoverBounds?.() ?? null;
    const kernel = root.querySelector("[data-hf-transform-kernel]");
    const rect = (node) => {
      if (!node) return null;
      const value = node.getBoundingClientRect();
      return { x: value.x, y: value.y, width: value.width, height: value.height };
    };
    const handleStyle = (node) => {
      if (!node) return null;
      const computed = getComputedStyle(node);
      return {
        rect: rect(node),
        inlineStyle: node.getAttribute("style"),
        left: computed.left,
        top: computed.top,
        marginLeft: computed.marginLeft,
        marginTop: computed.marginTop,
        transform: computed.transform,
        translate: computed.translate,
      };
    };
    const hitAt = (node) => {
      const value = node?.getBoundingClientRect();
      if (!value) return null;
      const hit = document.elementFromPoint(value.x + value.width / 2, value.y + value.height / 2);
      const computed = getComputedStyle(node);
      return hit ? {
        tag: hit.tagName,
        className: String(hit.className || ""),
        direction: hit.getAttribute("data-direction"),
        visibility: computed.visibility,
        pointerEvents: computed.pointerEvents,
      } : null;
    };
    const rootRect = rect(root);
    const hfScreenBounds = hfBounds && rootRect ? {
      x: rootRect.x + hfBounds.x / 1080 * rootRect.width,
      y: rootRect.y + hfBounds.y / 1920 * rootRect.height,
      width: hfBounds.width / 1080 * rootRect.width,
      height: hfBounds.height / 1920 * rootRect.height,
    } : null;
    const lineRects = Array.from(root.querySelectorAll(".moveable-line")).map((node) => ({
      className: String(node.className || ""),
      rect: rect(node),
    }));
    const outlineLines = lineRects.filter((item) => !item.className.includes("moveable-rotation-line") && item.rect);
    const controlOutline = outlineLines.length ? {
      x: Math.min(...outlineLines.map((item) => item.rect.x)),
      y: Math.min(...outlineLines.map((item) => item.rect.y)),
      width: Math.max(...outlineLines.map((item) => item.rect.x + item.rect.width)) - Math.min(...outlineLines.map((item) => item.rect.x)),
      height: Math.max(...outlineLines.map((item) => item.rect.y + item.rect.height)) - Math.min(...outlineLines.map((item) => item.rect.y)),
    } : null;
    const target = root.querySelector("[data-hf-transform-target]");
    const transform = target ? getComputedStyle(target).transform : "none";
    const matrix = transform === "none" ? null : new DOMMatrixReadOnly(transform);
    const parseOffset = (value) => {
      const [x, y] = String(value || "0,0").split(",").map(Number);
      return { x, y };
    };
    const kernelDebug = kernel ? {
      activeLayer: kernel.dataset.hfActiveLayer ?? null,
      marginLr: Number(kernel.dataset.hfMarginLr),
      lineWidth: Number(kernel.dataset.hfLineWidth),
      westOffset: parseOffset(kernel.dataset.hfLineWestOffset),
      eastOffset: parseOffset(kernel.dataset.hfLineEastOffset),
    } : null;
    const expectedSideBoundaryX = (direction) => {
      if (!rootRect || !hfBounds || !kernelDebug) return null;
      const percentage = direction === "w" ? hfBounds.xShiftPercent : hfBounds.xShiftPercent + 100;
      return rootRect.x + (hfBounds.anchorX + kernelDebug.lineWidth * percentage / 100) / 1080 * rootRect.width;
    };
    const sideBoundaryError = (direction, handle) => {
      const expectedX = expectedSideBoundaryX(direction);
      if (expectedX == null || !handle?.rect) return null;
      return Math.abs(handle.rect.x + handle.rect.width / 2 - expectedX);
    };
    const eastStyle = handleStyle(root.querySelector('.moveable-control[data-direction="e"]'));
    const westStyle = handleStyle(root.querySelector('.moveable-control[data-direction="w"]'));
    return {
      style: {
        position_x: Number(output.dataset.positionX),
        position_y: Number(output.dataset.positionY),
        bottom_margin: Number(output.dataset.bottomMargin),
        left_margin: Number(output.dataset.leftMargin),
        font_size: Number(output.dataset.fontSize),
        angle: Number(output.dataset.angle),
      },
      root: rootRect,
      canvasScale: Number(kernel?.dataset.hfCanvasScale),
      kernelDebug,
      hfBounds,
      hfScreenBounds,
      target: rect(target),
      controlOutline,
      controlCount: root.querySelectorAll(".moveable-control-box").length,
      southeastHandle: rect(root.querySelector('.moveable-control[data-direction="se"]')),
      southeastHandleHit: hitAt(root.querySelector('.moveable-control[data-direction="se"]')),
      eastHandle: rect(root.querySelector('.moveable-control[data-direction="e"]')),
      eastHandleHit: hitAt(root.querySelector('.moveable-control[data-direction="e"]')),
      westHandle: rect(root.querySelector('.moveable-control[data-direction="w"]')),
      westHandleHit: hitAt(root.querySelector('.moveable-control[data-direction="w"]')),
      sideHandleStyles: {
        e: eastStyle,
        w: westStyle,
      },
      sideBoundaryErrors: {
        e: sideBoundaryError("e", eastStyle),
        w: sideBoundaryError("w", westStyle),
      },
      rotationHandle: rect(root.querySelector(".moveable-rotation-control")),
      targetTransform: transform,
      targetTransformScale: matrix ? Math.hypot(matrix.a, matrix.b) : 1,
      events: window.__p1Harness.events.filter((event) => event.entry === "cover-owner"),
    };
  });
}

function maxRectError(left, right) {
  if (!left || !right) return Number.POSITIVE_INFINITY;
  return Math.max(...["x", "y", "width", "height"].map((key) => Math.abs(left[key] - right[key])));
}

function maxEdgeError(left, right) {
  if (!left || !right) return Number.POSITIVE_INFINITY;
  return Math.max(
    Math.abs(left.x - right.x),
    Math.abs(left.y - right.y),
    Math.abs(left.x + left.width - (right.x + right.width)),
    Math.abs(left.y + left.height - (right.y + right.height)),
  );
}

async function pointerDrag(selector, dx, dy, options = {}) {
  const rect = await page.$eval(selector, (node) => {
    const value = node.getBoundingClientRect();
    return { x: value.x, y: value.y, width: value.width, height: value.height };
  });
  const start = { x: rect.x + rect.width / 2, y: rect.y + rect.height / 2 };
  await page.mouse.move(start.x, start.y);
  if (options.shift) await page.keyboard.down("Shift");
  await page.mouse.down();
  await page.mouse.move(start.x + dx, start.y + dy, { steps: options.steps || 6 });
  await page.mouse.up();
  if (options.shift) await page.keyboard.up("Shift");
  await settle();
  return { rect, start };
}

async function pointerDragWithSnapProbe(selector, dx, dy, rootSelector, screenshotName = "") {
  const rect = await page.$eval(selector, (node) => {
    const value = node.getBoundingClientRect();
    return { x: value.x, y: value.y, width: value.width, height: value.height };
  });
  const start = { x: rect.x + rect.width / 2, y: rect.y + rect.height / 2 };
  const pointerEnd = { x: start.x + dx, y: start.y + dy };
  await page.mouse.move(start.x, start.y);
  await page.mouse.down();
  await page.mouse.move(pointerEnd.x, pointerEnd.y, { steps: 8 });
  await settle();
  const probe = await page.$eval(rootSelector, (root) => {
    const rectOf = (node) => {
      if (!node) return null;
      const value = node.getBoundingClientRect();
      return { x: value.x, y: value.y, width: value.width, height: value.height };
    };
    const nodes = Array.from(root.querySelectorAll('[class*="moveable-guideline"], .moveable-size-value'))
      .map((node) => {
        const computed = getComputedStyle(node);
        const rect = rectOf(node);
        const className = String(node.className || "");
        const text = String(node.textContent || "").trim();
        return {
          className,
          text,
          rect,
          display: computed.display,
          visibility: computed.visibility,
          opacity: Number(computed.opacity || 1),
          visible: computed.display !== "none"
            && computed.visibility !== "hidden"
            && Number(computed.opacity || 1) > 0
            && Boolean(text || rect?.width || rect?.height),
        };
      });
    const visible = nodes.filter((node) => node.visible);
    return {
      canvas: rectOf(root.querySelector("[data-hf-harness-canvas]")),
      target: rectOf(root.querySelector("[data-hf-transform-target]")),
      elementGuideline: rectOf(root.querySelector("[data-hf-visible-element-guideline]")),
      guidelines: visible.filter((node) => node.className.split(/\s+/).includes("moveable-guideline")),
      digits: visible.filter((node) => node.className.split(/\s+/).includes("moveable-size-value")),
      allVisibleSnapDom: visible,
    };
  });
  if (screenshotName) {
    const clip = await page.$eval(rootSelector, (root) => {
      const value = root.getBoundingClientRect();
      const x = Math.max(0, value.x - 16);
      const y = Math.max(0, value.y - 16);
      return {
        x,
        y,
        width: Math.min(window.innerWidth - x, value.width + 32),
        height: Math.min(window.innerHeight - y, value.height + 32),
      };
    });
    await page.screenshot({ path: path.join(outputDir, screenshotName), clip });
  }
  await page.mouse.up();
  await settle();
  return { rect, start, pointerEnd, probe };
}

function closestSnapLineError(probe, orientation, expectedCoordinate) {
  const coordinates = (probe?.guidelines || [])
    .filter((line) => line.className.split(/\s+/).includes(`moveable-${orientation}`) && line.rect)
    .map((line) => orientation === "vertical"
      ? line.rect.x + line.rect.width / 2
      : line.rect.y + line.rect.height / 2);
  return coordinates.length
    ? Math.min(...coordinates.map((coordinate) => Math.abs(coordinate - expectedCoordinate)))
    : Number.POSITIVE_INFINITY;
}

async function rotateBy(entry, degrees, shift) {
  const geometry = await page.evaluate((name) => {
    const section = document.querySelector(`[data-hf-harness-entry="${name}"]`);
    const targetRect = section.querySelector("[data-hf-transform-target]").getBoundingClientRect();
    const handleRect = section.querySelector(".moveable-rotation-control").getBoundingClientRect();
    const center = { x: targetRect.x + targetRect.width / 2, y: targetRect.y + targetRect.height / 2 };
    const start = { x: handleRect.x + handleRect.width / 2, y: handleRect.y + handleRect.height / 2 };
    return { center, start };
  }, entry);
  const radius = Math.hypot(geometry.start.x - geometry.center.x, geometry.start.y - geometry.center.y);
  const startAngle = Math.atan2(geometry.start.y - geometry.center.y, geometry.start.x - geometry.center.x);
  const endAngle = startAngle + degrees * Math.PI / 180;
  await page.mouse.move(geometry.start.x, geometry.start.y);
  if (shift) await page.keyboard.down("Shift");
  await page.mouse.down();
  await page.mouse.move(
    geometry.center.x + Math.cos(endAngle) * radius,
    geometry.center.y + Math.sin(endAngle) * radius,
    { steps: 8 },
  );
  await page.mouse.up();
  if (shift) await page.keyboard.up("Shift");
  await settle();
}

async function rotateCoverOwnerBy(degrees, shift) {
  const geometry = await page.evaluate(() => {
    const root = document.querySelector("[data-hf-cover-owner-harness]");
    const targetRect = root.querySelector("[data-hf-transform-target]").getBoundingClientRect();
    const handleRect = root.querySelector(".moveable-rotation-control").getBoundingClientRect();
    return {
      center: { x: targetRect.x + targetRect.width / 2, y: targetRect.y + targetRect.height / 2 },
      start: { x: handleRect.x + handleRect.width / 2, y: handleRect.y + handleRect.height / 2 },
    };
  });
  const radius = Math.hypot(geometry.start.x - geometry.center.x, geometry.start.y - geometry.center.y);
  const startAngle = Math.atan2(geometry.start.y - geometry.center.y, geometry.start.x - geometry.center.x);
  const endAngle = startAngle + degrees * Math.PI / 180;
  await page.mouse.move(geometry.start.x, geometry.start.y);
  if (shift) await page.keyboard.down("Shift");
  await page.mouse.down();
  await page.mouse.move(
    geometry.center.x + Math.cos(endAngle) * radius,
    geometry.center.y + Math.sin(endAngle) * radius,
    { steps: 8 },
  );
  await page.mouse.up();
  if (shift) await page.keyboard.up("Shift");
  await settle();
}

try {
  await page.goto(`http://127.0.0.1:${address.port}/scripts/fixtures/p1-interaction-harness.html`, { waitUntil: "networkidle0" });
  try {
    await page.waitForFunction(() => document.querySelectorAll("[data-hf-harness-entry] [data-hf-transform-kernel]").length === 3
      && document.querySelectorAll("[data-hf-harness-entry] .moveable-control-box").length === 3, { timeout: 15000 });
  } catch (error) {
    throw new Error(`P1 harness did not mount its three isolated kernels: ${errors.join("; ") || error.message}`);
  }
  await settle();
  const scaleProbeBeforeResize = await page.$$eval("[data-hf-harness-entry] [data-hf-transform-kernel]", (nodes) => nodes.map((node) => Number(node.dataset.hfCanvasScale)));
  if (process.env.HF_P1_DEBUG_FORCE_RESIZE === "1") {
    await page.evaluate(() => window.dispatchEvent(new Event("resize")));
    await settle();
  }
  const scaleProbeAfterOptionalResize = await page.$$eval("[data-hf-harness-entry] [data-hf-transform-kernel]", (nodes) => nodes.map((node) => Number(node.dataset.hfCanvasScale)));
  cases.push({
    name: "kernel-initial-scale-observation",
    ok: scaleProbeBeforeResize.every((value) => Math.abs(value - 0.25) <= 0.0001),
    expectedScales: [0.25, 0.25, 0.25],
    actualBeforeWindowResize: scaleProbeBeforeResize,
    debugForcedWindowResize: process.env.HF_P1_DEBUG_FORCE_RESIZE === "1",
    actualAfterOptionalWindowResize: scaleProbeAfterOptionalResize,
  });

  if (!realCoverOnly) {
    await reset("workflow-subtitle");
    await page.evaluate(() => window.__p1Harness.commands["workflow-subtitle"].setValues({ position_x: -24, position_y: 0 }));
    await settle();
    const subtitleCenterSnap = await pointerDragWithSnapProbe(
      `${selectorFor("workflow-subtitle")} [data-hf-transform-target]`,
      5,
      0,
      selectorFor("workflow-subtitle"),
    );
    const subtitleCenterAfter = await readState("workflow-subtitle");
    const subtitleCenterExpectedX = subtitleCenterSnap.probe.canvas.x + subtitleCenterSnap.probe.canvas.width / 2;
    const subtitleCenterLineErrorPx = closestSnapLineError(subtitleCenterSnap.probe, "vertical", subtitleCenterExpectedX);
    const subtitleCenterTargetErrorPx = Math.abs(
      subtitleCenterAfter.target.x + subtitleCenterAfter.target.width / 2 - subtitleCenterExpectedX,
    );
    cases.push({
      name: "workflow-subtitle-real-pointer-center-guideline-snap",
      ok: subtitleCenterAfter.values.position_x === 0
        && subtitleCenterLineErrorPx <= 0.75
        && subtitleCenterTargetErrorPx <= 0.75,
      startCanonicalPositionX: -24,
      screenPointerDeltaPx: 5,
      unsnappedCanonicalPositionX: -4,
      snappedCanonicalPositionX: subtitleCenterAfter.values.position_x,
      activeCenterGuidelineScreenErrorPx: subtitleCenterLineErrorPx,
      targetCenterScreenErrorPx: subtitleCenterTargetErrorPx,
      activeSnapDom: subtitleCenterSnap.probe.allVisibleSnapDom,
    });

    await reset("cover");
    await page.evaluate(() => window.__p1Harness.commands.cover.setValues({ position_x: -324, position_y: 0 }));
    await settle();
    const coverSafeSnap = await pointerDragWithSnapProbe(
      `${selectorFor("cover")} [data-hf-transform-target]`,
      5,
      0,
      selectorFor("cover"),
    );
    const coverSafeAfter = await readState("cover");
    const coverSafeExpectedX = coverSafeSnap.probe.canvas.x + 60 / 1080 * coverSafeSnap.probe.canvas.width;
    const coverSafeLineErrorPx = closestSnapLineError(coverSafeSnap.probe, "vertical", coverSafeExpectedX);
    const coverSafeTargetErrorPx = Math.abs(coverSafeAfter.target.x - coverSafeExpectedX);
    cases.push({
      name: "cover-real-pointer-safe-margin-guideline-snap",
      ok: coverSafeAfter.values.position_x === -300
        && coverSafeLineErrorPx <= 0.75
        && coverSafeTargetErrorPx <= 0.75,
      startCanonicalPositionX: -324,
      screenPointerDeltaPx: 5,
      unsnappedCanonicalPositionX: -304,
      snappedCanonicalPositionX: coverSafeAfter.values.position_x,
      expectedSafeMarginCanonicalPx: 60,
      activeSafeGuidelineScreenErrorPx: coverSafeLineErrorPx,
      targetLeftScreenErrorPx: coverSafeTargetErrorPx,
      activeSnapDom: coverSafeSnap.probe.allVisibleSnapDom,
    });

    await reset("workflow-subtitle");
    await page.evaluate(() => window.__p1Harness.commands["workflow-subtitle"].setValues({ position_x: 0, position_y: -509 }));
    await settle();
    const subtitleElementSnap = await pointerDragWithSnapProbe(
      `${selectorFor("workflow-subtitle")} [data-hf-transform-target]`,
      0,
      5,
      selectorFor("workflow-subtitle"),
      "p1-snap-guidelines-active.png",
    );
    const subtitleElementAfter = await readState("workflow-subtitle");
    const elementExpectedY = subtitleElementSnap.probe.canvas.y + 550 / 1920 * subtitleElementSnap.probe.canvas.height;
    const elementLineErrorPx = closestSnapLineError(subtitleElementSnap.probe, "horizontal", elementExpectedY);
    const elementTargetErrorPx = Math.abs(
      subtitleElementAfter.target.y + subtitleElementAfter.target.height - elementExpectedY,
    );
    const digitValues = subtitleElementSnap.probe.digits
      .map((node) => Number.parseFloat(node.text))
      .filter(Number.isFinite);
    cases.push({
      name: "workflow-subtitle-real-pointer-element-guideline-with-legacy-clean-visual",
      ok: subtitleElementAfter.values.position_y === -485
        && elementLineErrorPx <= 0.75
        && elementTargetErrorPx <= 0.75
        && digitValues.length === 0,
      startCanonicalPositionY: -509,
      screenPointerDeltaPx: 5,
      unsnappedCanonicalPositionY: -489,
      snappedCanonicalPositionY: subtitleElementAfter.values.position_y,
      elementGuidelineTopCanonicalY: 550,
      activeElementGuidelineScreenErrorPx: elementLineErrorPx,
      targetBottomScreenErrorPx: elementTargetErrorPx,
      visibleDistanceDigitValues: digitValues,
      distanceDigitsHidden: digitValues.length === 0,
      activeSnapDom: subtitleElementSnap.probe.allVisibleSnapDom,
      screenshot: path.join(outputDir, "p1-snap-guidelines-active.png"),
    });
  }

  await page.$eval("[data-hf-cover-settings-harness]", (node) => node.scrollIntoView({ block: "start", inline: "nearest" }));
  const coverSettingsDom = await page.evaluate(() => {
    const wrapper = document.querySelector("[data-hf-cover-settings-harness]");
    const labels = Array.from(wrapper.querySelectorAll("label"));
    const lineWidthLabel = labels.find((label) => label.textContent?.includes("行宽边距")) ?? null;
    const group = lineWidthLabel?.parentElement ?? null;
    const numberInput = group?.querySelector('input[type="number"]') ?? null;
    const rangeInput = group?.querySelector('input[type="range"]') ?? null;
    numberInput?.setAttribute("data-hf-cover-margin-number", "true");
    rangeInput?.setAttribute("data-hf-cover-margin-range", "true");
    return {
      hasLineWidthLabel: Boolean(lineWidthLabel),
      hasNumberInput: Boolean(numberInput),
      hasRangeInput: Boolean(rangeInput),
      underlineCount: wrapper.querySelectorAll('[title="下划线"]').length,
      hasSmartWrapCopy: wrapper.textContent?.includes("智能换行") ?? false,
      hasLineSpacingLabel: labels.some((label) => label.textContent?.includes("行间距")),
      numberInputCount: wrapper.querySelectorAll('input[type="number"]').length,
      rangeInputCount: wrapper.querySelectorAll('input[type="range"]').length,
      labels: labels.map((label) => label.textContent?.replace(/\s+/g, " ").trim()).filter(Boolean),
    };
  });
  const coverSettingsAfter = await page.evaluate(() => ({
    leftMargin: Number(document.querySelector("[data-hf-cover-settings-state]")?.dataset.leftMargin),
  }));
  cases.push({
    name: "cover-real-settings-b9-compact-controls-with-caption-only-controls-hidden",
    ok: !coverSettingsDom.hasLineWidthLabel
      && !coverSettingsDom.hasNumberInput
      && !coverSettingsDom.hasRangeInput
      && coverSettingsDom.numberInputCount === 5
      && coverSettingsDom.rangeInputCount === 12
      && coverSettingsAfter.leftMargin === 0
      && coverSettingsDom.underlineCount === 0
      && !coverSettingsDom.hasSmartWrapCopy
      && !coverSettingsDom.hasLineSpacingLabel,
    ...coverSettingsDom,
    afterInput: coverSettingsAfter,
  });

  if (!realCoverOnly) for (const entry of entries.filter((name) => name !== "cover")) {
    await resetSelection(entry);
    const initial = await readSelectionState();
    const overlap = initial.overlap;
    const overlapWidth = overlap ? overlap.right - overlap.left : -1;
    const overlapHeight = overlap ? overlap.bottom - overlap.top : -1;
    if (!(overlapWidth > 0 && overlapHeight > 0)) {
      cases.push({
        name: `${entry}-real-owner-overlap-click-cycle`,
        ok: false,
        reason: "real HyperFrames main/title bounds do not overlap",
        initial,
      });
    } else {
      const point = { x: (overlap.left + overlap.right) / 2, y: (overlap.top + overlap.bottom) / 2 };
      await page.mouse.click(point.x, point.y);
      await waitForSelection("title");
      const titleSelected = await readSelectionState();
      await page.mouse.click(point.x, point.y);
      await waitForSelection("main");
      const mainSelected = await readSelectionState();
      const selectedCallbacks = mainSelected.events.filter((event) => event.type === "selected").map((event) => event.layer);
      const titleTargetErrorPx = maxRectError(titleSelected.target, titleSelected.hfScreenBounds.title);
      const mainTargetErrorPx = maxRectError(mainSelected.target, mainSelected.hfScreenBounds.main);
      const titleOutlineErrorPx = maxEdgeError(titleSelected.controlOutline, titleSelected.hfScreenBounds.title);
      const mainOutlineErrorPx = maxEdgeError(mainSelected.controlOutline, mainSelected.hfScreenBounds.main);
      cases.push({
        name: `${entry}-real-owner-overlap-click-cycle`,
        ok: initial.selectedLayer === "main"
          && titleSelected.selectedLayer === "title"
          && mainSelected.selectedLayer === "main"
          && titleSelected.targetLayer === "title"
          && mainSelected.targetLayer === "main"
          && titleSelected.controlCount === 1
          && mainSelected.controlCount === 1
          && titleTargetErrorPx <= 0.75
          && mainTargetErrorPx <= 0.75
          && titleOutlineErrorPx <= 0.75
          && mainOutlineErrorPx <= 0.75
          && selectedCallbacks.join(",") === "title,main",
        realHfOverlapPx: { width: overlapWidth, height: overlapHeight },
        clickPoint: point,
        selectedSequence: [initial.selectedLayer, titleSelected.selectedLayer, mainSelected.selectedLayer],
        selectedCallbacks,
        titleTargetVsRealHfBoundsMaxErrorPx: titleTargetErrorPx,
        mainTargetVsRealHfBoundsMaxErrorPx: mainTargetErrorPx,
        titleOutlineVsRealHfBoundsMaxErrorPx: titleOutlineErrorPx,
        mainOutlineVsRealHfBoundsMaxErrorPx: mainOutlineErrorPx,
        titleHitProxies: titleSelected.hitProxyLayers,
        mainHitProxies: mainSelected.hitProxyLayers,
      });
    }

    await resetSelection(entry);
    const beforeBlank = await readSelectionState();
    await page.mouse.click(beforeBlank.root.x + 5, beforeBlank.root.y + 5);
    await waitForSelection("none");
    const blank = await readSelectionState();
    await page.keyboard.press("Tab");
    await waitForSelection("main");
    const tabMain = await readSelectionState();
    await page.keyboard.press("Tab");
    await waitForSelection("title");
    const tabTitle = await readSelectionState();
    const tabCallbacks = tabTitle.events.filter((event) => event.type === "selected").map((event) => event.layer ?? null);
    cases.push({
      name: `${entry}-real-owner-blank-and-tab-selection`,
      ok: blank.selectedLayer === "none"
        && blank.selectedLayerReported === "none"
        && blank.controlCount === 0
        && blank.hitProxyLayers.sort().join(",") === "main,title"
        && blank.activeElementIsRoot
        && tabMain.selectedLayer === "main"
        && tabMain.controlCount === 1
        && tabTitle.selectedLayer === "title"
        && tabTitle.controlCount === 1
        && tabCallbacks.length === 3
        && tabCallbacks[0] === null
        && tabCallbacks[1] === "main"
        && tabCallbacks[2] === "title",
      selectedSequence: [beforeBlank.selectedLayer, blank.selectedLayer, tabMain.selectedLayer, tabTitle.selectedLayer],
      selectedCallbacks: tabCallbacks,
      blankControlCount: blank.controlCount,
      blankHitProxyLayers: blank.hitProxyLayers,
      rootKeptFocusAfterBlank: blank.activeElementIsRoot,
      tabMainControlCount: tabMain.controlCount,
      tabTitleControlCount: tabTitle.controlCount,
    });

    await resetSelection(entry);
    const mainBefore = await readSelectionState();
    const mainDrag = await dragSelectedLayer(10, 0);
    await page.waitForFunction(() => Number(document.querySelector("[data-hf-selection-state]")?.dataset.positionX) === 40, { timeout: 5000 });
    await settle();
    const mainAfter = await readSelectionState();
    const mainCommit = mainAfter.events.findLast((event) => event.type === "commit");
    const mainRealBoundsErrorPx = maxRectError(mainAfter.target, mainAfter.hfScreenBounds.main);
    const mainOutlineErrorPx = maxEdgeError(mainAfter.controlOutline, mainAfter.hfScreenBounds.main);

    await resetSelection(entry);
    const titleInitial = await readSelectionState();
    const titleOverlap = titleInitial.overlap;
    const titlePoint = { x: (titleOverlap.left + titleOverlap.right) / 2, y: (titleOverlap.top + titleOverlap.bottom) / 2 };
    await page.mouse.click(titlePoint.x, titlePoint.y);
    await waitForSelection("title");
    const titleBefore = await readSelectionState();
    const titleDrag = await dragSelectedLayer(10, 0);
    await page.waitForFunction(() => Number(document.querySelector("[data-hf-selection-state]")?.dataset.titlePositionX) === 40, { timeout: 5000 });
    await settle();
    const titleAfter = await readSelectionState();
    const titleCommit = titleAfter.events.findLast((event) => event.type === "commit");
    const titleRealBoundsErrorPx = maxRectError(titleAfter.target, titleAfter.hfScreenBounds.title);
    const titleOutlineErrorPx = maxEdgeError(titleAfter.controlOutline, titleAfter.hfScreenBounds.title);
    cases.push({
      name: `${entry}-real-owner-main-title-drag-stability`,
      ok: mainAfter.style.position_x - mainBefore.style.position_x === 40
        && mainAfter.style.title_position_x === mainBefore.style.title_position_x
        && mainDrag.mid.selectedLayer === "main"
        && mainDrag.mid.controlCount === 1
        && mainAfter.selectedLayer === "main"
        && mainRealBoundsErrorPx <= 0.75
        && mainOutlineErrorPx <= 0.75
        && mainCommit?.patch?.position_x === 40
        && titleAfter.style.title_position_x - titleBefore.style.title_position_x === 40
        && titleAfter.style.position_x === titleBefore.style.position_x
        && titleDrag.mid.selectedLayer === "title"
        && titleDrag.mid.controlCount === 1
        && titleAfter.selectedLayer === "title"
        && titleRealBoundsErrorPx <= 0.75
        && titleOutlineErrorPx <= 0.75
        && titleCommit?.patch?.title_position_x === 40,
      screenDragPx: 10,
      expectedCanonicalDelta: 40,
      mainActualCanonicalDelta: mainAfter.style.position_x - mainBefore.style.position_x,
      titleActualCanonicalDelta: titleAfter.style.title_position_x - titleBefore.style.title_position_x,
      mainSelectedDuringDrag: mainDrag.mid.selectedLayer,
      titleSelectedDuringDrag: titleDrag.mid.selectedLayer,
      mainControlCountDuringDrag: mainDrag.mid.controlCount,
      titleControlCountDuringDrag: titleDrag.mid.controlCount,
      mainTargetVsRealHfBoundsMaxErrorPx: mainRealBoundsErrorPx,
      titleTargetVsRealHfBoundsMaxErrorPx: titleRealBoundsErrorPx,
      mainOutlineVsRealHfBoundsMaxErrorPx: mainOutlineErrorPx,
      titleOutlineVsRealHfBoundsMaxErrorPx: titleOutlineErrorPx,
      mainCommit,
      titleCommit,
    });

    for (const direction of ["e", "w"]) {
      await resetSelection(entry);
      await page.evaluate(() => window.__p1Harness.selection.setStyle({ margin_lr: 0 }));
      await settle();
      const sideBefore = await readSelectionState();
      const screenDeltaPx = direction === "e" ? -54 : 54;
      const drag = await pointerDrag(
        `[data-hf-selection-harness] .moveable-control[data-direction="${direction}"]`,
        screenDeltaPx,
        0,
        { steps: 12 },
      );
      const sideAfter = await readSelectionState();
      const handleRect = await page.$eval(
        `[data-hf-selection-harness] .moveable-control[data-direction="${direction}"]`,
        (node) => {
          const value = node.getBoundingClientRect();
          return { x: value.x, y: value.y, width: value.width, height: value.height };
        },
      );
      const handlePointerErrorPx = Math.abs(handleRect.x + handleRect.width / 2 - (drag.start.x + screenDeltaPx));
      const targetErrorPx = maxRectError(sideAfter.target, sideAfter.hfScreenBounds.main);
      const initialBoundaryErrorPx = sideBefore.sideBoundaryErrors[direction];
      const finalBoundaryErrorPx = sideAfter.sideBoundaryErrors[direction];
      cases.push({
        name: `${entry}-real-owner-${direction}-main-line-width`,
        ok: sideAfter.style.margin_lr - sideBefore.style.margin_lr === 216
          && sideAfter.style.font_size === sideBefore.style.font_size
          && handlePointerErrorPx <= 0.75
          && initialBoundaryErrorPx <= 0.75
          && finalBoundaryErrorPx <= 0.75
          && targetErrorPx <= 0.75,
        screenHandleDeltaPx: screenDeltaPx,
        expectedMarginLr: 216,
        actualMarginLr: sideAfter.style.margin_lr,
        initialRealHfWidthPx: sideBefore.hfScreenBounds.main.width,
        finalRealHfWidthPx: sideAfter.hfScreenBounds.main.width,
        handlePointerErrorPx,
        initialHandleVsLineBoundaryErrorPx: initialBoundaryErrorPx,
        finalHandleVsLineBoundaryErrorPx: finalBoundaryErrorPx,
        initialKernelDebug: sideBefore.kernelDebug,
        finalKernelDebug: sideAfter.kernelDebug,
        initialHfBounds: sideBefore.hfBounds.main,
        finalHfBounds: sideAfter.hfBounds.main,
        initialHandleStyle: sideBefore.sideHandles[direction],
        finalHandleStyle: sideAfter.sideHandles[direction],
        targetVsRealHfBoundsMaxErrorPx: targetErrorPx,
        finalCommit: sideAfter.events.findLast((event) => event.type === "commit"),
      });
    }
  }

  await resetCoverOwner();
  const coverInitial = await readCoverOwnerState();
  const coverInitialTargetErrorPx = maxRectError(coverInitial.target, coverInitial.hfScreenBounds);
  const coverInitialOutlineErrorPx = maxEdgeError(coverInitial.controlOutline, coverInitial.hfScreenBounds);
  cases.push({
    name: "cover-real-owner-initial-hf-bounds",
    ok: Math.abs(coverInitial.canvasScale - 0.25) <= 0.0001
      && coverInitial.controlCount === 1
      && coverInitialTargetErrorPx <= 0.75
      && coverInitialOutlineErrorPx <= 0.75,
    canvasScale: coverInitial.canvasScale,
    controlCount: coverInitial.controlCount,
    targetVsRealHfBoundsMaxErrorPx: coverInitialTargetErrorPx,
    outlineVsRealHfBoundsMaxErrorPx: coverInitialOutlineErrorPx,
    hfBounds: coverInitial.hfBounds,
  });

  await page.evaluate(() => window.__p1Harness.coverOwner.setStyle({ left_margin: 216, position_x: 80 }));
  await settle();
  const coverDragBefore = await readCoverOwnerState();
  await pointerDrag("[data-hf-cover-owner-harness] [data-hf-transform-target]", 10, 10);
  await settle();
  const coverDragged = await readCoverOwnerState();
  const coverDragTargetErrorPx = maxRectError(coverDragged.target, coverDragged.hfScreenBounds);
  const coverDragOutlineErrorPx = maxEdgeError(coverDragged.controlOutline, coverDragged.hfScreenBounds);
  cases.push({
    name: "cover-real-owner-drag-canonical-and-bottom-margin-bridge",
    ok: coverDragged.style.position_x - coverDragBefore.style.position_x === 40
      && coverDragged.style.position_y - coverDragBefore.style.position_y === 40
      && coverDragged.style.bottom_margin === 920
      && coverDragTargetErrorPx <= 0.75
      && coverDragOutlineErrorPx <= 0.75,
    screenDeltaPx: { x: 10, y: 10 },
    expectedCanonicalDelta: { x: 40, y: 40 },
    actualCanonicalDelta: {
      x: coverDragged.style.position_x - coverDragBefore.style.position_x,
      y: coverDragged.style.position_y - coverDragBefore.style.position_y,
    },
    expectedBottomMargin: 920,
    actualBottomMargin: coverDragged.style.bottom_margin,
    targetVsRealHfBoundsMaxErrorPx: coverDragTargetErrorPx,
    outlineVsRealHfBoundsMaxErrorPx: coverDragOutlineErrorPx,
    finalPatch: coverDragged.events.at(-1)?.patch,
  });

  await resetCoverOwner();
  const coverEscapeBefore = await readCoverOwnerState();
  const coverTargetRect = coverEscapeBefore.target;
  const coverEscapeStart = { x: coverTargetRect.x + coverTargetRect.width / 2, y: coverTargetRect.y + coverTargetRect.height / 2 };
  await page.mouse.move(coverEscapeStart.x, coverEscapeStart.y);
  await page.mouse.down();
  await page.mouse.move(coverEscapeStart.x + 8, coverEscapeStart.y + 5, { steps: 5 });
  await settle();
  const coverEscapeMid = await readCoverOwnerState();
  await page.keyboard.press("Escape");
  await page.mouse.up();
  await settle();
  const coverEscapeAfter = await readCoverOwnerState();
  cases.push({
    name: "cover-real-owner-escape-restores-adapter-snapshot",
    ok: (coverEscapeMid.style.position_x !== coverEscapeBefore.style.position_x
        || coverEscapeMid.style.position_y !== coverEscapeBefore.style.position_y)
      && coverEscapeAfter.style.position_x === coverEscapeBefore.style.position_x
      && coverEscapeAfter.style.position_y === coverEscapeBefore.style.position_y
      && coverEscapeAfter.style.bottom_margin === coverEscapeBefore.style.bottom_margin
      && coverEscapeAfter.style.left_margin === coverEscapeBefore.style.left_margin
      && coverEscapeAfter.style.font_size === coverEscapeBefore.style.font_size
      && coverEscapeAfter.style.angle === coverEscapeBefore.style.angle,
    before: coverEscapeBefore.style,
    during: coverEscapeMid.style,
    after: coverEscapeAfter.style,
    finalRestorePatch: coverEscapeAfter.events.at(-1)?.patch,
  });

  await resetCoverOwner();
  const coverResizeBefore = await readCoverOwnerState();
  await pointerDrag("[data-hf-cover-owner-harness] .moveable-control[data-direction=\"se\"]", 18, 12);
  const coverResized = await readCoverOwnerState();
  const coverResizeErrorPx = maxRectError(coverResized.target, coverResized.hfScreenBounds);
  cases.push({
    name: "cover-real-owner-corner-resize-normalizes-font-size",
    ok: Number.isInteger(coverResized.style.font_size)
      && coverResized.style.font_size !== coverResizeBefore.style.font_size
      && coverResizeBefore.southeastHandleHit?.direction === "se"
      && coverResizeBefore.southeastHandleHit?.visibility === "visible"
      && Math.abs(coverResized.targetTransformScale - 1) <= 0.001
      && !/scale\s*\(/i.test(coverResized.targetTransform)
      && coverResizeErrorPx <= 0.75,
    beforeFontSize: coverResizeBefore.style.font_size,
    afterFontSize: coverResized.style.font_size,
    initialHandleHit: coverResizeBefore.southeastHandleHit,
    targetTransform: coverResized.targetTransform,
    targetTransformScale: coverResized.targetTransformScale,
    targetVsRealHfBoundsMaxErrorPx: coverResizeErrorPx,
    finalPatch: coverResized.events.at(-1)?.patch,
  });

  await resetCoverOwner();
  await rotateCoverOwnerBy(22, true);
  const coverShiftRotation = await readCoverOwnerState();
  await resetCoverOwner();
  await rotateCoverOwnerBy(22, false);
  const coverFreeRotation = await readCoverOwnerState();
  const coverShiftOn15 = Math.abs(coverShiftRotation.style.angle / 15 - Math.round(coverShiftRotation.style.angle / 15)) <= 0.0001;
  const coverFreeOn15 = Math.abs(coverFreeRotation.style.angle / 15 - Math.round(coverFreeRotation.style.angle / 15)) <= 0.0001;
  // The production cover owner streams onStyleChange patches during a free rotate;
  // the lower-level kernel cases below separately assert the single commit event.
  const coverShiftChangeCount = coverShiftRotation.events.filter((event) => event.type === "change").length;
  const coverFreeChangeCount = coverFreeRotation.events.filter((event) => event.type === "change").length;
  cases.push({
    name: "cover-real-owner-shift-rotation-15-degree-step",
    ok: coverShiftOn15
      && !coverFreeOn15
      && coverShiftChangeCount >= 1
      && coverFreeChangeCount >= 1
      && coverShiftRotation.events.at(-1)?.patch?.angle === coverShiftRotation.style.angle
      && coverFreeRotation.events.at(-1)?.patch?.angle === coverFreeRotation.style.angle,
    shiftedAngle: coverShiftRotation.style.angle,
    freeAngle: coverFreeRotation.style.angle,
    shiftedChangeCount: coverShiftChangeCount,
    freeChangeCount: coverFreeChangeCount,
    shiftedPatch: coverShiftRotation.events.at(-1)?.patch,
    freePatch: coverFreeRotation.events.at(-1)?.patch,
  });

  for (const direction of ["e", "w"]) {
    await resetCoverOwner();
    const before = await readCoverOwnerState();
    const screenDeltaPx = direction === "e" ? -54 : 54;
    const drag = await pointerDrag(
      `[data-hf-cover-owner-harness] .moveable-control[data-direction="${direction}"]`,
      screenDeltaPx,
      0,
      { steps: 12 },
    );
    const after = await readCoverOwnerState();
    const handle = direction === "e" ? after.eastHandle : after.westHandle;
    const handlePointerErrorPx = Math.abs(handle.x + handle.width / 2 - (drag.start.x + screenDeltaPx));
    const targetErrorPx = maxRectError(after.target, after.hfScreenBounds);
    const initialBoundaryErrorPx = before.sideBoundaryErrors[direction];
    const finalBoundaryErrorPx = after.sideBoundaryErrors[direction];
    cases.push({
      name: `cover-real-owner-${direction}-left-margin-bridge`,
      ok: after.style.left_margin - before.style.left_margin === 216
        && after.style.font_size === before.style.font_size
        && (direction === "e" ? before.eastHandleHit : before.westHandleHit)?.direction === direction
        && (direction === "e" ? before.eastHandleHit : before.westHandleHit)?.visibility === "visible"
        && handlePointerErrorPx <= 0.75
        && initialBoundaryErrorPx <= 0.75
        && finalBoundaryErrorPx <= 0.75
        && targetErrorPx <= 0.75,
      screenHandleDeltaPx: screenDeltaPx,
      expectedLeftMargin: 216,
      actualLeftMargin: after.style.left_margin,
      fontSizeBefore: before.style.font_size,
      fontSizeAfter: after.style.font_size,
      handlePointerErrorPx,
      initialHandleVsLineBoundaryErrorPx: initialBoundaryErrorPx,
      finalHandleVsLineBoundaryErrorPx: finalBoundaryErrorPx,
      initialKernelDebug: before.kernelDebug,
      finalKernelDebug: after.kernelDebug,
      initialTargetRect: before.target,
      finalTargetRect: after.target,
      initialHfBounds: before.hfBounds,
      finalHfBounds: after.hfBounds,
      initialHandleStyle: before.sideHandleStyles[direction],
      initialHandleHit: direction === "e" ? before.eastHandleHit : before.westHandleHit,
      finalHandleStyle: after.sideHandleStyles[direction],
      targetVsRealHfBoundsMaxErrorPx: targetErrorPx,
      finalPatch: after.events.at(-1)?.patch,
    });
  }

  if (!realCoverOnly) for (const variant of [
    { id: "portrait-720x1280", width: 720, height: 1280 },
    { id: "landscape-1920x1080", width: 1920, height: 1080 },
  ]) {
    await resetCanonicalVariant(variant.id);
    await page.evaluate((name) => window.__p1Harness.variants[name].setValues({ margin_lr: 216, position_x: 30, position_y: 200 }), variant.id);
    await settle();
    const before = await readCanonicalVariant(variant.id);
    await pointerDrag(`[data-hf-canonical-variant="${variant.id}"] [data-hf-transform-target]`, 10, 10);
    const after = await readCanonicalVariant(variant.id);
    const expectedX = Math.round(40 * 1080 / variant.width);
    const expectedY = Math.round(40 * 1920 / variant.height);
    const commit = after.events.findLast((event) => event.type === "commit");
    cases.push({
      name: `${variant.id}-canonical-drag-reference-units`,
      ok: Math.abs(before.canvasScale - 0.25) <= 0.0001
        && after.position_x - before.position_x === expectedX
        && after.position_y - before.position_y === expectedY
        && commit?.patch?.position_x === after.position_x
        && commit?.patch?.position_y === after.position_y,
      composition: { width: variant.width, height: variant.height },
      canvasScale: before.canvasScale,
      screenDeltaPx: { x: 10, y: 10 },
      compositionDeltaPx: { x: 40, y: 40 },
      expectedCanonicalDelta: { x: expectedX, y: expectedY },
      actualCanonicalDelta: {
        x: after.position_x - before.position_x,
        y: after.position_y - before.position_y,
      },
      commit,
    });

    const screenMarginDelta = 216 * variant.width / 1080 * 0.25;
    for (const direction of ["e", "w"]) {
      await resetCanonicalVariant(variant.id);
      const sideBefore = await readCanonicalVariant(variant.id);
      const screenDeltaPx = direction === "e" ? -screenMarginDelta : screenMarginDelta;
      const drag = await pointerDrag(
        `[data-hf-canonical-variant="${variant.id}"] .moveable-control[data-direction="${direction}"]`,
        screenDeltaPx,
        0,
        { steps: 12 },
      );
      const sideAfter = await readCanonicalVariant(variant.id);
      const handle = direction === "e" ? sideAfter.eastHandle : sideAfter.westHandle;
      const pointerEndX = drag.start.x + screenDeltaPx;
      const handlePointerErrorPx = Math.abs(handle.x + handle.width / 2 - pointerEndX);
      const sideCommit = sideAfter.events.findLast((event) => event.type === "commit");
      cases.push({
        name: `${variant.id}-${direction}-canonical-margin-reference-units`,
        ok: sideAfter.margin_lr - sideBefore.margin_lr === 216
          && sideAfter.font_size === sideBefore.font_size
          && handlePointerErrorPx <= 0.75
          && Object.keys(sideCommit?.patch || {}).join(",") === "margin_lr",
        composition: { width: variant.width, height: variant.height },
        screenHandleDeltaPx: screenDeltaPx,
        expectedCanonicalMarginLr: 216,
        actualCanonicalMarginLr: sideAfter.margin_lr,
        handlePointerErrorPx,
        fontSizeBefore: sideBefore.font_size,
        fontSizeAfter: sideAfter.font_size,
        commit: sideCommit,
      });
    }
  }

  if (!realCoverOnly) for (const entry of entries) {
    await reset(entry);
    const before = await readState(entry);
    await clearEvents();
    await pointerDrag(`${selectorFor(entry)} [data-hf-transform-target]`, 10, 0);
    const after = await readState(entry);
    const commit = after.events.findLast((event) => event.type === "commit");
    const positionDelta = after.values.position_x - before.values.position_x;
    const rectErrorPx = maxRectError(after.target, after.visible);
    cases.push({
      name: `${entry}-drag-10px-at-25-percent`,
      ok: Math.abs(before.canvasScale - 0.25) <= 0.0001
        && Math.abs(positionDelta - 40) <= 1
        && after.values.position_y === before.values.position_y
        && rectErrorPx <= 0.75
        && commit?.patch?.position_x === after.values.position_x,
      canvasScale: before.canvasScale,
      screenDeltaPx: 10,
      expectedDesignDelta: 40,
      actualDesignDelta: positionDelta,
      targetVsVisibleMaxErrorPx: rectErrorPx,
      commit,
      before,
      after,
    });
  }

  if (!realCoverOnly) for (const entry of entries) {
    await reset(entry);
    const before = await readState(entry);
    await clearEvents();
    const targetSelector = `${selectorFor(entry)} [data-hf-transform-target]`;
    const targetRect = await page.$eval(targetSelector, (node) => {
      const value = node.getBoundingClientRect();
      return { x: value.x, y: value.y, width: value.width, height: value.height };
    });
    const startX = targetRect.x + targetRect.width / 2;
    const startY = targetRect.y + targetRect.height / 2;
    await page.mouse.move(startX, startY);
    await page.mouse.down();
    await page.mouse.move(startX + 6, startY + 3, { steps: 4 });
    await settle();
    await page.keyboard.press("Escape");
    await page.mouse.move(startX + 30, startY + 20, { steps: 3 });
    await page.mouse.up();
    await settle();
    const after = await readState(entry);
    const cancelEvents = after.events.filter((event) => event.type === "cancel");
    const commits = after.events.filter((event) => event.type === "commit");
    cases.push({
      name: `${entry}-escape-cancels-active-drag`,
      ok: cancelEvents.length === 1
        && commits.length === 0
        && after.values.position_x === before.values.position_x
        && after.values.position_y === before.values.position_y,
      cancelEventCount: cancelEvents.length,
      commitCount: commits.length,
      before: before.values,
      after: after.values,
      events: after.events,
    });
  }

  if (!realCoverOnly) for (const entry of entries) {
    await reset(entry);
    const before = await readState(entry);
    await clearEvents();
    await pointerDrag(`${selectorFor(entry)} .moveable-control[data-direction="se"]`, 18, 12);
    const after = await readState(entry);
    const commit = after.events.findLast((event) => event.type === "commit");
    const commitKeys = Object.keys(commit?.patch || {});
    cases.push({
      name: `${entry}-resize-normalizes-font-size`,
      ok: Number.isInteger(after.values.font_size)
        && after.values.font_size !== before.values.font_size
        && commitKeys.length === 1
        && commitKeys[0] === "font_size"
        && Math.abs(after.targetTransformScale - 1) <= 0.001
        && !/scale\s*\(/i.test(after.targetTransform),
      beforeFontSize: before.values.font_size,
      afterFontSize: after.values.font_size,
      targetTransform: after.targetTransform,
      targetTransformScale: after.targetTransformScale,
      commit,
    });
  }

  if (!realCoverOnly) for (const entry of entries) {
    await reset(entry);
    await clearEvents();
    await rotateBy(entry, 22, true);
    const shifted = await readState(entry);
    const shiftedCommit = shifted.events.findLast((event) => event.type === "commit");
    const shiftedMultiple = Math.abs(shifted.values.angle / 15 - Math.round(shifted.values.angle / 15)) <= 0.0001;

    await reset(entry);
    await clearEvents();
    await rotateBy(entry, 22, false);
    const free = await readState(entry);
    const freeCommit = free.events.findLast((event) => event.type === "commit");
    const freeMultiple = Math.abs(free.values.angle / 15 - Math.round(free.values.angle / 15)) <= 0.0001;
    cases.push({
      name: `${entry}-shift-rotation-15-degree-step`,
      ok: shiftedMultiple
        && !freeMultiple
        && Object.keys(shiftedCommit?.patch || {}).join(",") === "angle"
        && Object.keys(freeCommit?.patch || {}).join(",") === "angle",
      shiftedAngle: shifted.values.angle,
      freeAngle: free.values.angle,
      shiftedCommit,
      freeCommit,
    });
  }

  if (!realCoverOnly) for (const entry of entries.filter((name) => name !== "cover")) {
    for (const direction of ["e", "w"]) {
      await reset(entry);
      await page.evaluate((name) => window.__p1Harness.commands[name].setValues({ margin_lr: 0 }), entry);
      await settle();
      const before = await readState(entry);
      await clearEvents();
      const screenDeltaPx = direction === "e" ? -54 : 54;
      const drag = await pointerDrag(`${selectorFor(entry)} .moveable-control[data-direction="${direction}"]`, screenDeltaPx, 0, { steps: 12 });
      const after = await readState(entry);
      const commit = after.events.findLast((event) => event.type === "commit");
      const pointerEndX = drag.start.x + screenDeltaPx;
      const handle = direction === "e" ? after.eastHandle : after.westHandle;
      const finalHandleCenterX = handle.x + handle.width / 2;
      const handlePointerErrorPx = Math.abs(finalHandleCenterX - pointerEndX);
      cases.push({
        name: `${entry}-${direction}-side-handle-full-to-60-percent`,
        ok: Math.abs(after.values.margin_lr - 216) <= 1
          && after.values.font_size === before.values.font_size
          && handlePointerErrorPx <= 0.75
          && Object.keys(commit?.patch || {}).join(",") === "margin_lr",
        screenHandleDeltaPx: screenDeltaPx,
        expectedMarginLr: 216,
        actualMarginLr: after.values.margin_lr,
        handlePointerErrorPx,
        beforeFontSize: before.values.font_size,
        afterFontSize: after.values.font_size,
        commit,
      });
    }
  }

  if (!realCoverOnly) for (const entry of entries) {
    await reset(entry);
    for (let index = 0; index < 12; index += 1) {
      await page.evaluate(({ name, mounted }) => window.__p1Harness.commands[name].setMounted(mounted), { name: entry, mounted: false });
      await settle();
      const unmountedCount = await page.$$eval(`${selectorFor(entry)} .moveable-control-box`, (nodes) => nodes.length);
      if (unmountedCount !== 0) errors.push(`${entry}: StrictMode unmount left ${unmountedCount} Moveable controls`);
      await page.evaluate(({ name, mounted }) => window.__p1Harness.commands[name].setMounted(mounted), { name: entry, mounted: true });
      await settle();
      await page.evaluate((name) => {
        if (name !== "cover") window.__p1Harness.commands[name].setLayer(name === "workflow-subtitle" ? "title" : "main");
        window.__p1Harness.commands[name].hotUpdate();
      }, entry);
      await settle();
    }
    const state = await readState(entry);
    const rectErrorPx = maxRectError(state.target, state.visible);
    cases.push({
      name: `${entry}-react-19-strictmode-churn`,
      ok: state.controlCount === 1 && rectErrorPx <= 0.75,
      cycles: 12,
      finalControlCount: state.controlCount,
      targetVsVisibleMaxErrorPx: rectErrorPx,
      finalActiveLayer: state.activeLayer,
    });
  }

  await page.screenshot({ path: path.join(outputDir, "p1-interaction-harness.png"), fullPage: true });
} finally {
  await browser.close();
  await vite.close();
}

const report = {
  ok: cases.every((item) => item.ok) && errors.length === 0,
  errors,
  cases,
  coverage: {
    actualPointerEvents: true,
    actualVanillaMoveable: true,
    reactStrictMode: true,
    canvasScale: 0.25,
    entries,
    productionSelectionOwner: {
      component: "HyperframesSubtitleEditorLayer",
      controlledSelection: true,
      realHyperframesBounds: true,
      overlapClickCycle: true,
      blankCancel: true,
      tabCycle: true,
      mainAndTitleDrag: true,
    },
    productionCoverOwner: {
      component: "HyperframesCoverEditorCanvas",
      realHyperframesBounds: true,
      adapterBridge: true,
      sideHandleLineWidth: true,
      escapeSnapshot: true,
      cornerResizeNormalization: true,
      shiftRotation: true,
    },
    productionCoverSettings: {
      component: "CoverSettingsPanel",
      legacyCompactControls: true,
      lineWidthControlVisuallyHidden: true,
      captionOnlyControlsExcluded: true,
    },
    canonicalCompositionVariants: [
      { width: 720, height: 1280 },
      { width: 1920, height: 1080 },
    ],
  },
  outputDir,
};
await fsp.writeFile(path.join(outputDir, "report.json"), `${JSON.stringify(report, null, 2)}\n`, "utf8");
console.log(JSON.stringify(report, null, 2));
if (!report.ok) throw new Error(`P1 interaction smoke failed: ${cases.filter((item) => !item.ok).map((item) => item.name).join(", ") || errors.join("; ")}`);
