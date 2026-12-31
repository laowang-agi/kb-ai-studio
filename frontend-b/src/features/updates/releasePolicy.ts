import type { ReleaseUpdatePolicyResponse } from '../../api/releases'
import type { DesktopCapabilities, DesktopUpdateState } from '../desktop/desktopBridge'

export type ProductReleaseViewState = {
  hasDesktopUpdate: boolean
  hasOnlineUpdate: boolean
  targetVersion: string
  postponeKey: string
  required: boolean
  mustBlockClient: boolean
  open: boolean
  canUseNativeUpdater: boolean
}

export function shouldRequireLocalFeatureUpdate(
  policy: ReleaseUpdatePolicyResponse | null,
  capabilities: DesktopCapabilities | null,
) {
  return Boolean(
    capabilities?.available
    && policy?.desktop_update_available
    && policy.required
    && policy.force_scope === 'local_features',
  )
}

export function deriveProductReleaseViewState(
  policy: ReleaseUpdatePolicyResponse | null,
  capabilities: DesktopCapabilities | null,
  desktopState: DesktopUpdateState | null,
  postponedKey: string,
): ProductReleaseViewState {
  const hasNativeDesktopUpdate = Boolean(policy?.desktop_update_available)
  const hasManualDesktopDownload = Boolean(
    policy?.manual_download_available
    && policy.desktop_release
    && policy.desktop_release.installer_url,
  )
  const hasDesktopUpdate = Boolean(
    capabilities?.available
    && (hasNativeDesktopUpdate || hasManualDesktopDownload)
    && policy?.target_desktop_version,
  )
  const hasOnlineUpdate = Boolean(policy?.online_update_available && policy.target_product_version)
  const targetVersion = hasDesktopUpdate
    ? policy?.target_desktop_version || ''
    : policy?.target_product_version || ''
  const required = Boolean(hasNativeDesktopUpdate && hasDesktopUpdate && policy?.required)
  const mustBlockClient = Boolean(required && policy?.force_scope === 'client')
  const postponeKey = [
    `desktop:${hasDesktopUpdate ? policy?.target_desktop_version || '' : ''}`,
    `product:${hasOnlineUpdate ? policy?.target_product_version || '' : ''}`,
    `policy:${policy?.effective_policy || 'optional'}`,
    `required:${required ? policy?.force_scope || 'local_features' : 'no'}`,
  ].join('|')

  return {
    hasDesktopUpdate,
    hasOnlineUpdate,
    targetVersion,
    postponeKey,
    required,
    mustBlockClient,
    // A local-feature requirement is enforced at the feature boundary. It must
    // remain dismissible here; only a client-wide requirement owns the shell.
    open: Boolean(
      (hasDesktopUpdate || hasOnlineUpdate)
      && (mustBlockClient || postponedKey !== postponeKey),
    ),
    canUseNativeUpdater: Boolean(
      hasNativeDesktopUpdate
      && capabilities?.autoUpdate
      && desktopState?.enabled,
    ),
  }
}

export function normalizeReleaseReloadGuardResult(allowed: boolean, reasons: string[]) {
  const normalizedReasons = Array.from(new Set(
    reasons.map((reason) => String(reason || '').trim()).filter(Boolean),
  ))
  return {
    allowed: Boolean(allowed && normalizedReasons.length === 0),
    reasons: normalizedReasons,
  }
}
