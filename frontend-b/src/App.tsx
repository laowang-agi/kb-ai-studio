import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Routes, Route, Navigate, useLocation } from 'react-router-dom';

import TopBar from './components/layout/TopBarB';
import HeroTitle from './components/common/HeroTitleB';
import LegalAcceptanceGate from './features/auth/LegalAcceptanceGate';
import SensitiveConsentGate from './features/auth/SensitiveConsentGate';
import BackendDisconnectModal from './features/backend/BackendDisconnectModal';
import { BACKEND_CONNECTION_RESTORED_EVENT } from './features/backend/BackendHealthContext';
import ComplianceNotice, { getComplianceNoticeForPath } from './features/compliance/ComplianceNotice';
import { useToast } from './features/feedback/ToastContext';
import { clearAuthSession, getMe, logout, type AuthUser } from './api/auth';
import {
  AUTH_INVALID_EVENT,
  LEGAL_ACCEPTANCE_REQUIRED_EVENT,
  SENSITIVE_CONSENT_REQUIRED_EVENT,
  setApiUserId,
} from './api/client';
import MobileSessionCheck from './mobile/MobileSessionCheck';
import { useMobileLayout } from './mobile/useMobileLayout';
import { clearUser } from './features/tasks/mobileRecoveryContext';


const MobileWorkspace = React.lazy(() => import('./mobile/MobileWorkspace'));
const AuthB = React.lazy(() => import('./pages/AuthB'));
const ProductReleaseCoordinator = React.lazy(() => import('./features/updates/ProductReleaseCoordinator'));
const HomeB = React.lazy(() => import('./pages/HomeB'));
const CreationB = React.lazy(() => import('./pages/CreationB'));
const DigitalHumanB = React.lazy(() => import('./pages/DigitalHumanB'));
const VoiceCloneB = React.lazy(() => import('./pages/VoiceCloneB'));
const SettingsB = React.lazy(() => import('./pages/SettingsB'));
const WorksManagement = React.lazy(() => import('./pages/WorksManagement'));
const Updates = React.lazy(() => import('./pages/Updates'));
const DesktopDownloads = React.lazy(() => import('./pages/DesktopDownloads'));
const AdminB = React.lazy(() => import('./pages/AdminB'));
const LegalB = React.lazy(() => import('./pages/LegalB'));
const LOCAL_WORKSPACE_USER_ID = 'default_user';

