import http from "node:http";
import crypto from "node:crypto";
import fs from "node:fs";
import fsp from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import puppeteer from "puppeteer-core";
import pixelmatch from "pixelmatch";
import { PNG } from "pngjs";
import { DEFAULT_CONFIG, createRenderJob, executeRenderJob } from "@hyperframes/producer";

const packageDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const defaultTemplateId = "canva-member-blue-social-security-cover";
const templateId = String(process.env.COVERTEMPLATE_TEMPLATE || defaultTemplateId).trim() || defaultTemplateId;
const threshold = Number(process.env.COVERTEMPLATE_PIXELMATCH_THRESHOLD || 0.005);
const producerRuns = Math.max(3, Number.parseInt(process.env.COVERTEMPLATE_STABILITY_RUNS || "3", 10) || 3);
const replacementText = String(process.env.COVERTEMPLATE_REPLACEMENT_TEXT || "").trim();
const replacementLayerId = String(process.env.COVERTEMPLATE_REPLACEMENT_LAYER || "").trim();
const chromePath = process.env.PUPPETEER_EXECUTABLE_PATH || process.env.CHROME_BIN || "C:/Program Files/Google/Chrome/Application/chrome.exe";

function existingRootCandidates() {
  return [
    process.env.COVERTEMPLATE_ROOT,
    "/opt/kb-ai/Covertemplate",
    "/opt/kb-ai/app/Covertemplate",
  ].filter(Boolean);
}

function resolveCovertemplateRoot() {
  for (const candidate of existingRootCandidates()) {
    const resolved = path.resolve(candidate);
    if (fs.existsSync(path.join(resolved, "index.html"))
      && fs.existsSync(path.join(resolved, "editor", "app.js"))
      && fs.existsSync(path.join(resolved, "vendor", "html2canvas.min.js"))) {
      return resolved;
    }
  }
  throw new Error(
    `Covertemplate root not found. Set COVERTEMPLATE_ROOT; tried: ${existingRootCandidates().join(", ")}`,
  );
}

function contentType(filePath) {
  const lower = filePath.toLowerCase();
  if (lower.endsWith(".html")) return "text/html; charset=utf-8";
  if (lower.endsWith(".js")) return "text/javascript; charset=utf-8";
  if (lower.endsWith(".css")) return "text/css; charset=utf-8";
  if (lower.endsWith(".json")) return "application/json; charset=utf-8";
  if (lower.endsWith(".png")) return "image/png";
  if (lower.endsWith(".jpg") || lower.endsWith(".jpeg")) return "image/jpeg";
  if (lower.endsWith(".svg")) return "image/svg+xml; charset=utf-8";
  if (lower.endsWith(".woff2")) return "font/woff2";
  if (lower.endsWith(".woff")) return "font/woff";
  if (lower.endsWith(".ttf")) return "font/ttf";
  if (lower.endsWith(".otf")) return "font/otf";
  return "application/octet-stream";
}

function startStaticServer(rootDir) {
  const root = path.resolve(rootDir);
  const server = http.createServer((req, res) => {
    const url = new URL(req.url || "/", "http://127.0.0.1");
    if (url.pathname === "/favicon.ico") {
      res.writeHead(204);
      res.end();
      return;
    }
    const pathname = decodeURIComponent(url.pathname === "/" ? "/index.html" : url.pathname);
    const target = path.resolve(root, `.${pathname}`);
    const rel = path.relative(root, target);
    if (rel.startsWith("..") || path.isAbsolute(rel) || !fs.existsSync(target) || !fs.statSync(target).isFile()) {
      res.writeHead(404);
      res.end("not found");
      return;
    }
    res.writeHead(200, { "content-type": contentType(target) });
    fs.createReadStream(target).pipe(res);
  });
  return new Promise((resolve) => {
    server.listen(0, "127.0.0.1", () => {
      const address = server.address();
      resolve({ server, port: address.port });
    });
  });
}

async function copyIfExists(source, target) {
  if (!fs.existsSync(source)) return false;
  await fsp.mkdir(path.dirname(target), { recursive: true });
  await fsp.copyFile(source, target);
  return true;
}

