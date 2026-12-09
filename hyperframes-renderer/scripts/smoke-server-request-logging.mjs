import { spawn } from "node:child_process";
import fsp from "node:fs/promises";
import http from "node:http";
import net from "node:net";
import os from "node:os";
import path from "node:path";
import readline from "node:readline";
import { fileURLToPath } from "node:url";

const packageDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const serverPath = path.join(packageDir, "src", "server.mjs");
const outputDir = await fsp.mkdtemp(path.join(os.tmpdir(), "kb-hf-server-request-logging-"));
const dataRoot = path.join(outputDir, "allowed-data");
const fontRoot = path.join(outputDir, "allowed-fonts");
const successJobId = "p0-request-log-success";
const failureJobId = "p0-request-log-failure";
const oversizeRoute = "/build/caption-composition";
const requestPrefix = "[hf-renderer] request ";
const stdoutLines = [];
const stderrLines = [];
const failures = [];

await Promise.all([
  fsp.mkdir(dataRoot, { recursive: true }),
  fsp.mkdir(fontRoot, { recursive: true }),
]);

const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function waitFor(predicate, label, timeoutMs = 10000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (predicate()) return;
    await delay(25);
  }
  throw new Error(`Timed out waiting for ${label}`);
}

function allocatePort() {
  return new Promise((resolve, reject) => {
    const probe = net.createServer();
    probe.once("error", reject);
    probe.listen(0, "127.0.0.1", () => {
      const address = probe.address();
      const port = typeof address === "object" && address ? address.port : 0;
      probe.close((error) => error ? reject(error) : resolve(port));
    });
  });
}

async function postJson(url, body) {
  const response = await fetch(url, {
    method: "POST",
    headers: { "content-type": "application/json; charset=utf-8" },
    body: JSON.stringify(body),
  });
  return { status: response.status, body: await response.json() };
}

async function abortJsonRequest(url) {
  const target = new URL(url);
  await new Promise((resolve) => {
    const request = http.request({
      hostname: target.hostname,
      port: target.port,
      path: target.pathname,
      method: "POST",
      headers: { "content-type": "application/json; charset=utf-8" },
    });
    let settled = false;
    const done = () => {
      if (settled) return;
      settled = true;
      resolve();
    };
    request.on("error", done);
    request.on("close", done);
    request.write('{"jobId":"p0-request-log-aborted","payload":"partial');
    setTimeout(() => request.destroy(), 20);
  });
}

function captureLines(stream, target) {
  readline.createInterface({ input: stream, crlfDelay: Infinity })
    .on("line", (line) => target.push(line));
}

function check(condition, message) {
  if (!condition) failures.push(message);
}

function validateRecord(record, expected) {
  check(Boolean(record), `missing request log for ${expected.jobId}`);
  if (!record) return;
  const { entry } = record;
  for (const field of ["time", "method", "route", "jobId", "durationMs", "status", "success"]) {
    check(Object.hasOwn(entry, field), `${expected.jobId} missing field ${field}`);
  }
  check(Number.isFinite(Date.parse(String(entry.time || ""))), `${expected.jobId} time is invalid`);
  check(entry.method === "POST", `${expected.jobId} method=${String(entry.method)}`);
  check(entry.route === expected.route, `${expected.jobId} route=${String(entry.route)}`);
  check(entry.jobId === expected.jobId, `${expected.jobId} jobId=${String(entry.jobId)}`);
  check(Number.isFinite(entry.durationMs) && entry.durationMs >= 0, `${expected.jobId} durationMs=${String(entry.durationMs)}`);
  check(entry.status === expected.status, `${expected.jobId} status=${String(entry.status)}`);
  check(entry.success === expected.success, `${expected.jobId} success=${String(entry.success)}`);
  check(record.stream === expected.stream, `${expected.jobId} stream=${record.stream}`);
  if (expected.success) check(!Object.hasOwn(entry, "error"), `${expected.jobId} unexpectedly contains error`);
  else check(typeof entry.error === "string" && entry.error.trim().length > 0, `${expected.jobId} is missing error`);
}

const port = await allocatePort();
const baseUrl = `http://127.0.0.1:${port}`;
const child = spawn(process.execPath, [serverPath], {
  cwd: packageDir,
  env: {
    ...process.env,
    HF_RENDERER_PORT: String(port),
    HF_RENDERER_DATA_ROOT: dataRoot,
    HF_RENDERER_FONT_ROOT: fontRoot,
    HF_RENDERER_ALLOWED_ROOTS: "",
    HF_RENDERER_MAX_CONCURRENT: "1",
  },
  stdio: ["ignore", "pipe", "pipe"],
  windowsHide: true,
});
captureLines(child.stdout, stdoutLines);
captureLines(child.stderr, stderrLines);

let childExit = null;
child.once("exit", (code, signal) => { childExit = { code, signal }; });
let successResponse = null;
let failureResponse = null;
let oversizeResponse = null;

