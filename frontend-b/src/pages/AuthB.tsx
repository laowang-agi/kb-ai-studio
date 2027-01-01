import { FormEvent, useEffect, useId, useRef, useState, type ReactNode } from 'react'
import { AlertCircle, ChevronLeft, ExternalLink, Eye, EyeOff, KeyRound, Lock, LogIn, User, UserPlus, WandSparkles } from 'lucide-react'
import { Link } from 'react-router-dom'

import { login, register, type AuthUser } from '../api/auth'
import { useToast } from '../features/feedback/ToastContext'
import kbLogo from '../assets/kb-logo.png'

type AuthMode = 'login' | 'register'
type AuthPresentation = 'page' | 'modal' | 'mobile'
type AuthField = 'username' | 'password' | 'passwordConfirmation' | 'activationCode' | 'legalAccepted'
type AuthFieldErrors = Partial<Record<AuthField, string>>

const USERNAME_PATTERN = /^[A-Za-z0-9_.@-]{3,64}$/

type InMemoryMobileAuthDraft = {
  mode: AuthMode
  username: string
  password: string
  passwordConfirmation: string
  activationCode: string
  legalAccepted: boolean
}

let inMemoryMobileAuthDraft: InMemoryMobileAuthDraft | null = null

export default function AuthB({
  onAuthenticated,
  presentation = 'page',
}: {
  onAuthenticated: (user: AuthUser) => void
  presentation?: AuthPresentation
}) {
  const isMobile = presentation === 'mobile'
  const initialDraft = isMobile ? inMemoryMobileAuthDraft : null
  const initialMode = isMobile
    ? readAuthModeFromLocation(initialDraft?.mode ?? 'login')
    : 'login'
  const [mode, setMode] = useState<AuthMode>(initialMode)
  const [username, setUsername] = useState(initialDraft?.username ?? '')
  const [password, setPassword] = useState(initialDraft?.password ?? '')
  const [passwordConfirmation, setPasswordConfirmation] = useState(initialDraft?.passwordConfirmation ?? '')
  const [activationCode, setActivationCode] = useState(initialDraft?.activationCode ?? '')
  const [legalAccepted, setLegalAccepted] = useState(initialDraft?.legalAccepted ?? false)
  const [passwordVisible, setPasswordVisible] = useState(false)
  const [fieldErrors, setFieldErrors] = useState<AuthFieldErrors>({})
  const [formError, setFormError] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const submittingRef = useRef(false)
  const formId = useId()
  const toast = useToast()
  const isModal = presentation === 'modal'

  useEffect(() => {
    if (!isMobile) return
    inMemoryMobileAuthDraft = {
      mode,
      username,
      password,
      passwordConfirmation,
      activationCode,
      legalAccepted,
    }
  }, [
    activationCode,
    isMobile,
    legalAccepted,
    mode,
    password,
    passwordConfirmation,
    username,
  ])

  const title = mode === 'login' ? '登录工作台' : '注册并激活'
  const actionLabel = mode === 'login' ? '登录' : '注册激活'
  const headingId = isModal ? 'auth-dialog-title' : `${formId}-title`
  const descriptionId = isModal ? 'auth-dialog-description' : `${formId}-description`
  const inputIds: Record<AuthField, string> = {
    username: `${formId}-username`,
    password: `${formId}-password`,
    passwordConfirmation: `${formId}-password-confirmation`,
    activationCode: `${formId}-activation-code`,
    legalAccepted: `${formId}-legal-accepted`,
  }

  const clearFieldFeedback = (field: AuthField) => {
    setFieldErrors((current) => ({ ...current, [field]: undefined }))
    setFormError('')
  }

  const switchMode = (nextMode: AuthMode) => {
    if (submitting || nextMode === mode) return
    setMode(nextMode)
    if (isMobile && window.location.pathname === '/auth') {
      const nextUrl = new URL(window.location.href)
      nextUrl.searchParams.set('mode', nextMode)
      window.history.replaceState(window.history.state, '', `${nextUrl.pathname}${nextUrl.search}${nextUrl.hash}`)
    }
    setPassword('')
    setPasswordConfirmation('')
    setActivationCode('')
    setLegalAccepted(false)
    setPasswordVisible(false)
    setFieldErrors({})
    setFormError('')
    window.requestAnimationFrame(() => document.getElementById(inputIds.username)?.focus())
  }

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    if (submittingRef.current) return

    const errors = validateAuthFields({
      mode,
      username,
      password,
      passwordConfirmation,
      activationCode,
      legalAccepted,
    })
    if (Object.keys(errors).length > 0) {
      setFieldErrors(errors)
      setFormError('请检查标红字段后再提交。')
      const firstInvalidField = Object.keys(errors)[0] as AuthField
      window.requestAnimationFrame(() => document.getElementById(inputIds[firstInvalidField])?.focus())
      return
    }

    setFieldErrors({})
    setFormError('')
    submittingRef.current = true
    setSubmitting(true)
    try {
      const result = mode === 'login'
        ? await login(username.trim(), password)
        : await register(username.trim(), password, activationCode.trim(), legalAccepted)
      if (isMobile) inMemoryMobileAuthDraft = null
      toast.showSuccess(mode === 'login' ? '登录成功' : '注册成功，账号已激活')
      onAuthenticated(result.user)
    } catch (error) {
      setFormError(getAuthErrorMessage(error))
    } finally {
      submittingRef.current = false
      setSubmitting(false)
    }
  }

  const form = (
    <form
      id={`${formId}-form`}
      onSubmit={submit}
      noValidate
      aria-busy={submitting}
      className={isModal
        ? 'space-y-3.5'
        : isMobile
          ? mode === 'register' ? 'space-y-[25px]' : 'space-y-[18px]'
          : 'mt-8 space-y-4'}
    >
      <fieldset disabled={submitting} className={`${
        isMobile ? mode === 'register' ? 'space-y-6' : 'space-y-[22px]' : 'space-y-3.5'
      } disabled:cursor-wait`}>
        <AuthInput
          id={inputIds.username}
          icon={<User size={18} />}
          label="账号"
          value={username}
          onChange={(value) => {
            setUsername(value)
            clearFieldFeedback('username')
          }}
          error={fieldErrors.username}
          autoComplete="username"
          placeholder="请输入账号"
          maxLength={64}
          initialFocus={isModal}
          mobile={isMobile}
        />
        <AuthInput
          id={inputIds.password}
          icon={<Lock size={18} />}
          label="密码"
          value={password}
          onChange={(value) => {
            setPassword(value)
            clearFieldFeedback('password')
            if (fieldErrors.passwordConfirmation) clearFieldFeedback('passwordConfirmation')
          }}
          error={fieldErrors.password}
          helperText={mode === 'register' ? '至少 8 位，同时包含字母和数字。' : undefined}
          type={passwordVisible ? 'text' : 'password'}
          autoComplete={mode === 'login' ? 'current-password' : 'new-password'}
          placeholder="请输入密码"
          maxLength={256}
          passwordVisible={passwordVisible}
          onTogglePassword={() => setPasswordVisible((current) => !current)}
          mobile={isMobile}
        />
        {mode === 'register' && (
          <>
            <AuthInput
              id={inputIds.passwordConfirmation}
              icon={<Lock size={18} />}
              label="确认密码"
              value={passwordConfirmation}
              onChange={(value) => {
                setPasswordConfirmation(value)
                clearFieldFeedback('passwordConfirmation')
              }}
              error={fieldErrors.passwordConfirmation}
              type={passwordVisible ? 'text' : 'password'}
              autoComplete="new-password"
              placeholder="请再次输入密码"
              maxLength={256}
              passwordVisible={passwordVisible}
              onTogglePassword={() => setPasswordVisible((current) => !current)}
              mobile={isMobile}
            />
            <AuthInput
              id={inputIds.activationCode}
              icon={<KeyRound size={18} />}
              label="卡密"
              value={activationCode}
              onChange={(value) => {
                setActivationCode(value)
                clearFieldFeedback('activationCode')
              }}
              error={fieldErrors.activationCode}
              autoComplete="off"
              placeholder="请输入卡密"
              maxLength={128}
              mobile={isMobile}
            />
            <RegisterAgreement
              id={inputIds.legalAccepted}
              checked={legalAccepted}
              error={fieldErrors.legalAccepted}
              mobile={isMobile}
              onChange={(checked) => {
                setLegalAccepted(checked)
                clearFieldFeedback('legalAccepted')
              }}
            />
          </>
        )}
      </fieldset>

      {formError && (
        <div
          role="alert"
          aria-live="assertive"
          className={`flex items-start gap-2 text-red-600 ${
            isMobile
              ? '!mt-1.5 px-0 text-[11px] font-normal leading-[18px]'
              : 'rounded-2xl border border-red-200 bg-red-50 px-3.5 py-3 text-sm font-bold leading-5 text-red-700'
          }`}
        >
          <AlertCircle size={isMobile ? 16 : 17} className="mt-0.5 shrink-0" aria-hidden="true" />
          <span>{formError}</span>
        </div>
      )}

      <button
        type="submit"
        disabled={submitting}
        className={`mt-1 inline-flex w-full items-center justify-center gap-2 bg-violet-600 text-white transition focus-visible:outline-none disabled:cursor-wait disabled:bg-slate-300 disabled:shadow-none ${
          isMobile
            ? `${mode === 'register' ? 'h-[52px]' : 'h-[46px]'} ${formError ? '!mt-6' : ''} rounded-lg bg-gradient-to-r from-violet-600 to-violet-700 text-[15px] font-semibold shadow-[0_6px_14px_rgba(124,58,237,0.16)] active:scale-[0.99] focus-visible:ring-2 focus-visible:ring-violet-300`
            : 'h-12 rounded-2xl text-sm font-black shadow-lg shadow-violet-200 hover:-translate-y-0.5 hover:bg-violet-700 hover:shadow-xl hover:shadow-violet-200 focus-visible:ring-4 focus-visible:ring-violet-300 disabled:hover:translate-y-0'
        }`}
      >
        {!isMobile && (mode === 'login' ? <LogIn size={18} aria-hidden="true" /> : <UserPlus size={18} aria-hidden="true" />)}
        {submitting ? '正在提交...' : actionLabel}
      </button>
      {mode === 'login' && (
        isMobile ? (
          <p className="!mt-2 pt-2 text-center text-[12px] font-normal text-slate-500">
            还没有账号？
            <button
              type="button"
              onClick={() => switchMode('register')}
              className="ml-1 min-h-11 text-violet-600"
            >
              注册并激活
            </button>
          </p>
        ) : <LoginAgreementNotice />
      )}
    </form>
  )

  const modeSwitch = (
    <div className={`${isModal ? 'mb-4 rounded-2xl bg-slate-100 p-1' : isMobile ? `${mode === 'login' ? 'mx-1 w-[calc(100%_-_8px)]' : 'w-full'} overflow-hidden rounded-lg border border-slate-200 bg-white` : 'mb-7 inline-flex rounded-2xl bg-slate-100 p-1'} grid grid-cols-2`} role="group" aria-label="选择登录或注册">
      <button
        type="button"
        disabled={submitting}
        aria-pressed={mode === 'login'}
        onClick={() => switchMode('login')}
        className={`inline-flex h-11 items-center justify-center gap-2 px-4 text-sm transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-violet-500 focus-visible:ring-inset ${
          isMobile
            ? `${mode === 'login' ? 'bg-gradient-to-r from-violet-600 to-violet-700 text-white' : 'bg-white text-slate-700'} font-medium`
            : `rounded-xl font-black focus-visible:ring-offset-2 ${mode === 'login' ? 'bg-white text-violet-700 shadow-sm' : 'text-slate-500 hover:text-slate-800'}`
        }`}
      >
        {!isMobile && <LogIn size={16} aria-hidden="true" />}
        登录
      </button>
      <button
        type="button"
        disabled={submitting}
        aria-pressed={mode === 'register'}
        onClick={() => switchMode('register')}
        className={`inline-flex h-11 items-center justify-center gap-2 px-4 text-sm transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-violet-500 focus-visible:ring-inset ${
          isMobile
            ? `${mode === 'register' ? 'bg-white text-violet-600 shadow-[inset_0_0_0_1px_#e2e8f0]' : 'bg-slate-50 text-slate-600'} font-medium`
            : `rounded-xl font-black focus-visible:ring-offset-2 ${mode === 'register' ? 'bg-white text-violet-700 shadow-sm' : 'text-slate-500 hover:text-slate-800'}`
        }`}
      >
        {!isMobile && <UserPlus size={16} aria-hidden="true" />}
        注册
      </button>
    </div>
  )

  const heading = (
    <div className={`${isModal ? 'mb-4' : ''} ${isMobile && mode === 'login' ? 'text-center' : ''}`}>
      <h2 id={headingId} className={`${
        isModal
          ? 'text-2xl'
          : isMobile
            ? mode === 'login'
              ? 'text-[32px] leading-10'
              : 'text-[26px] leading-[34px]'
            : 'text-3xl'
      } font-black ${isMobile ? 'tracking-normal' : 'tracking-tight'} text-slate-950`}>{title}</h2>
      <p id={descriptionId} className={`${
        isMobile
          ? `${mode === 'login' ? 'mt-2' : 'mt-0.5'} text-[13px] font-normal leading-5`
          : 'mt-1.5 text-sm font-semibold leading-6'
      } text-slate-500`}>
        {mode === 'login'
          ? isModal ? '输入账号密码后即可解锁当前页面。' : '输入账号密码进入你的工作台。'
          : '输入管理员发放的卡密完成账号激活。'}
      </p>
    </div>
  )

  if (isModal) {
    return (
      <div className="mx-auto max-h-[calc(100svh-1rem)] w-full max-w-[420px] overflow-y-auto overscroll-contain rounded-[24px] border border-white/80 bg-white/95 p-5 text-slate-900 shadow-[0_24px_80px_rgba(15,23,42,0.22)] backdrop-blur-2xl [scrollbar-gutter:stable] sm:max-h-[calc(100svh-3rem)] sm:rounded-[28px] sm:p-7">
        <div className="mb-4 flex items-center gap-3">
          <img src={kbLogo} alt="" className="h-10 w-10 shrink-0 rounded-2xl object-contain shadow-lg shadow-violet-200 sm:h-11 sm:w-11" />
          <div className="min-w-0">
            <div className="text-lg font-black text-slate-900">KB-口播系统</div>
            <div className="mt-0.5 flex flex-wrap items-center gap-1.5 text-xs font-bold text-violet-600/90">
              <span>老王讲AI · AI实战圈</span>
              <span className="text-slate-300" aria-hidden="true">·</span>
              <a
                href="https://www.laowang.wang/?from=kb_local"
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-0.5 underline decoration-violet-300 underline-offset-2 transition hover:text-violet-800"
                title="访问老王讲AI官方网站 (https://www.laowang.wang)"
              >
                <span>官网 laowang.wang</span>
                <ExternalLink size={11} aria-hidden="true" />
              </a>
            </div>
          </div>
        </div>
        {modeSwitch}
        {heading}
        {form}
      </div>
    )
  }

  if (isMobile) {
    return (
      <div
        data-mobile-auth="true"
        className={`min-h-[100dvh] w-full overflow-y-auto bg-[#f8fafc] pb-[calc(2rem+env(safe-area-inset-bottom))] text-slate-900 ${
          mode === 'login'
            ? 'px-[42px] pt-[calc(65px+env(safe-area-inset-top))]'
            : 'px-[23px] pt-[calc(27px+env(safe-area-inset-top))]'
        }`}
      >
        <section className="mx-auto w-full max-w-[520px]">
          {mode === 'login' ? (
            <div className="flex flex-col items-center justify-center gap-1.5">
              <div className="flex h-7 items-center justify-center gap-2">
                <WandSparkles size={24} strokeWidth={2.2} className="text-violet-600" aria-hidden="true" />
                <div className="text-[17px] font-semibold tracking-normal text-slate-950">KB 口播</div>
              </div>
              <a
                href="https://www.laowang.wang/?from=kb_local"
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1 rounded-full bg-violet-50 px-2.5 py-0.5 text-[11px] font-semibold text-violet-700"
              >
                <span>老王讲AI · AI实战圈 · laowang.wang</span>
                <ExternalLink size={10} aria-hidden="true" />
              </a>
            </div>
          ) : (
            <div className="relative flex h-7 items-center justify-center">
              <button
                type="button"
                aria-label="返回登录"
                onClick={() => switchMode('login')}
                className="absolute -left-3 flex h-11 w-11 items-center justify-center rounded-full text-slate-700 active:bg-slate-100"
              >
                <ChevronLeft size={23} aria-hidden="true" />
              </button>
              <div className="flex items-center gap-2">
                <WandSparkles size={20} strokeWidth={2.2} className="text-violet-600" aria-hidden="true" />
                <div className="text-[15px] font-semibold text-slate-950">KB 口播</div>
              </div>
            </div>
          )}

          <div className={mode === 'login' ? 'mt-[35px]' : 'mt-[30px]'}>
            {heading}
          </div>
          <div className={mode === 'login' ? 'mt-[35px]' : 'mt-[36px]'}>
            {modeSwitch}
          </div>
          <div className={mode === 'login' ? 'mt-[27px]' : 'mt-[24px]'}>
            {form}
          </div>
        </section>
      </div>
    )
  }

  return (
    <div className="relative flex min-h-screen w-full items-center justify-center overflow-hidden bg-slate-950 px-5 py-10 text-slate-100">
      <div className="absolute inset-0 bg-[radial-gradient(circle_at_20%_20%,rgba(124,58,237,0.28),transparent_34%),radial-gradient(circle_at_85%_15%,rgba(14,165,233,0.18),transparent_28%),linear-gradient(135deg,#0f172a_0%,#111827_55%,#020617_100%)]" />
      <div className="relative mx-auto grid w-full max-w-5xl overflow-hidden rounded-[28px] border border-white/10 bg-white/[0.08] shadow-2xl shadow-black/40 backdrop-blur-2xl md:grid-cols-[1fr_420px]">
        <section className="hidden min-h-[560px] flex-col justify-between border-r border-white/10 p-10 md:flex">
          <div className="flex items-center gap-3">
            <img src={kbLogo} alt="" className="h-11 w-11 rounded-2xl object-contain shadow-lg shadow-violet-950/40" />
            <div>
              <div className="text-xl font-black tracking-wide">KB-口播系统</div>
              <div className="mt-1 flex flex-wrap items-center gap-1.5 text-sm text-slate-300">
                <span>老王讲AI · AI实战圈</span>
                <span className="text-slate-500" aria-hidden="true">·</span>
                <a
                  href="https://www.laowang.wang/?from=kb_local"
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1 text-violet-300 underline decoration-violet-400/60 underline-offset-2 transition hover:text-white"
                >
                  <span>laowang.wang</span>
                  <ExternalLink size={12} aria-hidden="true" />
                </a>
              </div>
            </div>
          </div>
          <div>
            <h1 className="max-w-xl text-4xl font-black leading-tight text-white">登录后，每个用户只看到自己的项目、素材和生成记录。</h1>
            <p className="mt-5 max-w-lg text-base leading-8 text-slate-300">后端会把项目、上传素材和生成记录绑定到账号，GPU 队列统一调度，用户之间的数据互不串线。</p>
          </div>
          <div className="grid grid-cols-3 gap-3 text-sm text-slate-300">
            <div className="rounded-2xl border border-white/10 bg-white/[0.06] p-4">账号隔离</div>
            <div className="rounded-2xl border border-white/10 bg-white/[0.06] p-4">任务队列</div>
            <div className="rounded-2xl border border-white/10 bg-white/[0.06] p-4">卡密激活</div>
          </div>
        </section>

        <section className="bg-white p-6 text-slate-900 sm:p-8 md:p-10">
          <div className="mb-8 md:hidden">
            <div className="flex items-center gap-3">
              <img src={kbLogo} alt="" className="h-10 w-10 rounded-2xl object-contain shadow-lg shadow-violet-100" />
              <div>
                <div className="text-lg font-black">KB-口播系统</div>
                <div className="flex flex-wrap items-center gap-1.5 text-xs font-bold text-violet-600/90">
                  <span>老王讲AI · AI实战圈</span>
                  <span className="text-slate-300" aria-hidden="true">·</span>
                  <a
                    href="https://www.laowang.wang/?from=kb_local"
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex items-center gap-0.5 underline decoration-violet-300 underline-offset-2"
                  >
                    <span>laowang.wang</span>
                    <ExternalLink size={11} aria-hidden="true" />
                  </a>
                </div>
              </div>
            </div>
          </div>
          {modeSwitch}
          {heading}
          {form}
        </section>
      </div>
    </div>
  )
}