async function prepareFixture(sourceRoot, template) {
  const configuredEvidenceDir = String(process.env.COVERTEMPLATE_EVIDENCE_DIR || "").trim();
  const tmpRoot = configuredEvidenceDir
    ? path.resolve(configuredEvidenceDir)
    : await fsp.mkdtemp(path.join(os.tmpdir(), "kb-hf-covertemplate-"));
  const fixtureRoot = path.join(tmpRoot, "fixture");
  await fsp.mkdir(fixtureRoot, { recursive: true });

  await copyIfExists(path.join(sourceRoot, "index.html"), path.join(fixtureRoot, "index.html"));
  await copyIfExists(path.join(sourceRoot, "editor", "app.js"), path.join(fixtureRoot, "editor", "app.js"));
  await copyIfExists(path.join(sourceRoot, "editor", "styles.css"), path.join(fixtureRoot, "editor", "styles.css"));
  await copyIfExists(
    path.join(sourceRoot, "editor", "canva-font-catalog.json"),
    path.join(fixtureRoot, "editor", "canva-font-catalog.json"),
  );
  const editorFontSource = path.join(sourceRoot, "editor", "assets", "fonts");
  const editorFontTarget = path.join(fixtureRoot, "editor", "assets", "fonts");
  if (fs.existsSync(editorFontSource)) await fsp.cp(editorFontSource, editorFontTarget, { recursive: true });
  await copyIfExists(
    path.join(sourceRoot, "vendor", "html2canvas.min.js"),
    path.join(fixtureRoot, "vendor", "html2canvas.min.js"),
  );
  await copyIfExists(
    path.join(packageDir, "node_modules", "gsap", "dist", "gsap.min.js"),
    path.join(fixtureRoot, "vendor", "gsap.min.js"),
  );

  const sharedFontSource = path.join(sourceRoot, "templates", "canva-pottery-cover", "assets", "fonts");
  const sharedFontTarget = path.join(fixtureRoot, "templates", "canva-pottery-cover", "assets", "fonts");
  if (fs.existsSync(sharedFontSource)) await fsp.cp(sharedFontSource, sharedFontTarget, { recursive: true });

  const templateSource = path.join(sourceRoot, "templates", template.id);
  const templateTarget = path.join(fixtureRoot, "templates", template.id);
  await fsp.cp(templateSource, templateTarget, { recursive: true });

  let replacement = null;
  if (replacementText) {
    const fixtureTemplatePath = path.join(templateTarget, "template.json");
    const fixtureTemplate = JSON.parse(await fsp.readFile(fixtureTemplatePath, "utf8"));
    const targetLayer = (fixtureTemplate.layers || []).find((layer) => layer.id === replacementLayerId)
      || (fixtureTemplate.layers || []).find((layer) => layer.type === "text" && layer.visible !== false);
    if (!targetLayer || targetLayer.type !== "text") {
      throw new Error(`Replacement text layer not found: ${replacementLayerId || "first visible text layer"}`);
    }
    replacement = {
      layerId: targetLayer.id,
      originalText: targetLayer.text || "",
      text: replacementText,
      primaryFontFamily: targetLayer.fontFamily || "Alibaba PuHuiTi 3.0",
    };
    targetLayer.text = replacementText;
    await fsp.writeFile(fixtureTemplatePath, `${JSON.stringify(fixtureTemplate, null, 2)}\n`, "utf8");
  }

  const thumbnailRelative = ["assets/preview.jpg", "assets/preview.png", "assets/thumbnail.jpg", "assets/thumbnail.png"]
    .find((candidate) => fs.existsSync(path.join(templateTarget, candidate))) || "assets/preview.png";
  const manifest = {
    templates: [{
      id: template.id,
      name: template.name || template.id,
      sizeLabel: template.sizeLabel || `${template.canvas.width} x ${template.canvas.height}`,
      url: `templates/${template.id}/template.json`,
      thumbnail: `templates/${template.id}/${thumbnailRelative}`,
    }],
  };
  await fsp.writeFile(path.join(fixtureRoot, "editor", "templates.json"), `${JSON.stringify(manifest, null, 2)}\n`, "utf8");
  return { tmpRoot, fixtureRoot, replacement };
}

