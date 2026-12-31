import fs from "node:fs";
import fsp from "node:fs/promises";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";

import puppeteer from "puppeteer-core";
import pixelmatch from "pixelmatch";
import { PNG } from "pngjs";

import { renderCaptionLayer } from "../src/renderCaptionLayer.mjs";

const packageDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const repoRoot = path.resolve(packageDir, "..");
const backendDir = path.join(repoRoot, "backend");
const playerScript = path.join(packageDir, "node_modules", "@hyperframes", "player", "dist", "hyperframes-player.global.js");
const fontDir = path.join(backendDir, "libs", "assets", "font");
const fontPath = path.join(fontDir, "AlibabaPuHuiTi-3-105-Heavy.ttf");
const width = 540;
const height = 960;
const fps = 30;
const sampleTime = 0.3;
const expectedScale = Math.min(width / 1080, height / 1920);
const tmpRoot = await fsp.mkdtemp(path.join(os.tmpdir(), "kb-p0-title-schema-render-"));
const pythonDataDir = path.join(tmpRoot, "python-data");

const PYTHON_RESULT_MARKER = "KB_P0_TITLE_SCHEMA_RESULT=";
const PYTHON_SCRIPT = String.raw`
import json
import os
import sys
from pathlib import Path

repo_root = Path(os.environ["KB_REPO_ROOT"])
sys.path.insert(0, str(repo_root / "backend"))

from app.api.schemas.subtitle_templates import SubtitleTemplate
from app.services.subtitle_template_service import SubtitleTemplateService

user_id = "p0-title-schema-render-user"
service = SubtitleTemplateService()
base_style = {
    "font_name": "Alibaba PuHuiTi 3.0",
    "font_size": 58,
    "margin_bottom": 200,
    "margin_lr": 80,
    "font_color": "#ffffff",
    "stroke_color": "#111111",
    "stroke_width": 3,
    "italic": False,
    "bold": True,
    "underline": False,
    "keyword_enable": False,
    "keywords": [],
    "shadow_depth": 0,
    "shadow_blur": 0,
    "bg_opacity": 0,
    "align": "middle-center",
    "position_x": 0,
    "position_y": 210,
    "is_vertical": False,
    "angle": 15,
    "letter_spacing": 0,
    "line_spacing": 1.45,
    "animation": "none",
    "title_enable": True,
    "title_font_name": "Alibaba PuHuiTi 3.0",
    "title_font_size": 80,
    "title_font_color": "#ffe600",
    "title_stroke_color": "#111111",
    "title_stroke_width": 3,
    "title_bold": True,
    "title_italic": False,
    "title_shadow_depth": 0,
    "title_shadow_blur": 0,
    "title_bg_opacity": 0,
    "title_align": "middle-center",
    "title_position_x": 0,
    "title_position_y": -250,
    "title_start_time": 0,
    "title_duration": 1,
    "title_animation": "none",
    "title_is_vertical": False,
}
case_specs = [
    {"name": "main15-title0-spacing9", "title_angle": 0, "title_letter_spacing": 9},
    {"name": "main15-title13-spacing9", "title_angle": 13, "title_letter_spacing": 9},
    {"name": "main15-title0-spacing0-reference", "title_angle": 0, "title_letter_spacing": 0},
]
results = []
for spec in case_specs:
    requested_style = {**base_style, **{
        "title_angle": spec["title_angle"],
        "title_letter_spacing": spec["title_letter_spacing"],
    }}
    request_model = SubtitleTemplate(
        id="p0-title-" + spec["name"],
        name="P0 title schema " + spec["name"],
        description="Pydantic to SQLite to HyperFrames validation",
        style=requested_style,
        isDefault=False,
    )
    request_dump = request_model.model_dump()
    success, message, saved = service.create_template(request_dump, user_id)
    if not success or saved is None:
        raise RuntimeError(message or "template save failed")
    loaded_raw = service.get_template(request_model.id, user_id)
    if loaded_raw is None:
        raise RuntimeError("template load failed: " + request_model.id)
    response_model = SubtitleTemplate(**loaded_raw)
    response_style = response_model.style.model_dump()
    results.append({
        "name": spec["name"],
        "requested": {
            "angle": requested_style["angle"],
            "title_angle": requested_style["title_angle"],
            "title_letter_spacing": requested_style["title_letter_spacing"],
        },
        "after_request_model_dump": {
            "angle": request_dump["style"]["angle"],
            "title_angle": request_dump["style"].get("title_angle"),
            "title_letter_spacing": request_dump["style"].get("title_letter_spacing"),
        },
        "after_sqlite_load": {
            "angle": loaded_raw["style"].get("angle"),
            "title_angle": loaded_raw["style"].get("title_angle"),
            "title_letter_spacing": loaded_raw["style"].get("title_letter_spacing"),
        },
        "after_response_model_dump": {
            "angle": response_style["angle"],
            "title_angle": response_style.get("title_angle"),
            "title_letter_spacing": response_style.get("title_letter_spacing"),
        },
        "style": response_style,
    })

print("${PYTHON_RESULT_MARKER}" + json.dumps({"cases": results}, ensure_ascii=False))
`;

