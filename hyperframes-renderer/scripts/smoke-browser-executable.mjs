import assert from "node:assert/strict";
import path from "node:path";
import { resolveBrowserExecutable } from "../src/browserExecutable.mjs";

assert.equal(
  resolveBrowserExecutable({
    platform: "win32",
    env: { PUPPETEER_EXECUTABLE_PATH: "D:\\Browser\\browser.exe" },
    existsSync: () => false,
  }),
  "D:\\Browser\\browser.exe",
);

const programFiles = "C:\\Program Files";
const chromePath = path.win32.join(programFiles, "Google", "Chrome", "Application", "chrome.exe");
assert.equal(
  resolveBrowserExecutable({
    platform: "win32",
    env: { PROGRAMFILES: programFiles },
    existsSync: (candidate) => candidate === chromePath,
  }),
  chromePath,
);

assert.equal(
  resolveBrowserExecutable({
    platform: "linux",
    env: {},
    existsSync: (candidate) => candidate === "/usr/bin/google-chrome",
  }),
  "/usr/bin/google-chrome",
);

console.log("browser executable resolution smoke test passed");
