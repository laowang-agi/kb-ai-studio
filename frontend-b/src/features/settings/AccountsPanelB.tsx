import { useEffect, useRef, useState } from 'react';
import {
  Users, Plus, Trash2, RefreshCw, Key, Loader2, CheckCircle2, AlertCircle, QrCode, ShieldCheck, ExternalLink, Download,
} from 'lucide-react';
import { useToast } from '../feedback/ToastContext';
import ModalPortal from '../feedback/ModalPortal';
import ConfirmDialogB from '../feedback/ConfirmDialogB';
import BusyOverlay from '../feedback/BusyOverlay';
import PublishAccountWorksButton from './PublishAccountWorksButton';
import {
  canStartDesktopBrowserLogin,
  DESKTOP_QR_PREPARE_TIMEOUT_MS,
  hasDesktopQrPreparationTimedOut,
  issueDesktopHandoffBeforePolling,
  isDesktopPublishLoginAvailable,
  isDesktopLocalQrLoginAvailable,
  isEmbeddedPublishScanPlatform,
  resolvePublishDesktopDownloadLinks,
  resolvePublishAccountLoginStart,
  resolvePublishLoginViewStage,
  shouldAcceptDesktopLoginSnapshot,
  shouldValidateAccountsAfterLogin,
  requiresServerIpScanConfirmation,
} from './publishAccountLoginPresentation';
import { getPublishCapability } from '../../api/publish';
import {
  listPublishAccounts, listPublishPlatforms, deletePublishAccount,
  validatePublishAccounts, startPublishAccountLoginSession,
  getPublishAccountLoginSession, cancelPublishAccountLoginSession, issuePublishAccountDesktopHandoff,
  openPublishAccountLoginSessionInBrowser, viewPublishAccountWorks,
  clearPublishAccounts,
  addPublishAccount, reauthorizePublishAccount,
  type PublishAccount, type PublishPlatform, type PublishAccountLoginSession,
} from '../../api/settings';
import {
  cancelDesktopPublishAccountLogin,
  getDesktopBridge,
  getDesktopLocalPublishAccountLoginState,
  getDesktopCapabilities,
  revealDesktopLocalPublishAccountLogin,
  runDesktopViewPublishAccountWorks,
  runDesktopPublishAccountLogin,
  startDesktopLocalPublishAccountLogin,
  subscribeDesktopLocalPublishAccountLoginState,
  type DesktopPublishAccountLoginSnapshot,
} from '../desktop/desktopBridge';

const ALL_PLATFORMS = '全部平台';

const QR_EXPIRY_MESSAGE_PATTERN = /二维码将在约\s*(\d+)\s*秒后过期/;

function platformIconClass(platform: string): string {
  if (platform === '抖音') return 'fa-brands fa-tiktok text-slate-800';
  if (platform === '小红书') return 'fa-solid fa-book-open text-rose-500';
  if (platform === '视频号') return 'fa-brands fa-weixin text-emerald-500';
  if (platform === '快手') return 'fa-solid fa-video text-orange-500';
  return 'fa-solid fa-circle-nodes text-slate-400';
}

function parseQrRemainingSeconds(message?: string): number | null {
  const match = message?.match(QR_EXPIRY_MESSAGE_PATTERN);
  if (!match) return null;
  const value = Number(match[1]);
  return Number.isFinite(value) ? value : null;
}

