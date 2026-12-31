import fs from "node:fs";
import fsp from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

import puppeteer from "puppeteer-core";
import { PNG } from "pngjs";

import { buildCoverCompositionHtml } from "../src/coverComposition.mjs";
import { renderCoverSnapshot } from "../src/renderCoverSnapshot.mjs";

const packageDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const repoRoot = path.resolve(packageDir, "..");
const fontDir = path.join(repoRoot, "backend", "libs", "assets", "font");
const width = 360;
const height = 640;

function findExecutable(candidates) {
  return candidates.find((candidate) => candidate && fs.existsSync(candidate)) || "";
}

const chromePath = findExecutable([
  process.env.PUPPETEER_EXECUTABLE_PATH,
  process.env.CHROME_BIN,
  "C:/Program Files/Google/Chrome/Application/chrome.exe",
  "C:/Program Files (x86)/Google/Chrome/Application/chrome.exe",
  "/usr/bin/chromium",
  "/usr/bin/chromium-browser",
]);
if (!chromePath) throw new Error("No Chromium/Chrome executable found");
process.env.PUPPETEER_EXECUTABLE_PATH = chromePath;

const fontPaths = fs.readdirSync(fontDir)
  .filter((name) => /\.(?:ttf|otf|woff2?)$/i.test(name))
  .map((name) => path.join(fontDir, name))
  .sort((left, right) => fs.statSync(left).size - fs.statSync(right).size)
  .slice(0, 2);
if (fontPaths.length < 2) throw new Error(`Need two real fonts under ${fontDir}`);

const tmpRoot = await fsp.mkdtemp(path.join(os.tmpdir(), "kb-hf-cover-layers-"));
const baseImagePath = path.join(tmpRoot, "base.png");
const outputPath = path.join(tmpRoot, "multilayer.png");

function createBaseImage(filePath) {
  const png = new PNG({ width, height });
  for (let y = 0; y < height; y += 1) {
    for (let x = 0; x < width; x += 1) {
      const index = (y * width + x) << 2;
      png.data[index] = Math.round(24 + 90 * x / width);
      png.data[index + 1] = Math.round(48 + 80 * y / height);
      png.data[index + 2] = 126;
      png.data[index + 3] = 255;
    }
  }
  fs.writeFileSync(filePath, PNG.sync.write(png));
}

const primaryStyle = {
  font_size: 62,
  font_color: "#fff4a8",
  stroke_color: "#101010",
  stroke_width: 5,
  shadow_color: "#000000",
  shadow_alpha: 60,
  shadow_depth: 6,
  shadow_blur: 2,
  shadow_angle: 315,
  bg_opacity: 28,
  bg_color: "#0f172a",
  bg_radius: 12,
  left_margin: 160,
  align: "middle-center",
  position_x: 0,
  position_y: -220,
  angle: 0,
  letter_spacing: 1,
  bold: true,
};
const secondaryStyle = {
  ...primaryStyle,
  font_size: 36,
  font_color: "#ffffff",
  stroke_width: 2,
  bg_opacity: 0,
  position_y: 160,
  angle: -7,
};
const unsafeText = `安全文本 <img src=x onerror="window.__injected=1"> & </script>`;
const initialLayers = [
  {
    id: "hidden-layer",
    name: "隐藏文字",
    visible: false,
    locked: true,
    order: 0,
    text: "不应渲染",
    style: secondaryStyle,
    fontFamily: "KBHF Font A",
  },
  {
    id: "primary",
    name: "主标题",
    role: "primary",
    visible: true,
    locked: false,
    order: 1,
    text: unsafeText,
    style: primaryStyle,
    fontFamily: "KBHF Font A",
  },
  {
    id: "副标题/unsafe id",
    name: "副标题",
    role: "free",
    visible: true,
    locked: true,
    order: 2,
    text: "第二文字图层",
    style: secondaryStyle,
    fontFamily: "KBHF Font B",
  },
];

createBaseImage(baseImagePath);