for (const [label, target] of [["HyperFrames Player", playerScript], ["caption font", fontPath]]) {
  if (!fs.existsSync(target)) throw new Error(`Missing ${label}: ${target}`);
}
await fsp.mkdir(pythonDataDir, { recursive: true });

function isRunnable(command) {
  if (!command) return false;
  if (path.isAbsolute(command) || command.includes(path.sep)) return fs.existsSync(command);
  const probe = spawnSync(command, ["--version"], { encoding: "utf8", windowsHide: true });
  return !probe.error && probe.status === 0;
}

function resolvePythonExecutable() {
  const candidates = [
    process.env.PYTHON_BIN,
    process.platform === "win32" ? path.join(repoRoot, "env", "python.exe") : path.join(repoRoot, "env", "bin", "python"),
    process.platform === "win32" ? "python" : "python3",
    "python",
  ].filter(Boolean);
  const resolved = candidates.find(isRunnable);
  if (!resolved) throw new Error("No Python interpreter found. Set PYTHON_BIN to the backend Python environment.");
  return resolved;
}

function resolveChromiumExecutable() {
  const candidates = [
    process.env.PUPPETEER_EXECUTABLE_PATH,
    process.env.CHROME_BIN,
    process.platform === "win32" ? "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe" : "",
    process.platform === "win32" ? "C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe" : "",
    process.platform === "win32" ? "C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe" : "",
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
    "/usr/bin/google-chrome",
  ].filter(Boolean);
  const resolved = candidates.find(isRunnable);
  if (!resolved) throw new Error("No Chromium/Chrome executable found. Set PUPPETEER_EXECUTABLE_PATH or CHROME_BIN.");
  return resolved;
}

function runSchemaRoundTrip() {
  const pythonExecutable = resolvePythonExecutable();
  const result = spawnSync(pythonExecutable, ["-c", PYTHON_SCRIPT], {
    cwd: backendDir,
    encoding: "utf8",
    windowsHide: true,
    maxBuffer: 10 * 1024 * 1024,
    env: {
      ...process.env,
      APP_DATA_DIR: pythonDataDir,
      APP_DB_PATH: path.join(pythonDataDir, "app.db"),
      KB_REPO_ROOT: repoRoot,
      PYTHONIOENCODING: "utf-8",
    },
  });
  if (result.error || result.status !== 0) {
    throw new Error(`Pydantic/SQLite round trip failed (${pythonExecutable}): ${result.stderr || result.stdout || result.error}`);
  }
  const markerLine = String(result.stdout || "")
    .split(/\r?\n/)
    .find((line) => line.startsWith(PYTHON_RESULT_MARKER));
  if (!markerLine) throw new Error(`Python validation did not emit its JSON marker. stdout=${result.stdout}`);
  return {
    pythonExecutable,
    ...JSON.parse(markerLine.slice(PYTHON_RESULT_MARKER.length)),
  };
}

function contentType(filePath) {
  const ext = path.extname(filePath).toLowerCase();
  if (ext === ".html") return "text/html; charset=utf-8";
  if (ext === ".js" || ext === ".mjs") return "text/javascript; charset=utf-8";
  if (ext === ".ttf") return "font/ttf";
  if (ext === ".otf") return "font/otf";
  if (ext === ".woff") return "font/woff";
  if (ext === ".woff2") return "font/woff2";
  if (ext === ".png") return "image/png";
  return "application/octet-stream";
}

