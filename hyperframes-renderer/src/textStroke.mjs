// Cover text is a single element, so it consumes this multi-pass shadow with
// paint-order directly. Captions apply the exact same shadow recipe to a cloned
// underlay plane: their per-word spans can overlap neighboring glyph fills, and
// cloning the fill plane guarantees identical wrapping, overrides, and future
// <wbr> breakpoints without maintaining a second layout implementation.
export function buildRoundStrokeShadows(width, strokeColor, scale = 1) {
  const numericWidth = Number(width);
  const numericScale = Number(scale);
  const radius = Math.max(0, Number.isFinite(numericWidth) ? numericWidth : 0)
    * Math.max(0, Number.isFinite(numericScale) ? numericScale : 1);
  if (!radius) return [];

  const shadows = [];
  const passes = Math.max(2, Math.min(6, Math.ceil(radius / 4)));
  for (let pass = 1; pass <= passes; pass += 1) {
    const passRadius = radius / passes * pass;
    const steps = Math.max(20, Math.ceil(passRadius * Math.PI * 2));
    for (let step = 0; step < steps; step += 1) {
      const theta = step / steps * Math.PI * 2;
      shadows.push(
        `${(Math.cos(theta) * passRadius).toFixed(1)}px ${(Math.sin(theta) * passRadius).toFixed(1)}px 0 ${strokeColor}`,
      );
    }
  }
  return shadows;
}

export function buildRoundStrokeCss(width, strokeColor, scale = 1) {
  const shadows = buildRoundStrokeShadows(width, strokeColor, scale);
  return shadows.length ? shadows.join(", ") : "none";
}

export const ROUND_STROKE_RUNTIME_SOURCE = `const buildRoundStrokeShadows = ${buildRoundStrokeShadows.toString()};`;
