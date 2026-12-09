import { describe, expect, it } from 'vitest';
import { restorePublishAccountSelection } from './step8AccountSelection';

const AVAILABLE_ACCOUNTS = [
  { id: 'douyin-1', platform: '抖音' },
  { id: 'xhs-1', platform: '小红书' },
  { id: 'douyin-2', platform: '抖音' },
];

describe('Step8 legacy account selection restoration', () => {
  it('rebuilds selected_accounts from legacy account_ids and loaded account platforms', () => {
    expect(restorePublishAccountSelection({
      selectedAccounts: undefined,
      selectedPlatforms: [],
      accountIds: ['douyin-1', 'xhs-1', 'douyin-2'],
      availableAccounts: AVAILABLE_ACCOUNTS,
    })).toEqual({
      selectedAccounts: {
        '抖音': ['douyin-1', 'douyin-2'],
        '小红书': ['xhs-1'],
      },
      selectedPlatforms: ['抖音', '小红书'],
      accountIds: ['douyin-1', 'douyin-2', 'xhs-1'],
      unresolvedAccountIds: [],
    });
  });

  it('round-trips the migrated selection without losing account ids', () => {
    const migrated = restorePublishAccountSelection({
      selectedAccounts: undefined,
      selectedPlatforms: [],
      accountIds: ['douyin-1', 'xhs-1'],
      availableAccounts: AVAILABLE_ACCOUNTS,
    });
    const restoredAgain = restorePublishAccountSelection({
      selectedAccounts: migrated.selectedAccounts,
      selectedPlatforms: migrated.selectedPlatforms,
      accountIds: migrated.accountIds,
      availableAccounts: AVAILABLE_ACCOUNTS,
    });

    expect(restoredAgain).toEqual(migrated);
  });

  it('retains an unavailable legacy id in account_ids instead of clearing it', () => {
    expect(restorePublishAccountSelection({
      selectedAccounts: undefined,
      selectedPlatforms: [],
      accountIds: ['missing-account'],
      availableAccounts: AVAILABLE_ACCOUNTS,
    })).toMatchObject({
      accountIds: ['missing-account'],
      unresolvedAccountIds: ['missing-account'],
    });
  });
});
