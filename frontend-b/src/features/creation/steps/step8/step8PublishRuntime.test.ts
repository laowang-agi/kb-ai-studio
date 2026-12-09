import { describe, expect, it } from 'vitest';
import {
  resolveStep8DesktopDownloadUrl,
  resolveStep8PublishRuntime,
  shouldValidatePublishAccountsOnServer,
} from './step8PublishRuntime';

describe('Step8 publish runtime selection', () => {
  it('guides a web user to download when server auto publish is disabled', () => {
    expect(resolveStep8PublishRuntime({ auto_publish_enabled: false }, false)).toBe('download');
  });

  it('keeps desktop bridge auto publish when server auto publish is disabled', () => {
    expect(resolveStep8PublishRuntime({ auto_publish_enabled: false }, true)).toBe('desktop');
  });

  it('keeps server auto publish for a web user when it is enabled', () => {
    expect(resolveStep8PublishRuntime({ auto_publish_enabled: true }, false, false)).toBe('server');
  });

  it('fails closed for an outdated desktop instead of switching to the server IP', () => {
    expect(resolveStep8PublishRuntime({ auto_publish_enabled: true }, false, true)).toBe('download');
  });

  it('fails closed to desktop download when capability is unavailable', () => {
    expect(resolveStep8PublishRuntime(null, false)).toBe('download');
  });
});

describe('Step8 desktop installer URL', () => {
  it('resolves a capability-provided relative URL against the API origin', () => {
    expect(resolveStep8DesktopDownloadUrl(
      '/downloads/desktop/windows/latest',
      'https://example.com:10443',
    )).toBe('https://example.com:10443/downloads/desktop/windows/latest');
  });

  it('keeps an absolute capability URL unchanged', () => {
    expect(resolveStep8DesktopDownloadUrl(
      'https://download.example.com/desktop/latest',
      'https://example.com:10443',
    )).toBe('https://download.example.com/desktop/latest');
  });

  it('uses the stable unversioned route when capability has no URL', () => {
    expect(resolveStep8DesktopDownloadUrl(null, '', 'https://example.com:10443'))
      .toBe('https://example.com:10443/downloads/desktop/windows/latest');
  });
});

describe('Step8 account validation locality', () => {
  it('does not validate protocol-v2 desktop accounts from the server IP', () => {
    expect(shouldValidatePublishAccountsOnServer('desktop', 2)).toBe(false);
  });

  it('keeps server validation only for web/server publishing', () => {
    expect(shouldValidatePublishAccountsOnServer('server', 2)).toBe(true);
    expect(shouldValidatePublishAccountsOnServer('desktop', 1)).toBe(false);
    expect(shouldValidatePublishAccountsOnServer('download', 0)).toBe(false);
  });
});
