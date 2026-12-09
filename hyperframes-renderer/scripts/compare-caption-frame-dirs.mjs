import fs from "node:fs";
import path from "node:path";
import pixelmatch from "pixelmatch";
import { PNG } from "pngjs";

const [leftArg, rightArg] = process.argv.slice(2);
if (!leftArg || !rightArg) {
  throw new Error("Usage: node scripts/compare-caption-frame-dirs.mjs <left-frames-dir> <right-frames-dir>");
}
const leftDir = path.resolve(leftArg);
const rightDir = path.resolve(rightArg);
const framePattern = /^frame_\d+\.png$/i;
const leftNames = fs.readdirSync(leftDir).filter((name) => framePattern.test(name)).sort();
const rightNames = new Set(fs.readdirSync(rightDir).filter((name) => framePattern.test(name)));
const frameNames = leftNames.filter((name) => rightNames.has(name));
if (!frameNames.length) throw new Error("No matching caption frames found");
if (frameNames.length !== leftNames.length || frameNames.length !== rightNames.size) {
  throw new Error(`Frame sets differ: left=${leftNames.length} right=${rightNames.size} matching=${frameNames.length}`);
}

const comparisons = [];
let totalMismatched = 0;
let totalPixels = 0;
for (const name of frameNames) {
  const left = PNG.sync.read(fs.readFileSync(path.join(leftDir, name)));
  const right = PNG.sync.read(fs.readFileSync(path.join(rightDir, name)));
  if (left.width !== right.width || left.height !== right.height) {
    throw new Error(`${name} dimensions differ: ${left.width}x${left.height} vs ${right.width}x${right.height}`);
  }
  const pixels = left.width * left.height;
  const mismatched = pixelmatch(left.data, right.data, null, left.width, left.height, { threshold: 0.1 });
  totalMismatched += mismatched;
  totalPixels += pixels;
  comparisons.push({ name, mismatched, ratio: mismatched / pixels });
}
comparisons.sort((left, right) => left.ratio - right.ratio);
const percentile = (ratio) => comparisons[Math.min(comparisons.length - 1, Math.floor((comparisons.length - 1) * ratio))];
const worst = comparisons.at(-1);
const report = {
  ok: worst.ratio <= 0.005,
  frameCount: frameNames.length,
  aggregateMismatchRatio: totalMismatched / totalPixels,
  medianMismatchRatio: percentile(0.5).ratio,
  p95MismatchRatio: percentile(0.95).ratio,
  maxMismatchRatio: worst.ratio,
  worstFrame: worst.name,
  leftDir,
  rightDir,
};
console.log(JSON.stringify(report, null, 2));
if (!report.ok) process.exitCode = 1;