function validateAuthFields({
  mode,
  username,
  password,
  passwordConfirmation,
  activationCode,
  legalAccepted,
}: {
  mode: AuthMode
  username: string
  password: string
  passwordConfirmation: string
  activationCode: string
  legalAccepted: boolean
}): AuthFieldErrors {
  const errors: AuthFieldErrors = {}
  const normalizedUsername = username.trim()

  if (!normalizedUsername) errors.username = '请输入账号。'
  else if (normalizedUsername.length > 64) errors.username = '账号长度不能超过 64 位。'
  else if (mode === 'register' && !USERNAME_PATTERN.test(normalizedUsername)) {
    errors.username = '账号需为 3–64 位，仅可使用字母、数字、下划线、点、@ 或横线。'
  }

  if (!password) errors.password = '请输入密码。'
  else if (password.length > 256) errors.password = '密码长度不能超过 256 位。'
  else if (mode === 'register' && password.length < 8) errors.password = '密码至少需要 8 位。'
  else if (mode === 'register' && (!/[A-Za-z]/.test(password) || !/\d/.test(password))) {
    errors.password = '密码需要同时包含字母和数字。'
  }

  if (mode === 'register') {
    if (!passwordConfirmation) errors.passwordConfirmation = '请再次输入密码。'
    else if (passwordConfirmation !== password) errors.passwordConfirmation = '两次输入的密码不一致。'
    if (!activationCode.trim()) errors.activationCode = '请输入管理员发放的卡密。'
    else if (activationCode.replace(/\s/g, '').length < 4) errors.activationCode = '卡密格式不正确，请检查后重试。'
    if (!legalAccepted) errors.legalAccepted = '请阅读并同意三份协议后再注册。'
  }

  return errors
}