function serveFile(res, filePath) {
  if (!fs.existsSync(filePath) || !fs.statSync(filePath).isFile()) {
    res.writeHead(404);
    res.end("not found");
    return;
  }
  res.writeHead(200, { "content-type": contentType(filePath) });
  fs.createReadStream(filePath).pipe(res);
}

function startStaticServer(compositionDir) {
  const resolvedCompositionDir = path.resolve(compositionDir);
  const server = http.createServer((req, res) => {
    const url = new URL(req.url || "/", "http://127.0.0.1");
    if (url.pathname === "/favicon.ico") {
      res.writeHead(204);
      res.end();
      return;
    }
    if (url.pathname === "/player.js") {
      serveFile(res, playerScript);
      return;
    }
    if (url.pathname === "/preview.html") {
      res.writeHead(200, { "content-type": "text/html; charset=utf-8" });
      res.end(`<!doctype html>
<html>
<head>
  <meta charset="utf-8" />
  <script src="/player.js"></script>
  <style>
    * { box-sizing: border-box; }
    html, body { margin: 0; width: ${width}px; height: ${height}px; overflow: hidden; background: transparent; }
    hyperframes-player { position: absolute; inset: 0; display: block; width: ${width}px; height: ${height}px; border: 0; background: transparent; }
  </style>
</head>
<body>
  <hyperframes-player id="player" src="/composition/index.html" width="${width}" height="${height}" muted audio-locked></hyperframes-player>
</body>
</html>`);
      return;
    }
    if (url.pathname.startsWith("/composition/")) {
      const relative = decodeURIComponent(url.pathname.slice("/composition/".length)) || "index.html";
      const target = path.resolve(resolvedCompositionDir, relative);
      const relation = path.relative(resolvedCompositionDir, target);
      if (relation.startsWith("..") || path.isAbsolute(relation)) {
        res.writeHead(403);
        res.end("forbidden");
        return;
      }
      serveFile(res, target);
      return;
    }
    res.writeHead(404);
    res.end("not found");
  });
  return new Promise((resolve) => {
    server.listen(0, "127.0.0.1", () => resolve({ server, port: server.address().port }));
  });
}

function readPng(filePath) {
  return PNG.sync.read(fs.readFileSync(filePath));
}

function alphaStats(png) {
  let transparent = 0;
  let translucent = 0;
  let opaque = 0;
  for (let offset = 3; offset < png.data.length; offset += 4) {
    const alpha = png.data[offset];
    if (alpha === 0) transparent += 1;
    else if (alpha === 255) opaque += 1;
    else translucent += 1;
  }
  return { transparent, translucent, opaque };
}

function translatePng(source, dx, dy) {
  const output = new PNG({ width: source.width, height: source.height });
  for (let y = 0; y < source.height; y += 1) {
    for (let x = 0; x < source.width; x += 1) {
      const sourceX = x - dx;
      const sourceY = y - dy;
      if (sourceX < 0 || sourceY < 0 || sourceX >= source.width || sourceY >= source.height) continue;
      const sourceOffset = (sourceY * source.width + sourceX) * 4;
      const outputOffset = (y * source.width + x) * 4;
      output.data.set(source.data.subarray(sourceOffset, sourceOffset + 4), outputOffset);
    }
  }
  return output;
}

function registerPlayerFrame(producer, player, tolerancePx = 1) {
  let best = null;
  for (let dy = -tolerancePx; dy <= tolerancePx; dy += 1) {
    for (let dx = -tolerancePx; dx <= tolerancePx; dx += 1) {
      const registered = translatePng(player, dx, dy);
      const mismatched = pixelmatch(producer.data, registered.data, null, producer.width, producer.height, { threshold: 0.1 });
      if (!best || mismatched < best.mismatched) best = { dx, dy, mismatched, registered };
    }
  }
  return best;
}

