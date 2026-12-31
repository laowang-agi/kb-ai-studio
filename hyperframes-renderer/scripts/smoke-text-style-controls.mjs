import fs from "node:fs";
import fsp from "node:fs/promises";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

import puppeteer from "puppeteer-core";
import pixelmatch from "pixelmatch";
import { PNG } from "pngjs";

import { buildCaptionCompositionHtml } from "../src/captionComposition.mjs";
import { buildCoverCompositionHtml } from "../src/coverComposition.mjs";

const packageDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const repoRoot = path.resolve(packageDir, "..");
const fontPath = path.resolve(
  process.env.HF_TEXT_STYLE_FONT
    || path.join(repoRoot, "backend", "libs", "assets", "font", "AlibabaPuHuiTi-3-55-Regular.ttf"),
);
const gsapPath = path.join(packageDir, "node_modules", "gsap", "dist", "gsap.min.js");
const executablePath = process.env.PUPPETEER_EXECUTABLE_PATH || process.env.CHROME_BIN;
const width = 540;
const height = 960;
const scale = 0.5;
const basePadding = 10 * scale;
const tmpRoot = await fsp.mkdtemp(path.join(os.tmpdir(), "kb-hf-text-styles-"));

for (const [label, target] of [["font", fontPath], ["GSAP", gsapPath]]) {
  if (!fs.existsSync(target)) throw new Error(`Missing ${label}: ${target}`);
}
if (!executablePath) throw new Error("Set PUPPETEER_EXECUTABLE_PATH or CHROME_BIN before running smoke:text-styles");

const shortText = "\u5b57\u5e55\u6837\u5f0f\u6d4b\u91cf";
const longText = "\u80cc\u666f\u6846\u5fc5\u987b\u5728\u53ef\u7528\u5bbd\u5ea6\u5185\u6b63\u786e\u6362\u884c\u800c\u4e0d\u80fd\u8d8a\u754c";
const captionStyle = {
  font_size: 90,
  font_color: "#ffffff",
  stroke_width: 0,
  shadow_depth: 0,
  shadow_blur: 0,
  bold: false,
  letter_spacing: 0,
  line_spacing: 1.45,
  margin_lr: 80,
  align: "middle-center",
  position_x: 0,
  position_y: 0,
  animation: "none",
  bg_color: "#ef4444",
  bg_opacity: 100,
  bg_width_offset: 0,
  bg_height_offset: 0,
  bg_radius: 0,
  keyword_enable: true,
  keywords: ["\u6837"],
  keyword_font_size: 90,
  keyword_font_color: "#ffffff",
  keyword_bold: false,
  keyword_bg_color: "#2563eb",
  keyword_bg_opacity: 0,
  keyword_bg_width_offset: 0,
  keyword_bg_height_offset: 0,
};
const captionHtml = buildCaptionCompositionHtml({
  width,
  height,
  duration: 4,
  displayCues: [
    { text: shortText, start: 0.1, end: 1.5 },
    { text: longText, start: 2, end: 3.5 },
  ],
  style: captionStyle,
  fontSources: { main: "/font.ttf", title: "/font.ttf", keyword: "/font.ttf" },
  gsapSrc: "/gsap.js",
});
const coverHtml = buildCoverCompositionHtml({
  width,
  height,
  baseImageSrc: "data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7",
  fontSrc: "/font.ttf",
  gsapSrc: "/gsap.js",
  titleText: shortText,
  style: {
    font_size: 90,
    font_color: "#ffffff",
    stroke_width: 0,
    shadow_depth: 0,
    shadow_blur: 0,
    bold: false,
    letter_spacing: 0,
    left_margin: 80,
    align: "middle-center",
    position_x: 0,
    position_y: 0,
    bg_color: "#ef4444",
    bg_opacity: 100,
    bg_width_offset: 0,
    bg_height_offset: 0,
    bg_radius: 0,
  },
});

function serveBuffer(res, contentType, buffer) {
  res.writeHead(200, { "content-type": contentType, "cache-control": "no-store" });
  res.end(buffer);
}

