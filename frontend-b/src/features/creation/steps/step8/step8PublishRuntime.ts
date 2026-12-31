export type Step8PublishRuntime = 'desktop' | 'server' | 'download';

type PublishCapabilityLike = {
  auto_publish_enabled: boolean;
} | null | undefined;

const DEFAULT_DESKTOP_DOWNLOAD_PATH = '/downloads/desktop/windows/latest';

export function resolveStep8PublishRuntime(
  capability: PublishCapabilityLike,
  desktopAutoPublishAvailable: boolean,
  desktopRuntimeDetected = false,
): Step8PublishRuntime {
  if (desktopAutoPublishAvailable) return 'desktop';
  // A desktop shell with a missing/legacy bridge must never silently switch to
  // the server publisher, because the platform would then observe server IP.
  if (desktopRuntimeDetected) return 'download';
  if (capability?.auto_publish_enabled === true) return 'server';
  return 'download';
}

export function shouldValidatePublishAccountsOnServer(
  runtime: Step8PublishRuntime,
  _desktopPublishAccountProtocol: number,
): boolean {
  return runtime === 'server';
}

export function resolveStep8DesktopDownloadUrl(
  capabilityUrl: string | null | undefined,
  apiBaseUrl: string,
  browserOrigin?: string,
  fallbackPath = DEFAULT_DESKTOP_DOWNLOAD_PATH,
) {
  const downloadUrl = String(capabilityUrl || '').trim() || fallbackPath;
  if (/^https?:\/\//i.test(downloadUrl)) return downloadUrl;

  const absoluteBase = /^https?:\/\//i.test(apiBaseUrl)
    ? apiBaseUrl
    : String(browserOrigin || '').trim();
  if (!absoluteBase) return downloadUrl;

  try {
    return new URL(downloadUrl, absoluteBase).toString();
  } catch {
    return downloadUrl;
  }
}