function compareProducerAndPlayer(caseName, producerPath, playerPath) {
  const producer = readPng(producerPath);
  const player = readPng(playerPath);
  if (producer.width !== player.width || producer.height !== player.height) {
    throw new Error(`Dimension mismatch for ${caseName}: producer=${producer.width}x${producer.height}, player=${player.width}x${player.height}`);
  }
  const rawMismatched = pixelmatch(producer.data, player.data, null, producer.width, producer.height, { threshold: 0.1 });
  const registration = registerPlayerFrame(producer, player, 1);
  const diff = new PNG({ width: producer.width, height: producer.height });
  const mismatched = pixelmatch(producer.data, registration.registered.data, diff.data, producer.width, producer.height, { threshold: 0.1 });
  const diffPath = path.join(tmpRoot, `${caseName}-producer-vs-player-diff.png`);
  const registeredPlayerPath = path.join(tmpRoot, `${caseName}-player-registered.png`);
  fs.writeFileSync(diffPath, PNG.sync.write(diff));
  fs.writeFileSync(registeredPlayerPath, PNG.sync.write(registration.registered));
  return {
    mismatchRatio: mismatched / (producer.width * producer.height),
    mismatched,
    rawMismatchRatio: rawMismatched / (producer.width * producer.height),
    rawMismatched,
    registrationOffset: { x: registration.dx, y: registration.dy },
    producerAlpha: alphaStats(producer),
    producerPath,
    playerPath,
    registeredPlayerPath,
    diffPath,
  };
}

function compareProducerCases(name, leftPath, rightPath) {
  const left = readPng(leftPath);
  const right = readPng(rightPath);
  if (left.width !== right.width || left.height !== right.height) {
    throw new Error(`Cross-case dimension mismatch for ${name}`);
  }
  const diff = new PNG({ width: left.width, height: left.height });
  const mismatched = pixelmatch(left.data, right.data, diff.data, left.width, left.height, { threshold: 0.1 });
  const diffPath = path.join(tmpRoot, `${name}-producer-diff.png`);
  fs.writeFileSync(diffPath, PNG.sync.write(diff));
  return {
    mismatched,
    mismatchRatio: mismatched / (left.width * left.height),
    leftPath,
    rightPath,
    diffPath,
  };
}

async function capturePlayerEvidence(browser, compositionDir, caseName) {
  const { server, port } = await startStaticServer(compositionDir);
  const page = await browser.newPage();
  const screenshotPath = path.join(tmpRoot, `${caseName}-player.png`);
  try {
    await page.goto(`http://127.0.0.1:${port}/preview.html`, { waitUntil: "networkidle0" });
    await page.waitForFunction(() => customElements.get("hyperframes-player"));
    await page.waitForFunction(() => document.querySelector("hyperframes-player")?.ready === true, { timeout: 15000 });
    const dom = await page.evaluate(async ({ seekTime, renderWidth, renderHeight }) => {
      const player = document.querySelector("hyperframes-player");
      player.pause();
      player.seek(seekTime);
      const frame = player.iframeElement;
      await frame.contentDocument.fonts.ready;
      await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
      const frameWindow = frame.contentWindow;
      const frameDocument = frame.contentDocument;
      const title = frameDocument.getElementById("caption-title");
      const titleText = title?.querySelector(".caption-fill-plane");
      const main = Array.from(frameDocument.querySelectorAll(".caption-group:not(#caption-title)"))
        .find((node) => {
          const computed = frameWindow.getComputedStyle(node);
          return computed.visibility !== "hidden" && Number(computed.opacity) > 0;
        });
      if (!title || !titleText || !main) throw new Error("Expected visible title and main caption DOM nodes");
      const matrixAngle = (node) => {
        const transform = frameWindow.getComputedStyle(node).transform;
        if (!transform || transform === "none") return 0;
        const matrix = new frameWindow.DOMMatrixReadOnly(transform);
        return Math.atan2(matrix.b, matrix.a) * 180 / Math.PI;
      };
      const rect = (node) => {
        const value = node.getBoundingClientRect();
        return { x: value.x, y: value.y, width: value.width, height: value.height };
      };
      const bounds = frameWindow.__kbGetCaptionBounds();
      const computedTitleLetterSpacing = frameWindow.getComputedStyle(titleText).letterSpacing;
      const parsedTitleLetterSpacing = Number.parseFloat(computedTitleLetterSpacing);
      return {
        composition: { width: renderWidth, height: renderHeight },
        title: {
          boundsReportedAngleDeg: bounds.title.angle,
          matrixAngleDeg: matrixAngle(title),
          inlineTransform: title.style.transform,
          computedTransform: frameWindow.getComputedStyle(title).transform,
          computedLetterSpacingRaw: computedTitleLetterSpacing,
          computedLetterSpacingPx: Number.isFinite(parsedTitleLetterSpacing)
            ? parsedTitleLetterSpacing
            : computedTitleLetterSpacing === "normal" ? 0 : null,
          computedFontSizePx: Number.parseFloat(frameWindow.getComputedStyle(titleText).fontSize),
          textOffsetWidthPx: titleText.offsetWidth,
          textScrollWidthPx: titleText.scrollWidth,
          textRect: rect(titleText),
          layerRect: rect(title),
        },
        main: {
          boundsReportedAngleDeg: bounds.main.angle,
          matrixAngleDeg: matrixAngle(main),
          inlineTransform: main.style.transform,
          computedTransform: frameWindow.getComputedStyle(main).transform,
          layerRect: rect(main),
        },
      };
    }, { seekTime: sampleTime, renderWidth: width, renderHeight: height });
    const clip = await page.evaluate(() => {
      const value = document.querySelector("hyperframes-player").iframeElement.getBoundingClientRect();
      return {
        x: Math.round(value.left),
        y: Math.round(value.top),
        width: Math.round(value.width),
        height: Math.round(value.height),
      };
    });
    await page.screenshot({ path: screenshotPath, clip, omitBackground: true });
    return { dom, screenshotPath };
  } finally {
    await page.close();
    await new Promise((resolve, reject) => {
      // Stop accepting connections first, then tear down Puppeteer's HTTP
      // keep-alive sockets so the smoke cannot hang after evidence is saved.
      server.close((error) => error ? reject(error) : resolve());
      server.closeIdleConnections?.();
      server.closeAllConnections?.();
    });
  }
}