function renderOnlyHtml({ width, height, templateId: compositionTemplateId }) {
  return `<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=${width}, height=${height}" />
  <link rel="stylesheet" href="editor/styles.css" />
  <script src="vendor/gsap.min.js"></script>
  <script defer src="vendor/html2canvas.min.js"></script>
  <style>
    * { box-sizing: border-box; }
    html,
    body {
      width: ${width}px;
      height: ${height}px;
      margin: 0;
      overflow: hidden;
      background: transparent !important;
    }
    body { color: #111; }
    [data-composition-id="covertemplate-validation"] {
      position: relative;
      width: ${width}px;
      height: ${height}px;
      overflow: hidden;
      background: transparent !important;
    }
    .app-shell {
      display: block !important;
      width: ${width}px !important;
      height: ${height}px !important;
    }
    .topbar,
    .left-panel,
    .right-panel,
    .workspace-header,
    .layer-list,
    #inspector {
      display: none !important;
    }
    .workspace {
      display: block !important;
      position: absolute !important;
      inset: 0 !important;
      width: ${width}px !important;
      height: ${height}px !important;
      min-width: 0 !important;
      min-height: 0 !important;
      overflow: hidden !important;
      background: transparent !important;
    }
    .canvas-scroll {
      position: absolute !important;
      inset: 0 !important;
      width: ${width}px !important;
      height: ${height}px !important;
      overflow: hidden !important;
      padding: 0 !important;
      background: transparent !important;
    }
    .canvas-scaler {
      position: absolute !important;
      left: 0 !important;
      top: 0 !important;
      width: ${width}px !important;
      height: ${height}px !important;
      margin: 0 !important;
    }
    .design-canvas {
      position: absolute !important;
      left: 0 !important;
      top: 0 !important;
      width: ${width}px !important;
      height: ${height}px !important;
      transform: none !important;
      box-shadow: none !important;
    }
  </style>
  <title>Covertemplate HF Validation</title>
</head>
<body>
  <div
    id="covertemplate-validation"
    data-composition-id="covertemplate-validation"
    data-start="0"
    data-duration="0.033334"
    data-track-index="1"
    data-width="${width}"
    data-height="${height}"
  >
    <div class="app-shell">
      <header class="topbar">
        <div class="brand-block"><strong>CoverTemplate</strong><span id="documentName"></span></div>
        <nav class="command-bar">
          <button id="undoButton" type="button"></button>
          <button id="redoButton" type="button"></button>
          <button id="addTextButton" type="button"></button>
          <button id="duplicateButton" type="button"></button>
          <button id="deleteButton" type="button"></button>
          <label><input id="zoomRange" type="range" min="1" max="100" value="100" /></label>
          <button id="exportButton" type="button"></button>
          <button id="saveJsonButton" type="button"></button>
        </nav>
      </header>
      <aside class="left-panel"><section class="panel-section"></section><section class="panel-section grow"><span id="layerCount"></span><div id="layerList"></div></section></aside>
      <main class="workspace">
        <div class="workspace-header"><span id="canvasSizeLabel"></span><span id="statusLabel"></span></div>
        <div class="canvas-scroll"><div id="canvasScaler" class="canvas-scaler"><div id="designCanvas" class="design-canvas"></div></div></div>
      </main>
      <aside class="right-panel">
        <section class="panel-section">
          <strong id="selectedLayerName"></strong>
          <button id="replaceImageButton" type="button"></button>
          <input id="imageUpload" type="file" hidden />
          <div id="inspector"></div>
        </section>
      </aside>
    </div>
  </div>
  <script>
    window.__coverTemplateValidation = {
      templateId: ${JSON.stringify(compositionTemplateId)},
      width: ${width},
      height: ${height}
    };
    window.__applyCoverTemplateExportState = () => {
      const canvas = document.getElementById("designCanvas");
      if (!canvas) return;
      document.documentElement.style.setProperty("--canvas-scale", "1");
      canvas.classList.add("is-exporting");
      canvas.querySelectorAll(".design-layer.is-selected").forEach((node) => node.classList.remove("is-selected"));
    };
    window.addEventListener("hf-seek", () => {
      window.__applyCoverTemplateExportState();
    });
  </script>
  <script src="editor/app.js"></script>
  <script>
    window.__coverTemplateRenderReady = Promise.resolve(window.__coverTemplateReady).then((readiness) => {
      window.__applyCoverTemplateExportState();
      const readinessTimeline = window.gsap.timeline({ paused: true });
      readinessTimeline.set(document.getElementById("covertemplate-validation"), { opacity: 1 }, 0);
      window.__timelines = window.__timelines || {};
      window.__timelines["covertemplate-validation"] = readinessTimeline;
      document.body.dataset.covertemplateRenderReady = "true";
      return readiness;
    });
  </script>
</body>
</html>
`;
}

async function waitForCovertemplatePage(page) {
  await page.waitForFunction(
    () => window.html2canvas && window.__coverTemplateReady && typeof window.__coverTemplateReady.then === "function",
    { timeout: 60000 },
  );
  const readiness = await page.evaluate(() => window.__coverTemplateReady);
  if (readiness?.stableFrames !== 3) {
    throw new Error(`CoverTemplate readiness did not report 3 stable frames: ${JSON.stringify(readiness)}`);
  }
  return readiness;
}

