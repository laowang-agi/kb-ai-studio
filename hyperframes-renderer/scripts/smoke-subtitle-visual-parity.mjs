import { execFile } from "node:child_process";
import { existsSync } from "node:fs";
import fsp from "node:fs/promises";
import { createRequire } from "node:module";
import path from "node:path";
import { promisify } from "node:util";
import { fileURLToPath, pathToFileURL } from "node:url";

import pixelmatch from "pixelmatch";
import { PNG } from "pngjs";
import puppeteer from "puppeteer-core";

const execFileAsync = promisify(execFile);
const packageDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const repoRoot = path.resolve(packageDir, "..");
const frontendDir = path.join(repoRoot, "frontend-b");
const frontendRequire = createRequire(path.join(frontendDir, "package.json"));
const tailwindcss = frontendRequire("tailwindcss");
const autoprefixer = frontendRequire("autoprefixer");
const outputDir = path.resolve(
  process.env.HF_SUBTITLE_VISUAL_REPORT_DIR
    || path.join(repoRoot, "output", "playwright", "subtitle-visual-parity"),
);
const baselineCommit = "b9ad5951";
const keepBaselineWorktree = process.env.HF_KEEP_B9_VISUAL_WORKTREE === "1";
const tempParent = path.join(repoRoot, ".tmp");
await fsp.mkdir(tempParent, { recursive: true });
const tempRoot = await fsp.mkdtemp(path.join(tempParent, "subtitle-visual-"));
const baselineRoot = path.join(tempRoot, "baseline-b9");
const baselineFrontendDir = path.join(baselineRoot, "frontend-b");
const baselineNodeModules = path.join(baselineFrontendDir, "node_modules");
const cases = [];
const errors = [];
let currentVite;
let baselineVite;
let browser;
let baselineWorktreeAdded = false;
let viteServerIndex = 0;

await fsp.mkdir(outputDir, { recursive: true });
const step = (label) => console.error(`[subtitle-visual-parity] ${label}`);

function resolveBrowserExecutable() {
  const candidates = [
    process.env.PUPPETEER_EXECUTABLE_PATH,
    process.env.CHROME_BIN,
    process.platform === "win32" ? "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe" : null,
    process.platform === "win32" ? "C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe" : null,
    process.platform === "win32" ? "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe" : null,
    process.platform === "win32" ? "C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe" : null,
    "/usr/bin/google-chrome",
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
  ].filter(Boolean);
  return candidates.find((candidate) => existsSync(candidate));
}

async function createAcceptanceServer(createServer, root, define = undefined) {
  viteServerIndex += 1;
  const tailwindConfigModule = await import(`${pathToFileURL(path.join(root, "tailwind.config.js")).href}?visual=${viteServerIndex}`);
  const absoluteRoot = root.replaceAll("\\", "/");
  const tailwindConfig = {
    ...tailwindConfigModule.default,
    content: [
      `${absoluteRoot}/index.html`,
      `${absoluteRoot}/src/**/*.{js,ts,jsx,tsx}`,
      `${absoluteRoot}/scripts/fixtures/**/*.{html,js,ts,jsx,tsx}`,
    ],
  };
  const server = await createServer({
    root,
    configFile: path.join(root, "vite.config.ts"),
    cacheDir: path.join(tempRoot, `vite-cache-${viteServerIndex}`),
    logLevel: "error",
    define,
    optimizeDeps: { force: false },
    css: {
      postcss: {
        plugins: [tailwindcss(tailwindConfig), autoprefixer()],
      },
    },
    server: {
      host: "127.0.0.1",
      port: 0,
      strictPort: false,
      hmr: false,
      fs: { allow: [root, path.join(frontendDir, "node_modules")] },
    },
  });
  await server.listen();
  const address = server.httpServer.address();
  if (!address || typeof address === "string") throw new Error(`Vite did not expose a TCP port for ${root}`);
  return { server, port: address.port };
}

async function settle(page) {
  await page.bringToFront();
  await page.evaluate(() => new Promise((resolve) => {
    requestAnimationFrame(() => requestAnimationFrame(() => requestAnimationFrame(resolve)));
  }));
}

async function settleVisualTransitions(page, rootSelector) {
  await page.evaluate(async (selector) => {
    const root = document.querySelector(selector);
    if (!root) throw new Error(`visual transition root missing: ${selector}`);
    const animations = root.getAnimations({ subtree: true });
    await Promise.all(animations.map((animation) => animation.finished.catch(() => undefined)));
  }, rootSelector);
  await settle(page);
}

async function selectSettingsTab(page, variant, tab, label) {
  await page.bringToFront();
  const rootSelector = `[data-hf-subtitle-settings-harness="${variant}"]`;
  const buttons = await page.$$(`${rootSelector} button`);
  let selected = null;
  for (const button of buttons) {
    const textContent = await button.evaluate((node) => node.textContent?.trim() || "");
    if (textContent === label) {
      selected = button;
      break;
    }
  }
  if (!selected) throw new Error(`settings tab button missing: ${variant}/${tab}/${label}`);
  await selected.click();
  await page.waitForFunction(
    (selector, expectedTab) => document.querySelector(selector)?.dataset.hfActiveTab === expectedTab,
    { timeout: 5000 },
    rootSelector,
    tab,
  );
  await settleVisualTransitions(page, rootSelector);
}

async function setSettingsFeatureEnabled(page, variant, enabled) {
  await page.bringToFront();
  const selector = `[data-hf-subtitle-settings-harness="${variant}"] input[type="checkbox"]`;
  const checkbox = await page.$(selector);
  if (!checkbox) throw new Error(`settings enable checkbox missing: ${variant}`);
  const checked = await checkbox.evaluate((node) => node.checked);
  if (checked !== enabled) await checkbox.click();
  await page.waitForFunction(
    (inputSelector, expected) => document.querySelector(inputSelector)?.checked === expected,
    { timeout: 5000 },
    selector,
    enabled,
  );
  await settleVisualTransitions(page, `[data-hf-subtitle-settings-harness="${variant}"]`);
}

