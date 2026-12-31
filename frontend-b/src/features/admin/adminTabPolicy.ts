const STANDALONE_ADMIN_TABS = new Set([
  'balances',
  'safety',
  'releases',
  'user-works',
])

export function isStandaloneAdminPanelTab(tab: string) {
  return STANDALONE_ADMIN_TABS.has(tab)
}
