import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const moduleDir = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(moduleDir, "..", "..");

function firstExisting(candidates, existsSync) {
  return candidates.find((candidate) => candidate && existsSync(candidate)) || "";
}

export function resolveBrowserExecutable({
  platform = process.platform,
  env = process.env,
  existsSync = fs.existsSync,
  appRoot = env.KB_AI_APP_ROOT || repoRoot,
} = {}) {
  const configured = String(env.PUPPETEER_EXECUTABLE_PATH || env.CHROME_BIN || "").trim();
  if (configured) return configured;

  if (platform === "win32") {
    const winRoot = String(appRoot || "");
    const candidates = [
      winRoot && path.win32.join(winRoot, "env", "chromium", "chrome-win64", "chrome.exe"),
      winRoot && path.win32.join(winRoot, "env", "chromium", "chrome-win", "chrome.exe"),
      winRoot && path.win32.join(winRoot, "env", "chromium", "chrome.exe"),
      winRoot && path.win32.join(winRoot, "env", "chromium", "chrome-headless-shell-win64", "chrome-headless-shell.exe"),
      env.PROGRAMFILES && path.win32.join(env.PROGRAMFILES, "Google", "Chrome", "Application", "chrome.exe"),
      env["PROGRAMFILES(X86)"] &&
        path.win32.join(env["PROGRAMFILES(X86)"], "Google", "Chrome", "Application", "chrome.exe"),
      env.LOCALAPPDATA &&
        path.win32.join(env.LOCALAPPDATA, "Google", "Chrome", "Application", "chrome.exe"),
      env.PROGRAMFILES && path.win32.join(env.PROGRAMFILES, "Microsoft", "Edge", "Application", "msedge.exe"),
      env["PROGRAMFILES(X86)"] &&
        path.win32.join(env["PROGRAMFILES(X86)"], "Microsoft", "Edge", "Application", "msedge.exe"),
    ];
    return firstExisting(candidates, existsSync) || "chrome.exe";
  }

  if (platform === "darwin") {
    return (
      firstExisting(
        [
          "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
          "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
          "/Applications/Chromium.app/Contents/MacOS/Chromium",
        ],
        existsSync,
      ) || "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    );
  }

  return (
    firstExisting(
      [
        "/usr/bin/chromium",
        "/usr/bin/chromium-browser",
        "/usr/bin/google-chrome",
        "/usr/bin/google-chrome-stable",
      ],
      existsSync,
    ) || "/usr/bin/chromium"
  );
}