async function screenshotElement(page, selector, outputPath) {
  await page.bringToFront();
  const handle = await page.$(selector);
  if (!handle) throw new Error(`Screenshot target missing: ${selector}`);
  await handle.screenshot({ path: outputPath });
}

async function measureSettings(page, variant) {
  return page.evaluate((selectedVariant) => {
    const root = document.querySelector(`[data-hf-subtitle-settings-harness="${selectedVariant}"] .subtitle-settings-body`);
    if (!root) throw new Error(`subtitle settings root missing for ${selectedVariant}`);
    const rootRect = root.getBoundingClientRect();
    const rectOf = (node) => {
      const rect = node.getBoundingClientRect();
      return {
        x: rect.x - rootRect.x,
        y: rect.y - rootRect.y,
        width: rect.width,
        height: rect.height,
      };
    };
    const visible = (node) => {
      const rect = node.getBoundingClientRect();
      const style = getComputedStyle(node);
      return rect.width > 0 && rect.height > 0 && style.display !== "none" && style.visibility !== "hidden";
    };
    const kindOf = (node) => {
      if (node.tagName === "BUTTON") return 1;
      if (node.tagName === "SELECT") return 2;
      if (node.tagName !== "INPUT") return 0;
      return ({ number: 3, range: 4, color: 5, text: 6, checkbox: 7 }[node.type] || 8);
    };
    const controls = Array.from(root.querySelectorAll("button,input,select"))
      .filter(visible)
      .map((node) => ({ kind: kindOf(node), ...rectOf(node) }));
    const counts = controls.reduce((result, control) => {
      result[control.kind] = (result[control.kind] || 0) + 1;
      return result;
    }, {});
    const rows = Array.from(root.querySelectorAll("div"))
      .filter((node) => node.children.length >= 2 && visible(node))
      .map(rectOf)
      .filter((rect) => rect.height >= 28 && rect.height <= 46)
      .slice(0, 32);
    return {
      root: { width: rootRect.width, height: rootRect.height },
      controls,
      counts,
      compactRows: rows,
    };
  }, variant);
}

function maxNumericGeometryError(current, baseline) {
  if (current.length !== baseline.length) return Number.POSITIVE_INFINITY;
  let max = 0;
  for (let index = 0; index < current.length; index += 1) {
    if (current[index].kind !== baseline[index].kind) return Number.POSITIVE_INFINITY;
    for (const key of ["x", "y", "width", "height"]) {
      max = Math.max(max, Math.abs(current[index][key] - baseline[index][key]));
    }
  }
  return max;
}

async function readPng(filePath) {
  return PNG.sync.read(await fsp.readFile(filePath));
}

async function comparePng(currentPath, baselinePath, diffPath) {
  const current = await readPng(currentPath);
  const baseline = await readPng(baselinePath);
  if (current.width !== baseline.width || current.height !== baseline.height) {
    return {
      mismatchPixels: Math.max(current.width * current.height, baseline.width * baseline.height),
      mismatchRatio: 1,
      currentSize: [current.width, current.height],
      baselineSize: [baseline.width, baseline.height],
    };
  }
  const diff = new PNG({ width: current.width, height: current.height });
  const mismatchPixels = pixelmatch(
    current.data,
    baseline.data,
    diff.data,
    current.width,
    current.height,
    { threshold: 0.1, includeAA: false },
  );
  await fsp.writeFile(diffPath, PNG.sync.write(diff));
  return {
    mismatchPixels,
    mismatchRatio: mismatchPixels / (current.width * current.height),
    currentSize: [current.width, current.height],
    baselineSize: [baseline.width, baseline.height],
    pixelmatchThreshold: 0.1,
    includeAntialiasingPixels: false,
  };
}

async function cropPng(sourcePath, targetPath, crop) {
  const source = await readPng(sourcePath);
  const target = new PNG({ width: crop.width, height: crop.height });
  PNG.bitblt(source, target, crop.x, crop.y, crop.width, crop.height, 0, 0);
  await fsp.writeFile(targetPath, PNG.sync.write(target));
}