function getAuthErrorMessage(error: unknown) {
  if (!(error instanceof Error) || !error.message.trim()) return '提交失败，请稍后重试。'
  if (error.message === 'Failed to fetch' || error.message.toLowerCase().includes('network')) {
    return '网络连接异常，请检查网络后重试。'
  }
  if (/用户名或密码错误|账号或密码错误/.test(error.message)) {
    return '账号或密码错误，请重新输入。'
  }
  if (/string should|validation error/i.test(error.message)) return '提交信息格式不正确，请检查后重试。'
  return error.message
}

function RegisterAgreement({
  id,
  checked,
  error,
  mobile = false,
  onChange,
}: {
  id: string
  checked: boolean
  error?: string
  mobile?: boolean
  onChange: (value: boolean) => void
}) {
  const errorId = `${id}-error`
  return (
    <div>
      <label className={`flex cursor-pointer gap-3 text-xs leading-5 text-slate-500 transition ${
        mobile
          ? '-translate-y-1 items-start bg-transparent px-0 py-0 font-normal'
          : `rounded-2xl border bg-slate-50 px-4 py-3 font-bold hover:border-violet-200 hover:bg-violet-50/50 ${error ? 'border-red-300' : 'border-slate-200'}`
      }`}>
        <input
          id={id}
          type="checkbox"
          checked={checked}
          required
          aria-invalid={!!error}
          aria-describedby={error ? errorId : undefined}
          onChange={(event) => onChange(event.target.checked)}
          className="mt-0.5 h-4 w-4 shrink-0 rounded border-slate-300 text-violet-600 accent-violet-600 focus:ring-violet-500"
        />
        <span>
          我已阅读并同意
          <LegalLink href="/legal/terms" mobile={mobile}>《用户服务协议》</LegalLink>
          <LegalLink href="/legal/privacy" mobile={mobile}>《隐私政策》</LegalLink>
          {mobile ? (
            <>
              <br />
              <LegalLink href="/legal/ai-compliance" mobile>《AI内容与数字人合规承诺》</LegalLink>
              <br />
              并确认仅使用自己获授权的合法素材与账号。
            </>
          ) : (
            <>
              和
              <LegalLink href="/legal/ai-compliance">《AI内容与数字人合规承诺》</LegalLink>
              ，承诺仅上传和使用已获授权、合法合规的素材与账号。
            </>
          )}
        </span>
      </label>
      {error && <p id={errorId} className="mt-1.5 px-1 text-xs font-bold text-red-600">{error}</p>}
    </div>
  )
}

