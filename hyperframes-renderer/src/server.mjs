import http from "node:http";
import os from "node:os";
import path from "node:path";
import { buildCoverPreviewComposition, renderCoverSnapshot, parseAllowedRoots } from "./renderCoverSnapshot.mjs";
import { buildCaptionPreviewComposition, renderCaptionLayer } from "./renderCaptionLayer.mjs";

const host = String(process.env.HF_RENDERER_HOST || "0.0.0.0").trim() || "0.0.0.0";
const port = Number(process.env.HF_RENDERER_PORT || 8847);
const dataRoot = path.resolve(process.env.HF_RENDERER_DATA_ROOT || "/app/backend/data");
const fontRoot = path.resolve(process.env.HF_RENDERER_FONT_ROOT || "/app/backend/libs/assets/font");
const allowedRoots = [
  dataRoot,
  fontRoot,
  ...parseAllowedRoots(process.env.HF_RENDERER_ALLOWED_ROOTS),
];
const maxConcurrent = Math.max(1, Number(process.env.HF_RENDERER_MAX_CONCURRENT || 1));
let activeRenders = 0;
const waitQueue = [];

function sendJson(res, status, body) {
  if (res.destroyed || res.writableEnded) return false;
  const payload = Buffer.from(JSON.stringify(body), "utf8");
  res.writeHead(status, {
    "content-type": "application/json; charset=utf-8",
    "content-length": String(payload.length),
  });
  res.end(payload);
  return true;
}

function readJson(req) {
  return new Promise((resolve, reject) => {
    const chunks = [];
    let size = 0;
    let settled = false;
    const fail = (error) => {
      if (settled) return;
      settled = true;
      reject(error);
    };
    req.on("data", (chunk) => {
      if (settled) return;
      size += chunk.length;
      if (size > 10 * 1024 * 1024) {
        chunks.length = 0;
        fail(new Error("Request body is too large"));
        return;
      }
      chunks.push(chunk);
    });
    req.on("end", () => {
      if (settled) return;
      try {
        const raw = Buffer.concat(chunks).toString("utf8");
        const parsed = raw ? JSON.parse(raw) : {};
        settled = true;
        resolve(parsed);
      } catch (error) {
        fail(error);
      }
    });
    req.on("aborted", () => fail(new Error("Request aborted by client")));
    req.on("error", fail);
  });
}

async function withRenderSlot(fn) {
  if (activeRenders >= maxConcurrent) {
    await new Promise((resolve) => waitQueue.push(resolve));
  }
  activeRenders += 1;
  try {
    return await fn();
  } finally {
    activeRenders -= 1;
    const next = waitQueue.shift();
    if (next) next();
  }
}

function queueStatus() {
  return {
    active: activeRenders,
    queued: waitQueue.length,
    maxConcurrent,
  };
}

function errorMessage(error) {
  return error instanceof Error ? error.message : String(error);
}

function markRequestBody(context, body) {
  context.jobId = String(body?.jobId || "").trim();
}

function markRequestError(context, error) {
  context.error = errorMessage(error);
}

function logRequest(context, statusCode) {
  const entry = {
    time: new Date(context.startedAt).toISOString(),
    method: context.method,
    route: context.route,
    jobId: context.jobId || "-",
    durationMs: Date.now() - context.startedAt,
    status: statusCode,
    success: statusCode >= 200 && statusCode < 400 && !context.error,
  };
  if (context.error) entry.error = context.error;
  const line = `[hf-renderer] request ${JSON.stringify(entry)}`;
  if (entry.success) console.log(line);
  else console.error(line);
}

