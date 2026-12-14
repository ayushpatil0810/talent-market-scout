import { ArrowUpRight, Check, ChevronDown, ChevronRight, CircleAlert, Compass, Info, LoaderCircle, Plus } from 'lucide-react'
import { type FormEvent, useEffect, useRef, useState } from 'react'
import { ApiError, type PlanEdits, type RunOptions, type RunResponse, readPreferences, readRun, resumeRun, startRun } from './api'
import { BriefView } from './BriefView'
import { ClarificationForm, PlanForm, RequestForm } from './WorkflowForms'

const storageKey = 'talent-market-scout.active-run'
const presets = [
  { request: 'Data Analyst, Bangalore', label: 'Clear request' },
  { request: 'Engineer, Texas', label: 'Needs clarification' },
  { request: 'Quantum Compiler Engineer, Boise', label: 'Niche market' },
]

type ActiveRun = RunOptions & { thread_id: string }
type Pending = 'start' | 'resume' | 'restore' | null

function loadRun(): ActiveRun | null {
  try {
    const saved = JSON.parse(sessionStorage.getItem(storageKey) ?? 'null')
    return typeof saved?.thread_id === 'string' && typeof saved?.user_id === 'string'
      && typeof saved?.auto_approve_plan === 'boolean' ? saved : null
  } catch {
    return null
  }
}

function rememberRun(run: ActiveRun | null) {
  try {
    if (run) sessionStorage.setItem(storageKey, JSON.stringify(run))
    else sessionStorage.removeItem(storageKey)
  } catch {
    // The current run still works in browsers that disable storage.
  }
}

function errorMessage(error: unknown) {
  if (error instanceof ApiError) return error.message
  return 'The API could not be reached. Check that the backend is running and try again.'
}

