import {
  buildRoundStrokeCss,
  ROUND_STROKE_RUNTIME_SOURCE,
} from "./textStroke.mjs";

const REF_WIDTH = 1080;
const REF_HEIGHT = 1920;
export const COVER_BACKGROUND_BASE_PADDING_PX = 10;

function htmlEscape(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function cssUrl(value) {
  return String(value ?? "").replace(/\\/g, "/").replace(/"/g, '\\"');
}

function htmlScript(value) {
  return String(value ?? "").replace(/<\/script/gi, "<\\/script");
}

function assetRef(value) {
  const raw = String(value ?? "");
  const normalized = cssUrl(raw);
  if (/^(?:https?:|data:|blob:|\/\/|\/)/i.test(normalized)) return normalized;
  return `./${normalized}`;
}

function fontFormat(value) {
  const normalized = String(value || "").toLowerCase().split("?", 1)[0];
  if (normalized.endsWith(".woff2")) return "woff2";
  if (normalized.endsWith(".woff")) return "woff";
  if (normalized.endsWith(".otf")) return "opentype";
  if (normalized.endsWith(".ttc")) return "collection";
  return "truetype";
}

function renderGsapScript({ gsapSrc = "./vendor/gsap.min.js", inlineGsapCode = "" } = {}) {
  if (inlineGsapCode) {
    return `<script>${htmlScript(inlineGsapCode)}</script>`;
  }
  return `<script src="${htmlEscape(gsapSrc)}"></script>`;
}

function clampNumber(value, fallback = 0, min = -Infinity, max = Infinity) {
  const parsed = Number(value);
  if (!Number.isFinite(parsed)) return fallback;
  return Math.min(max, Math.max(min, parsed));
}

function normalizeColor(value, fallback = "#ffffff") {
  const raw = String(value || "").trim();
  if (/^#[0-9a-fA-F]{6}$/.test(raw)) return raw;
  if (/^[0-9a-fA-F]{6}$/.test(raw)) return `#${raw}`;
  return fallback;
}

function alphaHex(percent) {
  return Math.round(clampNumber(percent, 100, 0, 100) * 2.55)
    .toString(16)
    .padStart(2, "0");
}

function resolveTextPlacement(style) {
  const rawAlign = String(style.align || "middle-center");
  const [vertical = "middle", horizontal = "center"] = rawAlign.includes("-")
    ? rawAlign.split("-")
    : ["middle", rawAlign];
  const xPercent = horizontal === "left" ? 0 : horizontal === "right" ? -100 : -50;
  const yPercent = vertical === "top" ? 0 : vertical === "bottom" ? -100 : -50;
  const left = 50 + (clampNumber(style.position_x, 0) / REF_WIDTH) * 100;
  const top = 50 + (clampNumber(style.position_y, 0) / REF_HEIGHT) * 100;
  const textAlign = horizontal === "left" ? "left" : horizontal === "right" ? "right" : "center";
  return { xPercent, yPercent, left, top, textAlign };
}

function stableDomToken(value) {
  const raw = String(value || "layer");
  let hash = 2166136261;
  for (let index = 0; index < raw.length; index += 1) {
    hash ^= raw.charCodeAt(index);
    hash = Math.imul(hash, 16777619);
  }
  const slug = raw
    .normalize("NFKC")
    .replace(/[^A-Za-z0-9_-]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 48) || "layer";
  return `${slug}-${(hash >>> 0).toString(36)}`;
}

function makeUniqueLayerId(value, index, usedIds) {
  const base = String(value || "").trim() || `text-${index + 1}`;
  let candidate = base;
  let suffix = 2;
  while (usedIds.has(candidate)) {
    candidate = `${base}-${suffix}`;
    suffix += 1;
  }
  usedIds.add(candidate);
  return candidate;
}

function resolveLayerFontSource(layer, fallback = "") {
  return String(layer?.fontSrc || layer?.fontUrl || layer?.fontPath || fallback || "").trim();
}

/**
 * Resolves both the v2 multi-layer payload and the legacy single-title payload
 * into one deterministic layer array. The returned `fontSrc` values are URLs
 * usable by the generated composition; renderCoverSnapshot is responsible for
 * copying local `fontPath` files into the composition workspace first.
 */
export function normalizeCoverTextLayers({
  textLayers,
  titleText = "",
  overlayText = true,
  style = {},
  fontSrc = "",
  fontFamily = "KBHF Cover Font",
} = {}) {
  const explicitLayers = Array.isArray(textLayers);
  const sourceLayers = explicitLayers
    ? textLayers
    : [{
      id: "primary",
      name: "主标题",
      role: "primary",
      visible: true,
      locked: false,
      order: 0,
      text: titleText,
      style,
      fontSrc,
      fontFamily,
    }];
  const usedIds = new Set();
  const resolved = sourceLayers.map((rawLayer, sourceIndex) => {
    const layer = rawLayer && typeof rawLayer === "object" ? rawLayer : {};
    const layerStyle = layer.style && typeof layer.style === "object" ? layer.style : {};
    const id = makeUniqueLayerId(layer.id, sourceIndex, usedIds);
    const content = layer.content && typeof layer.content === "object" ? layer.content : null;
    const text = String(
      layer.text
      ?? layer.titleText
      ?? (content?.type === "literal" ? content.text : null)
      ?? (content?.type === "binding" && content.key === "generated_title" ? titleText : ""),
    ).trim();
    const requestedVisible = layer.visible !== false;
    const order = clampNumber(layer.order, sourceIndex, -100000, 100000);
    const resolvedFontSrc = resolveLayerFontSource(layer, fontSrc);
    const requestedFontFamily = String(
      layer.fontFamily || layerStyle.font_name || layerStyle.font || fontFamily || "Arial",
    );
    return {
      id,
      name: String(layer.name || text || `文字 ${sourceIndex + 1}`),
      role: String(layer.role || "free"),
      visible: Boolean(overlayText && requestedVisible && text),
      locked: Boolean(layer.locked),
      order,
      text,
      content,
      style: layerStyle,
      fontSrc: resolvedFontSrc,
      // Explicit v2 layers may point at different font files that expose the
      // same internal family name. A source-derived CSS alias keeps browser
      // font selection deterministic while the legacy adapter keeps its exact
      // historical family name.
      fontFamily: explicitLayers && resolvedFontSrc
        ? `KBHF Cover Font ${stableDomToken(resolvedFontSrc)}`
        : requestedFontFamily,
      sourceIndex,
      isPrimary: false,
      domToken: stableDomToken(id),
    };
  });
  if (!resolved.length) return resolved;
  let primarySourceIndex = sourceLayers.findIndex((layer, index) => {
    const role = String(layer?.role || "").trim().toLowerCase();
    const id = String(layer?.id || "").trim().toLowerCase();
    return role === "primary" || id === "primary" || id === "main-title" || (!explicitLayers && index === 0);
  });
  if (primarySourceIndex >= 0) {
    resolved[primarySourceIndex].isPrimary = true;
    resolved[primarySourceIndex].role = resolved[primarySourceIndex].role || "primary";
  }
  return resolved.sort((left, right) => left.order - right.order || left.sourceIndex - right.sourceIndex);
}

function coverLayerDomIds(layer) {
  if (layer.isPrimary) {
    return {
      layer: "title-layer",
      box: "title-box",
      background: "title-bg",
      shadow: "title-shadow",
      fill: "title-fill",
    };
  }
  const prefix = `cover-text-${layer.domToken}`;
  return {
    layer: `${prefix}-layer`,
    box: `${prefix}-box`,
    background: `${prefix}-bg`,
    shadow: `${prefix}-shadow`,
    fill: `${prefix}-fill`,
  };
}

function resolveCoverLayerRenderData(layer, renderWidth, renderHeight) {
  const scaleX = renderWidth / REF_WIDTH;
  const scaleY = renderHeight / REF_HEIGHT;
  const scale = Math.min(scaleX, scaleY);
  const style = layer.style || {};
  const placement = resolveTextPlacement(style);
  const bgOpacity = clampNumber(style.bg_opacity, 0, 0, 100);
  const bgPadX = (COVER_BACKGROUND_BASE_PADDING_PX + Math.max(0, clampNumber(style.bg_width_offset, 0))) * scale;
  const bgPadY = (COVER_BACKGROUND_BASE_PADDING_PX + Math.max(0, clampNumber(style.bg_height_offset, 0))) * scale;
  const shadowDepth = Math.max(0, clampNumber(style.shadow_depth, 0) * scale);
  const shadowBlur = Math.max(0, clampNumber(style.shadow_blur, 0) * scale);
  const shadowAngle = clampNumber(style.shadow_angle, 315) * Math.PI / 180;
  const maxWidth = Math.max(1, renderWidth - Math.abs(clampNumber(style.left_margin, 0)) * 2 * scaleX);
  return {
    layer,
    ids: coverLayerDomIds(layer),
    scale,
    style,
    placement,
    fontSize: Math.max(1, clampNumber(style.font_size, 60, 1) * scale),
    letterSpacing: clampNumber(style.letter_spacing, 0) * scale,
    strokeWidth: Math.max(0, clampNumber(style.stroke_width, 0) * scale),
    strokeColor: normalizeColor(style.stroke_color, "#000000"),
    fontColor: normalizeColor(style.font_color, "#ffffff"),
    shadowDepth,
    shadowBlur,
    shadowX: shadowDepth * Math.cos(shadowAngle),
    shadowY: -shadowDepth * Math.sin(shadowAngle),
    shadowColor: `${normalizeColor(style.shadow_color, "#000000")}${alphaHex(style.shadow_alpha)}`,
    bgOpacity,
    bgColor: `${normalizeColor(style.bg_color, "#000000")}${alphaHex(bgOpacity)}`,
    bgPadX,
    bgPadY,
    bgRadius: Math.max(0, clampNumber(style.bg_radius, 12) * scale),
    isVertical: Boolean(style.is_vertical),
    fontWeight: style.bold ? "700" : "400",
    fontStyle: style.italic ? "italic" : "normal",
    maxWidth,
    textMaxWidth: Math.max(1, maxWidth - (bgOpacity > 0 ? bgPadX * 2 : 0)),
  };
}

function buildCoverTextLayerMarkup(renderData) {
  const { layer, ids } = renderData;
  if (!layer.visible) return "";
  return `<div id="${ids.layer}" class="cover-text-layer" data-layer-id="${htmlEscape(layer.id)}" data-layer-order="${layer.order}" data-layer-primary="${layer.isPrimary ? "true" : "false"}" data-layer-locked="${layer.locked ? "true" : "false"}" aria-hidden="true">
      <div id="${ids.box}" class="cover-title-box">
        <div id="${ids.background}" class="cover-title-bg"></div>
        <div id="${ids.shadow}" class="title-text cover-title-shadow">${htmlEscape(layer.text)}</div>
        <div id="${ids.fill}" class="title-text cover-title-fill">${htmlEscape(layer.text)}</div>
      </div>
    </div>`;
}

function buildCoverTextLayerCss(renderData, layerIndex) {
  const {
    layer, ids, style, placement, fontSize, letterSpacing, strokeWidth, strokeColor,
    fontColor, shadowDepth, shadowBlur, shadowX, shadowY, shadowColor, bgOpacity,
    bgColor, bgPadX, bgPadY, bgRadius, isVertical, fontWeight, fontStyle,
    maxWidth, textMaxWidth,
  } = renderData;
  const layerSelector = `#${ids.layer}`;
  const textSelector = layer.isPrimary ? ".title-text" : `${layerSelector} .title-text`;
  return `
    ${layerSelector} {
      position: absolute;
      left: ${placement.left.toFixed(6)}%;
      top: ${placement.top.toFixed(6)}%;
      transform: translate(${placement.xPercent}%, ${placement.yPercent}%) rotate(${clampNumber(style.angle, 0)}deg);
      transform-origin: center center;
      display: inline-flex;
      align-items: center;
      justify-content: center;
      width: max-content;
      max-width: ${maxWidth.toFixed(2)}px;
      z-index: ${10 + layerIndex};
      pointer-events: none;
    }
    #${ids.box} {
      position: relative;
      display: inline-flex;
      align-items: center;
      justify-content: center;
      width: max-content;
      max-width: ${textMaxWidth.toFixed(2)}px;
    }
    #${ids.background} {
      position: absolute;
      inset: ${(-bgPadY).toFixed(2)}px ${(-bgPadX).toFixed(2)}px;
      border-radius: ${bgRadius.toFixed(2)}px;
      background: ${bgColor};
      display: ${bgOpacity > 0 ? "block" : "none"};
      z-index: 0;
    }
    ${textSelector} {
      position: relative;
      z-index: 2;
      min-width: 0;
      width: max-content;
      max-width: 100%;
      font-family: "${htmlEscape(layer.fontFamily)}", Arial, sans-serif;
      font-size: ${fontSize.toFixed(4)}px;
      line-height: 1;
      font-weight: ${fontWeight};
      font-style: ${fontStyle};
      font-synthesis: weight style;
      color: ${fontColor};
      letter-spacing: ${letterSpacing.toFixed(4)}px;
      text-align: ${placement.textAlign};
      white-space: ${isVertical ? "nowrap" : "pre-wrap"};
      overflow-wrap: anywhere;
      writing-mode: ${isVertical ? "vertical-rl" : "horizontal-tb"};
      text-orientation: ${isVertical ? "upright" : "mixed"};
      text-shadow: ${buildRoundStrokeCss(strokeWidth, strokeColor)};
      paint-order: stroke fill;
    }
    #${ids.shadow} {
      position: absolute;
      left: ${shadowX.toFixed(2)}px;
      top: ${shadowY.toFixed(2)}px;
      z-index: 1;
      color: ${shadowColor};
      filter: ${shadowBlur > 0 ? `blur(${shadowBlur.toFixed(2)}px)` : "none"};
      display: ${shadowDepth > 0 || shadowBlur > 0 ? "block" : "none"};
      text-shadow: none;
    }`;
}

export function normalizeCoverTemplateId(value) {
  const raw = String(value || "").trim().toLowerCase();
  if (["launch-lockup", "hf-lockup", "lockup"].includes(raw)) return "launch-lockup";
  if (["aurora-end-card", "hf-end-card", "end-card"].includes(raw)) return "aurora-end-card";
  return "classic-title";
}

function buildTemplateDecorations(templateId) {
  if (templateId === "launch-lockup") {
    return `
    <div class="template-layer lockup-vignette"></div>
    <div class="template-layer lockup-grid"></div>
    <div class="lockup-topmark"><i></i><i></i><i></i></div>
    <div class="lockup-plus"><i></i><i></i></div>
    <div class="lockup-footer"><i></i><i></i></div>`;
  }
  if (templateId === "aurora-end-card") {
    return `
    <div class="template-layer aurora-deep"></div>
    <div class="template-layer aurora-field"></div>
    <div class="template-layer aurora-grain"></div>
    <div class="aurora-particles">
      <i></i><i></i><i></i><i></i><i></i><i></i><i></i><i></i>
    </div>
    <div class="aurora-pill"><i></i></div>
    <div class="aurora-dot"></div>`;
  }
  return "";
}

function buildTemplateCss(templateId, renderWidth, renderHeight) {
  const scale = Math.min(renderWidth / REF_WIDTH, renderHeight / REF_HEIGHT);
  if (templateId === "launch-lockup") {
    return `
    .template-layer {
      position: absolute;
      inset: 0;
      z-index: 1;
      pointer-events: none;
    }
    .lockup-vignette {
      background:
        radial-gradient(${(820 * scale).toFixed(1)}px ${(980 * scale).toFixed(1)}px at 50% 46%, rgba(255,255,255,0.12), transparent 58%),
        linear-gradient(180deg, rgba(3,7,18,0.38), rgba(3,7,18,0.88));
    }
    .lockup-grid {
      opacity: 0.2;
      background-image:
        linear-gradient(rgba(255,255,255,0.18) 1px, transparent 1px),
        linear-gradient(90deg, rgba(255,255,255,0.18) 1px, transparent 1px);
      background-size: ${(96 * scale).toFixed(1)}px ${(96 * scale).toFixed(1)}px;
      mask-image: radial-gradient(circle at 50% 46%, #000 0%, transparent 70%);
    }
    .lockup-topmark {
      position: absolute;
      left: 50%;
      top: ${(170 * scale).toFixed(1)}px;
      z-index: 3;
      transform: translateX(-50%);
      display: flex;
      gap: ${(12 * scale).toFixed(1)}px;
      align-items: center;
    }
    .lockup-topmark i {
      display: block;
      width: ${(96 * scale).toFixed(1)}px;
      height: ${(10 * scale).toFixed(1)}px;
      border-radius: ${(999 * scale).toFixed(1)}px;
      background: rgba(255,255,255,0.52);
    }
    .lockup-topmark i:nth-child(2) {
      width: ${(150 * scale).toFixed(1)}px;
      background: rgba(255,255,255,0.72);
    }
    .lockup-plus {
      position: absolute;
      left: 50%;
      top: 50%;
      z-index: 2;
      transform: translate(-50%, -50%);
      width: ${(170 * scale).toFixed(1)}px;
      height: ${(170 * scale).toFixed(1)}px;
    }
    .lockup-plus i {
      position: absolute;
      left: 50%;
      top: 50%;
      display: block;
      width: ${(146 * scale).toFixed(1)}px;
      height: ${(18 * scale).toFixed(1)}px;
      border-radius: ${(999 * scale).toFixed(1)}px;
      background: rgba(255,255,255,0.15);
      transform: translate(-50%, -50%);
    }
    .lockup-plus i:nth-child(2) {
      transform: translate(-50%, -50%) rotate(90deg);
    }
    .lockup-footer {
      position: absolute;
      left: ${(74 * scale).toFixed(1)}px;
      right: ${(74 * scale).toFixed(1)}px;
      bottom: ${(82 * scale).toFixed(1)}px;
      z-index: 3;
      display: flex;
      justify-content: space-between;
    }
    .lockup-footer i {
      display: block;
      width: ${(150 * scale).toFixed(1)}px;
      height: ${(12 * scale).toFixed(1)}px;
      border-radius: ${(999 * scale).toFixed(1)}px;
      background: rgba(255,255,255,0.62);
    }`;
  }
  if (templateId === "aurora-end-card") {
    return `
    .template-layer {
      position: absolute;
      inset: 0;
      z-index: 1;
      pointer-events: none;
    }
    .aurora-deep {
      background: radial-gradient(${(1180 * scale).toFixed(1)}px ${(1260 * scale).toFixed(1)}px at 50% 62%, rgba(12,17,32,0.18), rgba(2,6,23,0.72));
    }
    .aurora-field {
      background:
        radial-gradient(${(520 * scale).toFixed(1)}px ${(480 * scale).toFixed(1)}px at 20% 30%, rgba(83,58,253,0.42), transparent 70%),
        radial-gradient(${(620 * scale).toFixed(1)}px ${(560 * scale).toFixed(1)}px at 80% 36%, rgba(0,195,255,0.34), transparent 66%),
        radial-gradient(${(540 * scale).toFixed(1)}px ${(500 * scale).toFixed(1)}px at 50% 77%, rgba(62,207,142,0.32), transparent 70%);
      filter: blur(${(3 * scale).toFixed(1)}px);
      opacity: 0.95;
    }
    .aurora-grain {
      opacity: 0.22;
      background-image:
        radial-gradient(circle at 25% 35%, rgba(255,255,255,0.55) 1px, transparent 1px),
        radial-gradient(circle at 75% 65%, rgba(255,255,255,0.38) 1px, transparent 1px);
      background-size: ${(6 * scale).toFixed(1)}px ${(6 * scale).toFixed(1)}px, ${(10 * scale).toFixed(1)}px ${(10 * scale).toFixed(1)}px;
    }
    .aurora-particles {
      position: absolute;
      inset: 0;
      z-index: 2;
      pointer-events: none;
    }
    .aurora-particles i {
      position: absolute;
      width: ${(5 * scale).toFixed(1)}px;
      height: ${(5 * scale).toFixed(1)}px;
      border-radius: 50%;
      background: #f7f8f8;
      box-shadow: 0 0 ${(18 * scale).toFixed(1)}px rgba(255,255,255,0.75);
      opacity: 0.62;
    }
    .aurora-particles i:nth-child(1) { left: 14%; top: 22%; }
    .aurora-particles i:nth-child(2) { left: 78%; top: 20%; }
    .aurora-particles i:nth-child(3) { left: 28%; top: 42%; }
    .aurora-particles i:nth-child(4) { left: 86%; top: 47%; }
    .aurora-particles i:nth-child(5) { left: 16%; top: 69%; }
    .aurora-particles i:nth-child(6) { left: 68%; top: 76%; }
    .aurora-particles i:nth-child(7) { left: 50%; top: 15%; }
    .aurora-particles i:nth-child(8) { left: 43%; top: 86%; }
    .aurora-pill {
      position: absolute;
      left: 50%;
      top: ${(150 * scale).toFixed(1)}px;
      z-index: 3;
      transform: translateX(-50%);
      width: ${(260 * scale).toFixed(1)}px;
      height: ${(64 * scale).toFixed(1)}px;
      border: 1px solid rgba(255,255,255,0.2);
      border-radius: ${(999 * scale).toFixed(1)}px;
      background: rgba(255,255,255,0.08);
    }
    .aurora-pill i {
      position: absolute;
      left: 50%;
      top: 50%;
      width: ${(158 * scale).toFixed(1)}px;
      height: ${(10 * scale).toFixed(1)}px;
      border-radius: ${(999 * scale).toFixed(1)}px;
      background: rgba(255,255,255,0.72);
      transform: translate(-50%, -50%);
    }
    .aurora-dot {
      position: absolute;
      left: 50%;
      bottom: ${(96 * scale).toFixed(1)}px;
      z-index: 3;
      transform: translateX(-50%);
      width: ${(10 * scale).toFixed(1)}px;
      height: ${(10 * scale).toFixed(1)}px;
      border-radius: 50%;
      background: #00c3ff;
      box-shadow: 0 0 ${(26 * scale).toFixed(1)}px rgba(0,195,255,0.88);
    }`;
  }
  return "";
}

export function buildCoverCompositionHtml({
  width,
  height,
  baseImageSrc,
  fontSrc = "",
  fontFamily = "KBHF Cover Font",
  gsapSrc = "./vendor/gsap.min.js",
  inlineGsapCode = "",
  titleText = "",
  overlayText = true,
  imageBlurStrength = 0,
  style = {},
  compositionTemplate = "classic-title",
  textLayers,
}) {
  const renderWidth = Math.max(1, Math.round(clampNumber(width, REF_WIDTH, 1)));
  const renderHeight = Math.max(1, Math.round(clampNumber(height, REF_HEIGHT, 1)));
  const templateId = normalizeCoverTemplateId(compositionTemplate || style.composition_template || style.template_id);
  const resolvedLayers = normalizeCoverTextLayers({
    textLayers,
    titleText,
    overlayText,
    style,
    fontSrc,
    fontFamily,
  });
  const layerRenderData = resolvedLayers.map((layer) => resolveCoverLayerRenderData(layer, renderWidth, renderHeight));
  // Canvas blur is independent from text visibility. Image-only templates and
  // layouts with every text layer hidden must still preserve their background
  // treatment.
  const blur = Math.min(18, Math.max(0, clampNumber(imageBlurStrength, 0) * 0.18));
  const baseImageUrl = assetRef(baseImageSrc);
  const primaryLayer = resolvedLayers.find((layer) => layer.isPrimary) || null;
  const rootStyleJson = JSON.stringify(primaryLayer?.style || style).replace(/<\/script/gi, "<\\/script");
  const rootLayersJson = JSON.stringify(resolvedLayers).replace(/<\/script/gi, "<\\/script");
  const fontFaceKeys = new Set();
  const fontFaces = resolvedLayers.flatMap((layer) => {
    if (!layer.fontSrc) return [];
    const fontUrl = assetRef(layer.fontSrc);
    const key = `${fontUrl}\u0000${layer.fontFamily}`;
    if (fontFaceKeys.has(key)) return [];
    fontFaceKeys.add(key);
    return [`@font-face {
      font-family: "${htmlEscape(layer.fontFamily)}";
      src: url("${fontUrl}") format("${fontFormat(fontUrl)}");
      font-weight: 400;
      font-style: normal;
      font-display: block;
    }`];
  }).join("\n    ");
  const layerCss = layerRenderData.map((data, index) => buildCoverTextLayerCss(data, index)).join("");
  const layerMarkup = layerRenderData.map((data) => buildCoverTextLayerMarkup(data)).filter(Boolean).join("\n    ");

  return `<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=${renderWidth}, height=${renderHeight}" />
  <meta data-composition-id="kb-cover" data-width="${renderWidth}" data-height="${renderHeight}" />
  <link rel="icon" href="data:," />
  <title>KB 封面预览</title>
  ${renderGsapScript({ gsapSrc, inlineGsapCode })}
  <style>
    * { box-sizing: border-box; margin: 0; padding: 0; }
    html, body {
      width: ${renderWidth}px;
      height: ${renderHeight}px;
      overflow: hidden;
      background: transparent;
    }
    ${fontFaces}
    #stage {
      position: relative;
      width: ${renderWidth}px;
      height: ${renderHeight}px;
      overflow: hidden;
      background: transparent;
    }
    #base-cover {
      position: absolute;
      inset: 0;
      z-index: 0;
      width: 100%;
      height: 100%;
      object-fit: cover;
      ${blur > 0 ? `filter: blur(${blur.toFixed(2)}px); transform: scale(1.04);` : ""}
    }
    .cover-text-layer { pointer-events: none; }
    ${layerCss}
    ${buildTemplateCss(templateId, renderWidth, renderHeight)}
  </style>
</head>
<body>
  <div id="stage" data-composition-id="kb-cover" data-start="0" data-width="${renderWidth}" data-height="${renderHeight}">
    <img id="base-cover" src="${baseImageUrl}" alt="" />
    ${buildTemplateDecorations(templateId)}
    ${layerMarkup}
  </div>
  <script>
    var COVER_STYLE = ${rootStyleJson};
    var COVER_TEXT_LAYERS = ${rootLayersJson};
    var COVER_BOUND_TITLE = ${JSON.stringify(String(titleText || "")).replace(/<\/script/gi, "<\\/script")};
    (function () {
      const stage = document.getElementById("stage");
      const baseCover = document.getElementById("base-cover");
      const scaleX = ${renderWidth} / ${REF_WIDTH};
      const scaleY = ${renderHeight} / ${REF_HEIGHT};
      const scale = Math.min(scaleX, scaleY);
      const overlayTextEnabled = ${overlayText ? "true" : "false"};
      const initialBlurStrength = ${clampNumber(imageBlurStrength, 0)};
      let currentBlurStrength = initialBlurStrength;
      const num = (value, fallback) => Number.isFinite(Number(value)) ? Number(value) : fallback;
      const color = (value, fallback) => /^#?[0-9a-f]{6}$/i.test(String(value || ""))
        ? (String(value).startsWith("#") ? String(value) : "#" + value)
        : fallback;
      const alphaColor = (value, percent, fallback) => color(value, fallback)
        + Math.round(Math.max(0, Math.min(100, num(percent, 0))) * 2.55).toString(16).padStart(2, "0");
      ${ROUND_STROKE_RUNTIME_SOURCE}
      const placement = (s) => {
        const rawAlign = String(s.align || "middle-center");
        const parts = rawAlign.includes("-") ? rawAlign.split("-") : ["middle", rawAlign];
        const vertical = parts[0] || "middle";
        const horizontal = parts[1] || "center";
        const xShiftPercent = horizontal === "left" ? 0 : horizontal === "right" ? -100 : -50;
        const yShiftPercent = vertical === "top" ? 0 : vertical === "bottom" ? -100 : -50;
        return {
          left: 50 + num(s.position_x, 0) / ${REF_WIDTH} * 100,
          top: 50 + num(s.position_y, 0) / ${REF_HEIGHT} * 100,
          xShiftPercent,
          yShiftPercent,
          textAlign: horizontal === "left" ? "left" : horizontal === "right" ? "right" : "center",
          maxWidth: Math.max(1, ${renderWidth} - Math.abs(num(s.left_margin, 0)) * 2 * scaleX),
        };
      };
      const stableToken = (value) => {
        const raw = String(value || "layer");
        let hash = 2166136261;
        for (let index = 0; index < raw.length; index += 1) {
          hash ^= raw.charCodeAt(index);
          hash = Math.imul(hash, 16777619);
        }
        const slug = raw.normalize("NFKC").replace(/[^A-Za-z0-9_-]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 48) || "layer";
        return slug + "-" + (hash >>> 0).toString(36);
      };
      const domIds = (layer) => {
        if (layer.isPrimary) {
          return { layer: "title-layer", box: "title-box", background: "title-bg", shadow: "title-shadow", fill: "title-fill" };
        }
        const prefix = "cover-text-" + (layer.domToken || stableToken(layer.id));
        return {
          layer: prefix + "-layer",
          box: prefix + "-box",
          background: prefix + "-bg",
          shadow: prefix + "-shadow",
          fill: prefix + "-fill",
        };
      };
      const normalizeLayers = (nextLayers) => {
        const layerArray = Array.isArray(nextLayers) ? nextLayers : nextLayers?.layers;
        if (!Array.isArray(layerArray)) return COVER_TEXT_LAYERS;
        const usedIds = new Set();
        const layers = layerArray.map((rawLayer, sourceIndex) => {
          const source = rawLayer && typeof rawLayer === "object" ? rawLayer : {};
          const style = source.style && typeof source.style === "object" ? source.style : {};
          const previous = COVER_TEXT_LAYERS.find((layer) => layer.id === String(source.id || "")) || null;
          const baseId = String(source.id || "").trim() || "text-" + (sourceIndex + 1);
          let id = baseId;
          let suffix = 2;
          while (usedIds.has(id)) {
            id = baseId + "-" + suffix;
            suffix += 1;
          }
          usedIds.add(id);
          const content = source.content && typeof source.content === "object" ? source.content : null;
          const text = String(
            source.text
            ?? source.titleText
            ?? (content?.type === "literal" ? content.text : null)
            ?? (content?.type === "binding" && content.key === "generated_title" ? COVER_BOUND_TITLE : ""),
          ).trim();
          return {
            id,
            name: String(source.name || text || "文字 " + (sourceIndex + 1)),
            role: String(source.role || "free"),
            visible: Boolean(overlayTextEnabled && source.visible !== false && text),
            locked: Boolean(source.locked),
            order: Math.max(-100000, Math.min(100000, num(source.order, sourceIndex))),
            text,
            content,
            style,
            fontFamily: String(source.fontFamily || style.font_name || previous?.fontFamily || style.font || "Arial"),
            fontSrc: String(source.fontSrc || source.fontUrl || source.fontPath || previous?.fontSrc || ""),
            sourceIndex,
            isPrimary: false,
            domToken: stableToken(id),
          };
        });
        if (layers.length) {
          let primaryIndex = layers.findIndex((layer) => {
            const role = String(layer.role || "").toLowerCase();
            const id = String(layer.id || "").toLowerCase();
            return role === "primary" || id === "primary" || id === "main-title";
          });
          if (primaryIndex >= 0) layers[primaryIndex].isPrimary = true;
        }
        return layers.sort((left, right) => left.order - right.order || left.sourceIndex - right.sourceIndex);
      };
      const createLayerNode = (layer) => {
        const ids = domIds(layer);
        const node = document.createElement("div");
        const box = document.createElement("div");
        const background = document.createElement("div");
        const shadow = document.createElement("div");
        const fill = document.createElement("div");
        node.className = "cover-text-layer";
        box.className = "cover-title-box";
        background.className = "cover-title-bg";
        shadow.className = "title-text cover-title-shadow";
        fill.className = "title-text cover-title-fill";
        node.id = ids.layer;
        box.id = ids.box;
        background.id = ids.background;
        shadow.id = ids.shadow;
        fill.id = ids.fill;
        node.setAttribute("aria-hidden", "true");
        box.append(background, shadow, fill);
        node.appendChild(box);
        return node;
      };
      const findLayerNode = (id) => Array.from(stage?.querySelectorAll(".cover-text-layer") || [])
        .find((node) => node.dataset.layerId === String(id)) || null;
      const applyLayerStyle = (node, layer, layerIndex) => {
        const ids = domIds(layer);
        const s = layer.style || {};
        const p = placement(s);
        const currentFontSize = Math.max(1, num(s.font_size, 60) * scale);
        const bgPadX = (${COVER_BACKGROUND_BASE_PADDING_PX} + Math.max(0, num(s.bg_width_offset, 0))) * scale;
        const bgPadY = (${COVER_BACKGROUND_BASE_PADDING_PX} + Math.max(0, num(s.bg_height_offset, 0))) * scale;
        const hasBackground = Math.max(0, Math.min(100, num(s.bg_opacity, 0))) > 0;
        const vertical = Boolean(s.is_vertical);
        node.id = ids.layer;
        node.dataset.layerId = layer.id;
        node.dataset.layerOrder = String(layer.order);
        node.dataset.layerPrimary = layer.isPrimary ? "true" : "false";
        node.dataset.layerLocked = layer.locked ? "true" : "false";
        node.style.position = "absolute";
        node.style.left = p.left.toFixed(6) + "%";
        node.style.top = p.top.toFixed(6) + "%";
        node.style.transform = "translate(" + p.xShiftPercent + "%," + p.yShiftPercent + "%) rotate(" + num(s.angle, 0).toFixed(2) + "deg)";
        node.style.transformOrigin = "center center";
        node.style.display = "inline-flex";
        node.style.alignItems = "center";
        node.style.justifyContent = "center";
        node.style.width = "max-content";
        node.style.maxWidth = p.maxWidth.toFixed(2) + "px";
        node.style.zIndex = String(10 + layerIndex);
        node.style.pointerEvents = "none";
        const titleBox = node.firstElementChild;
        const titleBg = titleBox?.children?.[0] || null;
        const titleShadow = titleBox?.children?.[1] || null;
        const titleFill = titleBox?.children?.[2] || null;
        if (!titleBox || !titleFill || !titleBg) return;
        titleBox.id = ids.box;
        titleBg.id = ids.background;
        if (titleShadow) titleShadow.id = ids.shadow;
        titleFill.id = ids.fill;
        titleBox.style.position = "relative";
        titleBox.style.display = "inline-flex";
        titleBox.style.alignItems = "center";
        titleBox.style.justifyContent = "center";
        titleBox.style.width = "max-content";
        titleBox.style.maxWidth = Math.max(1, p.maxWidth - (hasBackground ? bgPadX * 2 : 0)).toFixed(2) + "px";
        titleBg.style.position = "absolute";
        titleBg.style.inset = (-bgPadY).toFixed(2) + "px " + (-bgPadX).toFixed(2) + "px";
        titleBg.style.borderRadius = Math.max(0, num(s.bg_radius, 12) * scale).toFixed(2) + "px";
        titleBg.style.background = alphaColor(s.bg_color, s.bg_opacity, "#000000");
        titleBg.style.display = num(s.bg_opacity, 0) > 0 ? "block" : "none";
        titleBg.style.zIndex = "0";
        const shadowDepth = Math.max(0, num(s.shadow_depth, 0) * scale);
        const shadowBlur = Math.max(0, num(s.shadow_blur, 0) * scale);
        const shadowAngle = num(s.shadow_angle, 315) * Math.PI / 180;
        [titleFill, titleShadow].filter(Boolean).forEach((node) => {
          node.textContent = layer.text;
          node.style.position = "relative";
          node.style.zIndex = "2";
          node.style.minWidth = "0";
          node.style.width = "max-content";
          node.style.maxWidth = "100%";
          node.style.fontFamily = '\"' + String(layer.fontFamily || "Arial").replace(/["\\\\]/g, "") + '\", Arial, sans-serif';
          node.style.fontSize = currentFontSize.toFixed(4) + "px";
          node.style.lineHeight = "1";
          node.style.fontWeight = s.bold ? "700" : "400";
          node.style.fontStyle = s.italic ? "italic" : "normal";
          node.style.fontSynthesis = "weight style";
          node.style.letterSpacing = (num(s.letter_spacing, 0) * scale).toFixed(4) + "px";
          node.style.textAlign = p.textAlign;
          node.style.whiteSpace = vertical ? "nowrap" : "pre-wrap";
          node.style.overflowWrap = vertical ? "normal" : "anywhere";
          node.style.writingMode = vertical ? "vertical-rl" : "horizontal-tb";
          node.style.textOrientation = vertical ? "upright" : "mixed";
          node.style.paintOrder = "stroke fill";
        });
        titleFill.style.color = color(s.font_color, "#ffffff");
        const strokeShadows = buildRoundStrokeShadows(s.stroke_width, color(s.stroke_color, "#000000"), scale);
        titleFill.style.textShadow = strokeShadows.length ? strokeShadows.join(", ") : "none";
        if (titleShadow) {
          titleShadow.style.display = shadowDepth > 0 || shadowBlur > 0 ? "block" : "none";
          titleShadow.style.position = "absolute";
          titleShadow.style.left = (shadowDepth * Math.cos(shadowAngle)).toFixed(2) + "px";
          titleShadow.style.top = (-shadowDepth * Math.sin(shadowAngle)).toFixed(2) + "px";
          titleShadow.style.zIndex = "1";
          titleShadow.style.color = alphaColor(s.shadow_color, s.shadow_alpha ?? 100, "#000000");
          titleShadow.style.filter = shadowBlur > 0 ? "blur(" + shadowBlur.toFixed(2) + "px)" : "none";
          titleShadow.style.textShadow = "none";
        }
      };
      window.__kbApplyCoverLayers = function applyCoverLayers(nextLayers, options) {
        if (!stage) return {};
        const requestedBlur = Array.isArray(nextLayers)
          ? options?.imageBlurStrength
          : nextLayers?.canvas?.image_blur_strength ?? options?.imageBlurStrength;
        if (Number.isFinite(Number(requestedBlur))) currentBlurStrength = Number(requestedBlur);
        const normalized = normalizeLayers(nextLayers);
        const existing = new Map(Array.from(stage.querySelectorAll(".cover-text-layer")).map((node) => [node.dataset.layerId, node]));
        const fragment = document.createDocumentFragment();
        normalized.forEach((layer, layerIndex) => {
          if (!layer.visible) return;
          let node = existing.get(layer.id) || null;
          const existingPrimary = node?.dataset.layerPrimary === "true";
          if (node && existingPrimary !== layer.isPrimary) node = null;
          if (!node) node = createLayerNode(layer);
          existing.delete(layer.id);
          applyLayerStyle(node, layer, layerIndex);
          fragment.appendChild(node);
        });
        Array.from(stage.querySelectorAll(".cover-text-layer")).forEach((node) => node.remove());
        stage.appendChild(fragment);
        COVER_TEXT_LAYERS = normalized;
        const primary = normalized.find((layer) => layer.isPrimary) || null;
        COVER_STYLE = primary?.style || {};
        const blurStrength = primary ? num(primary.style?.image_blur_strength, currentBlurStrength) : currentBlurStrength;
        const blurAmount = Math.min(18, Math.max(0, blurStrength * 0.18));
        if (baseCover) {
          baseCover.style.filter = blurAmount > 0 ? "blur(" + blurAmount.toFixed(2) + "px)" : "none";
          baseCover.style.transform = blurAmount > 0 ? "scale(1.04)" : "none";
        }
        return window.__kbGetAllCoverBounds();
      };
      window.__kbApplyCoverStyle = function applyCoverStyle(nextStyle) {
        if (Number.isFinite(Number(nextStyle?.image_blur_strength))) {
          currentBlurStrength = Number(nextStyle.image_blur_strength);
        }
        const layers = COVER_TEXT_LAYERS.map((layer) => layer.isPrimary
          ? { ...layer, style: Object.assign({}, layer.style || {}, nextStyle || {}) }
          : layer);
        window.__kbApplyCoverLayers(layers);
        return window.__kbGetCoverBounds();
      };
      window.__kbGetCoverBounds = function getCoverBounds(layerId) {
        if (!stage) return null;
        const selected = layerId == null
          ? (COVER_TEXT_LAYERS.find((layer) => layer.isPrimary) || null)
          : COVER_TEXT_LAYERS.find((layer) => layer.id === String(layerId));
        if (!selected || !selected.visible) return null;
        const titleLayer = findLayerNode(selected.id);
        if (!titleLayer) return null;
        const stageRect = stage.getBoundingClientRect();
        const rect = titleLayer.getBoundingClientRect();
        const p = placement(selected.style || {});
        return {
          id: selected.id,
          order: selected.order,
          visible: selected.visible,
          locked: selected.locked,
          x: rect.left - stageRect.left,
          y: rect.top - stageRect.top,
          width: rect.width,
          height: rect.height,
          anchorX: ${renderWidth} * p.left / 100,
          anchorY: ${renderHeight} * p.top / 100,
          layoutWidth: titleLayer.offsetWidth,
          layoutHeight: titleLayer.offsetHeight,
          xShiftPercent: p.xShiftPercent,
          yShiftPercent: p.yShiftPercent,
          angle: num(selected.style?.angle, 0),
        };
      };
      window.__kbGetAllCoverBounds = function getAllCoverBounds() {
        const result = Object.create(null);
        COVER_TEXT_LAYERS.forEach((layer) => {
          result[layer.id] = {
            id: layer.id,
            order: layer.order,
            visible: layer.visible,
            locked: layer.locked,
            bounds: window.__kbGetCoverBounds(layer.id),
          };
        });
        return result;
      };
      window.__kbApplyCoverLayers(COVER_TEXT_LAYERS);
    })();
    window.__timelines = window.__timelines || {};
    const tl = gsap.timeline({ paused: true });
    tl.set({}, {}, 1 / 30);
    window.__timelines["kb-cover"] = tl;
  </script>
</body>
</html>
`;
}