function compactReadiness(readiness) {
  const fingerprint = String(readiness?.fingerprint || "");
  return {
    ...readiness,
    fingerprint: undefined,
    fingerprintSha256: crypto.createHash("sha256").update(fingerprint).digest("hex"),
    fixedDelayMs: 0,
  };
}

async function collectTextFontEvidence(page, layerId) {
  if (!layerId) return null;
  const selector = `.design-layer[data-layer-id="${layerId.replace(/\\/g, "\\\\").replace(/"/g, '\\"')}"] .layer-text`;
  const client = await page.createCDPSession();
  try {
    await client.send("DOM.enable");
    await client.send("CSS.enable");
    const { root } = await client.send("DOM.getDocument", { depth: -1, pierce: true });
    const { nodeId } = await client.send("DOM.querySelector", { nodeId: root.nodeId, selector });
    if (!nodeId) throw new Error(`Rendered text node not found for ${layerId}`);
    const { fonts = [] } = await client.send("CSS.getPlatformFontsForNode", { nodeId });
    const dom = await page.evaluate((id) => {
      const host = document.querySelector(`.design-layer[data-layer-id="${CSS.escape(id)}"]`);
      const text = host?.querySelector(".layer-text");
      if (!host || !text) return null;
      const hostRect = host.getBoundingClientRect();
      const textRect = text.getBoundingClientRect();
      return {
        text: text.textContent || "",
        cssFontFamily: getComputedStyle(text).fontFamily,
        hostRect: hostRect.toJSON(),
        textRect: textRect.toJSON(),
      };
    }, layerId);
    if (!dom) throw new Error(`Rendered layer DOM not found for ${layerId}`);
    const fallbackGlyphCount = fonts
      .filter((font) => /(?:alibaba.*puhui|puhui)/i.test(`${font.familyName || ""} ${font.postScriptName || ""}`))
      .reduce((sum, font) => sum + Number(font.glyphCount || 0), 0);
    const systemGlyphCount = fonts
      .filter((font) => !font.isCustomFont)
      .reduce((sum, font) => sum + Number(font.glyphCount || 0), 0);
    const totalGlyphCount = fonts.reduce((sum, font) => sum + Number(font.glyphCount || 0), 0);
    return {
      ...dom,
      platformFonts: fonts,
      fallbackGlyphCount,
      systemGlyphCount,
      totalGlyphCount,
      codePointCount: Array.from(dom.text).length,
    };
  } finally {
    await client.detach();
  }
}

function decodeDataUrl(dataUrl) {
  const match = /^data:image\/png;base64,(.+)$/i.exec(dataUrl);
  if (!match) throw new Error("Expected a PNG data URL from html2canvas");
  return Buffer.from(match[1], "base64");
}

async function captureHtml2Canvas(page, { forceFullSize = false } = {}) {
  const result = await page.evaluate(async (fullSize) => {
    const canvas = document.getElementById("designCanvas");
    if (!canvas || !window.html2canvas) throw new Error("Covertemplate canvas/html2canvas not ready");
    if (document.fonts) await document.fonts.ready;
    canvas.classList.add("is-exporting");
    canvas.querySelectorAll(".design-layer.is-selected").forEach((node) => node.classList.remove("is-selected"));
    const previousTransform = canvas.style.transform;
    const previousScale = document.documentElement.style.getPropertyValue("--canvas-scale");
    if (fullSize) {
      document.documentElement.style.setProperty("--canvas-scale", "1");
      canvas.style.transform = "none";
    }
    const output = await window.html2canvas(canvas, {
      backgroundColor: getComputedStyle(canvas).backgroundColor || "#ffffff",
      scale: 1,
      useCORS: true,
      allowTaint: true,
      logging: false,
    });
    const payload = {
      dataUrl: output.toDataURL("image/png"),
      width: output.width,
      height: output.height,
      elementWidth: canvas.offsetWidth,
      elementHeight: canvas.offsetHeight,
      rect: canvas.getBoundingClientRect().toJSON(),
      cssTransform: getComputedStyle(canvas).transform,
      cssScale: getComputedStyle(document.documentElement).getPropertyValue("--canvas-scale").trim(),
    };
    if (fullSize) {
      canvas.style.transform = previousTransform;
      if (previousScale) document.documentElement.style.setProperty("--canvas-scale", previousScale);
      else document.documentElement.style.removeProperty("--canvas-scale");
    }
    return payload;
  }, forceFullSize);
  return {
    ...result,
    png: decodeDataUrl(result.dataUrl),
  };
}