async function handle(req, res, context) {
  const url = new URL(req.url || "/", `http://${req.headers.host || "localhost"}`);
  context.route = url.pathname;
  if (req.method === "GET" && url.pathname === "/health") {
    sendJson(res, 200, {
      ok: true,
      service: "kb-ai-hyperframes-renderer",
      node: process.version,
      platform: `${os.platform()}-${os.arch()}`,
      queue: queueStatus(),
    });
    return;
  }
  if (req.method === "GET" && url.pathname === "/queue") {
    sendJson(res, 200, queueStatus());
    return;
  }
  if (req.method === "POST" && url.pathname === "/render/cover-snapshot") {
    try {
      const body = await readJson(req);
      markRequestBody(context, body);
      const result = await withRenderSlot(() => renderCoverSnapshot(body, { allowedRoots }));
      sendJson(res, 200, result);
    } catch (error) {
      markRequestError(context, error);
      sendJson(res, 500, {
        ok: false,
        error: errorMessage(error),
      });
    }
    return;
  }
  if (req.method === "POST" && url.pathname === "/build/cover-composition") {
    try {
      const body = await readJson(req);
      markRequestBody(context, body);
      const html = await buildCoverPreviewComposition(body);
      sendJson(res, 200, {
        ok: true,
        html,
        width: Math.max(1, Math.round(Number(body.width || 1080))),
        height: Math.max(1, Math.round(Number(body.height || 1920))),
        compositionTemplate: body.compositionTemplate || body.templateId || "classic-title",
      });
    } catch (error) {
      markRequestError(context, error);
      sendJson(res, 500, {
        ok: false,
        error: errorMessage(error),
      });
    }
    return;
  }
  if (req.method === "POST" && url.pathname === "/build/caption-composition") {
    try {
      const body = await readJson(req);
      markRequestBody(context, body);
      const html = await buildCaptionPreviewComposition(body);
      sendJson(res, 200, {
        ok: true,
        html,
        width: Math.max(1, Math.round(Number(body.width || 1080))),
        height: Math.max(1, Math.round(Number(body.height || 1920))),
        fps: 30,
      });
    } catch (error) {
      markRequestError(context, error);
      sendJson(res, 500, { ok: false, error: errorMessage(error) });
    }
    return;
  }
  if (req.method === "POST" && url.pathname === "/render/caption-layer") {
    try {
      const body = await readJson(req);
      markRequestBody(context, body);
      const result = await withRenderSlot(() => renderCaptionLayer(body, { allowedRoots }));
      sendJson(res, 200, result);
    } catch (error) {
      markRequestError(context, error);
      sendJson(res, 500, { ok: false, error: errorMessage(error) });
    }
    return;
  }
  context.error = "Not found";
  sendJson(res, 404, { ok: false, error: context.error });
}

const server = http.createServer((req, res) => {
  const context = {
    startedAt: Date.now(),
    method: String(req.method || "GET"),
    route: String(req.url || "/").split("?", 1)[0],
    jobId: "",
    error: "",
  };
  let requestLogged = false;
  let closedEarly = false;
  let handlingFinished = false;
  const finishLog = (closedEarly = false) => {
    if (requestLogged) return;
    requestLogged = true;
    if (closedEarly && !context.error) context.error = "Client connection closed before response completed";
    logRequest(context, closedEarly ? 499 : res.statusCode);
  };
  res.once("finish", () => finishLog(false));
  res.once("close", () => {
    if (!res.writableFinished) {
      closedEarly = true;
      if (handlingFinished) finishLog(true);
    }
  });
  const handling = handle(req, res, context).catch((error) => {
    markRequestError(context, error);
    sendJson(res, 500, {
      ok: false,
      error: errorMessage(error),
    });
  });
  handling.finally(() => {
    handlingFinished = true;
    if (closedEarly) finishLog(true);
  });
});

server.listen(port, host, () => {
  console.log(`[hf-renderer] listening on ${host}:${port}`);
  console.log(`[hf-renderer] allowed roots: ${allowedRoots.join(", ")}`);
});

for (const signal of ["SIGTERM", "SIGINT"]) {
  process.on(signal, () => {
    server.close(() => process.exit(0));
    setTimeout(() => process.exit(1), 5000).unref();
  });
}
