import { lazy, Suspense, type ReactNode } from 'react'
import { LoaderCircle } from 'lucide-react'
import {
  Navigate,
  Outlet,
  Route,
  Routes,
  useLocation,
  useNavigate,
  useSearchParams,
} from 'react-router-dom'

import type { AuthUser } from '../api/auth'
import { sanitizeLegalReturnTo } from '../features/auth/legalReturnTo'
import MobileAppShell from './MobileAppShell'
import { hasAuthenticatedMobileAccount } from './mobileAccountAccess'

const AuthB = lazy(() => import('../pages/AuthB'))
const LegalB = lazy(() => import('../pages/LegalB'))
const MobileAiTemplateCategories = lazy(() => import('./pages/MobileAiTemplateCategories'))
const MobileAiTemplateEditor = lazy(() => import('./pages/MobileAiTemplateEditor'))
const MobileAvatarLibrary = lazy(() => import('./pages/MobileAvatarLibrary'))
const MobileAvatarOnboarding = lazy(() => import('./pages/MobileAvatarOnboarding'))
const MobileCoverTemplateLibrary = lazy(() => import('./pages/MobileCoverTemplateLibrary'))
const MobileCreationStudio = lazy(() => import('./pages/MobileCreationStudio'))
const MobileDeviceSessions = lazy(() => import('./pages/MobileDeviceSessions'))
const MobileDownloads = lazy(() => import('./pages/MobileDownloads'))
const MobileHome = lazy(() => import('./pages/MobileHome'))
const MobileMaterialDetail = lazy(() => import('./pages/MobileMaterialDetail'))
const MobileMaterialLibraries = lazy(() => import('./pages/MobileMaterialLibraries'))
const MobileModelConfigSummary = lazy(() => import('./pages/MobileModelConfigSummary'))
const MobilePrivacySecurity = lazy(() => import('./pages/MobilePrivacySecurity'))
const MobileProfile = lazy(() => import('./pages/MobileProfile'))
const MobilePublishAccounts = lazy(() => import('./pages/MobilePublishAccounts'))
const MobileSettingsHub = lazy(() => import('./pages/MobileSettingsHub'))
const MobileSubtitleTemplateLibrary = lazy(() => import('./pages/MobileSubtitleTemplateLibrary'))
const MobileTaskDetail = lazy(() => import('./pages/MobileTaskDetail'))
const MobileTasks = lazy(() => import('./pages/MobileTasks'))
const MobileVoiceLibrary = lazy(() => import('./pages/MobileVoiceLibrary'))
const MobileVoiceOnboarding = lazy(() => import('./pages/MobileVoiceOnboarding'))
const MobileWorkDetail = lazy(() => import('./pages/MobileWorkDetail'))
const MobileWorks = lazy(() => import('./pages/MobileWorks'))

type MobileWorkspaceProps = {
  authUser: AuthUser | null
  onAuthenticated: (user: AuthUser) => void
  onLogout: () => Promise<void>
}

const MOBILE_RETURN_TO_PATHS = [
  /^\/home\/?$/,
  /^\/creation\/?$/,
  /^\/create\/?$/,
  /^\/tasks(?:\/[^/]+)?\/?$/,
  /^\/works(?:\/[^/]+)?\/?$/,
  /^\/avatars(?:\/new)?\/?$/,
  /^\/digital-human\/?$/,
  /^\/voices(?:\/new)?\/?$/,
  /^\/voice-clone\/?$/,
  /^\/task-logs\/?$/,
  /^\/updates\/?$/,
  /^\/me(?:\/sessions)?\/?$/,
  /^\/settings(?:\/(?:privacy|accounts|models|subtitles|covers))?\/?$/,
  /^\/settings\/templates(?:\/[^/]+(?:\/[^/]+)?)?\/?$/,
  /^\/settings\/materials(?:\/[^/]+)?\/?$/,
  /^\/download\/?$/,
]

export function sanitizeMobileReturnTo(value: string | null | undefined) {
  const internal = sanitizeLegalReturnTo(value, '/home')
  try {
    const parsed = new URL(internal, 'https://kb-mobile.invalid')
    if (parsed.pathname === '/') return '/home'
    if (!MOBILE_RETURN_TO_PATHS.some((pattern) => pattern.test(parsed.pathname))) return '/home'
    return `${parsed.pathname}${parsed.search}${parsed.hash}`
  } catch {
    return '/home'
  }
}