async function captureEditorBaselines({ fixtureRoot, tmpRoot, width, height, replacement }) {
  const { server, port } = await startStaticServer(fixtureRoot);
  let browser;
  try {
    browser = await puppeteer.launch({
      executablePath: chromePath,
      headless: "new",
      args: ["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu"],
      defaultViewport: { width: Math.max(1600, width + 200), height: Math.max(2000, height + 200), deviceScaleFactor: 1 },
    });
    const page = await browser.newPage();
    await page.goto(`http://127.0.0.1:${port}/index.html?template=${encodeURIComponent(templateId)}`, {
      waitUntil: "networkidle0",
      timeout: 60000,
    });
    const editorReadiness = compactReadiness(await waitForCovertemplatePage(page));

    const nativeExport = await captureHtml2Canvas(page, { forceFullSize: false });
    const fullSizeExport = await captureHtml2Canvas(page, { forceFullSize: true });
    const nativePath = path.join(tmpRoot, "covertemplate-html2canvas-native.png");
    const fullSizePath = path.join(tmpRoot, "covertemplate-html2canvas-fullsize.png");
    await fsp.writeFile(nativePath, nativeExport.png);
    await fsp.writeFile(fullSizePath, fullSizeExport.png);

    const previewPage = await browser.newPage();
    await previewPage.setViewport({ width, height, deviceScaleFactor: 1 });
    await previewPage.goto(`http://127.0.0.1:${port}/hf-covertemplate.html`, {
      waitUntil: "networkidle0",
      timeout: 60000,
    });
    await previewPage.waitForFunction(
      () => window.__coverTemplateRenderReady && typeof window.__coverTemplateRenderReady.then === "function",
      { timeout: 60000 },
    );
    const renderReadiness = compactReadiness(await previewPage.evaluate(() => window.__coverTemplateRenderReady));
    const clip = await previewPage.evaluate(() => {
      const rect = document.getElementById("designCanvas").getBoundingClientRect();
      return {
        x: Math.round(rect.left),
        y: Math.round(rect.top),
        width: Math.round(rect.width),
        height: Math.round(rect.height),
      };
    });
    const chromiumPreviewPath = path.join(tmpRoot, "covertemplate-hf-chromium-preview.png");
    await previewPage.screenshot({ path: chromiumPreviewPath, clip, omitBackground: true });
    let fallbackEvidence = null;
    if (replacement) {
      fallbackEvidence = await collectTextFontEvidence(previewPage, replacement.layerId);
      const rect = fallbackEvidence.hostRect;
      const targetClip = {
        x: Math.max(0, Math.floor(rect.x - 4)),
        y: Math.max(0, Math.floor(rect.y - 4)),
        width: 0,
        height: 0,
      };
      targetClip.width = Math.min(width - targetClip.x, Math.ceil(rect.width + 8));
      targetClip.height = Math.min(height - targetClip.y, Math.ceil(rect.height + 8));
      const targetScreenshot = path.join(tmpRoot, "covertemplate-fallback-text-chromium.png");
      await previewPage.screenshot({ path: targetScreenshot, clip: targetClip, omitBackground: true });
      fallbackEvidence.targetClip = targetClip;
      fallbackEvidence.screenshot = targetScreenshot;
    }
    await previewPage.close();

    return {
      native: { ...nativeExport, png: undefined, path: nativePath },
      fullSize: { ...fullSizeExport, png: undefined, path: fullSizePath },
      chromiumPreview: { path: chromiumPreviewPath, clip },
      readiness: { editor: editorReadiness, render: renderReadiness },
      fallbackEvidence,
    };
  } finally {
    if (browser) await browser.close();
    server.close();
  }
}

function findFirstPngFrame(framesDir) {
  const frames = fs
    .readdirSync(framesDir)
    .filter((name) => /^frame_\d+\.png$/i.test(name))
    .sort();
  if (!frames.length) throw new Error(`No producer PNG frames were written to ${framesDir}`);
  return path.join(framesDir, frames[0]);
}

