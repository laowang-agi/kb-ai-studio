import { execFile } from "node:child_process";
import fsp from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { promisify } from "node:util";
import { fileURLToPath } from "node:url";
import { CAPTION_ANIMATION_NAMES } from "../src/captionComposition.mjs";

const execFileAsync = promisify(execFile);
const scriptDir = path.dirname(fileURLToPath(import.meta.url));
const smokeScript = path.join(scriptDir, "smoke-caption-pixelmatch.mjs");
const outputDir = process.env.HF_CAPTION_ANIMATION_REPORT_DIR
  ? path.resolve(process.env.HF_CAPTION_ANIMATION_REPORT_DIR)
  : await fsp.mkdtemp(path.join(os.tmpdir(), "kb-hf-caption-animation-matrix-"));
await fsp.mkdir(outputDir, { recursive: true });
const results = [];

for (const animation of CAPTION_ANIMATION_NAMES) {
  const reportPath = path.join(outputDir, `${animation}.json`);
  let processError = "";
  try {
    await execFileAsync(process.execPath, [smokeScript], {
      env: {
        ...process.env,
        HF_CAPTION_SMOKE_ANIMATION: animation,
        HF_CAPTION_SMOKE_LIVE_SWITCH: "1",
        HF_CAPTION_SMOKE_REPORT_PATH: reportPath,
      },
      maxBuffer: 20 * 1024 * 1024,
    });
  } catch (error) {
    processError = String(error?.stderr || error?.message || error);
  }

  let report = null;
  try {
    report = JSON.parse(await fsp.readFile(reportPath, "utf8"));
  } catch (error) {
    processError = `${processError}\nMissing report: ${String(error)}`.trim();
  }
  results.push({
    animation,
    ok: Boolean(report?.ok) && !processError,
    maxMismatchRatio: report?.maxMismatchRatio ?? null,
    semanticCheck: report?.semanticCheck ?? null,
    planeAnimationSyncCheck: report?.planeAnimationSyncCheck ?? null,
    atomicUpdateCheck: report?.atomicUpdateCheck ?? null,
    liveSwitchCheck: report?.liveSwitchCheck ?? null,
    uniqueFrames: report?.perfSummary?.sparseCapture?.uniqueFrames ?? null,
    reusedFrames: report?.perfSummary?.staticDedup?.reusedFrames ?? null,
    elapsedMs: report?.elapsedMs ?? null,
    reportPath,
    processError: processError.trim(),
  });
}

const matrixReport = {
  ok: results.every((result) => result.ok),
  animations: CAPTION_ANIMATION_NAMES,
  results,
  outputDir,
};
await fsp.writeFile(path.join(outputDir, "report.json"), `${JSON.stringify(matrixReport, null, 2)}\n`, "utf8");
console.log(JSON.stringify(matrixReport, null, 2));
if (!matrixReport.ok) throw new Error(`Caption animation matrix failed; reports: ${outputDir}`);