// This wrapper handles the global workflow step state since it spans across routes
export default function App() {
  const [workflowStep, setWorkflowStep] = useState(1);
  const [authRequired, setAuthRequired] = useState(() => shouldRequireAuth());
  const [authChecked, setAuthChecked] = useState(!authRequired);
  const [authCheckFailed, setAuthCheckFailed] = useState(false);
  const [authUser, setAuthUser] = useState<AuthUser | null>(
    () => authRequired ? null : createLocalWorkspaceUser(),
  );
  const [localIdentityReady, setLocalIdentityReady] = useState(authRequired);
  const authUserIdRef = useRef('');
  const [legalAcceptanceForced, setLegalAcceptanceForced] = useState(false);
  const [sensitiveConsentOpen, setSensitiveConsentOpen] = useState(false);
  const [releaseDialogOpen, setReleaseDialogOpen] = useState(false);
  const isMobileLayout = useMobileLayout();
  const toast = useToast();
  const location = useLocation();
  const isLegalPage = location.pathname.startsWith('/legal');
  const isUpdatesPage = location.pathname === '/updates' || location.pathname.startsWith('/updates/');
  const isDownloadsPage = location.pathname === '/download' || location.pathname.startsWith('/download/');
  const isPublicReadOnlyPage = isLegalPage || isUpdatesPage || isDownloadsPage;
  const authPending = authRequired && !authChecked && !isPublicReadOnlyPage;
  const authCheckNetworkError = authRequired && authChecked && authCheckFailed && !isPublicReadOnlyPage;
  const authLocked = authRequired && authChecked && !authCheckFailed && !authUser && !isPublicReadOnlyPage;
  const legalAcceptanceRequired = authChecked
    && !!authUser
    && (legalAcceptanceForced || !!authUser.legal_acceptance_required)
    && !isPublicReadOnlyPage;
  const canEnterWorkspace = !authRequired || (!!authUser && !legalAcceptanceRequired);
  const workspaceBlocked = authPending
    || authCheckNetworkError
    || (!isMobileLayout && authLocked)
    || legalAcceptanceRequired
    || sensitiveConsentOpen
    || (!isMobileLayout && releaseDialogOpen);
  const mainRef = useRef<HTMLElement | null>(null);
  const workspaceRef = useRef<HTMLDivElement | null>(null);
  const isSettingsPage = location.pathname.startsWith('/settings');
  const isAdminPage = location.pathname.startsWith('/admin');
  const shouldShowHeroTitle = location.pathname !== '/' && location.pathname !== '/home' && !isUpdatesPage && !isLegalPage;
  const complianceNotice = authUser ? getComplianceNoticeForPath(location.pathname) : null;
  const protectedElement = (element: React.ReactElement) => {
    if (authPending) return null;
    return canEnterWorkspace ? element : <Navigate to="/home" replace />;
  };
  const adminElement = () => {
    if (authPending) return null;
    return canEnterWorkspace && authUser?.role === 'admin'
      ? <AdminB currentUser={authUser} />
      : <Navigate to="/home" replace />;
  };

  useEffect(() => {
    mainRef.current?.scrollTo({ top: 0, left: 0 });
  }, [location.pathname]);

  useEffect(() => {
    authUserIdRef.current = currentAuthUserId(authUser);
  }, [authUser]);

  const localIdentityRequestRef = useRef(0);
  const syncLocalIdentity = useCallback(async () => {
    if (authRequired) {
      setLocalIdentityReady(true);
      return;
    }

    const requestId = ++localIdentityRequestRef.current;
    try {
      // APP_AUTH_REQUIRED=false may still receive a valid HttpOnly session
      // cookie. Resolve it before mounting user-scoped mobile pages so their
      // recovery key and the backend's effective identity cannot diverge.
      const response = await getMe({ timeoutMs: 5000 });
      if (requestId !== localIdentityRequestRef.current) return;
      if (response.auth_required === true && !response.authenticated) {
        setApiUserId('');
        authUserIdRef.current = '';
        clearAuthSession();
        setAuthUser(null);
        setLegalAcceptanceForced(false);
        setAuthRequired(true);
        return;
      }
      const resolvedUser = response.authenticated && response.user
        ? response.user
        : createLocalWorkspaceUser();
      const userId = currentAuthUserId(resolvedUser) || LOCAL_WORKSPACE_USER_ID;
      setApiUserId(userId);
      authUserIdRef.current = userId;
      setAuthUser(resolvedUser);
      setLegalAcceptanceForced(!!resolvedUser.legal_acceptance_required);
    } catch {
      if (requestId !== localIdentityRequestRef.current) return;
      const fallbackUser = createLocalWorkspaceUser();
      setApiUserId(LOCAL_WORKSPACE_USER_ID);
      authUserIdRef.current = LOCAL_WORKSPACE_USER_ID;
      setAuthUser(fallbackUser);
      setLegalAcceptanceForced(false);
    } finally {
      if (requestId === localIdentityRequestRef.current) {
        setAuthChecked(true);
        setAuthCheckFailed(false);
        setLocalIdentityReady(true);
      }
    }
  }, [authRequired]);

  useEffect(() => {
    void syncLocalIdentity();
    return () => {
      localIdentityRequestRef.current += 1;
    };
  }, [syncLocalIdentity]);

  const authCheckRequestRef = useRef(0);
  const checkAuthSession = useCallback(async () => {
    if (!authRequired) {
      setAuthChecked(true);
      setAuthCheckFailed(false);
      return;
    }
    const requestId = ++authCheckRequestRef.current;
    setAuthChecked(false);
    setAuthCheckFailed(false);
    try {
      const response = await getMe();
      if (requestId !== authCheckRequestRef.current) return;
      if (response.authenticated && response.user) {
        authUserIdRef.current = currentAuthUserId(response.user);
        setAuthUser(response.user);
        setLegalAcceptanceForced(false);
      } else if (response.auth_required === false) {
        const fallbackUser = createLocalWorkspaceUser();
        setApiUserId(LOCAL_WORKSPACE_USER_ID);
        authUserIdRef.current = LOCAL_WORKSPACE_USER_ID;
        setAuthUser(fallbackUser);
        setLegalAcceptanceForced(false);
        setLocalIdentityReady(true);
        setAuthRequired(false);
      } else {
        const previousUserId = authUserIdRef.current.trim();
        if (previousUserId) clearUser(previousUserId);
        authUserIdRef.current = '';
        clearAuthSession();
        setAuthUser(null);
        setLegalAcceptanceForced(false);
      }
    } catch {
      if (requestId !== authCheckRequestRef.current) return;
      // A network failure is not proof that the cookie/session is invalid.
      // Keep local identity untouched and let the user explicitly retry.
      setAuthCheckFailed(true);
    } finally {
      if (requestId === authCheckRequestRef.current) setAuthChecked(true);
    }
  }, [authRequired]);

  useEffect(() => {
    void checkAuthSession();
    return () => {
      authCheckRequestRef.current += 1;
    };
  }, [checkAuthSession]);

  useEffect(() => {
    const handleAuthInvalid = () => {
      const currentUserId = authUserIdRef.current.trim();
      if (currentUserId && currentUserId !== LOCAL_WORKSPACE_USER_ID) clearUser(currentUserId);
      setApiUserId('');
      authUserIdRef.current = '';
      clearAuthSession();
      setAuthRequired(true);
      setAuthUser(null);
      setAuthCheckFailed(false);
      setLegalAcceptanceForced(false);
      setAuthChecked(true);
      setLocalIdentityReady(true);
    };
    window.addEventListener(AUTH_INVALID_EVENT, handleAuthInvalid);
    return () => window.removeEventListener(AUTH_INVALID_EVENT, handleAuthInvalid);
  }, []);

  useEffect(() => {
    const handleLegalAcceptanceRequired = () => {
      setLegalAcceptanceForced(true);
      void getMe().then((response) => {
        if (response.authenticated && response.user) setAuthUser(response.user);
      }).catch(() => {
        // The legal gate will surface a retryable error if the status request also fails.
      });
    };
    window.addEventListener(LEGAL_ACCEPTANCE_REQUIRED_EVENT, handleLegalAcceptanceRequired);
    return () => window.removeEventListener(LEGAL_ACCEPTANCE_REQUIRED_EVENT, handleLegalAcceptanceRequired);
  }, []);

  useEffect(() => {
    const handleSensitiveConsentRequired = () => {
      setSensitiveConsentOpen(true);
    };
    window.addEventListener(SENSITIVE_CONSENT_REQUIRED_EVENT, handleSensitiveConsentRequired);
    return () => window.removeEventListener(SENSITIVE_CONSENT_REQUIRED_EVENT, handleSensitiveConsentRequired);
  }, []);

  useEffect(() => {
    const handleConnectionRestored = () => {
      toast.showInfo('连接已恢复，正在同步最新状态。');
      if (!authRequired) void syncLocalIdentity();
    };
    window.addEventListener(BACKEND_CONNECTION_RESTORED_EVENT, handleConnectionRestored);
    return () => window.removeEventListener(BACKEND_CONNECTION_RESTORED_EVENT, handleConnectionRestored);
  }, [authRequired, syncLocalIdentity, toast]);

  useEffect(() => {
    const workspace = workspaceRef.current;
    if (!workspace) return;
    if (workspaceBlocked) {
      workspace.setAttribute('inert', '');
      workspace.setAttribute('aria-hidden', 'true');
    } else {
      workspace.removeAttribute('inert');
      workspace.removeAttribute('aria-hidden');
    }
    return () => {
      workspace.removeAttribute('inert');
      workspace.removeAttribute('aria-hidden');
    };
  }, [workspaceBlocked]);

  const handleAuthenticated = (user: AuthUser) => {
    authUserIdRef.current = currentAuthUserId(user);
    setAuthUser(user);
    setAuthChecked(true);
    setAuthCheckFailed(false);
    setLegalAcceptanceForced(!!user.legal_acceptance_required);
  };

  const handleLogout = async () => {
    if (!authRequired) {
      try {
        if (authUser?.role !== 'local') await logout();
      } catch {
        // The local fallback remains usable while the backend reconnects.
      } finally {
        setApiUserId(LOCAL_WORKSPACE_USER_ID);
        authUserIdRef.current = LOCAL_WORKSPACE_USER_ID;
        setAuthUser(createLocalWorkspaceUser());
        setSensitiveConsentOpen(false);
      }
      return;
    }
    const currentUserId = authUserIdRef.current.trim();
    try {
      await logout();
    } catch {
      // The client clears its local session in logout's finally block even if the server is unavailable.
    } finally {
      if (currentUserId) clearUser(currentUserId);
      authUserIdRef.current = '';
      setAuthUser(null);
      setAuthCheckFailed(false);
      setLegalAcceptanceForced(false);
      setSensitiveConsentOpen(false);
    }
  };

  const handleLegalAccepted = async () => {
    const response = await getMe();
    if (!response.authenticated || !response.user) {
      const previousUserId = authUserIdRef.current.trim();
      if (previousUserId) clearUser(previousUserId);
      authUserIdRef.current = '';
      clearAuthSession();
      setAuthUser(null);
      setAuthCheckFailed(false);
      setLegalAcceptanceForced(false);
      return;
    }
    authUserIdRef.current = currentAuthUserId(response.user);
    setAuthUser(response.user);
    setLegalAcceptanceForced(false);
  };

  if (!localIdentityReady) {
    return <MobileWorkspaceFallback />;
  }

  if (isMobileLayout) {
    return (
      <div
        data-mobile-root="true"
        className="relative flex h-[100dvh] min-h-[100svh] w-full flex-col overflow-hidden bg-[#f8fafc] text-slate-900"
      >
        <div ref={workspaceRef} className="relative flex min-h-0 flex-1 flex-col">
          <BackendDisconnectModal />
          <React.Suspense fallback={<MobileWorkspaceFallback />}>
            <MobileWorkspace
              key={currentAuthUserId(authUser) || 'anonymous'}
              authUser={authUser}
              onAuthenticated={handleAuthenticated}
              onLogout={handleLogout}
            />
          </React.Suspense>
          <ComplianceNotice
            userId={authUser?.user_id || authUser?.id || ''}
            config={legalAcceptanceRequired ? null : complianceNotice}
          />
        </div>

        {authPending && (
          <MobileSessionCheck state="checking" onRetry={() => void checkAuthSession()} />
        )}
        {authCheckNetworkError && (
          <MobileSessionCheck state="network_error" onRetry={() => void checkAuthSession()} />
        )}
        {legalAcceptanceRequired && (
          <BlockingDialog
            labelledBy="legal-acceptance-title"
            describedBy="legal-acceptance-description"
          >
            <LegalAcceptanceGate onAccepted={handleLegalAccepted} onLogout={handleLogout} />
          </BlockingDialog>
        )}
        {sensitiveConsentOpen && authUser && !legalAcceptanceRequired && (
          <BlockingDialog
            labelledBy="sensitive-consent-title"
            describedBy="sensitive-consent-description"
            onDismiss={() => setSensitiveConsentOpen(false)}
          >
            <SensitiveConsentGate
              onAccepted={() => setSensitiveConsentOpen(false)}
              onDismiss={() => setSensitiveConsentOpen(false)}
            />
          </BlockingDialog>
        )}
      </div>
    );
  }

  const animationStyles = `
    @keyframes fadeInUp {
      0% { opacity: 0; transform: translateY(30px) scale(0.97); filter: blur(10px); }
      100% { opacity: 1; transform: translateY(0) scale(1); filter: blur(0); }
    }
    @keyframes float {
      0%, 100% { transform: translateY(0); }
      50% { transform: translateY(-24px); } 
    }
    @keyframes progress-fill {
      0% { width: 0%; }
      100% { width: 100%; }
    }
    @keyframes spin-slow {
      from { transform: rotate(0deg); }
      to { transform: rotate(360deg); }
    }
    @keyframes spin-reverse-slow {
      from { transform: rotate(360deg); }
      to { transform: rotate(0deg); }
    }
    @keyframes dashFlow {
      to { stroke-dashoffset: -40; }
    }
    .animate-fade-in-up {
      animation: fadeInUp 0.6s cubic-bezier(0.16, 1, 0.3, 1) forwards;
    }
    .animate-float {
      animation: float 6s ease-in-out infinite;
    }
    .animate-progress-fill {
      animation: progress-fill 3s linear infinite;
    }
    .animate-spin-slow {
      animation: spin-slow 10s linear infinite;
    }
    .animate-spin-reverse-slow {
      animation: spin-reverse-slow 14s linear infinite;
    }
    .animate-dash-flow {
      stroke-dasharray: 10 10;
      animation: dashFlow 1s linear infinite;
    }
    .scrollbar-hide::-webkit-scrollbar {
        display: none;
    }
    .scrollbar-hide {
        -ms-overflow-style: none;
        scrollbar-width: none;
    }
    .glass-card {
      background: rgba(255, 255, 255, 0.7);
      backdrop-filter: blur(24px);
      -webkit-backdrop-filter: blur(24px);
      border: 1px solid rgba(255, 255, 255, 0.8);
      box-shadow: 0 8px 32px rgba(31, 38, 135, 0.05);
    }
    .glass-input {
      background: rgba(255, 255, 255, 0.5);
      backdrop-filter: blur(12px);
      border: 1px solid rgba(255, 255, 255, 0.6);
    }
    .gradient-text {
      background: linear-gradient(135deg, #7c3aed 0%, #4f46e5 100%);
      -webkit-background-clip: text;
      -webkit-text-fill-color: transparent;
    }
    .gradient-bg {
      background: linear-gradient(135deg, #7c3aed 0%, #4f46e5 100%);
    }
    .gradient-hover:hover {
      box-shadow: 0 10px 25px -5px rgba(124, 58, 237, 0.4);
      transform: translateY(-2px);
    }
  `;

  return (
    <div className="flex flex-col h-screen w-full overflow-hidden text-slate-800 font-sans relative bg-slate-50 transition-colors duration-1000">
      <style>{animationStyles}</style>

      {/* Layer 0: 底层环境光晕 */}
      <div className="absolute top-[-10%] left-[-10%] w-[50%] h-[50%] bg-violet-300/30 rounded-full blur-[120px] pointer-events-none z-0"></div>
      <div className="absolute bottom-[-10%] right-[-10%] w-[50%] h-[50%] bg-blue-300/30 rounded-full blur-[120px] pointer-events-none z-0"></div>
      <div className="absolute top-[20%] right-[20%] w-[30%] h-[30%] bg-pink-200/20 rounded-full blur-[100px] pointer-events-none z-0"></div>

      <div ref={workspaceRef} className="relative flex min-h-0 flex-1 flex-col">
        <BackendDisconnectModal />
        <TopBar authUser={authUser} onLogout={authRequired ? handleLogout : undefined} />

        {/* 中心滚动区域 */}
        <main ref={mainRef} className="flex-1 overflow-y-auto scrollbar-hide relative flex flex-col items-center pb-20 transition-all duration-1000 z-30">
          {/* 动态大标题 */}
          {shouldShowHeroTitle && <HeroTitle />}

          {/* 前景视觉渲染区 */}
          <div className="relative z-40 w-full flex flex-col items-center px-6 md:px-10 mt-4">
            <div className={`${isAdminPage ? 'max-w-[1760px]' : 'max-w-[1400px]'} w-full relative flex-1 flex flex-col min-h-0`}>
              <div className={`${isSettingsPage ? '' : 'animate-fade-in-up'} w-full h-full flex flex-col`}>
                <React.Suspense fallback={<DesktopRouteFallback />}>
                  <Routes>
                    <Route path="/" element={<Navigate to="/home" replace />} />
                    <Route path="/home" element={<HomeB setWorkflowStep={setWorkflowStep} canLoadUserAssets={canEnterWorkspace} />} />
                    <Route path="/creation" element={protectedElement(<CreationB workflowStep={workflowStep} setWorkflowStep={setWorkflowStep} />)} />
                    <Route path="/create" element={<Navigate to={`/creation${location.search}`} replace />} />
                    <Route path="/avatars" element={protectedElement(<DigitalHumanB />)} />
                    <Route path="/avatars/new" element={protectedElement(<DigitalHumanB />)} />
                    <Route path="/digital-human" element={<Navigate to={`/avatars${location.search}`} replace />} />
                    <Route path="/voices" element={protectedElement(<VoiceCloneB />)} />
                    <Route path="/voices/new" element={protectedElement(<VoiceCloneB />)} />
                    <Route path="/voice-clone" element={<Navigate to={`/voices${location.search}`} replace />} />
                    <Route path="/works" element={protectedElement(<WorksManagement />)} />
                    <Route path="/works/:projectName" element={protectedElement(<WorksManagement />)} />
                    <Route path="/tasks" element={<HomeB setWorkflowStep={setWorkflowStep} canLoadUserAssets={canEnterWorkspace} />} />
                    <Route path="/tasks/:taskId" element={<HomeB setWorkflowStep={setWorkflowStep} canLoadUserAssets={canEnterWorkspace} />} />
                    <Route path="/task-logs" element={<Navigate to="/home" replace />} />
                    <Route path="/updates" element={<Updates />} />
                    <Route path="/download" element={<DesktopDownloads />} />
                    <Route path="/legal/:doc" element={<LegalB />} />
                    <Route path="/settings" element={protectedElement(<SettingsB />)} />
                    <Route path="/settings/*" element={protectedElement(<SettingsB />)} />
                    <Route path="/me" element={<HomeB setWorkflowStep={setWorkflowStep} canLoadUserAssets={canEnterWorkspace} />} />
                    <Route path="/me/sessions" element={protectedElement(<SettingsB />)} />
                    <Route path="/admin" element={adminElement()} />
                    <Route path="*" element={<Navigate to="/home" replace />} />
                  </Routes>
                </React.Suspense>
              </div>
            </div>
          </div>
        </main>
        <ComplianceNotice
          userId={authUser?.user_id || authUser?.id || ''}
          config={legalAcceptanceRequired ? null : complianceNotice}
        />
      </div>
      {(!(isUpdatesPage || isDownloadsPage) || !authRequired || !!authUser) ? (
        <React.Suspense fallback={null}>
          <ProductReleaseCoordinator onModalOpenChange={setReleaseDialogOpen} />
        </React.Suspense>
      ) : null}
      {authPending && (
        isMobileLayout
          ? <MobileSessionCheck state="checking" onRetry={() => void checkAuthSession()} />
          : (
            <div className="fixed inset-0 z-[9998] flex items-center justify-center bg-slate-950/45 px-4 py-6 backdrop-blur-sm" aria-busy="true">
              <div className="rounded-3xl border border-white/20 bg-slate-950/85 px-8 py-6 text-sm font-black text-white shadow-2xl shadow-slate-950/40" role="status" aria-live="polite">
                正在检查登录状态...
              </div>
            </div>
          )
      )}
      {authCheckNetworkError && (
        <MobileSessionCheck state="network_error" onRetry={() => void checkAuthSession()} />
      )}
      {authLocked && (
        <BlockingDialog
          labelledBy="auth-dialog-title"
          describedBy="auth-dialog-description"
        >
          <React.Suspense fallback={<DialogRouteFallback />}>
            <AuthB onAuthenticated={handleAuthenticated} presentation="modal" />
          </React.Suspense>
        </BlockingDialog>
      )}
      {legalAcceptanceRequired && (
        <BlockingDialog
          labelledBy="legal-acceptance-title"
          describedBy="legal-acceptance-description"
        >
          <LegalAcceptanceGate onAccepted={handleLegalAccepted} onLogout={handleLogout} />
        </BlockingDialog>
      )}
      {sensitiveConsentOpen && authUser && !legalAcceptanceRequired && (
        <BlockingDialog
          labelledBy="sensitive-consent-title"
          describedBy="sensitive-consent-description"
          onDismiss={() => setSensitiveConsentOpen(false)}
        >
          <SensitiveConsentGate
            onAccepted={() => setSensitiveConsentOpen(false)}
            onDismiss={() => setSensitiveConsentOpen(false)}
          />
        </BlockingDialog>
      )}
    </div>
  );
}