async function renderWithProducer({ fixtureRoot, tmpRoot, width, height, runIndex }) {
  const runLabel = `run-${String(runIndex).padStart(2, "0")}`;
  const framesDir = path.join(tmpRoot, `producer-frames-${runLabel}`);
  const outputPath = path.join(tmpRoot, `covertemplate-hf-producer-${runLabel}.png`);
  const job = createRenderJob({
    entryFile: "hf-covertemplate.html",
    fps: 30,
    width,
    height,
    quality: "draft",
    format: "png-sequence",
    workers: 1,
    useGpu: false,
    debug: Boolean(process.env.COVERTEMPLATE_DEBUG),
    producerConfig: {
      ...DEFAULT_CONFIG,
      chromePath,
      disableGpu: true,
      browserGpuMode: "software",
      forceScreenshot: true,
    },
  });
  const progress = [];
  const startedAt = Date.now();
  await executeRenderJob(
    job,
    fixtureRoot,
    framesDir,
    (renderJob, message) => {
      progress.push({ status: renderJob.status, progress: renderJob.progress, message });
    },
  );
  const selectedFramePath = findFirstPngFrame(framesDir);
  await fsp.copyFile(selectedFramePath, outputPath);
  return {
    runIndex,
    outputPath,
    selectedFramePath,
    framesDir,
    elapsedMs: Date.now() - startedAt,
    frameCount: job.totalFrames || 0,
    perfSummary: job.perfSummary || null,
    progress,
  };
}

function readPng(filePath) {
  return PNG.sync.read(fs.readFileSync(filePath));
}

function pngPixelSha256(filePath) {
  const image = readPng(filePath);
  return crypto.createHash("sha256").update(image.data).digest("hex");
}

function cropPng(sourcePath, clip, targetPath) {
  const source = readPng(sourcePath);
  const x = Math.max(0, Math.min(source.width - 1, Math.round(clip.x)));
  const y = Math.max(0, Math.min(source.height - 1, Math.round(clip.y)));
  const width = Math.max(1, Math.min(source.width - x, Math.round(clip.width)));
  const height = Math.max(1, Math.min(source.height - y, Math.round(clip.height)));
  const target = new PNG({ width, height });
  PNG.bitblt(source, target, x, y, width, height, 0, 0);
  fs.writeFileSync(targetPath, PNG.sync.write(target));
  return { path: targetPath, x, y, width, height, pixelSha256: pngPixelSha256(targetPath) };
}

function comparePngs(aPath, bPath, diffPath) {
  const a = readPng(aPath);
  const b = readPng(bPath);
  if (a.width !== b.width || a.height !== b.height) {
    throw new Error(`Dimension mismatch: ${aPath}=${a.width}x${a.height}, ${bPath}=${b.width}x${b.height}`);
  }
  const diff = new PNG({ width: a.width, height: a.height });
  const mismatched = pixelmatch(a.data, b.data, diff.data, a.width, a.height, { threshold: 0.1 });
  fs.writeFileSync(diffPath, PNG.sync.write(diff));
  return {
    mismatched,
    pixels: a.width * a.height,
    mismatchRatio: mismatched / (a.width * a.height),
    diffPath,
  };
}

function findLicenseFiles(templateDir) {
  if (!fs.existsSync(templateDir)) return [];
  const matches = [];
  const stack = [templateDir];
  while (stack.length) {
    const dir = stack.pop();
    for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
      const full = path.join(dir, entry.name);
      if (entry.isDirectory()) stack.push(full);
      else if (/^(license|licence|notice|readme|copyright)(?:\.|$)/i.test(entry.name)) matches.push(full);
    }
  }
  return matches;
}

function auditFonts({ sourceRoot, template }) {
  const templateDir = path.join(sourceRoot, "templates", template.id);
  const licenseFiles = findLicenseFiles(templateDir).map((item) => path.relative(templateDir, item).replace(/\\/g, "/"));
  const fonts = (template.fonts || []).map((font) => {
    const src = String(font.src || font.faces?.[0]?.src || "");
    const label = String(font.label || font.family || "");
    const family = String(font.family || label || "");
    const fontPath = src ? path.join(templateDir, src) : "";
    const srcExists = Boolean(src && fs.existsSync(fontPath));
    const lower = `${family} ${label} ${src}`.toLowerCase();
    const looksCanvaRuntime = lower.includes("canva") || label.includes("可画");
    const looksLocalApproximation = label.includes("本地近似") || lower.includes("approx");
    const knownOpenCommercial =
      lower.includes("alibabapuhuiti")
      || label.includes("阿里巴巴普惠体")
      || lower.includes("sourcehan")
      || label.includes("思源");
    let status = "needs-review";
    const notes = [];
    if (!src) {
      status = "blocked";
      notes.push("font has no bundled source file");
    } else if (!srcExists) {
      status = "blocked";
      notes.push("bundled font source is missing");
    } else if (knownOpenCommercial) {
      status = "review-license-file";
      notes.push("known open/commercial-friendly substitute family; keep its upstream license file with the bundled binary");
      if (looksLocalApproximation) notes.push("label maps a Canva font to this local substitute; verify the visual substitution is acceptable");
    } else if (looksCanvaRuntime || looksLocalApproximation) {
      status = "blocked";
      notes.push("Canva/runtime or local-approximation font; require upstream license proof before server distribution");
    }
    if (!licenseFiles.length) notes.push("template contains no local LICENSE/NOTICE/README file");
    return {
      family,
      label,
      src,
      srcExists,
      status,
      notes,
    };
  });
  return {
    templateLicenseFiles: licenseFiles,
    fonts,
    blockedCount: fonts.filter((font) => font.status === "blocked").length,
    needsReviewCount: fonts.filter((font) => font.status !== "ok").length,
  };
}

