import { loadDefaultSimplifiedChineseParser } from "budoux";

import { ROUND_STROKE_RUNTIME_SOURCE } from "./textStroke.mjs";

const PORTRAIT_REF_WIDTH = 1080;
const PORTRAIT_REF_HEIGHT = 1920;
const LANDSCAPE_REF_HEIGHT = 1080;
const simplifiedChinesePhraseParser = loadDefaultSimplifiedChineseParser();
const phraseBoundaryCache = new Map();
const PHRASE_BOUNDARY_CACHE_LIMIT = 4096;
export const CAPTION_MAIN_ENTER_DURATION_SECONDS = 0.42;
export const CAPTION_TITLE_ENTER_DURATION_SECONDS = 0.52;
export const CAPTION_SLIDE_DISTANCE_RATIO = 0.24;
export const CAPTION_BACKGROUND_BASE_PADDING_PX = 10;

export const CAPTION_BASIC_ANIMATION_NAMES = Object.freeze([
  "none",
  "fade",
  "float",
  "scale",
  "blur",
  "bounce",
  "slide",
]);
export const CAPTION_ANIMATION_NAMES = Object.freeze([
  ...CAPTION_BASIC_ANIMATION_NAMES,
  "typewriter",
  "karaoke",
]);

export function normalizeCaptionAnimation(value, { allowWordEffects = true } = {}) {
  const normalized = String(value || "none").trim().toLowerCase();
  const allowed = allowWordEffects ? CAPTION_ANIMATION_NAMES : CAPTION_BASIC_ANIMATION_NAMES;
  return allowed.includes(normalized) ? normalized : "none";
}