const browser = await puppeteer.launch({
  executablePath: chromePath,
  headless: "new",
  args: [
    "--no-sandbox",
    "--disable-setuid-sandbox",
    "--disable-dev-shm-usage",
    "--disable-gpu",
    "--use-angle=swiftshader",
    "--font-render-hinting=none",
    "--force-color-profile=srgb",
  ],
});

async function inspectPage(page) {
  return page.evaluate(async ({ unsafeText: expectedUnsafeText, nextPrimaryStyle }) => {
    await document.fonts.ready;
    await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
    const beforeAll = window.__kbGetAllCoverBounds();
    const beforeDom = Array.from(document.querySelectorAll(".cover-text-layer")).map((node) => ({
      id: node.id,
      layerId: node.dataset.layerId,
      primary: node.dataset.layerPrimary,
      locked: node.dataset.layerLocked,
      zIndex: getComputedStyle(node).zIndex,
      childClasses: Array.from(node.firstElementChild?.children || []).map((child) => child.className),
      fillText: node.querySelector(".cover-title-fill")?.textContent || "",
    }));
    const actualErrors = Object.values(beforeAll)
      .filter((entry) => entry.bounds)
      .map((entry) => {
        const node = Array.from(document.querySelectorAll(".cover-text-layer"))
          .find((candidate) => candidate.dataset.layerId === entry.id);
        const stageRect = document.getElementById("stage").getBoundingClientRect();
        const rect = node.getBoundingClientRect();
        return Math.max(
          Math.abs(entry.bounds.x - (rect.left - stageRect.left)),
          Math.abs(entry.bounds.y - (rect.top - stageRect.top)),
          Math.abs(entry.bounds.width - rect.width),
          Math.abs(entry.bounds.height - rect.height),
        );
      });
    const secondaryBefore = window.__kbGetCoverBounds("副标题/unsafe id");
    const primaryTextEscaped = document.getElementById("title-fill")?.textContent === expectedUnsafeText;
    const injectedNodeCount = document.querySelectorAll("#title-fill img, #title-fill script").length;
    const injectedFlag = Boolean(window.__injected);
    const startedAt = performance.now();
    const patchedLayers = [
      {
        id: "primary",
        role: "primary",
        visible: true,
        locked: false,
        content: { type: "binding", key: "generated_title" },
        style: nextPrimaryStyle,
      },
      {
        id: "runtime<script>",
        visible: true,
        locked: false,
        content: { type: "literal", text: "<b>运行时仍是纯文本</b>" },
        style: { ...nextPrimaryStyle, font_size: 28, position_y: 250 },
      },
    ];
    window.__kbApplyCoverLayers(patchedLayers);
    const applyDurationMs = performance.now() - startedAt;
    const runtimeNode = Array.from(document.querySelectorAll(".cover-text-layer"))
      .find((node) => node.dataset.layerId === "runtime<script>");
    const secondaryAfterRemoval = window.__kbGetCoverBounds("副标题/unsafe id");
    const primaryBeforeLegacyPatch = window.__kbGetCoverBounds();
    window.__kbApplyCoverStyle({ position_x: 90, font_size: 70 });
    const primaryAfterLegacyPatch = window.__kbGetCoverBounds();
    const runtimeEvidence = {
      layerCount: document.querySelectorAll(".cover-text-layer").length,
      id: runtimeNode?.id || "",
      text: runtimeNode?.querySelector(".cover-title-fill")?.textContent || "",
      primaryText: document.getElementById("title-fill")?.textContent || "",
      nestedMarkupCount: runtimeNode?.querySelectorAll("b,script,img").length ?? -1,
      secondaryBefore,
      secondaryAfterRemoval,
    };
    const perfLayers = Array.from({ length: 10 }, (_, index) => ({
      id: index === 0 ? "primary" : "perf-" + index,
      role: index === 0 ? "primary" : "free",
      visible: true,
      locked: false,
      content: index === 0
        ? { type: "binding", key: "generated_title" }
        : { type: "literal", text: "性能图层 " + index },
      style: { ...nextPrimaryStyle, font_size: 28, position_y: -360 + index * 72 },
    }));
    const perfDurations = [];
    for (let sample = 0; sample < 30; sample += 1) {
      const next = perfLayers.map((layer, index) => ({
        ...layer,
        style: { ...layer.style, position_x: (sample % 2) * 2 + index },
      }));
      const perfStartedAt = performance.now();
      window.__kbApplyCoverLayers(next);
      perfDurations.push(performance.now() - perfStartedAt);
    }
    perfDurations.sort((left, right) => left - right);
    const performanceEvidence = {
      layerCount: document.querySelectorAll(".cover-text-layer").length,
      samples: perfDurations.length,
      p50Ms: perfDurations[Math.floor(perfDurations.length * 0.5)],
      p95Ms: perfDurations[Math.floor(perfDurations.length * 0.95)],
      maxMs: perfDurations.at(-1),
    };
    window.__kbApplyCoverLayers([
      {
        id: "free-only",
        role: "free",
        visible: true,
        locked: false,
        content: { type: "literal", text: "无主标题时仍可渲染" },
        style: { ...nextPrimaryStyle, position_x: 30 },
      },
    ], { imageBlurStrength: 50 });
    const freeBoundsBeforeLegacyPatch = window.__kbGetCoverBounds("free-only");
    const blurAfterLayoutPatch = getComputedStyle(document.getElementById("base-cover")).filter;
    window.__kbApplyCoverStyle({ position_x: 300, font_size: 90, image_blur_strength: 20 });
    const freeBoundsAfterLegacyPatch = window.__kbGetCoverBounds("free-only");
    const zeroPrimaryEvidence = {
      defaultBounds: window.__kbGetCoverBounds(),
      freeBoundsBeforeLegacyPatch,
      freeBoundsAfterLegacyPatch,
      hasLegacyPrimaryDom: Boolean(document.getElementById("title-layer")),
      layerId: document.querySelector(".cover-text-layer")?.dataset.layerId || "",
      blurAfterLayoutPatch,
      blurAfterLegacyPatch: getComputedStyle(document.getElementById("base-cover")).filter,
    };
    return {
      apiTypes: {
        applyLayers: typeof window.__kbApplyCoverLayers,
        applyLegacyStyle: typeof window.__kbApplyCoverStyle,
        getBounds: typeof window.__kbGetCoverBounds,
        getAllBounds: typeof window.__kbGetAllCoverBounds,
      },
      stageCount: document.querySelectorAll("#stage").length,
      iframeCount: document.querySelectorAll("iframe").length,
      beforeDom,
      beforeAll,
      maxBoundsErrorPx: Math.max(0, ...actualErrors),
      primaryTextEscaped,
      injectedNodeCount,
      injectedFlag,
      applyDurationMs,
      runtime: runtimeEvidence,
      legacyPatch: {
        primaryBeforeLegacyPatch,
        primaryAfterLegacyPatch,
      },
      performance: performanceEvidence,
      zeroPrimary: zeroPrimaryEvidence,
    };
  }, { unsafeText, nextPrimaryStyle: { ...primaryStyle, position_y: -120 } });
}

