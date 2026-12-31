# KB-AI Desktop

This package is the Windows and macOS desktop shell for KB-AI.

- The UI is still loaded from the remote server, defaulting to `http://127.0.0.1:8777`.
- Generation, projects, login, task state, and user data still use the server backend.
- Auto publishing runs on the user's own computer through the `window.kbDesktop` bridge.

## Product releases and desktop auto-update

KB-AI uses one product release and update log for both the web app and the
desktop shell, but delivery has two independent layers:

- Backend and frontend changes are deployed online. Both browsers and the
  desktop shell load the newest remote UI after a guarded refresh; they do not
  require a new installer.
- Electron shell, local publishing helper, icon, Chromium, or updater changes
  require a new desktop package. Packaged Windows clients check the approved
  server policy before they contact the generic updater feed. The current
  unsigned macOS lane uses a manual DMG download and never starts native
  in-app installation.

The packaged Windows app checks after a randomized 30-120 second startup delay and then
every six hours. It never auto-installs on quit. Recommended and required
updates may download in the background, but installation still coordinates
with local QR login and publishing so those operations are not interrupted.
Old clients that predate the native updater are shown the latest installer
download instead.

See [05 · 桌面客户端双平台编译与自动打包指南](../docs/05-桌面客户端双平台编译与自动打包指南.md)
for one-click local macOS/Windows packaging scripts (`scripts/build_mac_oneclick.sh`
and `scripts/build_win_oneclick.ps1`), GitHub Actions cloud dual-platform
automated compilation (`.github/workflows/build-desktop.yml`), detached Ed25519
update manifest signing, and server auto-discovery mounting under `./models/desktop/`.

## Development

```bash
cd desktop
npm install
npm run dev
```

Environment variables:

- `KB_DESKTOP_REMOTE_URL`: override the remote app URL.
- `KB_DESKTOP_PYTHON`: Python executable used by macOS packaging (default: `python3`) and as the development fallback when the bundled publish helper is unavailable.
- `KB_DESKTOP_ALLOW_INSECURE_TLS=1`: allow self-signed TLS while debugging.
- `KB_DESKTOP_TRUSTED_API_ORIGINS`: optional comma-separated API origins for local development when the API is not served from the remote UI origin.
- `KB_DESKTOP_DISABLE_UPDATES=1`: disable native update checks for diagnostics only.
- `KB_DESKTOP_UPDATE_START_DELAY_MIN_MS` / `KB_DESKTOP_UPDATE_START_DELAY_MAX_MS`: override the randomized initial check delay.
- `KB_DESKTOP_UPDATE_CHECK_INTERVAL_MS`: override the six-hour periodic check interval.

## Publish Account Login

1. The authenticated remote UI creates a short-lived, one-time desktop handoff token for its login session.
2. The UI calls `window.kbDesktop.loginPublishAccount(...)`; Electron only accepts API origins matching the loaded UI or configured remote origin.
3. The bundled helper opens the platform login page on the user's Windows or Mac computer, keeps the headed Chromium window off-screen and out of the Windows taskbar during normal QR preparation, and reveals that same browser only when a platform security challenge requires interaction.
4. Electron validates the Playwright storage state and posts it, together with the one-time token, to the fixed session completion endpoint using the desktop UI's authenticated cookie.
5. Closing the login window, cancelling from the UI, timing out, or quitting Electron terminates the helper process tree and never exposes the storage state to the renderer.

## Publish Flow

1. The remote web app calls `/api/publish/project/{project}/desktop-prepare` to lock the publish assets.
2. Electron downloads the prepared video and optional cover to a temporary local folder.
3. Electron calls `/api/publish/accounts/desktop-export` to fetch the selected user's decrypted publish account sessions.
4. The bundled platform helper (`desktop_publish.exe` on Windows or `desktop_publish` on macOS) reuses `backend/libs/social_upload` to publish from the local machine.
5. The remote web app calls `/api/publish/project/{project}/desktop-result` to persist the publish result back to the server project.

## Packaging Notes

`electron-builder` copies these resources into the installer:

- `publish_agent/desktop_publish.exe` on Windows
- `publish_agent/desktop_publish` and an arm64 Playwright Chromium runtime on macOS
- `backend/libs/social_upload`

The desktop package bundles the local publish helper, so ordinary users do not need Python installed.
The Windows build emits both an NSIS installer and a ZIP package. The installer uses a current-user install without elevation; the ZIP package is useful as a fallback because users can unzip once and run the app directly from the extracted folder.

To build the installer on a development machine:

```bash
cd desktop
pip install pyinstaller playwright loguru opencv-python requests "numpy<2"
npm install
npm run dist
```