export function App() {
  const [active, setActive] = useState(loadRun)
  const [userId, setUserId] = useState(active?.user_id ?? 'default_csm')
  const [autoApprove, setAutoApprove] = useState(active?.auto_approve_plan ?? false)
  const [settingsOpen, setSettingsOpen] = useState(false)
  const [input, setInput] = useState('')
  const [run, setRun] = useState<RunResponse | null>(null)
  const [pending, setPending] = useState<Pending>(active ? 'restore' : null)
  const [error, setError] = useState('')
  const [preference, setPreference] = useState<{ userId: string; label: string } | null>(null)
  const requestInput = useRef<HTMLElement>(null)
  const normalizedId = userId.trim()
  const invalidId = !normalizedId || normalizedId.includes('/')
  const locked = Boolean(active || pending)
  const stage = run?.status === 'complete' ? 2 : run?.interrupt_payload ? 1 : 0

  useEffect(() => {
    if (invalidId) return
    const controller = new AbortController()
    const timer = window.setTimeout(async () => {
      try {
        const result = await readPreferences(normalizedId, controller.signal)
        if (!controller.signal.aborted) setPreference({ userId: normalizedId, label: result.preferences.default_currency ?? 'No saved currency' })
      } catch {
        if (!controller.signal.aborted) setPreference({ userId: normalizedId, label: 'Preferences unavailable' })
      }
    }, 275)
    return () => { window.clearTimeout(timer); controller.abort() }
  }, [normalizedId, invalidId, run?.status])

  useEffect(() => {
    if (!active || pending !== 'restore') return
    const controller = new AbortController()
    let retryTimer: number | undefined
    const threadId = active.thread_id

    async function restore() {
      try {
        const checkpoint = await readRun(threadId, controller.signal)
        if (controller.signal.aborted) return
        setRun(checkpoint)
        setPending(null)
      } catch (error) {
        if (controller.signal.aborted) return
        if (error instanceof ApiError && error.status === 409) {
          retryTimer = window.setTimeout(restore, 1000)
          return
        }
        setError(errorMessage(error))
        if (error instanceof ApiError && error.status === 404) {
          setActive(null)
          setRun(null)
          rememberRun(null)
        }
        setPending(null)
      }
    }

    void restore()
    return () => { window.clearTimeout(retryTimer); controller.abort() }
  }, [active, pending])

  function reset() {
    rememberRun(null)
    setActive(null)
    setRun(null)
    setInput('')
    setError('')
    setPending(null)
  }

  async function start(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (invalidId || !input.trim() || pending) return
    const options = { user_id: normalizedId, auto_approve_plan: autoApprove }
    setError('')
    setPending('start')
    try {
      const result = await startRun(input, options)
      const current = { ...options, thread_id: result.thread_id }
      rememberRun(current)
      setActive(current)
      setRun(result)
    } catch (error) {
      setError(errorMessage(error))
    } finally {
      setPending(null)
    }
  }

  async function resume(answer: string | PlanEdits) {
    if (!active || pending) return
    setError('')
    setPending('resume')
    try {
      setRun(await resumeRun(active.thread_id, answer, { user_id: active.user_id, auto_approve_plan: active.auto_approve_plan }))
      setPending(null)
    } catch (error) {
      if (error instanceof ApiError && error.status === 409) {
        setPending('restore')
      } else {
        setError(errorMessage(error))
        setPending(null)
      }
    }
  }

  function choosePreset(value: string) {
    setInput(value)
    setSettingsOpen(false)
    requestInput.current?.querySelector('textarea')?.focus()
  }

  const payload = run?.interrupt_payload
  let content
  if (pending === 'restore') {
    content = <div className="surface restore" role="status"><LoaderCircle className="spin" />Restoring your run…</div>
  } else if (run?.status === 'complete' && run.market_brief && run.markdown_brief && run.aggregated_metrics) {
    content = <BriefView brief={run.market_brief} markdown={run.markdown_brief} metrics={run.aggregated_metrics} postings={run.sample_postings} />
  } else if (run && payload?.type === 'clarification') {
    content = <ClarificationForm key={run.thread_id} payload={payload} busy={pending === 'resume'} onResume={resume} />
  } else if (run && payload?.type === 'plan_approval') {
    content = <PlanForm key={run.thread_id} payload={payload} busy={pending === 'resume'} onResume={resume} />
  } else if (active) {
    content = <div className="surface restore" role="status">This checkpoint has no pending approval or completed brief.</div>
  } else {
    content = <RequestForm value={input} onChange={setInput} onSubmit={start} busy={pending === 'start'} disabled={invalidId} />
  }
  return (
    <>
      <header className="app-header">
        <div className="shell flex min-h-[4.5rem] items-center justify-between gap-4">
          <div className="flex min-w-0 items-center gap-3">
            <span className="brand-mark"><Compass /></span>
            <span className="brand-name">Talent Market Scout</span>
          </div>
          <button className="button button-secondary shrink-0" type="button" onClick={reset} disabled={pending === 'start' || pending === 'resume'}>
            <Plus />New Run
          </button>
        </div>
      </header>

      <div className="shell workspace">
        <aside className="settings-panel" aria-label="Run settings and presets">
          <button className="flex w-full items-center justify-between gap-3 rounded-lg text-left text-sm font-semibold lg:hidden"
            type="button" aria-expanded={settingsOpen} aria-controls="run-controls" onClick={() => setSettingsOpen(!settingsOpen)}>
            Run settings &amp; presets <ChevronDown className={`size-4 text-accent ${settingsOpen ? 'rotate-180' : ''}`} />
          </button>
          <div id="run-controls" className={`${settingsOpen ? 'grid border-t border-line pt-4' : 'hidden'} mt-4 gap-5 lg:mt-0 lg:grid lg:border-0 lg:pt-0`}>
            <section>
              <h2 className="hidden lg:block">Run settings</h2>
              <label className="field-label lg:mt-5" htmlFor="user-id">User ID</label>
              <input id="user-id" className="field mt-2 w-full" value={userId} maxLength={160} disabled={locked}
                aria-invalid={invalidId} onChange={(event) => setUserId(event.target.value)} />
              <p className="mt-2 min-h-5 text-sm text-muted" aria-live="polite">
                {invalidId ? 'Enter a user ID without slashes.' : preference?.userId === normalizedId
                  ? (preference.label === 'No saved currency' || preference.label === 'Preferences unavailable'
                    ? preference.label : <>Saved currency <strong className="ml-1 text-ink">{preference.label}</strong></>)
                  : 'Checking saved currency…'}
              </p>
              <label className="toggle-row">
                <span><span className="field-label">Auto-approve search plan</span><span className="mt-1 block text-sm text-muted">Skip the second pause</span></span>
                <input className="switch" type="checkbox" role="switch" aria-label="Auto-approve search plan (skip 2nd pause)"
                  checked={autoApprove} disabled={locked} onChange={(event) => setAutoApprove(event.target.checked)} />
              </label>
            </section>
            <section className="border-t border-line pt-5">
              <h2>Demo presets</h2>
              <ul className="mt-2">
                {presets.map(({ request, label }) => <li key={request}>
                  <button className="preset" type="button" disabled={locked} onClick={() => choosePreset(request)}>
                    <span><span className="block font-medium">{request}</span><span className="mt-1 block text-xs text-muted">{label}</span></span>
                    <ArrowUpRight />
                  </button>
                </li>)}
              </ul>
            </section>
          </div>
        </aside>

        <main className="min-w-0" ref={requestInput}>
          <ol className="progress" aria-label="Run progress">
            {['Request', 'Review', 'Market brief'].map((label, index) => <li key={label}>
              {index > 0 && <ChevronRight className="progress-separator" />}
              <span aria-current={stage === index ? 'step' : undefined}>
                {stage > index && <Check />}{label}
              </span>
            </li>)}
          </ol>

          <div className="mb-5 flex items-center gap-2.5 rounded-xl border border-line bg-panel px-4 py-3 text-sm text-muted" role="note">
            <Info className="size-4 text-accent" />
            <p>The backend is hosted on Render&apos;s free tier, so it may take up to a minute to wake up or the first request may fail—if so, wait a moment and try again.</p>
          </div>

          {error && <div className="error-banner" role="alert">
            <CircleAlert /><p>{error}</p>
            {active && <button className="button button-secondary ml-auto" type="button" onClick={() => { setError(''); setPending('restore') }}>Reload checkpoint</button>}
          </div>}

          {content}
        </main>
      </div>
    </>
  )
}
