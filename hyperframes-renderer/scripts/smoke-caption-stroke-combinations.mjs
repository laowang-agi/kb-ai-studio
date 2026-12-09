import { spawn } from "node:child_process";
import fsp from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const scriptsDir = path.dirname(fileURLToPath(import.meta.url));
const packageDir = path.resolve(scriptsDir, "..");
const outputDir = path.resolve(
  process.env.HF_CAPTION_COMBO_REPORT_DIR
    || await fsp.mkdtemp(path.join(os.tmpdir(), "kb-hf-caption-stroke-combos-")),
);
await fsp.mkdir(outputDir, { recursive: true });

const cases = ["stroke-keyword-bg", "stroke-override-font-size", "stroke-vertical"];
const reports = [];
for (const caseName of cases) {
  const reportPath = path.join(outputDir, `${caseName}.json`);
  await new Promise((resolve, reject) => {
    const child = spawn(process.execPath, [path.join(scriptsDir, "smoke-caption-pixelmatch.mjs")], {
      cwd: packageDir,
      env: {
        ...process.env,
        HF_CAPTION_SMOKE_CASE: caseName,
        HF_CAPTION_SMOKE_REPORT_PATH: reportPath,
      },
      stdio: "inherit",
    });
    child.once("error", reject);
    child.once("exit", (code) => code === 0 ? resolve() : reject(new Error(`${caseName} exited with code ${code}`)));
  });
  reports.push(JSON.parse(await fsp.readFile(reportPath, "utf8")));
}

const summary = {
  ok: reports.every((report) => report.ok),
  cases: reports.map((report) => ({
    smokeCase: report.smokeCase,
    ok: report.ok,
    maxMismatchRatio: report.maxMismatchRatio,
    planeAnimationSyncCheck: report.planeAnimationSyncCheck,
    atomicUpdateCheck: report.atomicUpdateCheck,
    strokeIntegrity: report.strokeIntegrity,
    comboCaseCheck: report.comboCaseCheck,
    reportPath: path.join(outputDir, `${report.smokeCase}.json`),
  })),
  outputDir,
};
await fsp.writeFile(path.join(outputDir, "summary.json"), `${JSON.stringify(summary, null, 2)}\n`, "utf8");
console.log(JSON.stringify(summary, null, 2));
if (!summary.ok) throw new Error("Caption stroke combination smoke failed");