function MobileWorkspaceFallback() {
  return (
    <div
      className="flex min-h-[100dvh] flex-col items-center justify-center gap-3 bg-[#f8fafc] px-6 text-center"
      role="status"
      aria-live="polite"
    >
      <span className="h-7 w-7 animate-spin rounded-full border-[3px] border-violet-100 border-t-violet-600 motion-reduce:animate-none" />
      <p className="text-sm font-black text-slate-500">正在打开移动工作台...</p>
    </div>
  );
}

function DesktopRouteFallback() {
  return (
    <div
      className="flex min-h-[420px] w-full flex-col items-center justify-center gap-3 text-center"
      role="status"
      aria-live="polite"
    >
      <span className="h-7 w-7 animate-spin rounded-full border-[3px] border-violet-100 border-t-violet-600 motion-reduce:animate-none" />
      <p className="text-sm font-black text-slate-500">正在打开页面...</p>
    </div>
  );
}

function DialogRouteFallback() {
  return (
    <div className="mx-auto flex min-h-48 w-full max-w-[420px] flex-col items-center justify-center gap-3 rounded-3xl bg-white px-6 shadow-2xl">
      <span className="h-7 w-7 animate-spin rounded-full border-[3px] border-violet-100 border-t-violet-600 motion-reduce:animate-none" />
      <p className="text-sm font-black text-slate-500">正在打开...</p>
    </div>
  );
}

