export type PublishAccountIdentity = {
  id: string;
  platform: string;
};

export type RestoredPublishAccountSelection = {
  selectedAccounts: Record<string, string[]>;
  selectedPlatforms: string[];
  accountIds: string[];
  unresolvedAccountIds: string[];
};

/**
 * Restores the current platform-grouped selection and the legacy flat
 * `account_ids` shape without silently dropping either representation.
 */
export function restorePublishAccountSelection({
  selectedAccounts,
  selectedPlatforms,
  accountIds,
  availableAccounts,
}: {
  selectedAccounts: unknown;
  selectedPlatforms: unknown;
  accountIds: unknown;
  availableAccounts: PublishAccountIdentity[];
}): RestoredPublishAccountSelection {
  const savedGroups = normalizeSelectedAccounts(selectedAccounts);
  const savedPlatformByAccountId = new Map<string, string>();
  for (const [platform, ids] of Object.entries(savedGroups)) {
    for (const id of ids) savedPlatformByAccountId.set(id, platform);
  }

  const availableById = new Map(
    availableAccounts
      .map((account) => ({ id: normalizeText(account.id), platform: normalizeText(account.platform) }))
      .filter((account) => account.id && account.platform)
      .map((account) => [account.id, account] as const),
  );
  const allAccountIds = uniqueStrings([
    ...Object.values(savedGroups).flat(),
    ...normalizeStringArray(accountIds),
  ]);
  const restoredGroups: Record<string, string[]> = {};
  const unresolvedAccountIds: string[] = [];

  for (const accountId of allAccountIds) {
    const platform = availableById.get(accountId)?.platform || savedPlatformByAccountId.get(accountId) || '';
    if (!platform) {
      unresolvedAccountIds.push(accountId);
      continue;
    }
    (restoredGroups[platform] ||= []).push(accountId);
  }

  const restoredPlatforms = uniqueStrings([
    ...normalizeStringArray(selectedPlatforms),
    ...Object.keys(restoredGroups),
  ]);
  return {
    selectedAccounts: restoredGroups,
    selectedPlatforms: restoredPlatforms,
    accountIds: uniqueStrings([...Object.values(restoredGroups).flat(), ...unresolvedAccountIds]),
    unresolvedAccountIds,
  };
}

function normalizeSelectedAccounts(value: unknown): Record<string, string[]> {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return {};
  const groups: Record<string, string[]> = {};
  for (const [rawPlatform, rawIds] of Object.entries(value as Record<string, unknown>)) {
    const platform = normalizeText(rawPlatform);
    const ids = normalizeStringArray(rawIds);
    if (platform && ids.length) groups[platform] = ids;
  }
  return groups;
}

function normalizeStringArray(value: unknown): string[] {
  return Array.isArray(value) ? uniqueStrings(value.map(normalizeText)) : [];
}

function uniqueStrings(values: string[]): string[] {
  return [...new Set(values.filter(Boolean))];
}

function normalizeText(value: unknown): string {
  return String(value ?? '').trim();
}
