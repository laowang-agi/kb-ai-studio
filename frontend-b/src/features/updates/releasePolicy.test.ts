import { describe, expect, it } from 'vitest'

import type { ReleaseUpdatePolicyResponse } from '../../api/releases'
import type { DesktopCapabilities, DesktopUpdateState } from '../desktop/desktopBridge'
import {
  deriveProductReleaseViewState,
  normalizeReleaseReloadGuardResult,
  shouldRequireLocalFeatureUpdate,
} from './releasePolicy'

const desktopCapabilities: DesktopCapabilities = {
  available: true,
  autoPublish: false,
  publishAccountLogin: false,
  autoUpdate: true,
  version: '1.0.0',
}

const updaterState: DesktopUpdateState = {
  enabled: true,
  status: 'idle',
  currentVersion: '1.0.0',
  availableVersion: '',
  downloadedVersion: '',
  releaseNotes: '',
  progress: null,
  lastCheckedAt: '',
  error: '',
  installDeferredReason: '',
  policy: null,
}

function policy(overrides: Partial<ReleaseUpdatePolicyResponse> = {}): ReleaseUpdatePolicyResponse {
  return {
    available: true,
    online_update_available: false,
    desktop_update_available: true,
    reason: 'update_available',
    configured_policy: 'optional',
    effective_policy: 'optional',
    required: false,
    force_due: false,
    force_after: '',
    force_scope: 'local_features',
    min_supported_desktop_version: '',
    below_minimum: false,
    staging_percentage: 100,
    staging_eligible: true,
    target_product_version: '2.0.0',
    target_desktop_version: '2.0.0',
    desktop_release: null,
    current_release: null,
    ...overrides,
  }
}

const macArtifact = {
  desktop_version: '2.0.0',
  platform: 'macos' as const,
  architecture: 'arm64' as const,
  installer_filename: 'KB-AI-Desktop-2.0.0-mac-arm64.dmg',
  installer_size: 1024,
  installer_sha256: 'a'.repeat(64),
  installer_sha512: 'b'.repeat(128),
  installer_url: '/downloads/desktop/macos/arm64/KB-AI-Desktop-2.0.0-mac-arm64.dmg',
  blockmap_size: 0,
  blockmap_sha512: '',
  blockmap_url: '',
  metadata_url: '',
  signature_status: 'unsigned' as const,
  trust_mode: 'manual_unsigned' as const,
  auto_update_supported: false,
}