function LoginAgreementNotice({ mobile = false }: { mobile?: boolean }) {
  return (
    <p className="px-1 text-center text-[11px] font-semibold leading-5 text-slate-400">
      登录或继续使用即表示你将遵守
      <LegalLink href="/legal/terms" mobile={mobile}>用户服务协议</LegalLink>
      、
      <LegalLink href="/legal/privacy" mobile={mobile}>隐私政策</LegalLink>
      和
      <LegalLink href="/legal/ai-compliance" mobile={mobile}>AI内容与数字人合规承诺</LegalLink>
      。
    </p>
  )
}

function LegalLink({
  href,
  mobile = false,
  children,
}: {
  href: string
  mobile?: boolean
  children: ReactNode
}) {
  const targetHref = mobile ? withReturnTo(href, currentAuthReturnTo()) : href
  return (
    <Link
      to={targetHref}
      target={mobile ? undefined : '_blank'}
      rel={mobile ? undefined : 'noreferrer'}
      className={`mx-0.5 rounded-sm font-black text-violet-700 underline decoration-violet-200 underline-offset-2 transition hover:text-violet-900 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-violet-500 ${
        mobile ? 'inline text-violet-600 no-underline' : ''
      }`}
      onClick={(event) => event.stopPropagation()}
    >
      {children}
    </Link>
  )
}