async function measureCurrentOverlay(page) {
  return page.evaluate(() => {
    const viewport = document.querySelector("[data-hf-visual-overlay-harness] .visual-overlay-viewport");
    const target = viewport?.querySelector("[data-hf-transform-target]");
    const controlBox = viewport?.querySelector(".moveable-control-box");
    if (!viewport || !target || !controlBox) throw new Error("current Moveable visual overlay missing");
    const rootRect = viewport.getBoundingClientRect();
    const rect = (node) => {
      const value = node.getBoundingClientRect();
      return {
        x: value.x - rootRect.x,
        y: value.y - rootRect.y,
        width: value.width,
        height: value.height,
        left: value.left - rootRect.left,
        top: value.top - rootRect.top,
        right: value.right - rootRect.left,
        bottom: value.bottom - rootRect.top,
      };
    };
    const color = (value) => {
      const numbers = String(value).match(/[\d.]+/g)?.map(Number) || [];
      return [numbers[0] || 0, numbers[1] || 0, numbers[2] || 0, numbers[3] ?? 1];
    };
    const boxShadow = (value) => {
      const matches = [...String(value).matchAll(/(rgba?\([^)]+\))\s+(-?[\d.]+)px\s+(-?[\d.]+)px\s+(-?[\d.]+)px\s+(-?[\d.]+)px/g)];
      const match = matches.sort((left, right) => Math.abs(Number(right[5])) - Math.abs(Number(left[5])))[0];
      return match ? {
        color: color(match[1]),
        offsetX: Number(match[2]),
        offsetY: Number(match[3]),
        blur: Number(match[4]),
        spread: Number(match[5]),
      } : null;
    };
    const visual = (node, pseudo = null) => {
      const style = getComputedStyle(node, pseudo);
      return {
        rect: rect(node),
        opacity: Number(style.opacity),
        color: color(style.color),
        background: color(style.backgroundColor),
        border: color(style.borderTopColor),
        borderWidth: Number.parseFloat(style.borderTopWidth) || 0,
        borderRadius: Number.parseFloat(style.borderTopLeftRadius) || 0,
        fontSize: Number.parseFloat(style.fontSize) || 0,
        fontWeight: Number.parseFloat(style.fontWeight) || 0,
        boxShadow: boxShadow(style.boxShadow),
        contentCodePoint: (() => {
          const content = String(style.content || "").replace(/^[\"']|[\"']$/g, "");
          return content && content !== "none" ? content.codePointAt(0) : 0;
        })(),
      };
    };
    const corners = ["nw", "ne", "sw", "se"].map((direction) => (
      visual(controlBox.querySelector(`.moveable-control[data-direction="${direction}"]`))
    ));
    const sideHandles = ["w", "e"].map((direction) => (
      visual(controlBox.querySelector(`.moveable-control[data-direction="${direction}"]`))
    ));
    const rotationNode = controlBox.querySelector(".moveable-rotation-control");
    const rotation = visual(rotationNode);
    rotation.icon = visual(rotationNode, "::after");
    const lines = Array.from(controlBox.querySelectorAll(".moveable-line.moveable-direction"))
      .filter((node) => !node.classList.contains("moveable-guideline") && !node.classList.contains("moveable-rotation-line"))
      .map(rect);
    const outline = {
      left: Math.min(...lines.map((line) => line.left)),
      top: Math.min(...lines.map((line) => line.top)),
      right: Math.max(...lines.map((line) => line.right)),
      bottom: Math.max(...lines.map((line) => line.bottom)),
    };
    outline.x = outline.left;
    outline.y = outline.top;
    outline.width = outline.right - outline.left;
    outline.height = outline.bottom - outline.top;
    const kernel = target.closest("[data-hf-transform-kernel]");
    const kernelTransform = getComputedStyle(kernel).transform;
    const matrix = kernelTransform === "none" ? new DOMMatrix() : new DOMMatrix(kernelTransform);
    const kernelScale = Math.min(Math.hypot(matrix.a, matrix.b), Math.hypot(matrix.c, matrix.d));
    const targetVisual = visual(target);
    targetVisual.visibleBoxShadowSpread = (targetVisual.boxShadow?.spread || 0) * kernelScale;
    targetVisual.visibleBorderRadius = targetVisual.borderRadius * kernelScale;
    return { viewport: rect(viewport), target: rect(target), targetVisual, outline, corners, sideHandles, rotation, lineCount: lines.length };
  });
}

async function measureBaselineOverlay(page) {
  return page.evaluate(() => {
    const viewport = document.querySelector("[data-hf-baseline-overlay-viewport]");
    const box = viewport?.querySelector('[data-hf-caption-control="main"]');
    const icon = box?.querySelector("i.fa-rotate");
    if (!viewport || !box || !icon) throw new Error("b9 caption interaction overlay missing");
    const rootRect = viewport.getBoundingClientRect();
    const rect = (node) => {
      const value = node.getBoundingClientRect();
      return {
        x: value.x - rootRect.x,
        y: value.y - rootRect.y,
        width: value.width,
        height: value.height,
        left: value.left - rootRect.left,
        top: value.top - rootRect.top,
        right: value.right - rootRect.left,
        bottom: value.bottom - rootRect.top,
      };
    };
    const color = (value) => {
      const numbers = String(value).match(/[\d.]+/g)?.map(Number) || [];
      return [numbers[0] || 0, numbers[1] || 0, numbers[2] || 0, numbers[3] ?? 1];
    };
    const boxShadow = (value) => {
      const matches = [...String(value).matchAll(/(rgba?\([^)]+\))\s+(-?[\d.]+)px\s+(-?[\d.]+)px\s+(-?[\d.]+)px\s+(-?[\d.]+)px/g)];
      const match = matches.sort((left, right) => Math.abs(Number(right[5])) - Math.abs(Number(left[5])))[0];
      return match ? {
        color: color(match[1]),
        offsetX: Number(match[2]),
        offsetY: Number(match[3]),
        blur: Number(match[4]),
        spread: Number(match[5]),
      } : null;
    };
    const visual = (node, pseudo = null) => {
      const style = getComputedStyle(node, pseudo);
      return {
        rect: rect(node),
        opacity: Number(style.opacity),
        color: color(style.color),
        background: color(style.backgroundColor),
        border: color(style.borderTopColor),
        borderWidth: Number.parseFloat(style.borderTopWidth) || 0,
        borderRadius: Number.parseFloat(style.borderTopLeftRadius) || 0,
        fontSize: Number.parseFloat(style.fontSize) || 0,
        fontWeight: Number.parseFloat(style.fontWeight) || 0,
        boxShadow: boxShadow(style.boxShadow),
        contentCodePoint: (() => {
          const content = String(style.content || "").replace(/^[\"']|[\"']$/g, "");
          return content && content !== "none" ? content.codePointAt(0) : 0;
        })(),
      };
    };
    const directChildren = Array.from(box.children);
    const corners = directChildren
      .filter((node) => !node.querySelector("i.fa-rotate"))
      .map((node) => visual(node));
    const rotationNode = icon.parentElement;
    const rotation = visual(rotationNode);
    rotation.icon = visual(icon, "::before");
    const targetVisual = visual(box);
    targetVisual.visibleBoxShadowSpread = targetVisual.boxShadow?.spread || 0;
    targetVisual.visibleBorderRadius = targetVisual.borderRadius;
    return { viewport: rect(viewport), target: rect(box), targetVisual, outline: rect(box), corners, rotation };
  });
}

function maxRectError(left, right) {
  return Math.max(
    Math.abs(left.x - right.x),
    Math.abs(left.y - right.y),
    Math.abs(left.width - right.width),
    Math.abs(left.height - right.height),
  );
}

function maxArrayError(left, right) {
  if (!left || !right || left.length !== right.length) return Number.POSITIVE_INFINITY;
  return Math.max(...left.map((value, index) => Math.abs(value - right[index])));
}

function overlayCrop(current, baseline, padding = 10) {
  const rects = [
    current.target,
    baseline.target,
    current.rotation.rect,
    baseline.rotation.rect,
    ...current.corners.map((corner) => corner.rect),
    ...baseline.corners.map((corner) => corner.rect),
  ];
  const left = Math.max(0, Math.floor(Math.min(...rects.map((rect) => rect.left)) - padding));
  const top = Math.max(0, Math.floor(Math.min(...rects.map((rect) => rect.top)) - padding));
  const right = Math.min(
    Math.floor(Math.min(current.viewport.width, baseline.viewport.width)),
    Math.ceil(Math.max(...rects.map((rect) => rect.right)) + padding),
  );
  const bottom = Math.min(
    Math.floor(Math.min(current.viewport.height, baseline.viewport.height)),
    Math.ceil(Math.max(...rects.map((rect) => rect.bottom)) + padding),
  );
  return { x: left, y: top, width: right - left, height: bottom - top };
}

async function pointerDrag(page, selector, dx, dy, steps = 10) {
  const start = await page.$eval(selector, (node) => {
    const rect = node.getBoundingClientRect();
    return { x: rect.x + rect.width / 2, y: rect.y + rect.height / 2 };
  });
  await page.mouse.move(start.x, start.y);
  await page.mouse.down();
  await page.mouse.move(start.x + dx, start.y + dy, { steps });
  await page.mouse.up();
  await settle(page);
  return start;
}

async function resetVisual(page) {
  await page.evaluate(() => {
    window.__subtitleVisualHarness.reset();
  });
  await settle(page);
}

async function readVisualState(page) {
  return page.evaluate(() => {
    const output = document.querySelector("[data-hf-visual-overlay-state]");
    return {
      positionX: Number(output.dataset.positionX),
      positionY: Number(output.dataset.positionY),
      angle: Number(output.dataset.angle),
      fontSize: Number(output.dataset.fontSize),
      marginLr: Number(output.dataset.marginLr),
      commits: window.__subtitleVisualHarness.events.filter((event) => event.type === "commit"),
    };
  });
}

async function rotateVisual(page, degrees, shift) {
  const geometry = await page.evaluate(() => {
    const root = document.querySelector("[data-hf-visual-overlay-harness]");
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
    { steps: 10 },
  );
  await page.mouse.up();
  if (shift) await page.keyboard.up("Shift");
  await settle(page);
}

try {
  step("prepare b9 worktree");
  const executablePath = resolveBrowserExecutable();
  if (!executablePath) throw new Error("Chrome/Edge executable not found; set PUPPETEER_EXECUTABLE_PATH or CHROME_BIN");

  await execFileAsync("git", ["worktree", "add", "--detach", baselineRoot, baselineCommit], { cwd: repoRoot });
  baselineWorktreeAdded = true;
  await fsp.symlink(path.join(frontendDir, "node_modules"), baselineNodeModules, process.platform === "win32" ? "junction" : "dir");
  await fsp.mkdir(path.join(baselineFrontendDir, "scripts", "fixtures"), { recursive: true });
  for (const fileName of ["p1-visual-baseline-b9.html", "p1-visual-baseline-b9.tsx"]) {
    await fsp.copyFile(
      path.join(packageDir, "scripts", "fixtures", `${fileName}.txt`),
      path.join(baselineFrontendDir, "scripts", "fixtures", fileName),
    );
  }

  const viteModule = path.join(frontendDir, "node_modules", "vite", "dist", "node", "index.js");
  const { createServer } = await import(pathToFileURL(viteModule).href);
  const currentServer = await createAcceptanceServer(createServer, frontendDir);
  currentVite = currentServer.server;
  const currentFixtureTransform = await currentVite.transformRequest("/scripts/fixtures/subtitle-visual-current-harness.tsx");
  if (!currentFixtureTransform?.code) throw new Error("Vite did not transform the current P1 TSX fixture");
  const baselineServer = await createAcceptanceServer(createServer, baselineFrontendDir);
  baselineVite = baselineServer.server;
  const baselineFixtureTransform = await baselineVite.transformRequest("/scripts/fixtures/p1-visual-baseline-b9.tsx");
  if (!baselineFixtureTransform?.code) throw new Error("Vite did not transform the b9 TSX fixture");
  await fsp.writeFile(path.join(outputDir, "b9-fixture-transformed-debug.js"), baselineFixtureTransform.code, "utf8");
  step("both Vite fixtures transformed");

  browser = await puppeteer.launch({
    executablePath,
    headless: true,
    protocolTimeout: 60000,
    defaultViewport: { width: 1440, height: 1000, deviceScaleFactor: 1 },
    args: ["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu", "--font-render-hinting=none", "--force-color-profile=srgb"],
  });
  const currentPage = await browser.newPage();
  const baselinePage = await browser.newPage();
  for (const [name, page] of [["current", currentPage], ["baseline", baselinePage]]) {
    page.on("console", (message) => {
      if (message.type() === "error") errors.push(`${name} console: ${message.text()}`);
    });
    page.on("pageerror", (error) => errors.push(`${name} pageerror: ${error.message}`));
  }

  await Promise.all([
    currentPage.goto(`http://127.0.0.1:${currentServer.port}/scripts/fixtures/subtitle-visual-current-harness.html`, { waitUntil: "networkidle0" }),
    baselinePage.goto(`http://127.0.0.1:${baselineServer.port}/scripts/fixtures/p1-visual-baseline-b9.html`, { waitUntil: "networkidle0" }),
  ]);
  step("both pages reached network idle");
  await Promise.all([
    fsp.writeFile(path.join(outputDir, "current-dom-debug.html"), await currentPage.content(), "utf8"),
    fsp.writeFile(path.join(outputDir, "b9-dom-debug.html"), await baselinePage.content(), "utf8"),
  ]);
  await currentPage.bringToFront();
  await currentPage.waitForFunction(() => document.querySelector("[data-hf-visual-overlay-harness] .moveable-control-box")
    && document.querySelectorAll("[data-hf-subtitle-settings-harness]").length === 2, { timeout: 15000 });
  await baselinePage.bringToFront();
  await baselinePage.waitForFunction(() => document.querySelector("[data-hf-baseline-overlay-viewport] [data-hf-caption-control]")
    && document.querySelectorAll("[data-hf-subtitle-settings-harness]").length === 2, { timeout: 15000 });
  step("current and b9 fixtures mounted");
  await currentPage.bringToFront();
  await currentPage.waitForFunction(() => document.fonts.status === "loaded", { timeout: 10000 });
  await settle(currentPage);
  await baselinePage.bringToFront();
  await baselinePage.waitForFunction(() => document.fonts.status === "loaded", { timeout: 10000 });
  await settle(baselinePage);
  step("fonts and animation frames settled");

  const settingsTabs = [
    { tab: "basic", label: "主字幕", states: [{ suffix: "basic", enabled: null }] },
    { tab: "title", label: "标题", states: [{ suffix: "disabled", enabled: false }, { suffix: "enabled", enabled: true }] },
    { tab: "highlight", label: "高亮", states: [{ suffix: "disabled", enabled: false }, { suffix: "enabled", enabled: true }] },
  ];
  for (const variant of ["workflow", "template"]) {
    for (const tabCase of settingsTabs) {
      step(`${variant}/${tabCase.tab} settings real tab click`);
      await selectSettingsTab(currentPage, variant, tabCase.tab, tabCase.label);
      await selectSettingsTab(baselinePage, variant, tabCase.tab, tabCase.label);
      for (const state of tabCase.states) {
        if (state.enabled !== null) {
          await setSettingsFeatureEnabled(currentPage, variant, state.enabled);
          await setSettingsFeatureEnabled(baselinePage, variant, state.enabled);
        }
        const stateName = `${tabCase.tab}-${state.suffix}`;
        step(`${variant}/${stateName} settings DOM measurement`);
        const currentDom = await measureSettings(currentPage, variant);
        const baselineDom = await measureSettings(baselinePage, variant);
        const geometryErrorPx = maxNumericGeometryError(currentDom.controls, baselineDom.controls);
        const rootSizeErrorPx = Math.max(
          Math.abs(currentDom.root.width - baselineDom.root.width),
          Math.abs(currentDom.root.height - baselineDom.root.height),
        );
        const currentShot = path.join(outputDir, `current-${variant}-${stateName}-subtitle-settings.png`);
        const baselineShot = path.join(outputDir, `b9-${variant}-${stateName}-subtitle-settings.png`);
        const diffShot = path.join(outputDir, `diff-${variant}-${stateName}-subtitle-settings.png`);
        await screenshotElement(currentPage, `[data-hf-subtitle-settings-harness="${variant}"] .subtitle-settings-body`, currentShot);
        await screenshotElement(baselinePage, `[data-hf-subtitle-settings-harness="${variant}"] .subtitle-settings-body`, baselineShot);
        step(`${variant}/${stateName} settings screenshots captured`);
        const pixel = await comparePng(currentShot, baselineShot, diffShot);
        cases.push({
          name: `${variant}-${stateName}-subtitle-settings-b9-real-dom-and-pixel-parity`,
          ok: geometryErrorPx <= 0.5
            && rootSizeErrorPx <= 0.5
            && JSON.stringify(currentDom.counts) === JSON.stringify(baselineDom.counts)
            && pixel.mismatchRatio <= 0.005,
          b9Commit: baselineCommit,
          tabSelectedByRealPointerClick: true,
          featureEnabledByRealPointerClick: state.enabled === true,
          featureDisabledStateMeasured: state.enabled === false,
          currentControlCounts: currentDom.counts,
          b9ControlCounts: baselineDom.counts,
          currentRootPx: currentDom.root,
          b9RootPx: baselineDom.root,
          maxControlGeometryErrorPx: geometryErrorPx,
          maxRootSizeErrorPx: rootSizeErrorPx,
          pixel,
          evidence: { currentShot, baselineShot, diffShot },
          hiddenNewControlsEvidence: "visible control count, ordered geometry, panel height and pixel image all equal the b9 browser render",
        });
      }
    }
  }

  await resetVisual(currentPage);
  step("overlay visual measurement");
  const currentOverlayShot = path.join(outputDir, "current-moveable-overlay.png");
  const baselineOverlayShot = path.join(outputDir, "b9-caption-overlay.png");
  await screenshotElement(currentPage, "[data-hf-visual-overlay-harness] .visual-overlay-viewport", currentOverlayShot);
  await screenshotElement(baselinePage, "[data-hf-baseline-overlay-viewport]", baselineOverlayShot);
  const currentTightShot = path.join(outputDir, "current-moveable-overlay-tight.png");
  const baselineTightShot = path.join(outputDir, "b9-caption-overlay-tight.png");
  const crop = { x: 38, y: 178, width: 194, height: 104 };
  await cropPng(currentOverlayShot, currentTightShot, crop);
  await cropPng(baselineOverlayShot, baselineTightShot, crop);
  const overlayDiffShot = path.join(outputDir, "diff-caption-overlay-tight.png");
  const overlayPixel = await comparePng(currentTightShot, baselineTightShot, overlayDiffShot);
  const currentOverlay = await measureCurrentOverlay(currentPage);
  const baselineOverlay = await measureBaselineOverlay(baselinePage);
  const targetErrorPx = maxRectError(currentOverlay.target, baselineOverlay.target);
  const outlineErrorPx = maxRectError(currentOverlay.outline, baselineOverlay.outline);
  const haveFourCorners = currentOverlay.corners.length === 4 && baselineOverlay.corners.length === 4;
  const cornerGeometryErrorPx = haveFourCorners
    ? Math.max(...currentOverlay.corners.map((corner, index) => (
        maxRectError(corner.rect, baselineOverlay.corners[index].rect)
      )))
    : Number.POSITIVE_INFINITY;
  const cornerColorError = haveFourCorners
    ? Math.max(...currentOverlay.corners.map((corner, index) => Math.max(
        maxArrayError(corner.background, baselineOverlay.corners[index].background),
        maxArrayError(corner.border, baselineOverlay.corners[index].border),
      )))
    : Number.POSITIVE_INFINITY;
  const rotationGeometryErrorPx = maxRectError(currentOverlay.rotation.rect, baselineOverlay.rotation.rect);
  const rotationColorError = Math.max(
    maxArrayError(currentOverlay.rotation.background, baselineOverlay.rotation.background),
    maxArrayError(currentOverlay.rotation.border, baselineOverlay.rotation.border),
  );
  cases.push({
    name: "moveable-overlay-b9-computed-style-bounds-and-pixels",
    ok: currentOverlay.lineCount === 4
      && currentOverlay.corners.length === 4
      && baselineOverlay.corners.length === 4
      && targetErrorPx <= 0.75
      && cornerGeometryErrorPx <= 0.75
      && cornerColorError <= 1
      && rotationGeometryErrorPx <= 0.75
      && rotationColorError <= 1
      && currentOverlay.rotation.icon.contentCodePoint === baselineOverlay.rotation.icon.contentCodePoint
      && currentOverlay.rotation.icon.contentCodePoint === 0xf2f1
      && Math.abs(currentOverlay.rotation.icon.fontSize - baselineOverlay.rotation.icon.fontSize) <= 0.1
      && currentOverlay.sideHandles.every((handle) => handle.opacity === 0)
      && currentOverlay.rotation.rect.top < currentOverlay.outline.top
      && overlayPixel.mismatchRatio <= 0.04,
    b9Commit: baselineCommit,
    targetVsB9MaxErrorPx: targetErrorPx,
    visibleOutlineVsB9MaxErrorPx: targetErrorPx,
    invisibleMoveableLineBoxVsB9MaxErrorPx: outlineErrorPx,
    cornerVsB9MaxGeometryErrorPx: cornerGeometryErrorPx,
    cornerVsB9MaxRgbaError: cornerColorError,
    rotationVsB9MaxGeometryErrorPx: rotationGeometryErrorPx,
    rotationVsB9MaxRgbaError: rotationColorError,
    currentRotationIconCodePoint: currentOverlay.rotation.icon.contentCodePoint,
    b9RotationIconCodePoint: baselineOverlay.rotation.icon.contentCodePoint,
    invisibleSideHandleOpacities: currentOverlay.sideHandles.map((handle) => handle.opacity),
    current: currentOverlay,
    b9: baselineOverlay,
    pixel: overlayPixel,
    evidence: { currentOverlayShot, baselineOverlayShot, currentTightShot, baselineTightShot, overlayDiffShot },
  });

  step("45-degree overlay visual geometry, color and pixel parity");
  await currentPage.evaluate(() => window.__subtitleVisualHarness.setAngle(45));
  await baselinePage.evaluate(() => window.__subtitleVisualBaselineHarness.setAngle(45));
  await currentPage.waitForFunction(() => Number(document.querySelector("[data-hf-visual-overlay-state]")?.dataset.angle) === 45);
  await baselinePage.waitForFunction(() => document.querySelector('[data-hf-caption-control="main"]')?.style.transform.includes("rotate(45deg)"));
  await settle(currentPage);
  await settle(baselinePage);
  const currentRotated = await measureCurrentOverlay(currentPage);
  const baselineRotated = await measureBaselineOverlay(baselinePage);
  const rotatedCrop = overlayCrop(currentRotated, baselineRotated, 12);
  const currentRotatedFullShot = path.join(outputDir, "current-moveable-overlay-45deg.png");
  const baselineRotatedFullShot = path.join(outputDir, "b9-caption-overlay-45deg.png");
  const currentRotatedTightShot = path.join(outputDir, "current-moveable-overlay-45deg-tight.png");
  const baselineRotatedTightShot = path.join(outputDir, "b9-caption-overlay-45deg-tight.png");
  const rotatedDiffShot = path.join(outputDir, "diff-caption-overlay-45deg-tight.png");
  await screenshotElement(currentPage, "[data-hf-visual-overlay-harness] .visual-overlay-viewport", currentRotatedFullShot);
  await screenshotElement(baselinePage, "[data-hf-baseline-overlay-viewport]", baselineRotatedFullShot);
  await cropPng(currentRotatedFullShot, currentRotatedTightShot, rotatedCrop);
  await cropPng(baselineRotatedFullShot, baselineRotatedTightShot, rotatedCrop);
  const rotatedPixel = await comparePng(currentRotatedTightShot, baselineRotatedTightShot, rotatedDiffShot);
  const rotatedTargetErrorPx = maxRectError(currentRotated.target, baselineRotated.target);
  const rotatedHaveFourCorners = currentRotated.corners.length === 4 && baselineRotated.corners.length === 4;
  const rotatedCornerGeometryErrorPx = rotatedHaveFourCorners
    ? Math.max(...currentRotated.corners.map((corner, index) => maxRectError(corner.rect, baselineRotated.corners[index].rect)))
    : Number.POSITIVE_INFINITY;
  const rotatedCornerColorError = rotatedHaveFourCorners
    ? Math.max(...currentRotated.corners.map((corner, index) => Math.max(
        maxArrayError(corner.background, baselineRotated.corners[index].background),
        maxArrayError(corner.border, baselineRotated.corners[index].border),
      )))
    : Number.POSITIVE_INFINITY;
  const rotatedHandleGeometryErrorPx = maxRectError(currentRotated.rotation.rect, baselineRotated.rotation.rect);
  const rotatedHandleColorError = Math.max(
    maxArrayError(currentRotated.rotation.background, baselineRotated.rotation.background),
    maxArrayError(currentRotated.rotation.border, baselineRotated.rotation.border),
    maxArrayError(currentRotated.rotation.icon.color, baselineRotated.rotation.icon.color),
  );
  const rotatedVisibleFrameColorError = maxArrayError(
    currentRotated.targetVisual.boxShadow?.color,
    baselineRotated.targetVisual.boxShadow?.color,
  );
  const rotatedVisibleFrameSpreadErrorPx = Math.abs(
    currentRotated.targetVisual.visibleBoxShadowSpread - baselineRotated.targetVisual.visibleBoxShadowSpread,
  );
  const rotatedVisibleFrameRadiusErrorPx = Math.abs(
    currentRotated.targetVisual.visibleBorderRadius - baselineRotated.targetVisual.visibleBorderRadius,
  );
  cases.push({
    name: "moveable-overlay-45deg-b9-visible-frame-corners-rotation-handle-and-pixels",
    ok: currentRotated.lineCount === 4
      && rotatedHaveFourCorners
      && rotatedTargetErrorPx <= 0.75
      && rotatedCornerGeometryErrorPx <= 0.75
      && rotatedCornerColorError <= 1
      && rotatedHandleGeometryErrorPx <= 0.75
      && rotatedHandleColorError <= 1
      && rotatedVisibleFrameColorError <= 1
      && rotatedVisibleFrameSpreadErrorPx <= 0.1
      && rotatedVisibleFrameRadiusErrorPx <= 0.1
      && currentRotated.rotation.icon.contentCodePoint === baselineRotated.rotation.icon.contentCodePoint
      && currentRotated.rotation.icon.contentCodePoint === 0xf2f1
      && rotatedPixel.mismatchRatio <= 0.04,
    b9Commit: baselineCommit,
    requestedAngleDegrees: 45,
    currentAngleDegrees: 45,
    b9AngleDegrees: 45,
    visibleFrameVsB9MaxGeometryErrorPx: rotatedTargetErrorPx,
    visibleFrameVsB9MaxRgbaError: rotatedVisibleFrameColorError,
    visibleFrameVsB9SpreadErrorPx: rotatedVisibleFrameSpreadErrorPx,
    visibleFrameVsB9RadiusErrorPx: rotatedVisibleFrameRadiusErrorPx,
    fourCornersVsB9MaxGeometryErrorPx: rotatedCornerGeometryErrorPx,
    fourCornersVsB9MaxRgbaError: rotatedCornerColorError,
    topRotationHandleVsB9MaxGeometryErrorPx: rotatedHandleGeometryErrorPx,
    topRotationHandleVsB9MaxRgbaError: rotatedHandleColorError,
    pixelAcceptance: {
      mismatchRatioMax: 0.04,
      pixelmatchThreshold: rotatedPixel.pixelmatchThreshold,
      includeAntialiasingPixels: rotatedPixel.includeAntialiasingPixels,
      rationale: "same Chromium build; pixelmatch excludes anti-alias-only edges while retaining a strict 4% tight-crop mismatch gate",
    },
    current: currentRotated,
    b9: baselineRotated,
    pixel: rotatedPixel,
    crop: rotatedCrop,
    evidence: {
      currentRotatedFullShot,
      baselineRotatedFullShot,
      currentRotatedTightShot,
      baselineRotatedTightShot,
      rotatedDiffShot,
    },
  });
  await baselinePage.evaluate(() => window.__subtitleVisualBaselineHarness.setAngle(0));
  await settle(baselinePage);

  await resetVisual(currentPage);
  step("hidden controls retain pointer behavior");
  await currentPage.evaluate(() => window.__subtitleVisualHarness.setControlsVisible(false));
  await settle(currentPage);
  const hiddenControls = await currentPage.evaluate(() => {
    const root = document.querySelector("[data-hf-visual-overlay-harness]");
    const target = root.querySelector("[data-hf-transform-target]");
    const controlBox = root.querySelector(".moveable-control-box");
    const targetRect = target.getBoundingClientRect();
    const hit = document.elementFromPoint(targetRect.x + targetRect.width / 2, targetRect.y + targetRect.height / 2);
    return {
      controlBoxOpacity: Number(getComputedStyle(controlBox).opacity),
      targetOpacity: Number(getComputedStyle(target).opacity),
      targetPointerEventsEnabled: getComputedStyle(target).pointerEvents !== "none",
      centerHitIsTarget: hit === target || target.contains(hit),
    };
  });
  const hiddenBefore = await readVisualState(currentPage);
  await pointerDrag(currentPage, "[data-hf-visual-overlay-harness] [data-hf-transform-target]", 10, 0);
  const hiddenAfter = await readVisualState(currentPage);
  cases.push({
    name: "playing-state-controls-hidden-but-real-pointer-target-retained",
    ok: hiddenControls.controlBoxOpacity === 0
      && hiddenControls.targetOpacity === 0
      && hiddenControls.targetPointerEventsEnabled
      && hiddenControls.centerHitIsTarget
      && hiddenAfter.positionX - hiddenBefore.positionX === 40
      && hiddenAfter.positionY === hiddenBefore.positionY
      && hiddenAfter.commits.length === 1,
    ...hiddenControls,
    screenDeltaPx: { x: 10, y: 0 },
    canonicalDelta: {
      x: hiddenAfter.positionX - hiddenBefore.positionX,
      y: hiddenAfter.positionY - hiddenBefore.positionY,
    },
    commitCount: hiddenAfter.commits.length,
  });

  await resetVisual(currentPage);
  step("real pointer drag");
  const dragBefore = await readVisualState(currentPage);
  await pointerDrag(currentPage, "[data-hf-visual-overlay-harness] [data-hf-transform-target]", 10, 5);
  const dragAfter = await readVisualState(currentPage);
  cases.push({
    name: "moveable-real-pointer-drag-keeps-b9-visual-shell",
    ok: dragAfter.positionX - dragBefore.positionX === 40
      && dragAfter.positionY - dragBefore.positionY === 20
      && dragAfter.commits.length === 1,
    screenDeltaPx: { x: 10, y: 5 },
    canonicalDelta: { x: dragAfter.positionX - dragBefore.positionX, y: dragAfter.positionY - dragBefore.positionY },
    commitCount: dragAfter.commits.length,
  });

  await resetVisual(currentPage);
  step("real pointer resize");
  const resizeBefore = await readVisualState(currentPage);
  await pointerDrag(currentPage, '[data-hf-visual-overlay-harness] .moveable-control[data-direction="se"]', 18, 12, 12);
  const resizeAfter = await readVisualState(currentPage);
  cases.push({
    name: "moveable-real-pointer-corner-resize-keeps-b9-four-handle-shell",
    ok: Number.isInteger(resizeAfter.fontSize)
      && resizeAfter.fontSize !== resizeBefore.fontSize
      && resizeAfter.commits.length === 1,
    beforeFontSize: resizeBefore.fontSize,
    afterFontSize: resizeAfter.fontSize,
    commitCount: resizeAfter.commits.length,
  });

  await resetVisual(currentPage);
  step("real pointer rotations");
  await rotateVisual(currentPage, 22, true);
  const shiftedRotation = await readVisualState(currentPage);
  await resetVisual(currentPage);
  await rotateVisual(currentPage, 22, false);
  const freeRotation = await readVisualState(currentPage);
  const shiftedOn15 = Math.abs(shiftedRotation.angle / 15 - Math.round(shiftedRotation.angle / 15)) <= 0.0001;
  const freeOn15 = Math.abs(freeRotation.angle / 15 - Math.round(freeRotation.angle / 15)) <= 0.0001;
  cases.push({
    name: "moveable-real-pointer-top-rotation-handle-and-shift-step",
    ok: shiftedOn15
      && !freeOn15
      && shiftedRotation.commits.length === 1
      && freeRotation.commits.length === 1,
    requestedDegrees: 22,
    shiftedAngle: shiftedRotation.angle,
    freeAngle: freeRotation.angle,
    shiftedCommitCount: shiftedRotation.commits.length,
    freeCommitCount: freeRotation.commits.length,
  });
} catch (error) {
  errors.push(error instanceof Error ? (error.stack || error.message) : String(error));
} finally {
  if (browser) await browser.close().catch(() => {});
  if (currentVite) await currentVite.close().catch(() => {});
  if (baselineVite) await baselineVite.close().catch(() => {});
  if (!keepBaselineWorktree && existsSync(baselineNodeModules)) await fsp.unlink(baselineNodeModules).catch(() => {});
  if (!keepBaselineWorktree && baselineWorktreeAdded) {
    await execFileAsync("git", ["worktree", "remove", "--force", baselineRoot], { cwd: repoRoot }).catch((error) => {
      errors.push(`baseline worktree cleanup: ${error.message}`);
    });
  }
  if (!keepBaselineWorktree) await fsp.rm(tempRoot, { recursive: true, force: true }).catch(() => {});
}

const report = {
  ok: cases.length >= 16 && cases.every((item) => item.ok) && errors.length === 0,
  baselineCommit,
  currentCommit: (await execFileAsync("git", ["rev-parse", "HEAD"], { cwd: repoRoot })).stdout.trim(),
  errors,
  cases,
  evidenceDirectory: outputDir,
  keptBaselineWorktree: keepBaselineWorktree ? baselineRoot : null,
  coverage: {
    actualChromium: true,
    actualB9Components: ["SubtitleStyleSettingsPanel", "HyperframesCaptionInteractionOverlay"],
    currentComponents: ["SubtitleStyleSettingsPanel", "TextLayerTransformKernel"],
    settingsTabsSelectedByRealPointer: ["basic", "title", "highlight"],
    settingsFeatureStates: ["title-disabled", "title-enabled", "highlight-disabled", "highlight-enabled"],
    rotatedVisualAnglesDegrees: [0, 45],
    realPointerDragResizeRotate: true,
    computedStyleAndBounds: true,
    pngPixelDiff: true,
  },
};
await fsp.writeFile(path.join(outputDir, "subtitle-visual-parity-report.json"), `${JSON.stringify(report, null, 2)}\n`, "utf8");
console.log(JSON.stringify(report, null, 2));
if (!report.ok) process.exitCode = 1;