export default function MobileWorkspace({
  authUser,
  onAuthenticated,
  onLogout,
}: MobileWorkspaceProps) {
  const authenticatedAccount = hasAuthenticatedMobileAccount(authUser)

  return (
    <Routes>
      <Route path="/" element={<Navigate to="/home" replace />} />
      <Route
        path="/auth"
        element={(
          <MobileAuthRoute
            authUser={authUser}
            onAuthenticated={onAuthenticated}
          />
        )}
      />
      <Route path="/legal" element={<CompatibilityRedirect to="/legal/terms" />} />
      <Route
        path="/legal/:doc"
        element={(
          <MobilePublicPage>
            <Suspense fallback={<MobileRouteFallback />}>
              <LegalB />
            </Suspense>
          </MobilePublicPage>
        )}
      />
      <Route
        path="/download"
        element={(
          <MobileAppShell user={authUser}>
            <Suspense fallback={<MobileRouteFallback />}>
              <MobileDownloads />
            </Suspense>
          </MobileAppShell>
        )}
      />
      <Route path="/updates" element={<CompatibilityRedirect to="/download" />} />

      <Route element={<RequireMobileAuth authUser={authUser} />}>
        <Route element={<ProtectedMobileShell authUser={authUser} />}>
          <Route
            path="/home"
            element={<MobileHome />}
          />
          <Route
            path="/tasks"
            element={<MobileTasks userId={authUser?.user_id || authUser?.id || ''} />}
          />
          <Route path="/tasks/:taskId" element={<MobileTaskDetail />} />
          <Route path="/works" element={<MobileWorks />} />
          <Route path="/works/:projectName" element={<MobileWorkDetail />} />
          <Route path="/avatars" element={<MobileAvatarLibrary />} />
          <Route
            path="/avatars/new"
            element={<MobileAvatarOnboarding userId={authUser?.user_id || authUser?.id || ''} />}
          />
          <Route path="/voices" element={<MobileVoiceLibrary />} />
          <Route
            path="/voices/new"
            element={<MobileVoiceOnboarding userId={authUser?.user_id || authUser?.id || ''} />}
          />
          <Route path="/me" element={<MobileProfile user={authUser as AuthUser} onLogout={onLogout} />} />
          <Route path="/settings" element={<MobileSettingsHub />} />
          <Route path="/settings/templates" element={<MobileAiTemplateCategories />} />
          <Route path="/settings/templates/:category" element={<MobileAiTemplateEditor />} />
          <Route path="/settings/templates/:category/:templateId" element={<MobileAiTemplateEditor />} />
          <Route path="/settings/materials" element={<MobileMaterialLibraries />} />
          <Route path="/settings/materials/:assetId" element={<MobileMaterialDetail />} />
          <Route
            path="/settings/privacy"
            element={<MobilePrivacySecurity authenticatedAccount={authenticatedAccount} />}
          />
          <Route path="/settings/accounts" element={<MobilePublishAccounts />} />
          <Route path="/settings/models" element={<MobileModelConfigSummary />} />
          <Route path="/settings/subtitles" element={<MobileSubtitleTemplateLibrary />} />
          <Route path="/settings/covers" element={<MobileCoverTemplateLibrary />} />
          <Route
            path="/me/sessions"
            element={<MobileDeviceSessions authenticatedAccount={authenticatedAccount} />}
          />
          <Route path="/creation" element={<MobileCreationStudio />} />

          <Route path="/create" element={<CompatibilityRedirect to="/creation" />} />
          <Route path="/digital-human" element={<CompatibilityRedirect to="/avatars" />} />
          <Route path="/voice-clone" element={<CompatibilityRedirect to="/voices" />} />
          <Route path="/task-logs" element={<CompatibilityRedirect to="/tasks" />} />
          <Route path="/settings/*" element={<CompatibilityRedirect to="/settings" preserveSearch={false} />} />
          <Route path="*" element={<Navigate to="/home" replace />} />
        </Route>
      </Route>
    </Routes>
  )
}

function MobileAuthRoute({
  authUser,
  onAuthenticated,
}: {
  authUser: AuthUser | null
  onAuthenticated: (user: AuthUser) => void
}) {
  const navigate = useNavigate()
  const [searchParams] = useSearchParams()
  const returnTo = sanitizeMobileReturnTo(searchParams.get('returnTo'))

  if (authUser) return <Navigate to={returnTo} replace />

  return (
    <Suspense fallback={<MobileRouteFallback fullScreen />}>
      <AuthB
        presentation="mobile"
        onAuthenticated={(user) => {
          onAuthenticated(user)
          navigate(returnTo, { replace: true })
        }}
      />
    </Suspense>
  )
}

function RequireMobileAuth({ authUser }: { authUser: AuthUser | null }) {
  const location = useLocation()
  if (authUser) return <Outlet />

  const returnTo = sanitizeMobileReturnTo(
    `${location.pathname}${location.search}${location.hash}`,
  )
  const search = new URLSearchParams({
    mode: 'login',
    returnTo,
  })
  return <Navigate to={`/auth?${search.toString()}`} replace />
}

function ProtectedMobileShell({ authUser }: { authUser: AuthUser | null }) {
  return (
    <MobileAppShell user={authUser}>
      <Suspense fallback={<MobileRouteFallback />}>
        <Outlet />
      </Suspense>
    </MobileAppShell>
  )
}

function MobilePublicPage({ children }: { children: ReactNode }) {
  return (
    <div
      data-mobile-public="true"
      className="min-h-[100dvh] overflow-y-auto bg-[#f8fafc] pb-[env(safe-area-inset-bottom)] pt-[env(safe-area-inset-top)] text-slate-900"
    >
      <div className="mx-auto w-full max-w-3xl px-4 py-4 min-[640px]:px-6 min-[640px]:py-6">
        {children}
      </div>
    </div>
  )
}

function CompatibilityRedirect({
  to,
  preserveSearch = true,
}: {
  to: string
  preserveSearch?: boolean
}) {
  const location = useLocation()
  const suffix = `${preserveSearch ? location.search : ''}${location.hash}`
  return <Navigate to={`${to}${suffix}`} replace />
}

function MobileRouteFallback({ fullScreen = false }: { fullScreen?: boolean }) {
  return (
    <div
      className={`flex flex-col items-center justify-center gap-3 px-6 text-center ${
        fullScreen ? 'min-h-[100dvh]' : 'min-h-[48dvh]'
      }`}
      role="status"
      aria-live="polite"
    >
      <LoaderCircle size={23} className="animate-spin text-violet-600 motion-reduce:animate-none" aria-hidden="true" />
      <p className="text-sm font-bold text-slate-500">正在打开页面...</p>
    </div>
  )
}
