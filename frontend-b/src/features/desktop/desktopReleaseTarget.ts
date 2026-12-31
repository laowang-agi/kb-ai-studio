export type DesktopReleaseTargetInput = {
  platform?: string
  arch?: string
}

export function resolveDesktopReleaseTarget(capabilities?: DesktopReleaseTargetInput | null) {
  const platform = String(capabilities?.platform || '').trim().toLowerCase()
  if (platform === 'darwin') {
    return { platform: 'macos' as const, architecture: 'arm64' as const }
  }
  // The public website and all legacy clients omitted target fields. Keep that
  // contract pinned to Windows x64 so they can never receive a DMG by accident.
  return { platform: 'windows' as const, architecture: 'x64' as const }
}