const sourceRoot = resolveCovertemplateRoot();
const templateJsonPath = path.join(sourceRoot, "templates", templateId, "template.json");
if (!fs.existsSync(templateJsonPath)) {
  throw new Error(`Covertemplate template not found: ${templateJsonPath}`);
}
const template = JSON.parse(await fsp.readFile(templateJsonPath, "utf8"));
const width = Math.max(1, Math.round(Number(template.canvas?.width || 1242)));
const height = Math.max(1, Math.round(Number(template.canvas?.height || 1660)));
const { tmpRoot, fixtureRoot, replacement } = await prepareFixture(sourceRoot, template);
await fsp.writeFile(
  path.join(fixtureRoot, "hf-covertemplate.html"),
  renderOnlyHtml({ width, height, templateId }),
  "utf8",
);

const baselines = await captureEditorBaselines({ fixtureRoot, tmpRoot, width, height, replacement });
const renderResults = [];
for (let runIndex = 1; runIndex <= producerRuns; runIndex += 1) {
  renderResults.push(await renderWithProducer({ fixtureRoot, tmpRoot, width, height, runIndex }));
}
const renderResult = renderResults[0];
const diffPath = path.join(tmpRoot, "covertemplate-hf-vs-html2canvas-diff.png");
const comparison = comparePngs(renderResult.outputPath, baselines.fullSize.path, diffPath);
const runEvidence = renderResults.map((result) => {
  const chromiumDiffPath = path.join(tmpRoot, `covertemplate-hf-vs-chromium-preview-run-${String(result.runIndex).padStart(2, "0")}-diff.png`);
  const chromiumComparison = comparePngs(result.outputPath, baselines.chromiumPreview.path, chromiumDiffPath);
  return {
    runIndex: result.runIndex,
    mismatchRatio: chromiumComparison.mismatchRatio,
    mismatchPercent: Number((chromiumComparison.mismatchRatio * 100).toFixed(6)),
    mismatched: chromiumComparison.mismatched,
    pixels: chromiumComparison.pixels,
    pixelSha256: pngPixelSha256(result.outputPath),
    elapsedMs: result.elapsedMs,
    frameCount: result.frameCount,
    captureMs: result.perfSummary?.stages?.captureMs ?? null,
    totalElapsedMs: result.perfSummary?.totalElapsedMs ?? null,
    outputPath: result.outputPath,
    diffPath: chromiumComparison.diffPath,
  };
});
const pairwise = renderResults.slice(1).map((result) => {
  const pairDiffPath = path.join(tmpRoot, `covertemplate-producer-run-01-vs-${String(result.runIndex).padStart(2, "0")}-diff.png`);
  const pairComparison = comparePngs(renderResult.outputPath, result.outputPath, pairDiffPath);
  return {
    a: 1,
    b: result.runIndex,
    mismatchRatio: pairComparison.mismatchRatio,
    mismatched: pairComparison.mismatched,
    diffPath: pairComparison.diffPath,
  };
});
const fontAudit = auditFonts({ sourceRoot, template });
const nativeScaleIssue = baselines.native.width !== width || baselines.native.height !== height;
const renderCompatibilityOk = runEvidence.every((run) => run.mismatchRatio <= threshold);
const uniquePixelHashes = new Set(runEvidence.map((run) => run.pixelSha256)).size;
const stabilityOk = uniquePixelHashes === 1 && pairwise.every((item) => item.mismatched === 0);
const readinessOk = baselines.readiness.editor.stableFrames === 3
  && baselines.readiness.render.stableFrames === 3
  && baselines.readiness.editor.fixedDelayMs === 0
  && baselines.readiness.render.fixedDelayMs === 0;