export default function AccountsPanelB() {
  const { showSuccess, showError, showInfo } = useToast();
  const desktopRuntimeDetected = Boolean(getDesktopBridge());
  const [loading, setLoading] = useState(true);
  const [accounts, setAccounts] = useState<PublishAccount[]>([]);
  const [platforms, setPlatforms] = useState<PublishPlatform[]>([]);

  const [filterPlatform, setFilterPlatform] = useState(ALL_PLATFORMS);
  const [busyId, setBusyId] = useState('');
  const [validating, setValidating] = useState(false);

  // Modal state
  const [modalOpen, setModalOpen] = useState(false);
  const [modalMode, setModalMode] = useState<'create' | 'reauth'>('create');
  const [targetId, setTargetId] = useState('');
  const [selectedPlatform, setSelectedPlatform] = useState('抖音');
  const [accountName, setAccountName] = useState('');
  const [session, setSession] = useState<PublishAccountLoginSession | null>(null);
  const [sessionLoading, setSessionLoading] = useState(false);
  const [desktopLoginAvailable, setDesktopLoginAvailable] = useState(false);
  const [desktopLocalQrAvailable, setDesktopLocalQrAvailable] = useState(false);
  const [desktopCapabilityChecked, setDesktopCapabilityChecked] = useState(false);
  const [publishCapabilityChecked, setPublishCapabilityChecked] = useState(false);
  const [desktopViewWorksAvailable, setDesktopViewWorksAvailable] = useState(false);
  const [localHostBrowserAvailable, setLocalHostBrowserAvailable] = useState(false);
  const [serverIpRiskConfirmed, setServerIpRiskConfirmed] = useState(false);
  const [viewingWorksId, setViewingWorksId] = useState('');
  const [desktopLoginLoading, setDesktopLoginLoading] = useState(false);
  const [desktopLocalQrActive, setDesktopLocalQrActive] = useState(false);
  const [desktopLocalLoginState, setDesktopLocalLoginState] = useState<DesktopPublishAccountLoginSnapshot | null>(null);
  const [desktopRevealLoading, setDesktopRevealLoading] = useState(false);
  const [desktopRevealRequested, setDesktopRevealRequested] = useState(false);
  const [desktopDownloadLinks, setDesktopDownloadLinks] = useState(() => resolvePublishDesktopDownloadLinks());
  const [nowMs, setNowMs] = useState(() => Date.now());
  const [qrCountdown, setQrCountdown] = useState<{ remainingSeconds: number; capturedAtMs: number } | null>(null);
  const pollTimerRef = useRef<number | null>(null);
  const pollGenerationRef = useRef(0);
  const pollRequestSessionRef = useRef('');
  const completedLoginSessionIdsRef = useRef(new Set<string>());
  const desktopLoginSessionRef = useRef('');
  const desktopLoginCancelRequestedRef = useRef(false);
  const desktopLoginGenerationRef = useRef(0);
  const desktopLoginSequenceRef = useRef(-1);
  const desktopLoginStartInFlightRef = useRef(false);
  const desktopLoginRevealInFlightRef = useRef(false);
  const desktopLoginRevealRequestedRef = useRef(false);
  const desktopLoginCancelInFlightRef = useRef(false);
  const localBrowserLoginSessionIdsRef = useRef(new Set<string>());
  const desktopStatePollTimerRef = useRef<number | null>(null);
  const desktopStatePollRequestKeyRef = useRef('');
  const desktopLoginLastProgressAtRef = useRef(0);
  const desktopLoginPlatformKeyRef = useRef('');
  const desktopLoginWatchdogFailedSessionRef = useRef('');
  const desktopLoginWatchdogRequestKeyRef = useRef('');
  const desktopLocalLoginStateRef = useRef<DesktopPublishAccountLoginSnapshot | null>(null);

  // Confirm dialogs
  const [pendingDeleteId, setPendingDeleteId] = useState<string | null>(null);
  const [pendingClearAll, setPendingClearAll] = useState(false);

  const sessionStage = resolvePublishLoginViewStage({
    serverStatus: session?.status,
    localStatus: desktopLocalLoginState?.status,
    useDesktopLocalQr: desktopLocalQrActive,
  });

  const clearDesktopStatePollTimer = () => {
    if (desktopStatePollTimerRef.current !== null) {
      window.clearInterval(desktopStatePollTimerRef.current);
      desktopStatePollTimerRef.current = null;
    }
  };

  const acceptDesktopLoginSnapshot = (
    next: DesktopPublishAccountLoginSnapshot | null,
    generation = desktopLoginGenerationRef.current,
  ) => {
    if (!next || generation !== desktopLoginGenerationRef.current) return false;
    if (desktopLoginWatchdogFailedSessionRef.current === next.sessionId) return false;
    if (!shouldAcceptDesktopLoginSnapshot({
      expectedSessionId: desktopLoginSessionRef.current,
      currentSequence: desktopLoginSequenceRef.current,
      nextSessionId: next.sessionId,
      nextSequence: next.seq,
    })) return false;
    desktopLoginSequenceRef.current = next.seq;
    desktopLoginLastProgressAtRef.current = Date.now();
    desktopLocalLoginStateRef.current = next;
    if (next.status === 'browser_visible' || next.status === 'failed' || next.status === 'expired' || next.status === 'cancelled') {
      desktopLoginRevealRequestedRef.current = false;
      setDesktopRevealRequested(false);
    }
    if (next.status === 'success' || next.status === 'failed' || next.status === 'expired' || next.status === 'cancelled') {
      clearDesktopStatePollTimer();
    }
    setDesktopLocalLoginState(next);
    return true;
  };

  useEffect(() => {
    loadData();
    void getDesktopCapabilities()
      .then(capabilities => {
        setDesktopLoginAvailable(isDesktopPublishLoginAvailable(capabilities));
        setDesktopLocalQrAvailable(isDesktopLocalQrLoginAvailable(capabilities));
        setDesktopViewWorksAvailable(Boolean(
          capabilities.available && capabilities.localViewPublishAccountWorks,
        ));
      })
      .finally(() => setDesktopCapabilityChecked(true));
    void getPublishCapability()
      .then(capability => {
        setDesktopDownloadLinks(resolvePublishDesktopDownloadLinks(capability));
        setLocalHostBrowserAvailable(Boolean(capability?.local_browser_available));
      })
      .catch(() => undefined)
      .finally(() => setPublishCapabilityChecked(true));
    const unsubscribeDesktopLogin = subscribeDesktopLocalPublishAccountLoginState(next => {
      acceptDesktopLoginSnapshot(next);
    });
    return () => {
      desktopLoginGenerationRef.current += 1;
      clearPollTimer();
      clearDesktopStatePollTimer();
      if (desktopLoginSessionRef.current) {
        void cancelDesktopPublishAccountLogin(desktopLoginSessionRef.current);
      }
      unsubscribeDesktopLogin();
    };
  }, []);

  useEffect(() => {
    const qrMessage = desktopLocalQrActive ? desktopLocalLoginState?.message : session?.message;
    const remainingSeconds = parseQrRemainingSeconds(qrMessage);
    if (!modalOpen || sessionStage !== 'qr' || !qrMessage || remainingSeconds === null) {
      setQrCountdown(null);
      return;
    }
    setQrCountdown({
      remainingSeconds,
      capturedAtMs: Date.now(),
    });
  }, [desktopLocalLoginState?.message, desktopLocalQrActive, modalOpen, sessionStage, session?.message]);

  useEffect(() => {
    if (!qrCountdown) return undefined;
    setNowMs(Date.now());
    const timer = window.setInterval(() => setNowMs(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [qrCountdown]);

  const loadData = async () => {
    setLoading(true);
    try {
      const [accs, plats] = await Promise.all([
        listPublishAccounts(),
        listPublishPlatforms().catch(() => [
          { key: 'douyin', name: '抖音' }, { key: 'kuaishou', name: '快手' },
          { key: 'xhs', name: '小红书' }, { key: 'tencent', name: '视频号' },
        ]),
      ]);
      setAccounts(accs);
      setPlatforms(plats);
      if (plats.length > 0) setSelectedPlatform(plats[0].name);
    } catch (error: any) {
      showError(`加载账号失败: ${error.message}`);
    } finally {
      setLoading(false);
    }
  };

  const clearPollTimer = () => {
    pollGenerationRef.current += 1;
    if (pollTimerRef.current !== null) {
      window.clearInterval(pollTimerRef.current);
      pollTimerRef.current = null;
    }
  };

  const resetDesktopLoginTracking = () => {
    clearDesktopStatePollTimer();
    desktopLoginGenerationRef.current += 1;
    desktopLoginSequenceRef.current = -1;
    desktopLoginSessionRef.current = '';
    desktopLoginStartInFlightRef.current = false;
    desktopLoginRevealInFlightRef.current = false;
    desktopLoginRevealRequestedRef.current = false;
    desktopStatePollRequestKeyRef.current = '';
    desktopLoginLastProgressAtRef.current = 0;
    desktopLoginPlatformKeyRef.current = '';
    desktopLoginWatchdogFailedSessionRef.current = '';
    desktopLoginWatchdogRequestKeyRef.current = '';
    desktopLocalLoginStateRef.current = null;
    setDesktopLocalQrActive(false);
    setDesktopLocalLoginState(null);
    setDesktopRevealLoading(false);
    setDesktopRevealRequested(false);
  };

  const handleDesktopQrPrepareTimeout = async (sessionId: string, generation: number) => {
    const requestKey = `${generation}:${sessionId}`;
    if (desktopLoginWatchdogRequestKeyRef.current === requestKey) return;
    desktopLoginWatchdogRequestKeyRef.current = requestKey;
    try {
      let serverCheckTimeoutId: number | null = null;
      const latestServerSession = await Promise.race<PublishAccountLoginSession | null>([
        getPublishAccountLoginSession(sessionId).catch(() => null),
        new Promise(resolve => {
          serverCheckTimeoutId = window.setTimeout(() => resolve(null), 3000);
        }),
      ]);
      if (serverCheckTimeoutId !== null) window.clearTimeout(serverCheckTimeoutId);
      if (
        generation !== desktopLoginGenerationRef.current
        || desktopLoginSessionRef.current !== sessionId
        || desktopLoginWatchdogFailedSessionRef.current === sessionId
      ) return;

      const mirrorServerTerminalState = (serverState: PublishAccountLoginSession) => {
        const status = serverState.status;
        const terminal = status === 'success' || status === 'failed' || status === 'expired' || status === 'cancelled';
        const mirrored: DesktopPublishAccountLoginSnapshot = {
          sessionId,
          platformKey: desktopLocalLoginStateRef.current?.platformKey || desktopLoginPlatformKeyRef.current,
          seq: Math.max(0, desktopLoginSequenceRef.current + 1),
          status,
          message: serverState.message || desktopLocalLoginStateRef.current?.message || '',
          qr_image_data_url: '',
          browser_visibility: 'hidden',
          can_reveal: false,
          running: !terminal,
          success: status === 'success',
          code: '',
        };
        desktopLoginSequenceRef.current = mirrored.seq;
        desktopLocalLoginStateRef.current = mirrored;
        desktopLoginLastProgressAtRef.current = Date.now();
        setDesktopLocalLoginState(mirrored);
      };

      if (latestServerSession?.status === 'finalizing' || latestServerSession?.status === 'success') {
        setSession(latestServerSession);
        mirrorServerTerminalState(latestServerSession);
        if (latestServerSession.status === 'success') clearDesktopStatePollTimer();
        return;
      }
      if (latestServerSession?.status === 'desktop_required') {
        // The local helper owns the actionable reveal state. Keep querying it
        // instead of replacing it with the server's non-interactive fallback.
        desktopLoginLastProgressAtRef.current = Date.now();
        setSession(latestServerSession);
        return;
      }
      if (
        latestServerSession?.status === 'failed'
        || latestServerSession?.status === 'expired'
        || latestServerSession?.status === 'cancelled'
      ) {
        setSession(latestServerSession);
        mirrorServerTerminalState(latestServerSession);
        clearDesktopStatePollTimer();
        clearPollTimer();
        return;
      }

      if (!hasDesktopQrPreparationTimedOut({
        status: desktopLocalLoginStateRef.current?.status,
        lastProgressAtMs: desktopLoginLastProgressAtRef.current,
        timeoutMs: DESKTOP_QR_PREPARE_TIMEOUT_MS,
      })) return;

      desktopLoginWatchdogFailedSessionRef.current = sessionId;
      desktopLoginCancelRequestedRef.current = true;
      clearDesktopStatePollTimer();
      clearPollTimer();
      const failedSnapshot: DesktopPublishAccountLoginSnapshot = {
        sessionId,
        platformKey: desktopLocalLoginStateRef.current?.platformKey || desktopLoginPlatformKeyRef.current,
        seq: Math.max(0, desktopLoginSequenceRef.current + 1),
        status: 'failed',
        message: '二维码准备超时，本次授权已停止。请检查本机网络后重新获取。',
        qr_image_data_url: '',
        browser_visibility: 'hidden',
        can_reveal: false,
        running: false,
        success: false,
        code: 'QR_PREPARE_TIMEOUT',
      };
      desktopLoginSequenceRef.current = failedSnapshot.seq;
      desktopLocalLoginStateRef.current = failedSnapshot;
      setDesktopLocalLoginState(failedSnapshot);
      await Promise.all([
        cancelDesktopPublishAccountLogin(sessionId).catch(() => undefined),
        cancelPublishAccountLoginSession(sessionId).catch(() => undefined),
      ]);
    } finally {
      if (desktopLoginWatchdogRequestKeyRef.current === requestKey) {
        desktopLoginWatchdogRequestKeyRef.current = '';
      }
    }
  };

  const startDesktopStatePolling = (sessionId: string, platformKey: string, generation: number) => {
    clearDesktopStatePollTimer();
    desktopLoginLastProgressAtRef.current = Date.now();
    desktopLoginPlatformKeyRef.current = platformKey;

    const pollDesktopState = () => {
      if (
        generation !== desktopLoginGenerationRef.current
        || desktopLoginSessionRef.current !== sessionId
        || desktopLoginWatchdogFailedSessionRef.current === sessionId
      ) {
        return;
      }

      if (hasDesktopQrPreparationTimedOut({
        status: desktopLocalLoginStateRef.current?.status,
        lastProgressAtMs: desktopLoginLastProgressAtRef.current,
        timeoutMs: DESKTOP_QR_PREPARE_TIMEOUT_MS,
      })) {
        void handleDesktopQrPrepareTimeout(sessionId, generation);
      }

      const requestKey = `${generation}:${sessionId}`;
      if (desktopStatePollRequestKeyRef.current === requestKey) return;
      desktopStatePollRequestKeyRef.current = requestKey;
      void getDesktopLocalPublishAccountLoginState(sessionId)
        .then(next => acceptDesktopLoginSnapshot(next, generation))
        .catch(() => false)
        .finally(() => {
          if (desktopStatePollRequestKeyRef.current === requestKey) {
            desktopStatePollRequestKeyRef.current = '';
          }
        });
    };

    pollDesktopState();
    desktopStatePollTimerRef.current = window.setInterval(pollDesktopState, 1000);
  };

  const handleValidate = async () => {
    if (validating || !accounts.length) return;
    if (desktopRuntimeDetected) {
      const capabilities = await getDesktopCapabilities().catch(() => null);
      if (isDesktopLocalQrLoginAvailable(capabilities)) {
        showInfo('桌面版账号已在本机登录时完成校验；如账号失效，请直接重新授权，避免服务器异地访问触发平台风控。');
      } else {
        showInfo('为避免服务器异地访问账号，桌面版不执行服务器验证；请更新桌面版后重新授权。');
      }
      return;
    }
    setValidating(true);
    try {
      await validatePublishAccounts(accounts.map(a => a.id));
      showSuccess('账号状态已刷新');
    } catch (error: any) {
      showError(`验证失败: ${error.message}`);
    } finally {
      await loadData().catch(() => undefined);
      setValidating(false);
    }
  };

  const handleViewWorks = async (accountId: string) => {
    if (!desktopRuntimeDetected && localHostBrowserAvailable) {
      setViewingWorksId(accountId);
      try {
        const res = await viewPublishAccountWorks(accountId);
        if (!res.success) {
          throw new Error(res.message || '本机浏览器未能打开作品页');
        }
        showSuccess(res.message || '已在本机浏览器打开作品页');
      } catch (error: any) {
        showError(`打开作品失败: ${error.message}`);
      } finally {
        setViewingWorksId('');
      }
      return;
    }
    if (!desktopRuntimeDetected) {
      showInfo('Web 版不访问平台作品页，请使用 Windows 或 macOS 桌面版在本机查看。');
      return;
    }
    if (!desktopViewWorksAvailable) {
      showInfo('当前桌面版本不支持本机查看作品，请更新桌面版后重试。');
      return;
    }
    setViewingWorksId(accountId);
    try {
      const res = await runDesktopViewPublishAccountWorks(accountId);
      if (!res.success) {
        throw new Error(res.message || '桌面端未能打开作品页');
      }
      showSuccess(res.message || '已在本机浏览器打开作品页');
    } catch (error: any) {
      showError(`打开作品失败: ${error.message}`);
    } finally {
      setViewingWorksId('');
    }
  };

  const requestDelete = (id: string) => setPendingDeleteId(id);
  const confirmDelete = async () => {
    const id = pendingDeleteId;
    if (!id) return;
    setBusyId(id);
    try {
      await deletePublishAccount(id);
      showSuccess('删除成功');
      setAccounts(cur => cur.filter(a => a.id !== id));
    } catch (error: any) {
      showError(`删除失败: ${error.message}`);
    } finally {
      setBusyId('');
      setPendingDeleteId(null);
    }
  };

  const requestClearAll = () => setPendingClearAll(true);
  const confirmClearAll = async () => {
    try {
      await clearPublishAccounts();
      showSuccess('已清空全部账号');
      setAccounts([]);
    } catch (error: any) {
      showError(`清空失败: ${error.message}`);
    } finally {
      setPendingClearAll(false);
    }
  };

  const openCreateModal = () => {
    resetDesktopLoginTracking();
    setServerIpRiskConfirmed(false);
    setModalMode('create');
    setTargetId('');
    setAccountName('');
    if (platforms.length > 0) setSelectedPlatform(platforms[0].name);
    setSession(null);
    setModalOpen(true);
  };

  const openReauthModal = async (acc: PublishAccount) => {
    // 非嵌入平台：直接调 reauthorize（后端启动外部浏览器），不弹 modal
    if (!isEmbeddedPublishScanPlatform(acc.platform)) {
      setBusyId(acc.id);
      try {
        const res = await reauthorizePublishAccount(acc.id);
        showSuccess(res.message || `账号 ${acc.account_name} 已重新扫码授权。`);
        await loadData();
      } catch (error: any) {
        showError(`重新授权失败: ${error.message}`);
      } finally {
        setBusyId('');
      }
      return;
    }
    // 嵌入平台：弹 modal 显示 QR
    resetDesktopLoginTracking();
    setServerIpRiskConfirmed(false);
    setModalMode('reauth');
    setTargetId(acc.id);
    setAccountName(acc.account_name);
    setSelectedPlatform(acc.platform);
    setSession(null);
    setModalOpen(true);
  };

  const isServerWebQrFlow = requiresServerIpScanConfirmation({
    desktopRuntimeDetected,
    desktopLocalQrAvailable,
    localHostBrowserAvailable,
    capabilitiesChecked: desktopCapabilityChecked && publishCapabilityChecked,
  });

  const startLoginSession = async () => {
    if (modalMode === 'create' && !accountName.trim()) {
      showError('请先填写本地备注名');
      return;
    }
    if (isServerWebQrFlow && !serverIpRiskConfirmed) {
      showInfo('请先阅读并勾选确认云服务器固定 IP 扫码风控提示，或下载桌面版在本机扫码。');
      return;
    }
    // 非嵌入平台：走 external browser 路径（与 frontend-a 一致）
    if (!isEmbeddedPublishScanPlatform(selectedPlatform)) {
      await startExternalBrowserLogin();
      return;
    }
    if (desktopLoginStartInFlightRef.current || sessionLoading) return;
    desktopLoginStartInFlightRef.current = true;
    setSessionLoading(true);
    const requestGeneration = desktopLoginGenerationRef.current;
    let createdSessionId = '';
    let useDesktopLocalQr = false;
    let shouldPollSession = true;
    try {
      const capabilities = await getDesktopCapabilities().catch(() => null);
      if (requestGeneration !== desktopLoginGenerationRef.current) return;
      const loginFlow = resolvePublishAccountLoginStart(capabilities, desktopRuntimeDetected);
      useDesktopLocalQr = loginFlow.useDesktopLocalQr;
      setDesktopLoginAvailable(loginFlow.desktopFallbackAvailable);
      setDesktopLocalQrAvailable(loginFlow.useDesktopLocalQr);
      setDesktopLocalQrActive(useDesktopLocalQr);
      desktopLocalLoginStateRef.current = null;
      setDesktopLocalLoginState(null);
      if (loginFlow.requiresDesktopUpdate || !loginFlow.loginMode) {
        throw new Error('当前桌面版无法使用本机网络扫码，请先更新桌面版后重试。');
      }
      const res = await startPublishAccountLoginSession({
        platform: selectedPlatform,
        account_name: accountName,
        account_id: modalMode === 'reauth' ? targetId : undefined,
        login_mode: loginFlow.loginMode,
      });
      createdSessionId = res.session_id;
      if (requestGeneration !== desktopLoginGenerationRef.current) {
        await cancelPublishAccountLoginSession(res.session_id).catch(() => undefined);
        return;
      }
      setSession(res);

      if (useDesktopLocalQr) {
        const platformKey = platforms.find(item => item.name === selectedPlatform)?.key
          || ({ 抖音: 'douyin', 快手: 'kuaishou', 小红书: 'xhs', 视频号: 'tencent' } as Record<string, string>)[selectedPlatform]
          || '';
        if (!platformKey) throw new Error('当前平台暂不支持本机扫码授权。');
        const generation = requestGeneration + 1;
        desktopLoginGenerationRef.current = generation;
        desktopLoginSequenceRef.current = -1;
        desktopLoginSessionRef.current = res.session_id;
        desktopLoginCancelRequestedRef.current = false;
        desktopLoginWatchdogFailedSessionRef.current = '';
        localBrowserLoginSessionIdsRef.current.add(res.session_id);
        startDesktopStatePolling(res.session_id, platformKey, generation);
        const localState = await startDesktopLocalPublishAccountLogin(res.session_id, platformKey);
        if (desktopLoginWatchdogFailedSessionRef.current === res.session_id) return;
        acceptDesktopLoginSnapshot(localState, generation);
        shouldPollSession = localState.running || localState.status === 'finalizing' || localState.status === 'success';
        // Query once after start so an event emitted before the renderer
        // subscription cannot leave the modal stuck on "preparing".
        const latestLocalState = await getDesktopLocalPublishAccountLoginState(res.session_id).catch(() => null);
        acceptDesktopLoginSnapshot(latestLocalState, generation);
      }
      if (loginFlow.startPolling && shouldPollSession) {
        startPolling(res.session_id, res.poll_interval_ms || 2000);
      }
    } catch (error: any) {
      if (createdSessionId && desktopLoginWatchdogFailedSessionRef.current === createdSessionId) return;
      if (createdSessionId && useDesktopLocalQr) {
        desktopLoginCancelRequestedRef.current = true;
        await cancelDesktopPublishAccountLogin(createdSessionId).catch(() => undefined);
        await cancelPublishAccountLoginSession(createdSessionId).catch(() => undefined);
        clearPollTimer();
        resetDesktopLoginTracking();
        setSession(null);
      }
      showError(`无法发起授权: ${error.message}`);
    } finally {
      desktopLoginStartInFlightRef.current = false;
      setSessionLoading(false);
    }
  };

  const startDesktopBrowserLogin = async (
    targetSession: PublishAccountLoginSession | null = session,
    capabilityConfirmed = desktopLoginAvailable,
    cancelSessionOnFailure = false,
  ) => {
    if (!canStartDesktopBrowserLogin({
      sessionId: targetSession?.session_id,
      activeSessionId: desktopLoginSessionRef.current,
      loading: desktopLoginLoading,
      capabilityConfirmed,
    })) return;
    const sessionId = String(targetSession?.session_id || '');
    let handoffIssued = false;
    desktopLoginCancelRequestedRef.current = false;
    desktopLoginSessionRef.current = sessionId;
    localBrowserLoginSessionIdsRef.current.add(sessionId);
    setDesktopLoginLoading(true);
    try {
      const handoff = await issueDesktopHandoffBeforePolling({
        issueHandoff: () => issuePublishAccountDesktopHandoff(sessionId),
        startPolling: () => startPolling(sessionId, targetSession?.poll_interval_ms || 2000),
      });
      handoffIssued = true;
      setSession(current => current?.session_id === sessionId ? {
        ...current,
        status: 'desktop_browser',
        message: '本机浏览器已打开，请在浏览器中完成扫码登录。',
        qr_image_data_url: '',
      } : current);
      const result = await runDesktopPublishAccountLogin(
        sessionId,
        handoff.platform_key,
        handoff.handoff_token,
      );
      if (!result.success) {
        throw new Error(result.message || '本机浏览器登录未完成，请重新尝试。');
      }
      // Completion is already persisted by the desktop helper. Keep the shared
      // poller as the authoritative success path so a transient follow-up GET
      // cannot turn a completed login into a visible failure.
      const latest = await getPublishAccountLoginSession(sessionId).catch(() => null);
      if (latest) setSession(latest);
    } catch (error: any) {
      if (handoffIssued || cancelSessionOnFailure) {
        await cancelDesktopPublishAccountLogin(sessionId).catch(() => undefined);
        await cancelPublishAccountLoginSession(sessionId).catch(() => undefined);
        clearPollTimer();
        setSession(null);
      }
      if (!desktopLoginCancelRequestedRef.current) {
        showError(`本机浏览器授权失败: ${error?.message || '请重新尝试'}`);
      }
    } finally {
      if (desktopLoginSessionRef.current === sessionId) {
        desktopLoginSessionRef.current = '';
      }
      setDesktopLoginLoading(false);
    }
  };

  const revealDesktopBrowserForVerification = async () => {
    const sessionId = desktopLoginSessionRef.current;
    if (
      !sessionId
      || desktopLoginRevealInFlightRef.current
      || desktopLoginRevealRequestedRef.current
      || desktopRevealLoading
      || !desktopLocalLoginState?.can_reveal
    ) return;
    desktopLoginRevealInFlightRef.current = true;
    desktopLoginRevealRequestedRef.current = true;
    setDesktopRevealRequested(true);
    setDesktopRevealLoading(true);
    const generation = desktopLoginGenerationRef.current;
    try {
      const next = await revealDesktopLocalPublishAccountLogin(sessionId);
      acceptDesktopLoginSnapshot(next, generation);
      const latest = await getDesktopLocalPublishAccountLoginState(sessionId).catch(() => null);
      acceptDesktopLoginSnapshot(latest, generation);
    } catch (error: any) {
      desktopLoginRevealRequestedRef.current = false;
      setDesktopRevealRequested(false);
      if (!desktopLoginCancelRequestedRef.current && generation === desktopLoginGenerationRef.current) {
        showError(`打开本机验证窗口失败: ${error?.message || '请重新尝试'}`);
      }
    } finally {
      desktopLoginRevealInFlightRef.current = false;
      setDesktopRevealLoading(false);
    }
  };

  // 非嵌入平台：直接调后端 add / reauthorize（后端会启动外部浏览器扫码），完成后自动 validate
  const startExternalBrowserLogin = async () => {
    setSessionLoading(true);
    try {
      if (modalMode === 'reauth' && targetId) {
        const res = await reauthorizePublishAccount(targetId);
        showSuccess(res.message || `账号 ${accountName} 已重新扫码授权。`);
      } else {
        await addPublishAccount({ platform: selectedPlatform, account_name: accountName });
        const fresh = await listPublishAccounts();
        const created = fresh.find(a => a.platform === selectedPlatform && a.account_name === accountName);
        if (created) {
          await validatePublishAccounts([created.id]).catch(() => null);
          showSuccess(`账号 ${accountName} 已完成扫码登录，已自动校验状态。`);
        } else {
          showSuccess(`账号 ${accountName} 已完成扫码登录，请点击"一键验证"确认状态。`);
        }
      }
      setModalOpen(false);
      setSession(null);
      await loadData();
    } catch (error: any) {
      showError(`授权失败: ${error.message}`);
    } finally {
      setSessionLoading(false);
    }
  };

  const startPolling = (sessionId: string, _intervalMs: number) => {
    clearPollTimer();
    const pollGeneration = pollGenerationRef.current;
    pollTimerRef.current = window.setInterval(async () => {
      if (pollGenerationRef.current !== pollGeneration || pollRequestSessionRef.current === sessionId) return;
      pollRequestSessionRef.current = sessionId;
      try {
        const res = await getPublishAccountLoginSession(sessionId);
        if (pollGenerationRef.current !== pollGeneration) return;
        if (res.status === 'browser_visible' || res.status === 'manual_browser') {
          localBrowserLoginSessionIdsRef.current.add(sessionId);
        }
        const localBrowserLogin = localBrowserLoginSessionIdsRef.current.has(sessionId);
        const isElectronOwnedLogin = desktopLoginSessionRef.current === sessionId;
        if (
          !localBrowserLogin
          || !isElectronOwnedLogin
          || res.status === 'finalizing'
          || res.status === 'success'
          || res.status === 'failed'
          || res.status === 'expired'
          || res.status === 'cancelled'
        ) {
          setSession(res);
        }
        if (res.status === 'success') {
          if (completedLoginSessionIdsRef.current.has(sessionId)) return;
          completedLoginSessionIdsRef.current.add(sessionId);
          const completedInLocalBrowser = localBrowserLoginSessionIdsRef.current.has(sessionId);
          clearPollTimer();
          clearDesktopStatePollTimer();
          showSuccess('授权成功');
          setTimeout(async () => {
            setModalOpen(false);
            setSession(null);
            await loadData();
            // Desktop login already proved the account in the local browser.
            // A server-side validation here would contact the platform from the
            // data-centre IP immediately after the user's local login.
            if (shouldValidateAccountsAfterLogin(completedInLocalBrowser)) {
              try {
                const fresh = await listPublishAccounts();
                if (fresh.length) {
                  await validatePublishAccounts(fresh.map(a => a.id));
                  await loadData();
                }
              } catch { /* validate 失败也不影响新增 */ }
            }
            localBrowserLoginSessionIdsRef.current.delete(sessionId);
            resetDesktopLoginTracking();
          }, 1200);
        } else if (
          res.status === 'desktop_required'
          || res.status === 'failed'
          || res.status === 'expired'
          || res.status === 'cancelled'
        ) {
          clearPollTimer();
          clearDesktopStatePollTimer();
        }
      } catch {
        /* poll error: keep retrying */
      } finally {
        if (pollRequestSessionRef.current === sessionId) {
          pollRequestSessionRef.current = '';
        }
      }
    }, 1000);
  };

  const closeModal = async (keepOpen = false) => {
    if (desktopLoginCancelInFlightRef.current) return;
    desktopLoginCancelInFlightRef.current = true;
    clearPollTimer();
    const activeSessionId = desktopLoginSessionRef.current || session?.session_id || '';
    desktopLoginGenerationRef.current += 1;
    desktopLoginCancelRequestedRef.current = true;
    try {
      if (activeSessionId) {
        try { await cancelDesktopPublishAccountLogin(activeSessionId); } catch { /* ignore */ }
      }
      if (activeSessionId && session?.status !== 'success') {
        try {
          await cancelPublishAccountLoginSession(activeSessionId);
        } catch {
          const latest = await getPublishAccountLoginSession(activeSessionId).catch(() => null);
          if (latest?.status === 'finalizing' || latest?.status === 'success') {
            setSession(latest);
            desktopLoginCancelRequestedRef.current = false;
            startPolling(activeSessionId, latest.poll_interval_ms || 2000);
            showError('扫码结果已经提交，正在保存账号授权，当前不能取消。');
            return;
          }
        }
      }
      localBrowserLoginSessionIdsRef.current.delete(activeSessionId);
      resetDesktopLoginTracking();
      setDesktopLoginLoading(false);
      setModalOpen(keepOpen);
      setSession(null);
    } finally {
      desktopLoginCancelInFlightRef.current = false;
    }
  };

  const filtered = filterPlatform === ALL_PLATFORMS
    ? accounts
    : accounts.filter(a => a.platform === filterPlatform);

  const qrRemainingSeconds = qrCountdown
    ? Math.max(0, qrCountdown.remainingSeconds - Math.floor((nowMs - qrCountdown.capturedAtMs) / 1000))
    : null;
  const rawSessionMessage = desktopLocalQrActive
    ? desktopLocalLoginState?.message || session?.message
    : session?.message;
  const sessionMessage = rawSessionMessage && qrRemainingSeconds !== null
    ? rawSessionMessage.replace(QR_EXPIRY_MESSAGE_PATTERN, `二维码将在约 ${qrRemainingSeconds} 秒后过期`)
    : rawSessionMessage;
  const sessionPlatform = session?.platform || selectedPlatform;
  const qrScannerName = sessionPlatform === '视频号' ? '微信' : `${sessionPlatform} App`;
  const effectiveLoginStatus = desktopLocalQrActive ? desktopLocalLoginState?.status : session?.status;
  const qrImageDataUrl = desktopLocalQrActive
    ? desktopLocalLoginState?.qr_image_data_url || ''
    : session?.qr_image_data_url || '';
  const qrTitle = effectiveLoginStatus === 'pending_confirm'
    ? `已扫码，请在手机上确认${sessionPlatform}登录`
    : `请使用 ${qrScannerName} 扫描二维码`;
  const isPersistingLogin = session?.status === 'finalizing';
  const isVisibleBrowserLogin = !isPersistingLogin && (
    effectiveLoginStatus === 'browser_visible'
    || effectiveLoginStatus === 'manual_browser'
    || (!desktopLocalQrActive && (
      session?.status === 'desktop_browser'
      || session?.status === 'browser_visible'
      || session?.status === 'manual_browser'
    ))
  );

  const viewingWorksAccount = viewingWorksId
    ? accounts.find(account => account.id === viewingWorksId)
    : null;

  return (
    <div className="relative flex-1 min-h-0 flex flex-col animate-fade-in-up">
      {viewingWorksId && (
        <BusyOverlay
          className="absolute inset-0 z-30 rounded-2xl"
          title="正在打开本机作品页"
          detail={`正在使用${viewingWorksAccount ? `「${viewingWorksAccount.account_name}」` : '该账号'}的本机登录状态，请稍候…`}
        />
      )}
      {/* Section header */}
      <div className="flex justify-between items-start mb-6 pb-4 border-b border-slate-200">
        <div>
          <h3 className="text-xl font-extrabold text-slate-800 tracking-tight flex items-center">
            <Users size={20} className="mr-2.5 text-violet-600" /> 发布账号管理
          </h3>
          <p className="text-xs font-medium text-slate-500 mt-1.5 ml-7">绑定与管理多平台短视频发布账号</p>
        </div>
        <div className="flex gap-2">
          <button
            onClick={handleValidate}
            disabled={validating || !accounts.length}
            className="px-3.5 py-2 rounded-xl font-bold text-xs bg-white border border-slate-200 hover:border-violet-300 hover:text-violet-700 text-slate-700 transition flex items-center disabled:opacity-50"
          >
            {validating ? <Loader2 size={14} className="animate-spin mr-1.5" /> : <ShieldCheck size={14} className="mr-1.5" />}
            {desktopRuntimeDetected || desktopLocalQrAvailable ? '本机登录时校验' : '一键验证'}
          </button>
          <button
            onClick={openCreateModal}
            className="px-4 py-2 rounded-xl font-bold text-xs text-white bg-gradient-to-br from-violet-500 to-indigo-600 hover:opacity-90 transition shadow-sm flex items-center"
          >
            <Plus size={14} className="mr-1.5" />
            新增授权
          </button>
        </div>
      </div>

      {/* Filter pills */}
      <div className="flex flex-wrap gap-2 mb-5">
        {[ALL_PLATFORMS, ...platforms.map(p => p.name)].map(plat => (
          <button
            key={plat}
            onClick={() => setFilterPlatform(plat)}
            className={`px-3.5 py-1.5 rounded-full text-xs font-bold transition ${
              filterPlatform === plat
                ? 'bg-violet-100 text-violet-700 border border-violet-200'
                : 'bg-slate-100 text-slate-500 hover:bg-slate-200 border border-transparent'
            }`}
          >
            {plat}
          </button>
        ))}
      </div>

      {/* Table */}
      <div className="flex-1 min-h-0 overflow-y-auto custom-scrollbar pr-1">
        <div className="bg-slate-50/70 rounded-2xl border border-slate-200/70 overflow-hidden">
          <table className="w-full text-left border-collapse">
            <thead>
              <tr className="bg-slate-100/50 text-slate-500 text-xs uppercase tracking-wider border-b border-slate-200">
                <th className="p-3.5 font-bold">平台</th>
                <th className="p-3.5 font-bold">账号名（备注）</th>
                <th className="p-3.5 font-bold">状态</th>
                <th className="p-3.5 font-bold">账号 ID</th>
                <th className="p-3.5 font-bold text-right">操作</th>
              </tr>
            </thead>
            <tbody className="text-sm text-slate-700">
              {loading ? (
                <tr>
                  <td colSpan={5} className="p-12 text-center">
                    <Loader2 size={24} className="animate-spin text-violet-500 mx-auto mb-2" />
                    <span className="text-slate-400 text-sm">正在加载账号列表...</span>
                  </td>
                </tr>
              ) : filtered.length === 0 ? (
                <tr>
                  <td colSpan={5} className="p-12 text-center text-slate-400 text-sm">
                    暂无账号，请点击右上角新增授权
                  </td>
                </tr>
              ) : filtered.map(acc => {
                const ok = acc.status.includes('有效') || acc.status.includes('正常');
                const busy = busyId === acc.id;
                return (
                  <tr key={acc.id} className="border-b border-slate-200/70 last:border-0 hover:bg-white/60 transition">
                    <td className="p-3.5 font-bold">
                      <div className="flex items-center gap-2">
                        <i className={`${platformIconClass(acc.platform)} text-base`}></i>
                        <span>{acc.platform}</span>
                      </div>
                    </td>
                    <td className="p-3.5 font-medium">{acc.account_name}</td>
                    <td className="p-3.5">
                      <span className={`inline-flex items-center px-2 py-1 rounded text-xs font-bold border ${
                        ok ? 'bg-emerald-50 text-emerald-700 border-emerald-200' : 'bg-rose-50 text-rose-700 border-rose-200'
                      }`}>
                        {ok ? <CheckCircle2 size={12} className="mr-1" /> : <AlertCircle size={12} className="mr-1" />}
                        {acc.status}
                      </span>
                    </td>
                    <td className="p-3.5 text-slate-400 font-mono text-xs">{String(acc.id).slice(0, 16)}...</td>
                    <td className="p-3.5 text-right">
                      <div className="inline-flex items-center gap-1">
                        <PublishAccountWorksButton
                          accountReady={ok}
                          busy={viewingWorksId === acc.id}
                          desktopRuntimeDetected={desktopRuntimeDetected}
                          desktopCapabilityChecked={desktopCapabilityChecked}
                          desktopViewWorksAvailable={desktopViewWorksAvailable}
                          localHostBrowserAvailable={localHostBrowserAvailable}
                          onClick={() => void handleViewWorks(acc.id)}
                        />
                        <button
                          onClick={() => void openReauthModal(acc)}
                          disabled={busy}
                          title="重新扫码授权"
                          className="p-1.5 rounded-lg text-slate-500 hover:text-violet-600 hover:bg-violet-50 transition disabled:opacity-40 disabled:cursor-not-allowed"
                        >
                          <Key size={16} />
                        </button>
                        <button
                          onClick={() => requestDelete(acc.id)}
                          disabled={busy}
                          title="删除账号"
                          className="p-1.5 rounded-lg text-slate-500 hover:text-rose-600 hover:bg-rose-50 transition disabled:opacity-40 disabled:cursor-not-allowed"
                        >
                          {busy ? <Loader2 size={16} className="animate-spin" /> : <Trash2 size={16} />}
                        </button>
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>

        {accounts.length > 0 && (
          <div className="flex justify-end mt-4">
            <button
              onClick={requestClearAll}
              className="text-rose-500 hover:text-rose-700 text-xs font-bold px-3 py-1.5 rounded-lg hover:bg-rose-50 transition flex items-center"
            >
              <RefreshCw size={12} className="mr-1.5" />
              清空全部账号
            </button>
          </div>
        )}
      </div>

      {/* Login modal */}
      {modalOpen && (
        <ModalPortal>
          {/* A live login session may only be cancelled through an explicit action button. */}
          <div
            className="fixed inset-0 z-[100] bg-black/40 backdrop-blur-sm flex items-center justify-center p-4"
          >
            <div
              className="w-full max-w-md bg-white/95 backdrop-blur-xl rounded-[2rem] shadow-2xl border border-white/50 overflow-hidden flex flex-col"
              onClick={e => e.stopPropagation()}
            >
            <div className="px-7 py-5 border-b border-slate-200/70 flex items-center">
              <h3 className="text-base font-bold text-slate-800 flex items-center">
                {modalMode === 'create'
                  ? <><Plus size={18} className="mr-2 text-violet-500" /> 新增账号授权</>
                  : <><Key size={18} className="mr-2 text-violet-500" /> 重新授权账号</>}
              </h3>
            </div>

            <div className="p-7 flex flex-col gap-5">
              {sessionStage === 'idle' && (
                <>
                  {modalMode === 'create' && (
                    <div className="flex flex-col gap-2">
                      <label className="text-xs font-bold text-slate-500">选择平台</label>
                      <select
                        value={selectedPlatform}
                        onChange={e => setSelectedPlatform(e.target.value)}
                        disabled={sessionLoading}
                        className="w-full bg-white border border-slate-200 rounded-lg px-3 py-2.5 text-sm font-bold text-slate-800 outline-none focus:border-violet-400 focus:ring-2 focus:ring-violet-100 appearance-none cursor-pointer pr-8 transition"
                        style={{
                          backgroundImage: "url(\"data:image/svg+xml;charset=UTF-8,%3csvg xmlns='http://www.w3.org/2000/svg' fill='none' viewBox='0 0 24 24' stroke='%2394a3b8' stroke-width='2'%3e%3cpath stroke-linecap='round' stroke-linejoin='round' d='M19 9l-7 7-7-7'/%3e%3c/svg%3e\")",
                          backgroundRepeat: 'no-repeat',
                          backgroundPosition: 'right 10px center',
                          backgroundSize: '16px',
                        }}
                      >
                        {platforms.map(p => <option key={p.key} value={p.name}>{p.name}</option>)}
                      </select>
                    </div>
                  )}

                  <div className="flex flex-col gap-2">
                    <label className="text-xs font-bold text-slate-500">
                      {modalMode === 'create' ? '本地备注名' : '账号名称'}
                    </label>
                    <input
                      type="text"
                      value={accountName}
                      onChange={e => setAccountName(e.target.value)}
                      disabled={modalMode === 'reauth' || sessionLoading}
                      placeholder="例如：主账号01"
                      className="w-full bg-white border border-slate-200 rounded-lg px-3 py-2.5 text-sm text-slate-800 outline-none focus:border-violet-400 focus:ring-2 focus:ring-violet-100 disabled:bg-slate-50 disabled:text-slate-500 transition"
                    />
                  </div>

                  {isServerWebQrFlow ? (
                    <div className="rounded-xl border border-amber-200 bg-amber-50/85 px-3.5 py-3 text-[11px] leading-relaxed text-amber-800 space-y-2.5">
                      <div className="font-bold flex items-center gap-1.5 text-amber-900">
                        <AlertCircle size={14} className="shrink-0 text-amber-600" />
                        <span>云服务器固定 IP 扫码与多账号风控提示</span>
                      </div>
                      <p className="text-amber-800/95">
                        当前为线上网页端，将通过<span className="font-bold">服务器固定 IP</span>向 {selectedPlatform} 获取登录态：个人独享自用一般影响不大（若触发异地安全验证需改用桌面版）；若<span className="font-bold">对外运营或多人共用，多用户使用同一服务器 IP 获取与校验 Cookie 极易触发平台关联风控或掉线</span>，且网页端不支持自动发布，建议下载 PC 桌面版在各自本机网络扫码与发布。
                      </p>
                      {desktopDownloadLinks.length > 0 && (
                        <div className="flex flex-wrap gap-2 pt-0.5">
                          {desktopDownloadLinks.map(link => (
                            <a
                              key={`idle-${link.label}:${link.url}`}
                              href={link.url}
                              target="_blank"
                              rel="noreferrer"
                              download
                              className="inline-flex items-center gap-1 rounded-lg border border-amber-300 bg-white px-2.5 py-1 text-[11px] font-bold text-amber-800 transition hover:border-amber-400 hover:bg-amber-100"
                            >
                              <Download size={12} />
                              {link.label}
                            </a>
                          ))}
                        </div>
                      )}
                      <label className="flex items-start gap-2 pt-1 border-t border-amber-200/70 cursor-pointer select-none font-bold text-amber-900">
                        <input
                          type="checkbox"
                          checked={serverIpRiskConfirmed}
                          onChange={e => setServerIpRiskConfirmed(e.target.checked)}
                          disabled={sessionLoading}
                          className="mt-0.5 h-3.5 w-3.5 rounded border-amber-400 text-violet-600 focus:ring-violet-400"
                        />
                        <span>我已知晓服务器固定 IP 与多用户共用 Cookie 风险，仍继续网页端扫码</span>
                      </label>
                    </div>
                  ) : (
                    <div className="rounded-lg border border-violet-100 bg-violet-50 px-3 py-2.5 text-[11px] leading-relaxed text-violet-700">
                      {isEmbeddedPublishScanPlatform(selectedPlatform)
                        ? (desktopLocalQrAvailable
                            ? `${selectedPlatform} 将通过本机网络获取二维码，二维码仍在本弹窗中显示，可减少异地登录验证。`
                            : localHostBrowserAvailable
                            ? `${selectedPlatform} 将调用当前电脑本机浏览器与本机网络扫码授权，遇安全验证自动弹窗接力，避免异地风控。`
                            : modalMode === 'reauth'
                            ? `${selectedPlatform} 支持嵌入扫码，将在本弹窗内显示二维码并更新账号登录状态。`
                            : `${selectedPlatform} 支持嵌入扫码，将在本弹窗内显示二维码，扫码后自动写入账号并校验状态。`)
                        : '当前平台仍走外部浏览器流程，点击开始后会打开浏览器窗口完成扫码。'}
                    </div>
                  )}

                  <div className="flex justify-end gap-2 mt-2">
                    <button
                      onClick={() => void closeModal()}
                      disabled={sessionLoading}
                      className="px-4 py-2.5 rounded-xl font-bold text-xs text-slate-500 hover:bg-slate-100 transition disabled:cursor-not-allowed disabled:opacity-50"
                    >
                      取消
                    </button>
                    <button
                      onClick={() => void startLoginSession()}
                      disabled={
                        sessionLoading
                        || (modalMode === 'create' && !accountName.trim())
                        || (isServerWebQrFlow && !serverIpRiskConfirmed)
                      }
                      className="px-5 py-2.5 rounded-xl font-bold text-xs text-white bg-gradient-to-br from-violet-500 to-indigo-600 hover:opacity-90 shadow-sm transition flex items-center disabled:opacity-50"
                    >
                      {sessionLoading ? <Loader2 size={14} className="animate-spin mr-1.5" /> : (
                        isEmbeddedPublishScanPlatform(selectedPlatform)
                          ? <QrCode size={14} className="mr-1.5" />
                          : <ExternalLink size={14} className="mr-1.5" />
                      )}
                      {isEmbeddedPublishScanPlatform(selectedPlatform)
                          ? '获取授权二维码'
                          : '在浏览器中开始'}
                    </button>
                  </div>
                </>
              )}

              {sessionStage === 'success' && (
                <div className="flex flex-col items-center py-6 text-emerald-500">
                  <CheckCircle2 size={56} className="mb-3" />
                  <p className="font-bold text-base text-slate-800">授权成功</p>
                  <p className="text-xs text-slate-500 mt-1">即将关闭...</p>
                </div>
              )}

              {sessionStage === 'processing' && (
                <div className="flex flex-col items-center py-10 text-violet-500">
                  <div className="mb-4 flex h-16 w-16 items-center justify-center rounded-2xl border border-violet-100 bg-violet-50">
                    <Loader2 size={30} className="animate-spin" />
                  </div>
                  <p className="font-bold text-base text-slate-800">
                    {isVisibleBrowserLogin ? '请在本机浏览器中完成验证' : '正在保存授权'}
                  </p>
                  <p className="mt-2 max-w-xs text-center text-xs leading-5 text-slate-500">
                    {sessionMessage || (isVisibleBrowserLogin
                      ? '请在浏览器中完成平台要求的安全验证，授权成功后会自动返回。'
                      : '已确认登录，正在保存并校验账号状态...')}
                  </p>
                  {isVisibleBrowserLogin && (
                    <button
                      onClick={() => void closeModal()}
                      className="mt-5 px-4 py-2 rounded-xl font-bold text-xs text-slate-500 hover:bg-slate-100 transition"
                    >
                      取消本机登录
                    </button>
                  )}
                </div>
              )}

              {sessionStage === 'preparing' && (
                <div className="flex flex-col items-center py-8 text-violet-500">
                  <div className="mb-4 flex h-16 w-16 items-center justify-center rounded-2xl border border-violet-100 bg-violet-50">
                    <Loader2 size={30} className="animate-spin" />
                  </div>
                  <p className="font-bold text-base text-slate-800">正在准备二维码</p>
                  <p className="mt-2 max-w-xs text-center text-xs leading-5 text-slate-500">
                    {sessionMessage || '正在连接平台登录页，请稍候...'}
                  </p>
                  <div className="mt-5 flex flex-wrap justify-center gap-2">
                    <button
                      onClick={() => void closeModal()}
                      className="px-4 py-2 rounded-xl font-bold text-xs text-slate-500 hover:bg-slate-100 transition"
                    >
                      取消并返回
                    </button>
                  </div>
                </div>
              )}

              {sessionStage === 'desktop_required' && (
                <div className="flex flex-col items-center py-5 text-amber-500">
                  <AlertCircle size={56} className="mb-3" />
                  <p className="font-bold text-base text-slate-800">当前账号需要安全验证</p>
                  <p className="mt-2 max-w-xs text-center text-xs leading-5 text-slate-500">
                    {sessionMessage || '当前账号需要安全验证，请下载并使用桌面版完成授权。'}
                  </p>
                  <div className="mt-5 flex flex-wrap justify-center gap-2">
                    <button
                      onClick={() => void closeModal()}
                      className="px-4 py-2 rounded-xl font-bold text-xs text-slate-500 hover:bg-slate-100 transition"
                    >
                      关闭
                    </button>
                    {desktopLocalQrActive ? (
                      <button
                        onClick={() => void revealDesktopBrowserForVerification()}
                        disabled={desktopRevealLoading || desktopRevealRequested || !desktopLocalLoginState?.can_reveal}
                        className="px-4 py-2 rounded-xl font-bold text-xs text-white bg-gradient-to-br from-violet-500 to-indigo-600 hover:opacity-90 transition flex items-center disabled:opacity-50"
                      >
                        {desktopRevealLoading || desktopRevealRequested
                          ? <Loader2 size={14} className="animate-spin mr-1.5" />
                          : <ExternalLink size={14} className="mr-1.5" />}
                        {desktopRevealRequested ? '正在打开验证窗口' : '在本机浏览器中继续验证'}
                      </button>
                    ) : desktopLoginAvailable && session ? (
                      <button
                        onClick={() => void startDesktopBrowserLogin(session, true)}
                        disabled={desktopLoginLoading}
                        className="px-4 py-2 rounded-xl font-bold text-xs text-white bg-gradient-to-br from-violet-500 to-indigo-600 hover:opacity-90 transition flex items-center disabled:opacity-50"
                      >
                        {desktopLoginLoading
                          ? <Loader2 size={14} className="animate-spin mr-1.5" />
                          : <ExternalLink size={14} className="mr-1.5" />}
                        在本机浏览器中继续
                      </button>
                    ) : localHostBrowserAvailable && session ? (
                      <button
                        onClick={async () => {
                          setDesktopRevealLoading(true);
                          try {
                            const opened = await openPublishAccountLoginSessionInBrowser(session.session_id);
                            localBrowserLoginSessionIdsRef.current.add(session.session_id);
                            setSession(curr => curr ? {
                              ...curr,
                              status: 'browser_visible',
                              message: opened.message || '已在本机桌面弹出验证窗口，请在浏览器中完成验证。',
                              qr_image_data_url: '',
                            } : curr);
                            startPolling(session.session_id, session.poll_interval_ms || 2000);
                          } catch (error: any) {
                            showError(`打开本机验证窗口失败: ${error?.message || '请稍后重试'}`);
                          } finally {
                            setDesktopRevealLoading(false);
                          }
                        }}
                        disabled={desktopRevealLoading}
                        className="px-4 py-2 rounded-xl font-bold text-xs text-white bg-gradient-to-br from-violet-500 to-indigo-600 hover:opacity-90 transition flex items-center disabled:opacity-50"
                      >
                        {desktopRevealLoading
                          ? <Loader2 size={14} className="animate-spin mr-1.5" />
                          : <ExternalLink size={14} className="mr-1.5" />}
                        在本机浏览器中继续验证
                      </button>
                    ) : desktopDownloadLinks.map(link => (
                      <a
                        key={`${link.label}:${link.url}`}
                        href={link.url}
                        target="_blank"
                        rel="noreferrer"
                        download
                        className="px-4 py-2 rounded-xl font-bold text-xs text-white bg-gradient-to-br from-violet-500 to-indigo-600 hover:opacity-90 transition flex items-center"
                      >
                        <Download size={14} className="mr-1.5" />
                        {link.label}
                      </a>
                    ))}
                  </div>
                </div>
              )}

              {sessionStage === 'failed' && (
                <div className="flex flex-col items-center py-4 text-rose-500">
                  <AlertCircle size={56} className="mb-3" />
                  <p className="font-bold text-base text-slate-800 mb-3">
                    {effectiveLoginStatus === 'expired' ? '二维码已过期' : effectiveLoginStatus === 'cancelled' ? '已取消授权' : '授权失败'}
                  </p>
                  {sessionMessage && <p className="text-xs text-slate-500 mb-4 text-center max-w-xs">{sessionMessage}</p>}
                  <div className="flex flex-wrap justify-center gap-2">
                    <button
                      onClick={() => void closeModal()}
                      className="px-4 py-2 rounded-xl font-bold text-xs text-slate-500 hover:bg-slate-100 transition"
                    >
                      关闭
                    </button>
                    <button
                      onClick={() => void closeModal(true)}
                      className="px-4 py-2 rounded-xl font-bold text-xs text-white bg-gradient-to-br from-violet-500 to-indigo-600 hover:opacity-90 transition"
                    >
                      重新获取
                    </button>
                  </div>
                </div>
              )}

              {sessionStage === 'qr' && session && (
                <div className="flex flex-col items-center">
                  <p className="font-bold text-sm text-slate-700 mb-4">{qrTitle}</p>
                  <div className="bg-white p-3 rounded-2xl border border-slate-200 mb-4 relative">
                    {qrImageDataUrl ? (
                      <img src={qrImageDataUrl} alt="QR Code" className="w-48 h-48" />
                    ) : (
                      <div className="w-48 h-48 bg-slate-100 rounded-xl flex items-center justify-center">
                        <Loader2 size={28} className="animate-spin text-violet-500" />
                      </div>
                    )}
                  </div>
                  {sessionMessage && <p className="text-xs text-slate-500 mb-4">{sessionMessage}</p>}
                  <div className="flex flex-wrap justify-center gap-2">
                    <button
                      onClick={() => void closeModal()}
                      className="px-4 py-2 rounded-xl font-bold text-xs text-slate-500 hover:bg-slate-100 transition"
                    >
                      取消并返回
                    </button>
                  </div>
                </div>
              )}
            </div>
            </div>
          </div>
        </ModalPortal>
      )}

      <ConfirmDialogB
        open={pendingDeleteId !== null}
        title="删除账号"
        description="删除后该账号的扫码授权和 Cookie 都会被清除，发布功能需要重新扫码。确认删除吗？"
        confirmLabel="删除"
        tone="danger"
        onConfirm={confirmDelete}
        onCancel={() => setPendingDeleteId(null)}
      />

      <ConfirmDialogB
        open={pendingClearAll}
        title="清空全部账号"
        description={
          <>
            将清空 <span className="font-bold text-slate-700">{accounts.length}</span> 个已绑定账号及其 Cookie。
            <br />
            该操作不可恢复，确认继续？
          </>
        }
        confirmLabel="全部清空"
        tone="danger"
        onConfirm={confirmClearAll}
        onCancel={() => setPendingClearAll(false)}
      />
    </div>
  );
}