function htmlEscape(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function htmlScript(value) {
  return String(value ?? "").replace(/<\/script/gi, "<\\/script");
}

function assetRef(value) {
  const raw = String(value ?? "").replace(/\\/g, "/").replace(/"/g, '\\"');
  if (/^(?:https?:|data:|blob:|\/\/|\/)/i.test(raw)) return raw;
  return `./${raw}`;
}

function fontFormat(value) {
  const normalized = String(value || "").toLowerCase().split("?", 1)[0];
  if (normalized.endsWith(".woff2")) return "woff2";
  if (normalized.endsWith(".woff")) return "woff";
  if (normalized.endsWith(".otf")) return "opentype";
  if (normalized.endsWith(".ttc")) return "collection";
  return "truetype";
}

function finiteNumber(value, fallback = 0) {
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : fallback;
}

function clamp(value, fallback, min, max) {
  return Math.min(max, Math.max(min, finiteNumber(value, fallback)));
}

function normalizeColor(value, fallback = "#ffffff") {
  const raw = String(value || "").trim();
  if (/^#[0-9a-f]{6}$/i.test(raw)) return raw;
  if (/^[0-9a-f]{6}$/i.test(raw)) return `#${raw}`;
  return fallback;
}

function normalizeSegment(item) {
  const text = String(item?.text || "").trim();
  const start = Math.max(0, finiteNumber(item?.start, 0));
  const end = Math.max(start + 1 / 30, finiteNumber(item?.end, start + 1 / 30));
  return text ? { text, start, end } : null;
}

function isCjk(char) {
  const code = char.codePointAt(0) || 0;
  return (code >= 0x3400 && code <= 0x4dbf)
    || (code >= 0x4e00 && code <= 0x9fff)
    || (code >= 0xf900 && code <= 0xfaff);
}

function splitTextUnits(text) {
  const chars = Array.from(String(text || ""));
  const units = [];
  let latin = "";
  const flushLatin = () => {
    if (!latin) return;
    const matches = latin.match(/\S+\s*|\s+/g) || [];
    for (const match of matches) {
      if (match.trim()) units.push(match);
    }
    latin = "";
  };
  for (const char of chars) {
    if (isCjk(char) || /[\u3000-\u303f\uff00-\uff65]/u.test(char)) {
      flushLatin();
      units.push(char);
    } else {
      latin += char;
    }
  }
  flushLatin();
  return units.length ? units : [String(text || "")];
}

function compactText(value) {
  return String(value || "").replace(/[\s\u3000-\u303f\uff00-\uff65]/gu, "");
}

function allocateUnits(text, start, end) {
  const units = splitTextUnits(text);
  const duration = Math.max(end - start, 1 / 30);
  const weights = units.map((unit) => Math.max(Array.from(unit.trim()).length, 1));
  const total = Math.max(weights.reduce((sum, weight) => sum + weight, 0), 1);
  let used = 0;
  return units.map((unit, index) => {
    const unitStart = start + duration * used / total;
    used += weights[index];
    const unitEnd = index === units.length - 1 ? end : start + duration * used / total;
    return { text: unit, start: unitStart, end: Math.max(unitEnd, unitStart + 1 / 30) };
  });
}

function wordsForCue(cue, asrWords) {
  const overlap = asrWords.filter((word) => word.end >= cue.start - 0.12 && word.start <= cue.end + 0.12);
  if (!overlap.length) return allocateUnits(cue.text, cue.start, cue.end);
  if (compactText(overlap.map((word) => word.text).join("")) !== compactText(cue.text)) {
    return allocateUnits(cue.text, cue.start, cue.end);
  }
  return overlap.flatMap((word) => allocateUnits(word.text, word.start, word.end));
}

export function normalizeCaptionTranscript(input = {}) {
  const cues = (Array.isArray(input.displayCues) ? input.displayCues : input.transcript || [])
    .map(normalizeSegment)
    .filter(Boolean)
    .sort((left, right) => left.start - right.start || left.end - right.end);
  const asrWords = (Array.isArray(input.asrWords) ? input.asrWords : [])
    .map(normalizeSegment)
    .filter(Boolean)
    .sort((left, right) => left.start - right.start || left.end - right.end);
  return cues.map((cue, index) => {
    const words = wordsForCue(cue, asrWords);
    const visibleStart = Math.max(0, cue.start - 0.08);
    const naturalEnd = Math.max(cue.end, words.at(-1)?.end || cue.end) + 0.6;
    const nextStart = index + 1 < cues.length ? Math.max(0, cues[index + 1].start - 0.08) : Infinity;
    const visibleEnd = Math.max(visibleStart + 1 / 30, Math.min(naturalEnd, nextStart - 0.05));
    return {
      id: `cg-${String(index).padStart(3, "0")}`,
      text: cue.text,
      start: visibleStart,
      end: visibleEnd,
      words,
    };
  });
}

function wordOverrideStyle(value, scale) {
  if (!value || typeof value !== "object" || Array.isArray(value)) return "";
  const declarations = [];
  if (value.color) declarations.push(`color:${normalizeColor(value.color, "#ffffff")}`);
  if (value.font_size != null) declarations.push(`font-size:${Math.max(1, finiteNumber(value.font_size, 60) * scale).toFixed(4)}px`);
  if (value.font_weight != null) declarations.push(`font-weight:${Math.round(clamp(value.font_weight, 400, 100, 900))}`);
  if (value.italic != null) declarations.push(`font-style:${value.italic ? "italic" : "normal"}`);
  if (value.underline != null) declarations.push(`text-decoration:${value.underline ? "underline" : "none"}`);
  if (value.opacity != null) declarations.push(`opacity:${clamp(value.opacity, 1, 0, 1)}`);
  if (value.scale != null) declarations.push(`--word-scale:${clamp(value.scale, 1, 0.1, 8)}`);
  if (!declarations.length) return "";
  const cssText = declarations.join(";");
  return ` data-caption-override-style="${htmlEscape(cssText)}" style="${htmlEscape(cssText)}"`;
}

function keywordWordMetadata(words, keywords) {
  const compactUnits = words.map((word) => compactText(word.text));
  const offsets = [];
  let joined = "";
  for (const unit of compactUnits) {
    const start = joined.length;
    joined += unit;
    offsets.push({ start, end: joined.length });
  }
  const indexes = new Set();
  const protectedBreaks = new Set();
  for (const rawKeyword of keywords) {
    const keyword = compactText(rawKeyword);
    if (!keyword) continue;
    let matchStart = joined.indexOf(keyword);
    while (matchStart >= 0) {
      const matchEnd = matchStart + keyword.length;
      const matchedIndexes = [];
      offsets.forEach((range, index) => {
        if (range.end > matchStart && range.start < matchEnd) {
          indexes.add(index);
          matchedIndexes.push(index);
        }
      });
      if (matchedIndexes.length > 1) {
        for (let index = matchedIndexes[0]; index < matchedIndexes.at(-1); index += 1) {
          protectedBreaks.add(index);
        }
      }
      matchStart = joined.indexOf(keyword, matchStart + Math.max(1, keyword.length));
    }
  }
  return { indexes, protectedBreaks };
}

function codePointLength(value) {
  return Array.from(String(value || "")).length;
}

function phraseBreakOffsets(text) {
  const source = String(text || "");
  const cached = phraseBoundaryCache.get(source);
  if (cached) return cached;
  const phrases = simplifiedChinesePhraseParser.parse(source);
  const boundaries = new Set();
  let offset = 0;
  if (Array.isArray(phrases) && phrases.join("") === source) {
    for (let index = 0; index < phrases.length - 1; index += 1) {
      offset += codePointLength(phrases[index]);
      boundaries.add(offset);
    }
  }
  if (phraseBoundaryCache.size >= PHRASE_BOUNDARY_CACHE_LIMIT) {
    phraseBoundaryCache.delete(phraseBoundaryCache.keys().next().value);
  }
  phraseBoundaryCache.set(source, boundaries);
  return boundaries;
}

function phraseWordGroups(words, protectedBreaks) {
  const renderedText = words.map((word) => String(word.text || "")).join("");
  const phraseOffsets = phraseBreakOffsets(renderedText);
  const groups = [];
  let current = [];
  let offset = 0;
  words.forEach((word, wordIndex) => {
    current.push({ word, wordIndex });
    offset += codePointLength(word.text);
    if (wordIndex < words.length - 1 && phraseOffsets.has(offset) && !protectedBreaks.has(wordIndex)) {
      groups.push(current);
      current = [];
    }
  });
  if (current.length) groups.push(current);
  return groups;
}

function renderGroup(group, groupIndex, keywords, overrides, scale) {
  const keywordMetadata = keywordWordMetadata(group.words, keywords);
  const renderWord = (word, wordIndex) => {
    const keyword = keywordMetadata.indexes.has(wordIndex);
    const wordId = `${group.id}-w-${wordIndex}`;
    const override = overrides[wordId] || overrides[`${groupIndex}:${wordIndex}`] || null;
    return `<span id="${wordId}" class="caption-word${keyword ? " keyword" : ""}" data-word-start="${word.start.toFixed(6)}" data-word-end="${word.end.toFixed(6)}"${wordOverrideStyle(override, scale)}>${htmlEscape(word.text)}</span>`;
  };
  // Phrase boundaries are built before any word span reaches the DOM. The fill
  // plane is then cloned for keyword backgrounds and strokes, so every <wbr>
  // and phrase wrapper is inherited by all three planes from one source tree.
  const phrases = phraseWordGroups(group.words, keywordMetadata.protectedBreaks);
  const phraseHtml = phrases.map((phrase, phraseIndex) => {
    const spans = phrase.map(({ word, wordIndex }) => renderWord(word, wordIndex)).join("");
    const separator = phraseIndex < phrases.length - 1
      ? `<wbr class="caption-phrase-break" data-phrase-break-after="${phraseIndex}">`
      : "";
    return `<span class="caption-phrase" data-caption-phrase="${phraseIndex}">${spans}</span>${separator}`;
  }).join("");
  return `<div id="${group.id}" class="caption-group clip" data-start="${group.start.toFixed(6)}" data-duration="${Math.max(group.end - group.start, 1 / 30).toFixed(6)}" data-track-index="1"><div class="caption-motion"><div class="caption-bg"></div><div class="caption-text caption-fill-plane">${phraseHtml}</div></div></div>`;
}

function renderTitleUnits(text) {
  return splitTextUnits(text)
    .map((unit, index) => `<span id="caption-title-w-${index}" class="caption-word">${htmlEscape(unit)}</span>`)
    .join("");
}

function normalizeFontSources({ fontSources, fontSrc }) {
  const sources = fontSources && typeof fontSources === "object" ? fontSources : {};
  const main = String(sources.main || fontSrc || "");
  return {
    main,
    title: String(sources.title || main),
    keyword: String(sources.keyword || main),
  };
}

function fontFace(role, source) {
  if (!source) return "";
  const url = assetRef(source);
  // Each role points at one exact font file. Declaring that static file as a
  // 100-900 range prevents Chromium from synthesizing a visible bold face.
  return `@font-face { font-family: "KBHF Caption ${role}"; src: url("${url}") format("${fontFormat(url)}"); font-weight: 400; font-style: normal; font-display: block; }`;
}

export function buildCaptionCompositionHtml({
  width = PORTRAIT_REF_WIDTH,
  height = PORTRAIT_REF_HEIGHT,
  duration = 0,
  displayCues = [],
  asrWords = [],
  transcript = [],
  style = {},
  titleText = "",
  captionOverrides = {},
  fontSources = {},
  fontSrc = "",
  fontFamily = "Alibaba PuHuiTi 3.0",
  gsapSrc = "./vendor/gsap.min.js",
  inlineGsapCode = "",
} = {}) {
  const renderWidth = Math.max(1, Math.round(finiteNumber(width, PORTRAIT_REF_WIDTH)));
  const renderHeight = Math.max(1, Math.round(finiteNumber(height, PORTRAIT_REF_HEIGHT)));
  const groups = normalizeCaptionTranscript({ displayCues, asrWords, transcript });
  const titleEnabled = Boolean(style.title_enable && String(titleText || "").trim());
  const titleStart = Math.max(0, finiteNumber(style.title_start_time, 0));
  const titleEnd = titleStart + Math.max(1 / 30, finiteNumber(style.title_duration, 5));
  const timelineEnd = Math.max(titleEnabled ? titleEnd : 0, ...groups.map((group) => group.end), 1 / 30);
  const compositionDuration = Math.max(timelineEnd + 1 / 30, finiteNumber(duration, 0));
  const keywords = style.keyword_enable && Array.isArray(style.keywords) ? style.keywords.map(String) : [];
  const safeOverrides = captionOverrides && typeof captionOverrides === "object" && !Array.isArray(captionOverrides) ? captionOverrides : {};
  const sources = normalizeFontSources({ fontSources, fontSrc });
  const normalizedStyle = {
    ...style,
    animation: normalizeCaptionAnimation(style.animation),
    title_animation: normalizeCaptionAnimation(style.title_animation, { allowWordEffects: false }),
  };
  const rootStyleJson = JSON.stringify(normalizedStyle).replace(/<\/script/gi, "<\\/script");
  const transcriptJson = JSON.stringify(groups).replace(/<\/script/gi, "<\\/script");
  const overridesJson = JSON.stringify(safeOverrides).replace(/<\/script/gi, "<\\/script");
  const gsapTag = inlineGsapCode
    ? `<script>${htmlScript(inlineGsapCode)}</script>`
    : `<script src="${htmlEscape(gsapSrc)}"></script>`;
  const scale = Math.min(renderWidth / PORTRAIT_REF_WIDTH, renderHeight / (renderWidth >= renderHeight ? LANDSCAPE_REF_HEIGHT : PORTRAIT_REF_HEIGHT));
  const groupHtml = groups.map((group, index) => renderGroup(group, index, keywords, safeOverrides, scale)).join("\n    ");
  const titleUnitsHtml = renderTitleUnits(titleText);
  const fontFaces = [fontFace("Main", sources.main), fontFace("Title", sources.title), fontFace("Keyword", sources.keyword)].filter(Boolean).join("\n    ");
  const fallbackFont = `"${htmlEscape(fontFamily)}", sans-serif`;
  return `<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=${renderWidth}, height=${renderHeight}" />
  <meta data-composition-id="captions" data-width="${renderWidth}" data-height="${renderHeight}" data-duration="${compositionDuration.toFixed(6)}" data-fps="30" />
  <link rel="icon" href="data:," />
  <title>KB 字幕预览</title>
  ${gsapTag}
  <style>
    * { box-sizing: border-box; margin: 0; padding: 0; }
    html, body { width: ${renderWidth}px; height: ${renderHeight}px; overflow: hidden; background: transparent !important; }
    ${fontFaces}
    #captions-stage { position: relative; width: ${renderWidth}px; height: ${renderHeight}px; overflow: hidden; pointer-events: none; background: transparent; }
    .caption-group {
      position: absolute;
      left: 50%;
      top: 50%;
      display: inline-flex;
      max-width: ${renderWidth}px;
      transform: translate(-50%, -50%);
      transform-origin: center center;
      overflow: visible;
      opacity: 0;
      visibility: visible;
      z-index: 10;
    }
    .caption-motion { position: relative; display: inline-flex; align-items: center; justify-content: center; max-width: ${renderWidth}px; overflow: visible; }
    .caption-text {
      position: relative;
      display: flex;
      flex-wrap: wrap;
      align-items: baseline;
      justify-content: center;
      width: max-content;
      max-width: ${renderWidth}px;
      overflow: visible;
      white-space: normal;
      word-break: normal;
      font-family: ${sources.main ? '"KBHF Caption Main"' : fallbackFont};
      font-size: 60px;
      line-height: 1.45;
      font-weight: 400;
      font-style: normal;
      font-synthesis: weight style;
      color: #ffffff;
      text-align: center;
      paint-order: stroke fill;
    }
    .caption-bg { position: absolute; inset: 0; z-index: 0; display: none; border-radius: 12px; background: transparent; }
    .caption-plane-clone { position: absolute; left: 0; top: 0; pointer-events: none; user-select: none; }
    .caption-keyword-bg-plane { z-index: 1; color: transparent !important; -webkit-text-fill-color: transparent !important; text-shadow: none !important; }
    .caption-keyword-bg-plane .caption-word { color: transparent !important; -webkit-text-fill-color: transparent !important; text-shadow: none !important; }
    .caption-keyword-bg-plane .caption-word:not(.keyword) { background: transparent !important; }
    .caption-stroke-plane { z-index: 2; color: transparent !important; -webkit-text-fill-color: transparent !important; }
    .caption-stroke-plane .caption-word { color: transparent !important; -webkit-text-fill-color: transparent !important; background: transparent !important; }
    .caption-fill-plane { z-index: 3; text-shadow: none !important; }
    .caption-fill-plane .caption-word { text-shadow: none !important; }
    .caption-fill-plane .caption-word.keyword { background: transparent !important; }
    .caption-phrase { display: contents; }
    .caption-phrase-break { display: none; }
    .caption-group.smart-wrap-enabled .caption-text {
      display: inline-block;
      word-break: keep-all;
      overflow-wrap: anywhere;
      text-wrap: balance;
      line-break: strict;
    }
    .caption-group.smart-wrap-enabled .caption-phrase {
      display: inline-flex;
      flex-wrap: wrap;
      max-inline-size: 100%;
      vertical-align: baseline;
      text-decoration: inherit;
    }
    .caption-group.smart-wrap-enabled .caption-word { text-decoration: inherit; }
    .caption-group.smart-wrap-enabled .caption-phrase-break { display: inline; }
    .caption-word { display: inline-block; flex: 0 0 auto; white-space: pre; text-decoration: inherit; transform: scale(var(--word-scale, 1)); transform-origin: center bottom; }
    .caption-word.keyword { font-family: ${sources.keyword ? '"KBHF Caption Keyword"' : fallbackFont}; color: #ffffff; }
    .caption-group.vertical .caption-text { flex-wrap: nowrap; width: max-content; max-width: none; writing-mode: vertical-rl; text-orientation: upright; }
    #caption-title { z-index: 20; }
    #caption-title .caption-text { min-width: 0; max-width: 100%; font-family: ${sources.title ? '"KBHF Caption Title"' : fallbackFont}; }
  </style>
</head>
<body>
  <div id="captions-stage" data-composition-id="captions" data-start="0" data-duration="${compositionDuration.toFixed(6)}" data-width="${renderWidth}" data-height="${renderHeight}">
    ${groupHtml}
    ${titleEnabled ? `<div id="caption-title" class="caption-group clip" data-start="${titleStart.toFixed(6)}" data-duration="${Math.max(titleEnd - titleStart, 1 / 30).toFixed(6)}" data-track-index="2"><div class="caption-motion"><div class="caption-bg"></div><div class="caption-text caption-fill-plane">${titleUnitsHtml}</div></div></div>` : ""}
  </div>
  <script>
    var TRANSCRIPT = ${transcriptJson};
    var CAPTION_STYLE = ${rootStyleJson};
    var CAPTION_OVERRIDES = ${overridesJson};
    (function () {
      const stage = document.getElementById("captions-stage");
      const scaleX = ${renderWidth} / ${PORTRAIT_REF_WIDTH};
      const scaleY = ${renderHeight} / (${renderWidth} >= ${renderHeight} ? ${LANDSCAPE_REF_HEIGHT} : ${PORTRAIT_REF_HEIGHT});
      const scale = Math.min(scaleX, scaleY);
      const color = (value, fallback) => /^#?[0-9a-f]{6}$/i.test(String(value || "")) ? (String(value).startsWith("#") ? String(value) : "#" + value) : fallback;
      const num = (value, fallback) => Number.isFinite(Number(value)) ? Number(value) : fallback;
      const alphaColor = (value, percent, fallback) => color(value, fallback) + Math.round(Math.max(0, Math.min(100, num(percent, 0))) * 2.55).toString(16).padStart(2, "0");
      const prefixed = (s, prefix, key, fallback) => {
        const own = s[prefix + key];
        if (own !== undefined && own !== null) return own;
        const base = s[key];
        return base !== undefined && base !== null ? base : fallback;
      };
      ${ROUND_STROKE_RUNTIME_SOURCE}
      const textShadow = (s, prefix) => {
        const shadows = buildRoundStrokeShadows(
          prefixed(s, prefix, "stroke_width", 0),
          color(prefixed(s, prefix, "stroke_color", "#000000"), "#000000"),
          scale,
        );
        const depth = Math.max(0, num(prefixed(s, prefix, "shadow_depth", 0), 0)) * scale;
        const blur = Math.max(0, num(prefixed(s, prefix, "shadow_blur", 0), 0)) * scale;
        const angle = num(prefixed(s, prefix, "shadow_angle", 315), 315) * Math.PI / 180;
        const shadowAlpha = num(prefixed(s, prefix, "shadow_alpha", 100), 100);
        if (depth > 0 || blur > 0) {
          shadows.push((depth * Math.cos(angle)).toFixed(2) + "px " + (-depth * Math.sin(angle)).toFixed(2) + "px " + blur.toFixed(2) + "px " + alphaColor(prefixed(s, prefix, "shadow_color", "#000000"), shadowAlpha, "#000000"));
        }
        return shadows.length ? shadows.join(",") : "none";
      };
      const planeElements = (root) => root ? [root, ...root.querySelectorAll("*")] : [];
      const cloneCaptionPlane = (fillPlane, roleClass) => {
        const clone = fillPlane.cloneNode(true);
        clone.classList.remove("caption-fill-plane");
        clone.classList.add("caption-plane-clone", roleClass);
        clone.setAttribute("aria-hidden", "true");
        clone.setAttribute("role", "presentation");
        const sources = planeElements(fillPlane);
        const targets = planeElements(clone);
        sources.forEach((source, index) => {
          const target = targets[index];
          if (!target) return;
          target.removeAttribute("id");
          if (source.id) target.dataset.captionSourceId = source.id;
        });
        return clone;
      };
      const initializeCaptionPlanes = (group) => {
        const motion = group && group.querySelector(".caption-motion");
        const fillPlane = motion && motion.querySelector(":scope > .caption-fill-plane");
        if (!motion || !fillPlane || motion.querySelector(":scope > .caption-plane-clone")) return;
        const keywordBackgroundPlane = cloneCaptionPlane(fillPlane, "caption-keyword-bg-plane");
        const strokePlane = cloneCaptionPlane(fillPlane, "caption-stroke-plane");
        motion.insertBefore(keywordBackgroundPlane, fillPlane);
        motion.insertBefore(strokePlane, fillPlane);
      };
      const syncPlaneStyles = (fillPlane, targetPlane) => {
        const sources = planeElements(fillPlane);
        const targets = planeElements(targetPlane);
        if (sources.length !== targets.length) {
          throw new Error("Caption plane structure diverged from its fill source");
        }
        sources.forEach((source, index) => {
          const target = targets[index];
          if (!source.hasAttribute("style") && !target.hasAttribute("style")) return;
          const cssText = source.getAttribute("style") || "";
          if ((target.getAttribute("style") || "") === cssText) return;
          if (cssText) target.setAttribute("style", cssText);
          else target.removeAttribute("style");
        });
      };
      const syncCaptionPlanes = (group) => {
        if (!group) return;
        const fillPlane = group.querySelector(".caption-fill-plane");
        const keywordBackgroundPlane = group.querySelector(".caption-keyword-bg-plane");
        const strokePlane = group.querySelector(".caption-stroke-plane");
        if (!fillPlane || !keywordBackgroundPlane || !strokePlane) return;
        syncPlaneStyles(fillPlane, keywordBackgroundPlane);
        syncPlaneStyles(fillPlane, strokePlane);
      };
      const applyCaptionOverrideStyle = (node) => {
        const cssText = node?.dataset?.captionOverrideStyle;
        if (!cssText) return;
        const parsed = document.createElement("span");
        parsed.style.cssText = cssText;
        for (const property of parsed.style) {
          node.style.setProperty(property, parsed.style.getPropertyValue(property), parsed.style.getPropertyPriority(property));
        }
      };
      const placement = (s, prefix) => {
        const align = String(prefixed(s, prefix, "align", prefix ? "top-center" : "bottom-center"));
        const parts = align.split("-");
        const vertical = parts[0] || "middle";
        const horizontal = parts[1] || "center";
        const positionX = num(prefixed(s, prefix, "position_x", 0), 0);
        const positionY = num(prefixed(s, prefix, "position_y", 0), 0);
        const margin = Math.max(0, num(prefixed(s, prefix, "margin_lr", 0), 0) * scaleX);
        const anchorX = horizontal === "left"
          ? margin + positionX * scaleX
          : horizontal === "right"
            ? ${renderWidth} - margin + positionX * scaleX
            : ${renderWidth} / 2 + positionX * scaleX;
        let maxWidth = Math.max(1, ${renderWidth} - margin * 2);
        if (horizontal === "left") maxWidth = Math.max(1, ${renderWidth} - margin - anchorX);
        else if (horizontal === "right") maxWidth = Math.max(1, anchorX - margin);
        else maxWidth = Math.max(1, Math.min(anchorX - margin, ${renderWidth} - margin - anchorX) * 2);
        const xShiftPercent = horizontal === "left" ? 0 : horizontal === "right" ? -100 : -50;
        const yShiftPercent = vertical === "top" ? 0 : vertical === "bottom" ? -100 : -50;
        return {
          left: anchorX / ${renderWidth} * 100,
          top: 50 + positionY / ${PORTRAIT_REF_HEIGHT} * 100,
          xShift: xShiftPercent + "%",
          yShift: yShiftPercent + "%",
          xShiftPercent,
          yShiftPercent,
          textAlign: horizontal === "left" ? "left" : horizontal === "right" ? "right" : "center",
          justify: horizontal === "left" ? "flex-start" : horizontal === "right" ? "flex-end" : "center",
          maxWidth,
        };
      };
      const applyLayer = (element, s, prefix, fontFamily) => {
        if (!element) return;
        const motion = element.querySelector(".caption-motion");
        const text = element.querySelector(".caption-fill-plane");
        const bg = element.querySelector(".caption-bg");
        if (!motion || !text || !bg) return;
        const p = placement(s, prefix);
        const fontSize = Math.max(1, num(prefixed(s, prefix, "font_size", prefix ? 90 : 60), prefix ? 90 : 60) * scale);
        const bgX = (${CAPTION_BACKGROUND_BASE_PADDING_PX} + Math.max(0, num(prefixed(s, prefix, "bg_width_offset", 0), 0))) * scale;
        const bgY = (${CAPTION_BACKGROUND_BASE_PADDING_PX} + Math.max(0, num(prefixed(s, prefix, "bg_height_offset", 0), 0))) * scale;
        const bgOpacity = Math.max(0, Math.min(100, num(prefixed(s, prefix, "bg_opacity", 0), 0)));
        const hasBackground = bgOpacity > 0;
        const vertical = Boolean(prefixed(s, prefix, "is_vertical", false));
        const smartWrap = !prefix && s.smart_wrap !== false;
        const lineHeight = Math.max(1, Math.min(2, num(prefixed(s, prefix, "line_spacing", 1.45), 1.45)));
        const outerLineLeading = Math.max(0, (lineHeight - 1) * fontSize / 2);
        const bgExpandX = bgX - (vertical ? outerLineLeading : 0);
        const bgExpandY = bgY - (vertical ? 0 : outerLineLeading);
        const textMaxWidth = vertical ? p.maxWidth : Math.max(1, p.maxWidth - (hasBackground ? bgX * 2 : 0));
        element.style.left = p.left.toFixed(6) + "%";
        element.style.top = p.top.toFixed(6) + "%";
        element.style.maxWidth = p.maxWidth.toFixed(2) + "px";
        element.style.transform = "translate(" + p.xShift + "," + p.yShift + ") rotate(" + num(prefixed(s, prefix, "angle", 0), 0).toFixed(2) + "deg)";
        element.classList.toggle("vertical", vertical);
        element.classList.toggle("smart-wrap-enabled", smartWrap);
        motion.style.maxWidth = vertical ? "none" : p.maxWidth.toFixed(2) + "px";
        text.style.maxWidth = vertical ? "none" : textMaxWidth.toFixed(2) + "px";
        text.style.maxInlineSize = smartWrap ? textMaxWidth.toFixed(2) + "px" : "";
        text.style.justifyContent = p.justify;
        text.style.textAlign = p.textAlign;
        text.style.fontFamily = fontFamily;
        text.style.fontSize = fontSize.toFixed(4) + "px";
        text.style.lineHeight = String(lineHeight);
        text.style.letterSpacing = (num(prefixed(s, prefix, "letter_spacing", 0), 0) * scale).toFixed(4) + "px";
        text.style.fontWeight = prefixed(s, prefix, "bold", false) ? "700" : "400";
        text.style.fontStyle = prefixed(s, prefix, "italic", false) ? "italic" : "normal";
        text.style.textDecoration = prefixed(s, prefix, "underline", false) ? "underline" : "none";
        // Each caption word is its own inline-block for deterministic word
        // animation. Chromium does not paint a decoration propagated from the
        // flex/inline-block plane across those atomic children, so apply the
        // same value to the single-source word nodes before the planes clone.
        text.querySelectorAll(".caption-word").forEach((word) => {
          word.style.textDecoration = text.style.textDecoration;
        });
        text.style.color = color(prefixed(s, prefix, "font_color", "#ffffff"), "#ffffff");
        text.style.textShadow = textShadow(s, prefix);
        bg.style.inset = (-bgExpandY).toFixed(2) + "px " + (-bgExpandX).toFixed(2) + "px";
        bg.style.borderRadius = Math.max(0, num(prefixed(s, prefix, "bg_radius", 12), 12) * scale).toFixed(2) + "px";
        bg.style.background = alphaColor(prefixed(s, prefix, "bg_color", "#000000"), bgOpacity, "#000000");
        bg.style.display = hasBackground ? "block" : "none";
      };
      const normalizeRuntimeAnimation = (value, allowWordEffects) => {
        const name = String(value || "none").trim().toLowerCase();
        const allowed = allowWordEffects ? ${JSON.stringify(CAPTION_ANIMATION_NAMES)} : ${JSON.stringify(CAPTION_BASIC_ANIMATION_NAMES)};
        return allowed.includes(name) ? name : "none";
      };
      let visibleMainCache = null;
      const isVisibleLayer = (node) => {
        if (!node) return false;
        const computed = getComputedStyle(node);
        return computed.visibility !== "hidden" && num(computed.opacity, 0) > 0;
      };
      const resolveVisibleMain = () => {
        if (isVisibleLayer(visibleMainCache)) return visibleMainCache;
        visibleMainCache = Array.from(document.querySelectorAll(".caption-group:not(#caption-title)"))
          .find((node) => isVisibleLayer(node)) || null;
        return visibleMainCache;
      };
      let captionTimeline = null;
      window.__kbApplyCaptionStyle = function applyCaptionStyle(nextStyle) {
        const previousMainAnimation = normalizeRuntimeAnimation(CAPTION_STYLE.animation, true);
        const previousTitleAnimation = normalizeRuntimeAnimation(CAPTION_STYLE.title_animation, false);
        CAPTION_STYLE = Object.assign({}, CAPTION_STYLE, nextStyle || {});
        CAPTION_STYLE.animation = normalizeRuntimeAnimation(CAPTION_STYLE.animation, true);
        CAPTION_STYLE.title_animation = normalizeRuntimeAnimation(CAPTION_STYLE.title_animation, false);
        const animationChanged = previousMainAnimation !== CAPTION_STYLE.animation
          || previousTitleAnimation !== CAPTION_STYLE.title_animation;
        document.querySelectorAll(".caption-fill-plane .caption-word").forEach((node) => {
          if (Object.prototype.hasOwnProperty.call(node.dataset, "kbBaseColor")) {
            node.style.color = node.dataset.kbBaseColor || "";
          }
        });
        const s = CAPTION_STYLE;
        stage.style.setProperty("--karaoke-active-color", color(prefixed(s, "keyword_", "font_color", "#facc15"), "#facc15"));
        document.querySelectorAll(".caption-group:not(#caption-title)").forEach((node) => applyLayer(node, s, "", ${JSON.stringify(sources.main ? '"KBHF Caption Main"' : fontFamily)}));
        applyLayer(document.getElementById("caption-title"), s, "title_", ${JSON.stringify(sources.title ? '"KBHF Caption Title"' : fontFamily)});
        const keywordFamily = ${JSON.stringify(sources.keyword ? '"KBHF Caption Keyword"' : fontFamily)};
        const keywordSize = Math.max(1, num(prefixed(s, "keyword_", "font_size", prefixed(s, "", "font_size", 60)), 70) * scale);
        const keywordBgOpacity = Math.max(0, Math.min(100, num(prefixed(s, "keyword_", "bg_opacity", 0), 0)));
        const keywordPadX = keywordBgOpacity > 0
          ? (${CAPTION_BACKGROUND_BASE_PADDING_PX} + Math.max(0, num(prefixed(s, "keyword_", "bg_width_offset", 0), 0))) * scale
          : 0;
        const keywordPadY = keywordBgOpacity > 0
          ? (${CAPTION_BACKGROUND_BASE_PADDING_PX} + Math.max(0, num(prefixed(s, "keyword_", "bg_height_offset", 0), 0))) * scale
          : 0;
        document.querySelectorAll(".caption-fill-plane .caption-word.keyword").forEach((node) => {
          node.style.fontFamily = keywordFamily;
          node.style.fontSize = keywordSize.toFixed(4) + "px";
          node.style.fontWeight = prefixed(s, "keyword_", "bold", false) ? "700" : "400";
          node.style.fontStyle = prefixed(s, "keyword_", "italic", false) ? "italic" : "normal";
          node.style.color = color(prefixed(s, "keyword_", "font_color", prefixed(s, "", "font_color", "#ffffff")), "#ffffff");
          node.style.textShadow = textShadow(s, "keyword_");
          node.style.background = alphaColor(prefixed(s, "keyword_", "bg_color", "#000000"), keywordBgOpacity, "#000000");
          node.style.borderRadius = Math.max(0, num(prefixed(s, "keyword_", "bg_radius", 0), 0) * scale).toFixed(2) + "px";
          node.style.padding = keywordPadY.toFixed(2) + "px " + keywordPadX.toFixed(2) + "px";
          node.style.setProperty("--word-scale", String(Math.max(0.1, num(s.highlight_scale, 1))));
        });
        document.querySelectorAll(".caption-fill-plane .caption-word").forEach((node) => {
          applyCaptionOverrideStyle(node);
          node.dataset.kbBaseColor = node.style.color || "";
        });
        document.querySelectorAll(".caption-group").forEach(syncCaptionPlanes);
        if (captionTimeline && animationChanged) {
          rebuildCaptionTimeline(captionTimeline.time());
        }
      };
      window.__kbPatchCaptionInteraction = function patchCaptionInteraction(nextStyle, layer) {
        CAPTION_STYLE = Object.assign({}, CAPTION_STYLE, nextStyle || {});
        if (layer === "title") {
          const title = document.getElementById("caption-title");
          applyLayer(title, CAPTION_STYLE, "title_", ${JSON.stringify(sources.title ? '"KBHF Caption Title"' : fontFamily)});
          syncCaptionPlanes(title);
          return;
        }
        const main = resolveVisibleMain();
        applyLayer(main, CAPTION_STYLE, "", ${JSON.stringify(sources.main ? '"KBHF Caption Main"' : fontFamily)});
        syncCaptionPlanes(main);
      };
      window.__kbGetCaptionBounds = function getCaptionBounds() {
        const stageRect = stage.getBoundingClientRect();
        const read = (node, prefix) => {
          if (!node) return null;
          const computed = getComputedStyle(node);
          if (computed.visibility === "hidden" || num(computed.opacity, 0) <= 0) return null;
          const rect = node.getBoundingClientRect();
          const p = placement(CAPTION_STYLE, prefix);
          return {
            x: rect.left - stageRect.left,
            y: rect.top - stageRect.top,
            width: rect.width,
            height: rect.height,
            anchorX: ${renderWidth} * p.left / 100,
            anchorY: ${renderHeight} * p.top / 100,
            layoutWidth: node.offsetWidth,
            layoutHeight: node.offsetHeight,
            xShiftPercent: p.xShiftPercent,
            yShiftPercent: p.yShiftPercent,
            angle: num(prefixed(CAPTION_STYLE, prefix, "angle", 0), 0),
          };
        };
        return {
          main: read(resolveVisibleMain(), ""),
          title: read(document.getElementById("caption-title"), "title_"),
        };
      };
      const enterVarsFor = (name) => {
        if (name === "fade") return { opacity: 0 };
        if (name === "float") return { opacity: 0, y: 32 };
        if (name === "scale") return { opacity: 0, scale: 0.72 };
        if (name === "blur") return { opacity: 0, filter: "blur(12px)" };
        if (name === "bounce") return { opacity: 0, scale: 0.65 };
        if (name === "slide") return { opacity: 0, x: -Math.max(72, ${renderWidth} * ${CAPTION_SLIDE_DISTANCE_RATIO}) };
        return null;
      };
      const addGroup = (tl, group, animation, enterDuration) => {
        const groupEl = document.getElementById(group.id);
        const motion = groupEl && groupEl.querySelector(".caption-motion");
        if (!groupEl || !motion) return;
        const enterVars = enterVarsFor(animation);
        tl.set(groupEl, { opacity: 1 }, group.start);
        if (enterVars) {
          tl.fromTo(motion, { ...enterVars, force3D: false }, { opacity: 1, x: 0, y: 0, scale: 1, filter: "blur(0px)", force3D: false, duration: enterDuration, ease: animation === "bounce" ? "back.out(1.7)" : "power1.out", immediateRender: false }, group.start);
        }
        if (animation === "typewriter") {
          group.words.forEach(function (word, wi) {
            const wordEl = document.getElementById(group.id + "-w-" + wi);
            if (!wordEl) return;
            const selector = '[data-caption-source-id="' + wordEl.id + '"]';
            const targets = [
              groupEl.querySelector(".caption-keyword-bg-plane " + selector),
              groupEl.querySelector(".caption-stroke-plane " + selector),
              wordEl,
            ].filter(Boolean);
            tl.set(targets, { opacity: 0 }, group.start);
            tl.set(targets, { opacity: 1 }, word.start);
          });
        }
        if (animation === "karaoke") {
          group.words.forEach(function (word, wi) {
            const wordEl = document.getElementById(group.id + "-w-" + wi);
            if (!wordEl) return;
            const selector = '[data-caption-source-id="' + wordEl.id + '"]';
            const targets = [
              groupEl.querySelector(".caption-keyword-bg-plane " + selector),
              groupEl.querySelector(".caption-stroke-plane " + selector),
              wordEl,
            ].filter(Boolean);
            tl.set(targets, { opacity: 0.48, scale: 1 }, group.start);
            tl.to(targets, { opacity: 1, scale: "var(--word-scale)", duration: 0.06, ease: "power1.out" }, word.start);
            tl.to(wordEl, { color: "var(--karaoke-active-color)", duration: 0.06, ease: "power1.out" }, word.start);
          });
        }
        if (animation !== "none") {
          tl.to(motion, { opacity: 0, scale: 0.97, force3D: false, duration: 0.12, ease: "power2.in" }, Math.max(group.start, group.end - 0.12));
        }
        tl.set(groupEl, { opacity: 0 }, group.end);
      };
      const resetAnimationState = () => {
        gsap.set(".caption-group", { opacity: 0 });
        gsap.set(".caption-motion", { opacity: 1, x: 0, y: 0, scale: 1, filter: "blur(0px)", force3D: false });
        gsap.set(".caption-word", { clearProps: "opacity,transform" });
        document.querySelectorAll(".caption-fill-plane .caption-word").forEach((node) => {
          node.style.color = node.dataset.kbBaseColor || "";
        });
      };
      const rebuildCaptionTimeline = (time) => {
        if (!captionTimeline) return;
        const seekTime = Math.max(0, num(time, 0));
        captionTimeline.pause();
        captionTimeline.clear();
        resetAnimationState();
        TRANSCRIPT.forEach((group) => addGroup(captionTimeline, group, CAPTION_STYLE.animation, ${CAPTION_MAIN_ENTER_DURATION_SECONDS}));
        ${titleEnabled ? `addGroup(captionTimeline, { id: "caption-title", start: ${titleStart.toFixed(6)}, end: ${titleEnd.toFixed(6)}, words: [] }, CAPTION_STYLE.title_animation, ${CAPTION_TITLE_ENTER_DURATION_SECONDS});` : ""}
        captionTimeline.seek(seekTime);
      };
      window.__timelines = window.__timelines || {};
      captionTimeline = gsap.timeline({ paused: true });
      window.__timelines["captions"] = captionTimeline;
      document.querySelectorAll(".caption-group").forEach(initializeCaptionPlanes);
      window.__kbApplyCaptionStyle(CAPTION_STYLE);
      rebuildCaptionTimeline(0);
    })();
  </script>
</body>
</html>`;
}