let domEvidence;
try {
  const page = await browser.newPage();
  const pageErrors = [];
  page.on("pageerror", (error) => pageErrors.push(String(error)));
  const html = buildCoverCompositionHtml({
    width,
    height,
    baseImageSrc: pathToFileURL(baseImagePath).href,
    titleText: unsafeText,
    inlineGsapCode: "window.gsap={timeline:()=>({set(){}})}",
    overlayText: true,
    imageBlurStrength: 0,
    textLayers: initialLayers,
  });
  await page.setContent(html, { waitUntil: "load" });
  domEvidence = { ...(await inspectPage(page)), pageErrors };
  await page.close();

  const blurOnlyPage = await browser.newPage();
  await blurOnlyPage.setViewport({ width, height });
  const blurOnlyHtml = buildCoverCompositionHtml({
    width,
    height,
    baseImageSrc: pathToFileURL(baseImagePath).href,
    inlineGsapCode: "window.gsap={timeline:()=>({set(){}})}",
    overlayText: false,
    imageBlurStrength: 50,
    textLayers: [],
  });
  await blurOnlyPage.setContent(blurOnlyHtml, { waitUntil: "load" });
  const initialFilter = await blurOnlyPage.$eval("#base-cover", (node) => getComputedStyle(node).filter);
  await blurOnlyPage.evaluate(() => window.__kbApplyCoverLayers([], { imageBlurStrength: 0 }));
  const stage = await blurOnlyPage.$("#stage");
  const noBlurPng = PNG.sync.read(await stage.screenshot({ type: "png" }));
  await blurOnlyPage.evaluate(() => window.__kbApplyCoverLayers([], { imageBlurStrength: 50 }));
  const emptyFilter = await blurOnlyPage.$eval("#base-cover", (node) => getComputedStyle(node).filter);
  const blurPng = PNG.sync.read(await stage.screenshot({ type: "png" }));
  await blurOnlyPage.evaluate((style) => window.__kbApplyCoverLayers([{
    id: "hidden-only",
    role: "free",
    visible: false,
    locked: false,
    content: { type: "literal", text: "hidden" },
    style,
  }], { imageBlurStrength: 20 }), primaryStyle);
  const hiddenFilter = await blurOnlyPage.$eval("#base-cover", (node) => getComputedStyle(node).filter);
  let mismatchedPixels = 0;
  for (let offset = 0; offset < noBlurPng.data.length; offset += 4) {
    if (
      noBlurPng.data[offset] !== blurPng.data[offset]
      || noBlurPng.data[offset + 1] !== blurPng.data[offset + 1]
      || noBlurPng.data[offset + 2] !== blurPng.data[offset + 2]
      || noBlurPng.data[offset + 3] !== blurPng.data[offset + 3]
    ) mismatchedPixels += 1;
  }
  domEvidence.blurOnly = {
    initialFilter,
    emptyFilter,
    hiddenFilter,
    mismatchedPixels,
    totalPixels: width * height,
  };
  await blurOnlyPage.close();
} finally {
  await browser.close();
}