const schemaRoundTrip = runSchemaRoundTrip();
const chromiumExecutable = resolveChromiumExecutable();
process.env.PUPPETEER_EXECUTABLE_PATH = chromiumExecutable;

const browser = await puppeteer.launch({
  executablePath: chromiumExecutable,
  headless: "new",
  defaultViewport: { width, height, deviceScaleFactor: 1 },
  args: [
    "--no-sandbox",
    "--disable-setuid-sandbox",
    "--disable-dev-shm-usage",
    "--enable-webgl",
    "--ignore-gpu-blocklist",
    "--use-gl=angle",
    "--use-angle=swiftshader",
    "--enable-unsafe-swiftshader",
    "--font-render-hinting=none",
    "--force-color-profile=srgb",
    `--window-size=${width},${height}`,
    "--disable-background-timer-throttling",
    "--disable-backgrounding-occluded-windows",
    "--disable-renderer-backgrounding",
    "--disable-gpu",
  ],
});

const renderedCases = [];
try {
  for (const schemaCase of schemaRoundTrip.cases) {
    const caseOutputDir = path.join(tmpRoot, schemaCase.name);
    await fsp.mkdir(caseOutputDir, { recursive: true });
    const renderResult = await renderCaptionLayer(
      {
        jobId: schemaCase.name,
        outputDir: caseOutputDir,
        width,
        height,
        duration: 1,
        displayCues: [{ text: "主字幕旋转十五度", start: 0, end: 0.55 }],
        asrWords: [],
        style: schemaCase.style,
        titleText: "标题角度字距渲染验证",
        captionOverrides: {},
        fontPaths: { main: fontPath, title: fontPath, keyword: fontPath },
      },
      { allowedRoots: [tmpRoot, fontDir], timeoutMs: 120000 },
    );
    const sampleFrameIndex = Math.round(sampleTime * fps);
    const producerPath = path.join(renderResult.framesDir, `frame_${String(sampleFrameIndex + 1).padStart(6, "0")}.png`);
    if (!fs.existsSync(producerPath)) throw new Error(`Producer frame missing: ${producerPath}`);
    const playerEvidence = await capturePlayerEvidence(browser, renderResult.workspaceDir, schemaCase.name);
    const parity = compareProducerAndPlayer(schemaCase.name, producerPath, playerEvidence.screenshotPath);
    renderedCases.push({
      name: schemaCase.name,
      persisted: schemaCase.after_response_model_dump,
      expected: {
        mainAngleDeg: 15,
        titleAngleDeg: schemaCase.after_response_model_dump.title_angle,
        titleLetterSpacingDesignPx: schemaCase.after_response_model_dump.title_letter_spacing,
        titleLetterSpacingRenderedPx: schemaCase.after_response_model_dump.title_letter_spacing * expectedScale,
      },
      dom: playerEvidence.dom,
      parity,
      render: {
        frameCount: renderResult.frameCount,
        elapsedMs: renderResult.elapsedMs,
        workspaceDir: renderResult.workspaceDir,
        producerPath,
        playerPath: playerEvidence.screenshotPath,
      },
    });
  }
} finally {
  await browser.close();
}