function BlockingDialog({
  labelledBy,
  describedBy,
  onDismiss,
  children,
}: {
  labelledBy: string;
  describedBy: string;
  onDismiss?: () => void;
  children: React.ReactNode;
}) {
  const dialogRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    const previousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const frameId = window.requestAnimationFrame(() => {
      const initial = dialog.querySelector<HTMLElement>('[data-dialog-initial-focus="true"], [data-auth-initial-focus="true"]');
      (initial || getDialogFocusableElements(dialog)[0] || dialog).focus();
    });
    return () => {
      window.cancelAnimationFrame(frameId);
      window.requestAnimationFrame(() => {
        if (previousFocus?.isConnected) previousFocus.focus();
      });
    };
  }, []);

  const handleKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    if (event.key === 'Escape' && onDismiss) {
      event.preventDefault();
      onDismiss();
      return;
    }
    if (event.key !== 'Tab') return;
    const dialog = dialogRef.current;
    if (!dialog) return;
    const focusable = getDialogFocusableElements(dialog);
    if (!focusable.length) {
      event.preventDefault();
      dialog.focus();
      return;
    }
    const first = focusable[0];
    const last = focusable[focusable.length - 1];
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault();
      first.focus();
    }
  };

  return (
    <div className="fixed inset-0 z-[9998] overflow-y-auto overscroll-contain bg-slate-950/35 p-2 backdrop-blur-sm sm:p-6">
      <div className="flex min-h-full items-start justify-center sm:items-center">
        <div
          ref={dialogRef}
          role="dialog"
          aria-modal="true"
          aria-labelledby={labelledBy}
          aria-describedby={describedBy}
          tabIndex={-1}
          onKeyDown={handleKeyDown}
          className="w-full outline-none"
        >
          {children}
        </div>
      </div>
    </div>
  );
}