const renderedLayers = initialLayers.map((layer, index) => ({
  ...layer,
  fontPath: index === 2 ? fontPaths[1] : fontPaths[0],
}));
const renderResult = await renderCoverSnapshot(
  {
    jobId: "cover-multilayer-smoke",
    baseImagePath,
    outputPath,
    width,
    height,
    overlayText: true,
    imageBlurStrength: 0,
    textLayers: renderedLayers,
    quality: "draft",
  },
  { allowedRoots: [tmpRoot, fontDir], timeoutMs: 120000 },
);

const copiedFonts = fs.readdirSync(path.join(renderResult.compositionDir, "assets"))
  .filter((name) => /\.(?:ttf|otf|woff2?)$/i.test(name));
const renderedPng = PNG.sync.read(fs.readFileSync(outputPath));
const renderedHtml = fs.readFileSync(path.join(renderResult.compositionDir, "index.html"), "utf8");
const fontFaceCount = (renderedHtml.match(/@font-face\s*\{/g) || []).length;
let missingLayerFontRejected = false;
let missingLayerFontError = "";
try {
  await renderCoverSnapshot(
    {
      jobId: "cover-multilayer-missing-font",
      baseImagePath,
      outputPath: path.join(tmpRoot, "must-not-render.png"),
      width,
      height,
      textLayers: [{
        id: "primary",
        role: "primary",
        text: "missing font",
        style: primaryStyle,
        fontPath: path.join(fontDir, "kb-hf-missing-font.ttf"),
      }],
    },
    { allowedRoots: [tmpRoot, fontDir], timeoutMs: 120000 },
  );
} catch (error) {
  missingLayerFontError = error instanceof Error ? error.message : String(error);
  missingLayerFontRejected = /textLayers\[0\]\.fontPath does not exist or is not a file/.test(missingLayerFontError);
}

const beforeValues = Object.values(domEvidence.beforeAll);
const domOk = domEvidence.pageErrors.length === 0
  && Object.values(domEvidence.apiTypes).every((type) => type === "function")
  && domEvidence.stageCount === 1
  && domEvidence.iframeCount === 0
  && domEvidence.beforeDom.length === 2
  && domEvidence.beforeDom[0].id === "title-layer"
  && domEvidence.beforeDom[0].layerId === "primary"
  && domEvidence.beforeDom[0].childClasses.join("|") === "cover-title-bg|title-text cover-title-shadow|title-text cover-title-fill"
  && !/[\s/<>]/.test(domEvidence.beforeDom[1].id)
  && beforeValues.length === 3
  && domEvidence.beforeAll["hidden-layer"].visible === false
  && domEvidence.beforeAll["hidden-layer"].bounds === null
  && domEvidence.beforeAll["副标题/unsafe id"].locked === true
  && domEvidence.maxBoundsErrorPx <= 0.75
  && domEvidence.primaryTextEscaped
  && domEvidence.injectedNodeCount === 0
  && !domEvidence.injectedFlag
  && domEvidence.runtime.layerCount === 2
  && domEvidence.runtime.text === "<b>运行时仍是纯文本</b>"
  && domEvidence.runtime.primaryText === unsafeText
  && domEvidence.runtime.nestedMarkupCount === 0
  && domEvidence.runtime.secondaryBefore != null
  && domEvidence.runtime.secondaryAfterRemoval == null
  && domEvidence.legacyPatch.primaryAfterLegacyPatch.x !== domEvidence.legacyPatch.primaryBeforeLegacyPatch.x
  && (
    domEvidence.legacyPatch.primaryAfterLegacyPatch.width !== domEvidence.legacyPatch.primaryBeforeLegacyPatch.width
    || domEvidence.legacyPatch.primaryAfterLegacyPatch.height !== domEvidence.legacyPatch.primaryBeforeLegacyPatch.height
  )
  && domEvidence.performance.layerCount === 10
  && domEvidence.performance.p95Ms < 16
  && domEvidence.zeroPrimary.defaultBounds == null
  && domEvidence.zeroPrimary.freeBoundsBeforeLegacyPatch != null
  && domEvidence.zeroPrimary.freeBoundsAfterLegacyPatch.x === domEvidence.zeroPrimary.freeBoundsBeforeLegacyPatch.x
  && domEvidence.zeroPrimary.freeBoundsAfterLegacyPatch.width === domEvidence.zeroPrimary.freeBoundsBeforeLegacyPatch.width
  && !domEvidence.zeroPrimary.hasLegacyPrimaryDom
  && domEvidence.zeroPrimary.layerId === "free-only"
  && domEvidence.zeroPrimary.blurAfterLayoutPatch === "blur(9px)"
  && domEvidence.zeroPrimary.blurAfterLegacyPatch === "blur(3.6px)"
  && domEvidence.blurOnly.initialFilter === "blur(9px)"
  && domEvidence.blurOnly.emptyFilter === "blur(9px)"
  && domEvidence.blurOnly.hiddenFilter === "blur(3.6px)"
  && domEvidence.blurOnly.mismatchedPixels > 0;
const renderOk = fs.existsSync(outputPath)
  && renderedPng.width === width
  && renderedPng.height === height
  && copiedFonts.length === 2
  && fontFaceCount === 2
  && copiedFonts.every((assetName) => renderedHtml.includes(`assets/${assetName}`))
  && (renderedHtml.match(/data-composition-id="kb-cover"/g) || []).length >= 1
  && !renderedHtml.includes("<iframe")
  && missingLayerFontRejected;

const report = {
  ok: domOk && renderOk,
  domOk,
  renderOk,
  domEvidence,
  renderEvidence: {
    outputPath,
    bytes: fs.statSync(outputPath).size,
    dimensions: { width: renderedPng.width, height: renderedPng.height },
    elapsedMs: renderResult.elapsedMs,
    compositionDir: renderResult.compositionDir,
    copiedFonts,
    copiedFontCount: copiedFonts.length,
    fontFaceCount,
    sourceFontCount: new Set(renderedLayers.map((layer) => path.resolve(layer.fontPath))).size,
    iframeCountInHtml: (renderedHtml.match(/<iframe/gi) || []).length,
    missingLayerFontRejected,
    missingLayerFontError,
  },
};

console.log(JSON.stringify(report, null, 2));
if (!report.ok) throw new Error(`Cover multilayer smoke failed; temp evidence: ${tmpRoot}`);