const byName = new Map(renderedCases.map((item) => [item.name, item]));
const zeroAngle = byName.get("main15-title0-spacing9");
const thirteenAngle = byName.get("main15-title13-spacing9");
const zeroSpacing = byName.get("main15-title0-spacing0-reference");
if (!zeroAngle || !thirteenAngle || !zeroSpacing) throw new Error("Missing an expected render case");

const crossCase = {
  titleAngle0Vs13: compareProducerCases(
    "title-angle-0-vs-13",
    zeroAngle.render.producerPath,
    thirteenAngle.render.producerPath,
  ),
  titleSpacing0Vs9: compareProducerCases(
    "title-spacing-0-vs-9",
    zeroSpacing.render.producerPath,
    zeroAngle.render.producerPath,
  ),
  titleTextOffsetWidthDeltaPx: zeroAngle.dom.title.textOffsetWidthPx - zeroSpacing.dom.title.textOffsetWidthPx,
};

const nearly = (left, right, tolerance = 0.05) => left !== null
  && left !== undefined
  && right !== null
  && right !== undefined
  && Number.isFinite(Number(left))
  && Number.isFinite(Number(right))
  && Math.abs(Number(left) - Number(right)) <= tolerance;
const selectedFieldsSurvived = schemaRoundTrip.cases.every((item) => {
  return [item.after_request_model_dump, item.after_sqlite_load, item.after_response_model_dump].every((stage) => (
    stage.angle === item.requested.angle
      && stage.title_angle === item.requested.title_angle
      && stage.title_letter_spacing === item.requested.title_letter_spacing
  ));
});
const parityOk = renderedCases.every((item) => item.parity.mismatchRatio < 0.005);
const domOk = renderedCases.every((item) => (
  nearly(item.dom.main.boundsReportedAngleDeg, item.expected.mainAngleDeg)
    && nearly(item.dom.main.matrixAngleDeg, item.expected.mainAngleDeg)
    && nearly(item.dom.title.boundsReportedAngleDeg, item.expected.titleAngleDeg)
    && nearly(item.dom.title.matrixAngleDeg, item.expected.titleAngleDeg)
    && nearly(item.dom.title.computedLetterSpacingPx, item.expected.titleLetterSpacingRenderedPx)
));
const visiblePixelChangeOk = crossCase.titleAngle0Vs13.mismatched > 0
  && crossCase.titleSpacing0Vs9.mismatched > 0
  && crossCase.titleTextOffsetWidthDeltaPx > 1;
const report = {
  ok: selectedFieldsSurvived && parityOk && domOk && visiblePixelChangeOk,
  resolution: { width, height },
  fps,
  sampleTime,
  expectedScale,
  chromiumExecutable,
  pythonExecutable: schemaRoundTrip.pythonExecutable,
  schemaRoundTrip: {
    selectedFieldsSurvived,
    cases: schemaRoundTrip.cases.map(({ style, ...evidence }) => evidence),
  },
  checks: {
    producerPlayerPixelmatchBelowHalfPercent: parityOk,
    domAnglesAndLetterSpacingMatchPersistedValues: domOk,
    producerPixelsAndTitleWidthReactToPersistedFields: visiblePixelChangeOk,
  },
  renderedCases,
  crossCase,
  outputDir: tmpRoot,
};
const reportPath = path.join(tmpRoot, "report.json");
await fsp.writeFile(reportPath, `${JSON.stringify(report, null, 2)}\n`, "utf8");
if (process.env.HF_P0_TITLE_REPORT_PATH) {
  const requestedPath = path.resolve(process.env.HF_P0_TITLE_REPORT_PATH);
  await fsp.mkdir(path.dirname(requestedPath), { recursive: true });
  await fsp.writeFile(requestedPath, `${JSON.stringify(report, null, 2)}\n`, "utf8");
}
console.log(JSON.stringify({ ...report, reportPath }, null, 2));
if (!report.ok) {
  throw new Error(`P0 title schema/render validation failed. See ${reportPath}`);
}