Production releases support two explicit trust modes. Authenticode is the
default and preferred mode. Set
`KB_DESKTOP_REQUIRE_SIGNING=1` and configure either
`KB_DESKTOP_SIGN_CERT_SHA1` or `KB_DESKTOP_SIGN_PFX` (plus
`KB_DESKTOP_SIGN_PFX_PASSWORD` when required) for the unpacked application and
bundled publishing helper. Set `KB_DESKTOP_PUBLISHER_NAME` to the full signing
certificate subject so the packaged `app-update.yml` pins the updater
publisher. Set electron-builder's `CSC_LINK` and
`CSC_KEY_PASSWORD` to sign the final NSIS installer. Do not publish `latest.yml`
or enable an Authenticode rollout for an unsigned build.
Authenticode releases also require the detached Ed25519 signature on
`latest.yml`; this is a second, independent update-channel integrity layer and
does not replace Windows code signing.

When a Windows certificate is temporarily unavailable, use the controlled
`detached_ed25519` mode. The NSIS installer remains `NotSigned`, while an
offline Ed25519 release key signs a bounded payload in `latest.yml` that binds
the stable channel, version, filename, byte size, and SHA-512. The private key
must stay off the server and out of Git; only its SPKI public key is bundled in
the desktop app and configured on the backend. Windows may still display an
unknown-publisher/SmartScreen warning. This mode protects in-app update
integrity but does not provide Windows publisher reputation.

Generate the release key once outside the repository, build with
`KB_DESKTOP_UPDATE_TRUST_MODE=detached_ed25519`, then sign the generated
manifest with `npm run sign:update-manifest -- --metadata ... --signer
KEY_ID=PRIVATE_KEY_PATH`. Detached releases require an exact version approval
in both the release API/pipeline and `publish_desktop_artifacts.ps1`.

The Linux release validator is independently pinned to `osslsigncode 2.13`
and refuses versions below `2.12` before opening an installer. Keep this
runtime gate in place even when the operating-system package changes.

Use `scripts/publish_desktop_artifacts.ps1 -Mode Stage` to upload immutable
versioned artifacts. After backend validation and the audited 0% publication
succeed, run the same script with `-Mode Activate` and an exact
`-ApproveActivationVersion`. Only activation may switch the public
`latest.yml` feed.

Before shipping, verify:

- `social_upload/third_party/chromium-with-codecs` is present when the platform publisher needs it.
- Publish account sessions are only written to temporary files and are removed after publishing.

## Unsigned macOS arm64 build

The first macOS delivery lane targets Apple Silicon (`arm64`) and intentionally
does not require an Apple Developer certificate. It emits an ad-hoc-signed app,
a DMG for installation, and a ZIP/update manifest reserved for a future signed
update channel. Because the app is not notarized, first launch may require
Control-clicking the app and choosing **Open**, or approving it under **System
Settings > Privacy & Security**.

Install the macOS build dependencies on an Apple Silicon Mac, then run:

```bash
cd desktop
export KB_DESKTOP_PYTHON="${KB_DESKTOP_PYTHON:-python3}"
"$KB_DESKTOP_PYTHON" -m pip install pyinstaller playwright loguru opencv-python requests "numpy<2"
npm install
npm run dist:mac
```

The build performs four guarded steps: generates `app-icon.icns` from the
existing brand PNG, resolves and preflights `KB_DESKTOP_PYTHON` once, uses that
interpreter's exact `sys.executable` for both the Playwright Chromium install and
the extensionless PyInstaller helper, then emits arm64 DMG and ZIP artifacts
whose filenames contain `mac-arm64`. The preflight rejects non-arm64 Node or
Python runtimes and missing Python build dependencies; the helper is also
inspected after creation to ensure its Mach-O architecture is arm64.

Set `KB_DESKTOP_PYTHON` to the executable inside the intended virtual
environment when system `python3` does not contain the build dependencies. The
value must name one executable (not a shell command with arguments).

Packaged builds fail closed when either the publishing helper or bundled browser
runtime is absent; they do not silently fall back to a user's Python install.
Both Windows and macOS packaging exclude local cookies, `accounts.json`,
`temp_gradio`, logs, and Python bytecode from `social_upload`; the after-pack
hook scans the actual Resources tree and fails if any of those files remain.
Cancelling or quitting terminates the helper's complete macOS process group so
Chromium children are not left behind.

The unsigned macOS client reports update mode `manual-download`. Native
download/install calls return `MANUAL_DOWNLOAD_REQUIRED`, while Windows keeps
its existing in-app updater. Upload the DMG to the macOS arm64 download channel
and let the product UI direct users to download and replace the app manually.