describe('deriveProductReleaseViewState', () => {
  it('opens an available optional desktop update and detects the native updater', () => {
    const result = deriveProductReleaseViewState(policy(), desktopCapabilities, updaterState, '')
    expect(result).toMatchObject({
      hasDesktopUpdate: true,
      targetVersion: '2.0.0',
      required: false,
      mustBlockClient: false,
      open: true,
      canUseNativeUpdater: true,
    })
  })

  it('opens a manual DMG update for an older Mac without enabling the native updater', () => {
    const result = deriveProductReleaseViewState(
      policy({
        desktop_update_available: false,
        manual_download_available: true,
        reason: 'manual_download_available',
        desktop_release: macArtifact,
      }),
      {
        ...desktopCapabilities,
        autoUpdate: false,
        platform: 'darwin',
        arch: 'arm64',
      },
      null,
      '',
    )
    expect(result).toMatchObject({
      hasDesktopUpdate: true,
      targetVersion: '2.0.0',
      required: false,
      open: true,
      canUseNativeUpdater: false,
    })
  })

  it('does not show a manual Mac download when the backend reports the same version', () => {
    const result = deriveProductReleaseViewState(
      policy({
        available: false,
        desktop_update_available: false,
        manual_download_available: false,
        reason: 'desktop_current',
        desktop_release: macArtifact,
      }),
      {
        ...desktopCapabilities,
        autoUpdate: false,
        platform: 'darwin',
        arch: 'arm64',
      },
      null,
      '',
    )
    expect(result).toMatchObject({
      hasDesktopUpdate: false,
      hasOnlineUpdate: false,
      open: false,
      canUseNativeUpdater: false,
    })
  })

  it('allows a local-feature requirement to be postponed while retaining required semantics', () => {
    const requiredPolicy = policy({ required: true, effective_policy: 'required', force_scope: 'local_features' })
    const initial = deriveProductReleaseViewState(
      requiredPolicy,
      desktopCapabilities,
      updaterState,
      '',
    )
    const result = deriveProductReleaseViewState(
      requiredPolicy,
      desktopCapabilities,
      updaterState,
      initial.postponeKey,
    )
    expect(result.required).toBe(true)
    expect(result.mustBlockClient).toBe(false)
    expect(result.open).toBe(false)
  })

  it('never lets a client-wide requirement be dismissed', () => {
    const requiredPolicy = policy({ required: true, effective_policy: 'required', force_scope: 'client' })
    const initial = deriveProductReleaseViewState(
      requiredPolicy,
      desktopCapabilities,
      updaterState,
      '',
    )
    const result = deriveProductReleaseViewState(
      requiredPolicy,
      desktopCapabilities,
      updaterState,
      initial.postponeKey,
    )
    expect(result.mustBlockClient).toBe(true)
    expect(result.open).toBe(true)
  })

  it('uses the online product version when no desktop update applies', () => {
    const result = deriveProductReleaseViewState(
      policy({ desktop_update_available: false, online_update_available: true }),
      { ...desktopCapabilities, available: false },
      null,
      '',
    )
    expect(result).toMatchObject({
      hasDesktopUpdate: false,
      hasOnlineUpdate: true,
      targetVersion: '2.0.0',
      open: true,
      canUseNativeUpdater: false,
    })
  })

  it('shows a newly deployed online release even when the desktop target was postponed', () => {
    const firstPolicy = policy({
      online_update_available: true,
      target_product_version: '2.0.0',
    })
    const first = deriveProductReleaseViewState(firstPolicy, desktopCapabilities, updaterState, '')
    const next = deriveProductReleaseViewState(
      { ...firstPolicy, target_product_version: '2.0.1' },
      desktopCapabilities,
      updaterState,
      first.postponeKey,
    )
    expect(next.open).toBe(true)
    expect(next.postponeKey).not.toBe(first.postponeKey)
  })

  it('shows the same target again when its policy escalates to required', () => {
    const optional = deriveProductReleaseViewState(policy(), desktopCapabilities, updaterState, '')
    const required = deriveProductReleaseViewState(
      policy({ required: true, effective_policy: 'required', force_scope: 'local_features' }),
      desktopCapabilities,
      updaterState,
      optional.postponeKey,
    )
    expect(required.open).toBe(true)
    expect(required.postponeKey).not.toBe(optional.postponeKey)
  })
})

describe('shouldRequireLocalFeatureUpdate', () => {
  it('blocks only local features for an applicable required desktop release', () => {
    const requiredLocal = policy({ required: true, force_scope: 'local_features' })
    expect(shouldRequireLocalFeatureUpdate(requiredLocal, desktopCapabilities)).toBe(true)
    expect(shouldRequireLocalFeatureUpdate({ ...requiredLocal, force_scope: 'client' }, desktopCapabilities)).toBe(false)
    expect(shouldRequireLocalFeatureUpdate(requiredLocal, { ...desktopCapabilities, available: false })).toBe(false)
  })
})

describe('normalizeReleaseReloadGuardResult', () => {
  it('deduplicates and trims blocking reasons', () => {
    expect(normalizeReleaseReloadGuardResult(false, [' 未保存的设置 ', '', '未保存的设置', '任务运行中']))
      .toEqual({ allowed: false, reasons: ['未保存的设置', '任务运行中'] })
  })

  it('does not report an allowed refresh when a listener supplied a reason', () => {
    expect(normalizeReleaseReloadGuardResult(true, ['任务运行中']))
      .toEqual({ allowed: false, reasons: ['任务运行中'] })
  })
})