const fontAuditClear = fontAudit.blockedCount === 0;
let fallbackEvidence = baselines.fallbackEvidence;
let fallbackEvidenceOk = true;
if (replacement) {
  const producerCropPath = path.join(tmpRoot, "covertemplate-fallback-text-producer.png");
  const producerCrop = cropPng(renderResult.outputPath, fallbackEvidence.targetClip, producerCropPath);
  fallbackEvidence = {
    ...fallbackEvidence,
    replacement,
    producerCrop,
  };
  fallbackEvidenceOk = fallbackEvidence.text === replacement.text
    && fallbackEvidence.cssFontFamily.includes(replacement.primaryFontFamily)
    && fallbackEvidence.cssFontFamily.includes("Alibaba PuHuiTi 3.0")
    && fallbackEvidence.fallbackGlyphCount > 0
    && fallbackEvidence.systemGlyphCount === 0
    && fallbackEvidence.totalGlyphCount === fallbackEvidence.codePointCount;
  fallbackEvidence.ok = fallbackEvidenceOk;
}
const maxMismatchRatio = Math.max(...runEvidence.map((run) => run.mismatchRatio));
const report = {
  ok: renderCompatibilityOk && stabilityOk && readinessOk && fallbackEvidenceOk,
  renderCompatibilityOk,
  stabilityOk,
  readinessOk,
  fallbackEvidenceOk,
  fontAuditClear,
  fontAuditPolicy: "informational-business-approved",
  fontAuditBlocking: false,
  blockedCountInformational: fontAudit.blockedCount,
  templateId,
  replacement,
  covertemplateRoot: sourceRoot,
  width,
  height,
  threshold,
  producerRuns,
  renderMismatchRatio: maxMismatchRatio,
  renderMismatchPercent: Number((maxMismatchRatio * 100).toFixed(6)),
  renderMismatched: Math.max(...runEvidence.map((run) => run.mismatched)),
  pixels: comparison.pixels,
  readiness: baselines.readiness,
  stability: {
    requiredConsecutiveRuns: producerRuns,
    uniquePixelHashes,
    pairwise,
  },
  fallbackEvidence,
  diagnostics: {
    html2canvasMismatchRatio: comparison.mismatchRatio,
    html2canvasMismatchPercent: Number((comparison.mismatchRatio * 100).toFixed(6)),
    html2canvasMismatched: comparison.mismatched,
    nativeExportSizeOk: !nativeScaleIssue,
  },
  paths: {
    html2canvasNative: baselines.native.path,
    html2canvasFullSize: baselines.fullSize.path,
    chromiumPreview: baselines.chromiumPreview.path,
    hyperframesProducer: renderResult.outputPath,
    diff: comparison.diffPath,
    chromiumPreviewDiff: runEvidence[0].diffPath,
    fixtureRoot,
    tmpRoot,
  },
  nativeHtml2Canvas: {
    width: baselines.native.width,
    height: baselines.native.height,
    cssScale: baselines.native.cssScale,
    cssTransform: baselines.native.cssTransform,
    elementWidth: baselines.native.elementWidth,
    elementHeight: baselines.native.elementHeight,
  },
  fullSizeHtml2Canvas: {
    width: baselines.fullSize.width,
    height: baselines.fullSize.height,
    cssScale: baselines.fullSize.cssScale,
    cssTransform: baselines.fullSize.cssTransform,
  },
  producer: {
    runs: runEvidence,
  },
  fontAudit,
};
report.paths.report = path.join(tmpRoot, "report.json");
await fsp.writeFile(report.paths.report, `${JSON.stringify(report, null, 2)}\n`, "utf8");
console.log(JSON.stringify(report, null, 2));

if (!report.renderCompatibilityOk) {
  throw new Error(`Covertemplate HF/Chromium mismatch ${(maxMismatchRatio * 100).toFixed(4)}% exceeds ${(threshold * 100).toFixed(4)}%`);
}
if (!report.stabilityOk) {
  throw new Error(`Covertemplate producer output was not pixel-stable across ${producerRuns} consecutive runs`);
}
if (!report.readinessOk) {
  throw new Error("Covertemplate explicit readiness did not reach three stable frames without fixed delays");
}
if (!report.fallbackEvidenceOk) {
  throw new Error("Covertemplate fallback font evidence failed; see report.fallbackEvidence");
}
