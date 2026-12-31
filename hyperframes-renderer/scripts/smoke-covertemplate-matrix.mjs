import { spawn } from "node:child_process";
import fs from "node:fs";
import fsp from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";

const packageDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const singleSmoke = path.join(packageDir, "scripts", "smoke-covertemplate-pixelmatch.mjs");
const timestamp = new Date().toISOString().replace(/[:.]/g, "-");
const evidenceRoot = path.resolve(
  process.env.COVERTEMPLATE_MATRIX_EVIDENCE_DIR
    || path.join(packageDir, "..", ".tmp", "subtitle-cover-v2", "P4", `covertemplate-matrix-${timestamp}`),
);

const cases = [
  {
    id: "clean-drama",
    category: "clean-font-binary",
    templateId: "canva-member-drama-cover",
    note: "Bundled Alibaba PuHuiTi and Zhi Mang Xing binaries; no Canva runtime binary.",
  },
  {
    id: "clean-source-han",
    category: "clean-font-binary",
    templateId: "canva-member-brown-storage-cover",
    note: "Editable layers use bundled Source Han binaries; legacy labels mention Canva approximations.",
  },
  {
    id: "canva-social-security",
    category: "canva-font",
    templateId: "canva-member-blue-social-security-cover",
  },
  {
    id: "canva-red-tutorial",
    category: "canva-font",
    templateId: "canva-member-red-tutorial-cover",
  },
  {
    id: "canva-blue-ai-safety",
    category: "canva-font",
    templateId: "canva-member-blue-ai-safety-cover",
  },
  {
    id: "fallback-dynamic-copy",
    category: "fallback",
    templateId: "canva-member-blue-ai-safety-cover",
    replacementLayerId: "subtitle-safety-boundary",
    replacementText: "智能口播测试123",
  },
];

async function runCase(testCase) {
  const caseDir = path.join(evidenceRoot, testCase.id);
  await fsp.mkdir(caseDir, { recursive: true });
  const stdout = [];
  const stderr = [];
  process.stdout.write(`[covertemplate-matrix] start ${testCase.id} (${testCase.templateId})\n`);
  const child = spawn(process.execPath, [singleSmoke], {
    cwd: packageDir,
    env: {
      ...process.env,
      COVERTEMPLATE_TEMPLATE: testCase.templateId,
      COVERTEMPLATE_STABILITY_RUNS: "3",
      COVERTEMPLATE_EVIDENCE_DIR: caseDir,
      COVERTEMPLATE_REPLACEMENT_LAYER: testCase.replacementLayerId || "",
      COVERTEMPLATE_REPLACEMENT_TEXT: testCase.replacementText || "",
    },
    stdio: ["ignore", "pipe", "pipe"],
  });
  child.stdout.on("data", (chunk) => stdout.push(chunk));
  child.stderr.on("data", (chunk) => stderr.push(chunk));
  const exitCode = await new Promise((resolve, reject) => {
    child.once("error", reject);
    child.once("close", resolve);
  });
  const stdoutText = Buffer.concat(stdout).toString("utf8");
  const stderrText = Buffer.concat(stderr).toString("utf8");
  const logPath = path.join(caseDir, "smoke.log");
  await fsp.writeFile(logPath, `${stdoutText}\n${stderrText}`, "utf8");
  const reportPath = path.join(caseDir, "report.json");
  const report = fs.existsSync(reportPath)
    ? JSON.parse(await fsp.readFile(reportPath, "utf8"))
    : null;
  const result = {
    ...testCase,
    exitCode,
    ok: exitCode === 0 && report?.ok === true,
    reportPath,
    logPath,
    renderMismatchRatio: report?.renderMismatchRatio ?? null,
    renderMismatchPercent: report?.renderMismatchPercent ?? null,
    readiness: report?.readiness ?? null,
    stability: report?.stability ?? null,
    producerRuns: report?.producer?.runs ?? null,
    fontAuditPolicy: report?.fontAuditPolicy ?? null,
    fontAuditBlocking: report?.fontAuditBlocking ?? null,
    blockedCountInformational: report?.blockedCountInformational ?? null,
    fontAudit: report?.fontAudit ?? null,
    fallbackEvidence: report?.fallbackEvidence ?? null,
    paths: report?.paths ?? null,
  };
  process.stdout.write(
    `[covertemplate-matrix] ${result.ok ? "pass" : "FAIL"} ${testCase.id} mismatch=${result.renderMismatchPercent ?? "n/a"}%\n`,
  );
  return result;
}

await fsp.mkdir(evidenceRoot, { recursive: true });
const results = [];
for (const testCase of cases) results.push(await runCase(testCase));

const originalCases = results.filter((result) => result.category !== "fallback");
const fallbackCase = results.find((result) => result.category === "fallback") || null;
const maxMismatchRatio = Math.max(...results.map((result) => Number(result.renderMismatchRatio || 0)));
const report = {
  ok: results.every((result) => result.ok)
    && originalCases.length === 5
    && originalCases.filter((result) => result.category === "clean-font-binary").length === 2
    && originalCases.filter((result) => result.category === "canva-font").length === 3
    && fallbackCase?.fallbackEvidence?.ok === true,
  generatedAt: new Date().toISOString(),
  evidenceRoot,
  policy: {
    fontAudit: {
      mode: "informational-business-approved",
      blocking: false,
      retained: true,
    },
    readiness: {
      explicitSignal: "window.__coverTemplateReady",
      fixedDelayMs: 0,
      stableFrames: 3,
      producerRunsPerCase: 3,
    },
  },
  summary: {
    originalCaseCount: originalCases.length,
    cleanFontCaseCount: originalCases.filter((result) => result.category === "clean-font-binary").length,
    canvaFontCaseCount: originalCases.filter((result) => result.category === "canva-font").length,
    totalProducerRuns: results.reduce((sum, result) => sum + Number(result.producerRuns?.length || 0), 0),
    stableCaseCount: results.filter((result) => result.stability?.uniquePixelHashes === 1).length,
    maxMismatchRatio,
    maxMismatchPercent: Number((maxMismatchRatio * 100).toFixed(6)),
    blockedCountInformational: results.reduce((sum, result) => sum + Number(result.blockedCountInformational || 0), 0),
  },
  originalCases,
  fallbackCase,
};
const matrixReportPath = path.join(evidenceRoot, "matrix-report.json");
report.matrixReportPath = matrixReportPath;
await fsp.writeFile(matrixReportPath, `${JSON.stringify(report, null, 2)}\n`, "utf8");
console.log(JSON.stringify({
  ok: report.ok,
  matrixReportPath,
  summary: report.summary,
}, null, 2));

if (!report.ok) throw new Error(`Covertemplate PoC matrix failed; see ${matrixReportPath}`);