try {
  await waitFor(
    () => stdoutLines.includes(`[hf-renderer] listening on ${port}`) || Boolean(childExit),
    "renderer startup",
  );
  if (childExit) throw new Error(`Renderer exited during startup: ${JSON.stringify(childExit)}`);

  successResponse = await postJson(`${baseUrl}/render/caption-layer`, {
    jobId: successJobId,
    outputDir: path.join(dataRoot, "render-success"),
    width: 320,
    height: 180,
    duration: 0.3,
    displayCues: [{ text: "日志成功渲染", start: 0, end: 0.2 }],
    asrWords: [],
    style: { font_size: 32, align: "middle-center", animation: "none" },
  });
  failureResponse = await postJson(`${baseUrl}/render/caption-layer`, {
    jobId: failureJobId,
    outputDir: path.join(outputDir, "outside-allowed-roots"),
    width: 320,
    height: 180,
    duration: 1,
    displayCues: [],
    asrWords: [],
    style: {},
  });
  oversizeResponse = await postJson(`${baseUrl}${oversizeRoute}`, {
    jobId: "p0-request-log-oversize",
    payload: "x".repeat(10 * 1024 * 1024 + 1),
  });
  await abortJsonRequest(`${baseUrl}/build/cover-composition`);
  await waitFor(
    () => [...stdoutLines, ...stderrLines].filter((line) => line.startsWith(requestPrefix)).length >= 4,
    "request log lines",
    20000,
  );
} finally {
  if (!childExit) {
    child.kill("SIGTERM");
    await waitFor(() => Boolean(childExit), "renderer exit", 3000).catch(() => child.kill("SIGKILL"));
  }
}

const records = [];
for (const [stream, lines] of [["stdout", stdoutLines], ["stderr", stderrLines]]) {
  for (const line of lines.filter((item) => item.startsWith(requestPrefix))) {
    try {
      records.push({ stream, line, entry: JSON.parse(line.slice(requestPrefix.length)) });
    } catch (error) {
      failures.push(`${stream} request log is not one-line JSON: ${String(error)}`);
    }
  }
}

check(successResponse?.status === 200 && successResponse?.body?.ok === true, `success HTTP=${JSON.stringify(successResponse)}`);
check(failureResponse?.status === 500 && failureResponse?.body?.ok === false, `failure HTTP=${JSON.stringify(failureResponse)}`);
check(oversizeResponse?.status === 500 && oversizeResponse?.body?.ok === false, `oversize HTTP=${JSON.stringify(oversizeResponse)}`);
check(records.length === 4, `expected exactly 4 request logs, found ${records.length}`);
const successRecord = records.find((item) => item.entry?.jobId === successJobId);
const failureRecord = records.find((item) => item.entry?.jobId === failureJobId);
const oversizeRecord = records.find((item) => item.entry?.route === oversizeRoute && String(item.entry?.error || "").includes("too large"));
const abortedRecord = records.find((item) => item.entry?.route === "/build/cover-composition" && item.entry?.status === 499);
validateRecord(successRecord, {
  stream: "stdout", route: "/render/caption-layer", jobId: successJobId, status: 200, success: true,
});
validateRecord(failureRecord, {
  stream: "stderr", route: "/render/caption-layer", jobId: failureJobId, status: 500, success: false,
});
check(
  String(failureRecord?.entry?.error || "").includes("outside allowed renderer roots"),
  `unexpected failure error=${JSON.stringify(failureRecord?.entry?.error)}`,
);
check(Boolean(oversizeRecord), "missing oversized-body error request log");
check(oversizeRecord?.stream === "stderr", `oversize stream=${String(oversizeRecord?.stream)}`);
check(oversizeRecord?.entry?.status === 500 && oversizeRecord?.entry?.success === false, `oversize log=${JSON.stringify(oversizeRecord?.entry)}`);
check(Boolean(abortedRecord), "missing client-aborted request log");
check(abortedRecord?.stream === "stderr", `aborted stream=${String(abortedRecord?.stream)}`);
check(abortedRecord?.entry?.success === false && Boolean(abortedRecord?.entry?.error), `aborted log=${JSON.stringify(abortedRecord?.entry)}`);

const report = {
  ok: failures.length === 0,
  failures,
  serverPath,
  http: {
    success: successResponse && {
      status: successResponse.status,
      ok: successResponse.body?.ok,
      htmlLength: String(successResponse.body?.html || "").length,
    },
    failure: failureResponse,
    oversize: oversizeResponse,
  },
  requestRecords: records,
  stdoutLines,
  stderrLines,
  childExit,
  outputDir,
};
const reportPath = path.join(outputDir, "report.json");
await fsp.writeFile(reportPath, `${JSON.stringify(report, null, 2)}\n`, "utf8");
if (process.env.HF_P0_REQUEST_LOGGING_REPORT_PATH) {
  const requestedPath = path.resolve(process.env.HF_P0_REQUEST_LOGGING_REPORT_PATH);
  await fsp.mkdir(path.dirname(requestedPath), { recursive: true });
  await fsp.writeFile(requestedPath, `${JSON.stringify(report, null, 2)}\n`, "utf8");
}
console.log(JSON.stringify(report, null, 2));
if (!report.ok) throw new Error(`Sidecar request logging smoke failed; report: ${reportPath}`);