function getDialogFocusableElements(container: HTMLElement) {
  const selector = [
    'a[href]',
    'button:not([disabled])',
    'input:not([disabled])',
    'select:not([disabled])',
    'textarea:not([disabled])',
    '[tabindex]:not([tabindex="-1"])',
  ].join(',');
  return Array.from(container.querySelectorAll<HTMLElement>(selector)).filter((element) => {
    return element.getAttribute('aria-hidden') !== 'true' && element.getClientRects().length > 0;
  });
}

function currentAuthUserId(user: AuthUser | null | undefined) {
  return String(user?.user_id || user?.id || '').trim();
}

function createLocalWorkspaceUser(): AuthUser {
  return {
    id: LOCAL_WORKSPACE_USER_ID,
    user_id: LOCAL_WORKSPACE_USER_ID,
    username: '本地工作区',
    role: 'local',
    status: 'local',
    expires_at: '',
    created_at: '',
    updated_at: '',
    last_login_at: '',
    legal_acceptance_required: false,
  };
}

function shouldRequireAuth() {
  const explicit = String(import.meta.env.VITE_AUTH_REQUIRED || '').trim().toLowerCase();
  if (['1', 'true', 'yes', 'on'].includes(explicit)) return true;
  const hostname = window.location.hostname;
  const isLocalHost = ['', 'localhost', '127.0.0.1'].includes(hostname);
  if (['0', 'false', 'no', 'off'].includes(explicit) && isLocalHost) return false;
  const deploymentMode = String(import.meta.env.VITE_DEPLOYMENT_MODE || 'local').trim().toLowerCase();
  if (deploymentMode && deploymentMode !== 'local') return true;
  return !isLocalHost;
}