function startServer() {
  const server = http.createServer((req, res) => {
    const url = new URL(req.url || "/", "http://127.0.0.1");
    if (url.pathname === "/caption.html") return serveBuffer(res, "text/html; charset=utf-8", captionHtml);
    if (url.pathname === "/cover.html") return serveBuffer(res, "text/html; charset=utf-8", coverHtml);
    if (url.pathname === "/font.ttf") return serveBuffer(res, "font/ttf", fs.readFileSync(fontPath));
    if (url.pathname === "/gsap.js") return serveBuffer(res, "text/javascript; charset=utf-8", fs.readFileSync(gsapPath));
    if (url.pathname === "/favicon.ico") {
      res.writeHead(204);
      res.end();
      return;
    }
    res.writeHead(404);
    res.end("not found");
  });
  return new Promise((resolve) => server.listen(0, "127.0.0.1", () => resolve({ server, port: server.address().port })));
}

async function settle(page) {
  await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))));
}

function readPng(buffer) {
  return PNG.sync.read(buffer);
}

function mismatch(left, right) {
  return pixelmatch(left.data, right.data, null, left.width, left.height, { threshold: 0.1 });
}

function closeTo(actual, expected, tolerance = 0.35) {
  return Math.abs(Number(actual) - Number(expected)) <= tolerance;
}