function readAuthModeFromLocation(fallback: AuthMode): AuthMode {
  if (typeof window === 'undefined') return fallback
  const mode = new URLSearchParams(window.location.search).get('mode')
  return mode === 'register' ? 'register' : mode === 'login' ? 'login' : fallback
}

function currentAuthReturnTo() {
  if (typeof window === 'undefined') return '/auth?mode=login'
  const current = `${window.location.pathname}${window.location.search}`
  return current.startsWith('/') && !current.startsWith('//') ? current : '/auth?mode=login'
}

function withReturnTo(path: string, returnTo: string) {
  const params = new URLSearchParams()
  params.set('returnTo', returnTo)
  return `${path}?${params.toString()}`
}

function AuthInput({
  id,
  icon,
  label,
  value,
  onChange,
  type = 'text',
  autoComplete,
  placeholder,
  error,
  helperText,
  maxLength,
  initialFocus = false,
  passwordVisible,
  onTogglePassword,
  mobile = false,
}: {
  id: string
  icon: ReactNode
  label: string
  value: string
  onChange: (value: string) => void
  type?: string
  autoComplete?: string
  placeholder?: string
  error?: string
  helperText?: string
  maxLength?: number
  initialFocus?: boolean
  passwordVisible?: boolean
  onTogglePassword?: () => void
  mobile?: boolean
}) {
  const descriptionId = error ? `${id}-error` : helperText ? `${id}-help` : undefined
  return (
    <div>
      <label htmlFor={id} className={`mb-1.5 block ${
        mobile
          ? 'text-[13px] font-medium text-slate-900'
          : 'text-xs font-black uppercase tracking-wide text-slate-500'
      }`}>{label}</label>
      <div className={`flex h-12 items-center border px-3.5 transition focus-within:bg-white ${
        mobile ? 'gap-0 rounded-lg bg-white focus-within:ring-2' : 'gap-3 rounded-2xl bg-slate-50 focus-within:ring-4'
      } ${error ? 'border-red-300 focus-within:border-red-400 focus-within:ring-red-100' : 'border-slate-200 focus-within:border-violet-400 focus-within:ring-violet-100'}`}>
        {!mobile && <span className={error ? 'text-red-400' : 'text-slate-400'} aria-hidden="true">{icon}</span>}
        <input
          id={id}
          value={value}
          onChange={(event) => onChange(event.target.value)}
          type={type}
          autoComplete={autoComplete}
          autoCapitalize="none"
          spellCheck={false}
          placeholder={placeholder}
          maxLength={maxLength}
          required
          aria-invalid={!!error}
          aria-describedby={descriptionId}
          data-auth-initial-focus={initialFocus ? 'true' : undefined}
          className={`min-w-0 flex-1 bg-transparent text-slate-900 outline-none placeholder:text-slate-400 disabled:cursor-wait ${
            mobile ? 'text-[14px] font-normal' : 'text-sm font-bold'
          }`}
          style={mobile ? { fontSize: '14px' } : undefined}
        />
        {onTogglePassword && (
          <button
            type="button"
            onClick={onTogglePassword}
            className="-mr-2 inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-xl text-slate-400 transition hover:bg-violet-50 hover:text-violet-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-violet-500"
            aria-label={passwordVisible ? `隐藏${label}` : `显示${label}`}
            title={passwordVisible ? '隐藏密码' : '显示密码'}
          >
            {passwordVisible ? <EyeOff size={17} aria-hidden="true" /> : <Eye size={17} aria-hidden="true" />}
          </button>
        )}
      </div>
      {error
        ? <p id={`${id}-error`} className={`mt-1.5 text-xs text-red-600 ${mobile ? 'px-0 font-normal' : 'px-1 font-bold'}`}>{error}</p>
        : helperText && <p id={`${id}-help`} className={`mt-1.5 text-xs text-slate-400 ${mobile ? 'px-0 font-normal' : 'px-1 font-semibold'}`}>{helperText}</p>}
    </div>
  )
}
