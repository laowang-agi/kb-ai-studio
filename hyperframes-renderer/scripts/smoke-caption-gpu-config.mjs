import assert from "node:assert/strict";
import { readBrowserGraphicsInfo, resolveCaptionBrowserGpuMode } from "../src/renderCaptionLayer.mjs";

assert.equal(resolveCaptionBrowserGpuMode(undefined), "software");
assert.equal(resolveCaptionBrowserGpuMode(" SOFTWARE "), "software");
assert.equal(resolveCaptionBrowserGpuMode("auto"), "auto");
assert.equal(resolveCaptionBrowserGpuMode("HARDWARE"), "hardware");
assert.throws(
  () => resolveCaptionBrowserGpuMode("gpu"),
  /expected software, auto, or hardware/,
);

const failedProbe = await readBrowserGraphicsInfo(
  { evaluate: async () => { throw new Error("WebGL context lost"); } },
  "software",
);
assert.equal(failedProbe.available, false);
assert.equal(failedProbe.hardwareAccelerated, null);
assert.match(failedProbe.note, /without affecting capture/);

const lavapipeProbe = await readBrowserGraphicsInfo(
  {
    evaluate: async () => ({
      available: true,
      vendor: "Mesa",
      renderer: "llvmpipe (LLVM 18.1, 256 bits)",
      version: "WebGL 2.0",
    }),
  },
  "auto",
);
assert.equal(lavapipeProbe.hardwareAccelerated, false);

console.log(JSON.stringify({ ok: true, defaultMode: "software", validModes: ["software", "auto", "hardware"] }));