const { server, port } = await startServer();
let browser = null;
const failures = [];
let captionMetrics = null;
let coverMetrics = null;
try {
  browser = await puppeteer.launch({
    executablePath,
    headless: true,
    defaultViewport: { width, height, deviceScaleFactor: 1 },
    args: ["--no-sandbox", "--disable-dev-shm-usage", "--font-render-hinting=none", "--force-color-profile=srgb"],
  });

  const captionPage = await browser.newPage();
  await captionPage.goto(`http://127.0.0.1:${port}/caption.html`, { waitUntil: "networkidle0" });
  await captionPage.evaluate(async () => {
    await document.fonts.ready;
    window.__timelines.captions.seek(0.8);
  });
  await settle(captionPage);

  const measureCaption = async (patch, time = 0.8) => {
    const result = await captionPage.evaluate(({ nextStyle, seekTime }) => {
      window.__kbApplyCaptionStyle(nextStyle);
      window.__timelines.captions.seek(seekTime);
      const group = Array.from(document.querySelectorAll(".caption-group:not(#caption-title)"))
        .find((node) => Number(getComputedStyle(node).opacity) > 0);
      if (!group) throw new Error("No visible caption group");
      const text = group.querySelector(".caption-fill-plane");
      const word = group.querySelector(".caption-fill-plane .caption-word");
      const keyword = group.querySelector(".caption-fill-plane .caption-word.keyword");
      const background = group.querySelector(".caption-bg");
      const textRect = text.getBoundingClientRect();
      const backgroundRect = background.getBoundingClientRect();
      const computedText = getComputedStyle(text);
      const fontSize = Number.parseFloat(computedText.fontSize);
      const lineHeight = Number.parseFloat(computedText.lineHeight);
      const keywordStyle = keyword ? getComputedStyle(keyword) : null;
      const keywordRect = keyword?.getBoundingClientRect();
      const keywordTransform = keywordStyle?.transform || "none";
      const keywordScale = keywordTransform === "none"
        ? 1
        : Math.hypot(
            new DOMMatrixReadOnly(keywordTransform).a,
            new DOMMatrixReadOnly(keywordTransform).b,
          );
      const outerLineLeading = Math.max(0, (lineHeight - fontSize) / 2);
      const lineNodes = Array.from(group.querySelectorAll(".caption-fill-plane .caption-word"));
      return {
        textWidth: textRect.width,
        textHeight: textRect.height,
        backgroundWidth: backgroundRect.width,
        backgroundHeight: backgroundRect.height,
        backgroundPadX: (backgroundRect.width - textRect.width) / 2,
        backgroundPadY: (backgroundRect.height - textRect.height) / 2,
        backgroundVisualPadY: (backgroundRect.height - (textRect.height - outerLineLeading * 2)) / 2,
        groupMaxWidth: Number.parseFloat(group.style.maxWidth),
        lineCount: new Set(lineNodes.map((node) => node.offsetTop)).size,
        fontSize,
        lineHeight,
        lineHeightRatio: lineHeight / Math.max(1, fontSize),
        textDecorationLine: computedText.textDecorationLine,
        textLetterSpacing: computedText.letterSpacing,
        wordLetterSpacing: getComputedStyle(word).letterSpacing,
        wordFontWeight: getComputedStyle(word).fontWeight,
        keywordPaddingX: keyword ? Number.parseFloat(getComputedStyle(keyword).paddingLeft) : null,
        keywordPaddingY: keyword ? Number.parseFloat(getComputedStyle(keyword).paddingTop) : null,
        keywordScale,
        keywordWidth: keywordRect?.width ?? null,
        keywordHeight: keywordRect?.height ?? null,
      };
    }, { nextStyle: patch, seekTime: time });
    await settle(captionPage);
    return result;
  };

  const captionNormal = await measureCaption({ letter_spacing: 0, bold: false, bg_width_offset: 0, bg_height_offset: 0, keyword_bg_opacity: 0 });
  const captionNormalPng = readPng(await captionPage.screenshot({ path: path.join(tmpRoot, "caption-normal.png") }));
  const captionSpaced = await measureCaption({ letter_spacing: 20, bold: false });
  const captionTight = await measureCaption({ letter_spacing: -10, bold: false });
  const captionOffset = await measureCaption({ letter_spacing: 0, bg_width_offset: 20, bg_height_offset: 12 });
  await measureCaption({ letter_spacing: 0, bold: true, bg_width_offset: 0, bg_height_offset: 0 });
  const captionBoldPng = readPng(await captionPage.screenshot({ path: path.join(tmpRoot, "caption-bold.png") }));
  const captionBoldMismatch = mismatch(captionNormalPng, captionBoldPng);
  const captionKeyword = await measureCaption({ bold: false, keyword_bg_opacity: 100, keyword_bg_width_offset: 0, keyword_bg_height_offset: 0 });
  const captionLong = await measureCaption({ keyword_bg_opacity: 0, bg_opacity: 100, bg_width_offset: 0, bg_height_offset: 0 }, 2.6);

  const marginFull = await measureCaption({
    margin_lr: 0,
    line_spacing: 1.45,
    underline: false,
    highlight_scale: 1,
    bg_opacity: 0,
    keyword_bg_opacity: 0,
  }, 2.6);
  const marginFullPng = readPng(await captionPage.screenshot({ path: path.join(tmpRoot, "caption-margin-full.png"), omitBackground: true }));
  const marginSixty = await measureCaption({ margin_lr: 216 }, 2.6);
  const marginSixtyPng = readPng(await captionPage.screenshot({ path: path.join(tmpRoot, "caption-margin-60.png"), omitBackground: true }));
  const marginPixelMismatch = mismatch(marginFullPng, marginSixtyPng);

  const lineSpacingOne = await measureCaption({ margin_lr: 216, line_spacing: 1 }, 2.6);
  const lineSpacingOnePng = readPng(await captionPage.screenshot({ path: path.join(tmpRoot, "caption-line-spacing-1.png"), omitBackground: true }));
  const lineSpacingTwo = await measureCaption({ line_spacing: 2 }, 2.6);
  const lineSpacingTwoPng = readPng(await captionPage.screenshot({ path: path.join(tmpRoot, "caption-line-spacing-2.png"), omitBackground: true }));
  const lineSpacingPixelMismatch = mismatch(lineSpacingOnePng, lineSpacingTwoPng);

  const underlineOff = await measureCaption({ margin_lr: 80, line_spacing: 1.45, underline: false, highlight_scale: 1 }, 0.8);
  const underlineOffPng = readPng(await captionPage.screenshot({ path: path.join(tmpRoot, "caption-underline-off.png"), omitBackground: true }));
  const underlineOn = await measureCaption({ underline: true }, 0.8);
  const underlineOnPng = readPng(await captionPage.screenshot({ path: path.join(tmpRoot, "caption-underline-on.png"), omitBackground: true }));
  const underlinePixelMismatch = mismatch(underlineOffPng, underlineOnPng);

  const highlightNormal = await measureCaption({ underline: false, highlight_scale: 1 }, 0.8);
  const highlightNormalPng = readPng(await captionPage.screenshot({ path: path.join(tmpRoot, "caption-highlight-scale-1.png"), omitBackground: true }));
  const highlightLarge = await measureCaption({ highlight_scale: 1.5 }, 0.8);
  const highlightLargePng = readPng(await captionPage.screenshot({ path: path.join(tmpRoot, "caption-highlight-scale-1.5.png"), omitBackground: true }));
  const highlightPixelMismatch = mismatch(highlightNormalPng, highlightLargePng);

  captionMetrics = {
    normal: captionNormal,
    spaced: captionSpaced,
    tight: captionTight,
    offset: captionOffset,
    keyword: captionKeyword,
    long: captionLong,
    boldPixelMismatch: captionBoldMismatch,
    p1Controls: {
      marginLr: { full: marginFull, sixtyPercent: marginSixty, pixelMismatch: marginPixelMismatch },
      lineSpacing: { one: lineSpacingOne, two: lineSpacingTwo, pixelMismatch: lineSpacingPixelMismatch },
      underline: { off: underlineOff, on: underlineOn, pixelMismatch: underlinePixelMismatch },
      highlightScale: { normal: highlightNormal, large: highlightLarge, pixelMismatch: highlightPixelMismatch },
    },
  };
  if (!(captionSpaced.textWidth > captionNormal.textWidth + 20 && captionSpaced.wordLetterSpacing === "10px")) failures.push("caption positive letter spacing is not visible");
  if (!(captionTight.textWidth < captionNormal.textWidth - 10 && captionTight.wordLetterSpacing === "-5px")) failures.push("caption negative letter spacing is not visible");
  if (!(captionBoldMismatch > 0 && captionKeyword.wordFontWeight === "400")) failures.push("caption bold toggle did not change rendered pixels");
  if (!closeTo(captionNormal.backgroundPadX, basePadding) || !closeTo(captionNormal.backgroundVisualPadY, basePadding)) failures.push("caption base background padding is not balanced");
  if (!closeTo(captionOffset.backgroundPadX, 15) || !closeTo(captionOffset.backgroundVisualPadY, 11)) failures.push("caption background offsets are not applied per side");
  if (!closeTo(captionKeyword.keywordPaddingX, basePadding) || !closeTo(captionKeyword.keywordPaddingY, basePadding)) failures.push("keyword background does not use the shared base padding");
  if (!(captionLong.lineCount >= 2 && captionLong.backgroundWidth <= captionLong.groupMaxWidth + 0.75)) failures.push("caption background exceeds the available width");
  if (!(closeTo(marginSixty.groupMaxWidth, width * 0.6, 0.75)
      && marginSixty.lineCount > marginFull.lineCount
      && marginPixelMismatch > 0)) {
    failures.push("P1 margin_lr 60% line-width control did not change real wrapping pixels");
  }
  if (!(closeTo(lineSpacingOne.lineHeightRatio, 1, 0.01)
      && closeTo(lineSpacingTwo.lineHeightRatio, 2, 0.01)
      && lineSpacingTwo.textHeight > lineSpacingOne.textHeight
      && lineSpacingPixelMismatch > 0)) {
    failures.push("P1 line_spacing 1.0-2.0 control did not change real multiline layout");
  }
  if (!(underlineOff.textDecorationLine === "none"
      && underlineOn.textDecorationLine.includes("underline")
      && underlinePixelMismatch > 0)) {
    failures.push("P1 underline control did not change rendered decoration pixels");
  }
  if (!(closeTo(highlightNormal.keywordScale, 1, 0.01)
      && closeTo(highlightLarge.keywordScale, 1.5, 0.01)
      && highlightLarge.keywordWidth > highlightNormal.keywordWidth
      && highlightPixelMismatch > 0)) {
    failures.push("P1 highlight_scale control did not change rendered keyword geometry");
  }

  const coverPage = await browser.newPage();
  await coverPage.goto(`http://127.0.0.1:${port}/cover.html`, { waitUntil: "networkidle0" });
  await coverPage.evaluate(() => document.fonts.ready);
  await settle(coverPage);
  const measureCover = async (patch) => {
    const result = await coverPage.evaluate((nextStyle) => {
      window.__kbApplyCoverStyle(nextStyle);
      const text = document.getElementById("title-fill");
      const background = document.getElementById("title-bg");
      const layer = document.getElementById("title-layer");
      const textRect = text.getBoundingClientRect();
      const backgroundRect = background.getBoundingClientRect();
      return {
        textWidth: textRect.width,
        textHeight: textRect.height,
        backgroundWidth: backgroundRect.width,
        backgroundHeight: backgroundRect.height,
        backgroundPadX: (backgroundRect.width - textRect.width) / 2,
        backgroundPadY: (backgroundRect.height - textRect.height) / 2,
        layerMaxWidth: Number.parseFloat(layer.style.maxWidth),
        letterSpacing: getComputedStyle(text).letterSpacing,
        fontWeight: getComputedStyle(text).fontWeight,
      };
    }, patch);
    await settle(coverPage);
    return result;
  };
  const coverNormal = await measureCover({ letter_spacing: 0, bold: false, bg_width_offset: 0, bg_height_offset: 0 });
  const coverNormalPng = readPng(await coverPage.screenshot({ path: path.join(tmpRoot, "cover-normal.png") }));
  const coverSpaced = await measureCover({ letter_spacing: 20, bold: false });
  const coverOffset = await measureCover({ letter_spacing: 0, bg_width_offset: 20, bg_height_offset: 12 });
  await measureCover({ letter_spacing: 0, bold: true, bg_width_offset: 0, bg_height_offset: 0 });
  const coverBoldPng = readPng(await coverPage.screenshot({ path: path.join(tmpRoot, "cover-bold.png") }));
  const coverBoldMismatch = mismatch(coverNormalPng, coverBoldPng);
  coverMetrics = { normal: coverNormal, spaced: coverSpaced, offset: coverOffset, boldPixelMismatch: coverBoldMismatch };
  if (!(coverSpaced.textWidth > coverNormal.textWidth + 20 && coverSpaced.letterSpacing === "10px")) failures.push("cover positive letter spacing is not visible");
  if (!(coverBoldMismatch > 0 && coverOffset.fontWeight === "400")) failures.push("cover bold toggle did not change rendered pixels");
  if (!closeTo(coverNormal.backgroundPadX, basePadding) || !closeTo(coverNormal.backgroundPadY, basePadding)) failures.push("cover base background padding is not balanced");
  if (!closeTo(coverOffset.backgroundPadX, 15) || !closeTo(coverOffset.backgroundPadY, 11)) failures.push("cover background offsets are not applied per side");
} finally {
  if (browser) await browser.close();
  server.close();
}

const report = {
  ok: failures.length === 0,
  failures,
  resolution: { width, height },
  scale,
  basePadding,
  caption: captionMetrics,
  cover: coverMetrics,
  outputDir: tmpRoot,
};
await fsp.writeFile(path.join(tmpRoot, "report.json"), `${JSON.stringify(report, null, 2)}\n`, "utf8");
if (process.env.HF_TEXT_STYLE_REPORT_PATH) {
  const reportPath = path.resolve(process.env.HF_TEXT_STYLE_REPORT_PATH);
  await fsp.mkdir(path.dirname(reportPath), { recursive: true });
  await fsp.writeFile(reportPath, `${JSON.stringify(report, null, 2)}\n`, "utf8");
}
console.log(JSON.stringify(report, null, 2));
if (!report.ok) throw new Error(`Text style smoke failed: ${failures.join("; ")}`);
