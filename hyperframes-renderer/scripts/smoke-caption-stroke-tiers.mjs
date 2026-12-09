import { spawn } from "node:child_process";
import fsp from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const scriptsDir = path.dirname(fileURLToPath(import.meta.url));
const packageDir = path.resolve(scriptsDir, "..");
const outputDir = path.resolve(
  process.env.HF_CAPTION_STROKE_TIER_REPORT_DIR
    || await fsp.mkdtemp(path.join(os.tmpdir(), "kb-hf-caption-stroke-tiers-")),
);
await fsp.mkdir(outputDir, { recursive: true });

const widths = [4, 8, 15];
const reports = [];
for (const width of widths) {
  const reportPath = path.join(outputDir, `stroke-${width}.json`);
  await new Promise((resolve, reject) => {
    const child = spawn(process.execPath, [path.join(scriptsDir, "smoke-caption-pixelmatch.mjs")], {
      cwd: packageDir,
      env: {
        ...process.env,
        HF_CAPTION_SMOKE_STROKE_INTEGRITY: "1",
        HF_CAPTION_SMOKE_STROKE_WIDTH: String(width),
        HF_CAPTION_SMOKE_REPORT_PATH: reportPath,
      },
      stdio: "inherit",
    });
    child.once("error", reject);
    child.once("exit", (code) => code === 0 ? resolve() : reject(new Error(`stroke ${width}px exited with code ${code}`)));
  });
  reports.push(JSON.parse(await fsp.readFile(reportPath, "utf8")));
}

const summary = {
  ok: reports.every((report) => report.ok),
  tiers: reports.map((report) => ({
    width: report.strokeWidth,
    ok: report.ok,
    maxMismatchRatio: report.maxMismatchRatio,
    maxUnregisteredMismatchRatio: report.maxUnregisteredMismatchRatio,
    strokeIntegrity: report.strokeIntegrity,
    planeAnimationSyncCheck: report.planeAnimationSyncCheck,
    reportPath: path.join(outputDir, `stroke-${report.strokeWidth}.json`),
  })),
  outputDir,
};
await fsp.writeFile(path.join(outputDir, "summary.json"), `${JSON.stringify(summary, null, 2)}\n`, "utf8");
console.log(JSON.stringify(summary, null, 2));
if (!summary.ok) throw new Error("Caption stroke tier smoke failed");
