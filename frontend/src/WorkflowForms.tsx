import { ArrowRight, LoaderCircle, Search } from 'lucide-react'
import { type FormEvent, useState } from 'react'
import type { Clarification, PlanApproval, PlanEdits } from './api'

export function RequestForm({ value, onChange, onSubmit, busy, disabled }: {
  value: string
  onChange: (value: string) => void
  onSubmit: (event: FormEvent<HTMLFormElement>) => void
  busy: boolean
  disabled: boolean
}) {
  return (
    <>
      <header className="workflow-heading">
        <h1>Scout a hiring market</h1>
        <p>Enter a role and location to build a brief on hiring demand, pay, and skills.</p>
      </header>
      <form className="surface" onSubmit={onSubmit} aria-busy={busy}>
        <div className="surface-body">
          <label className="field-label" htmlFor="hiring-request">Hiring request</label>
          <textarea id="hiring-request" className="field mt-2 w-full" rows={5}
            placeholder="e.g. Senior Data Analyst in Bangalore, hybrid" value={value} maxLength={8000}
            required disabled={busy} aria-describedby="request-hint" onChange={(event) => onChange(event.target.value)} />
          <p id="request-hint" className="mt-2 text-sm text-muted">Add seniority or work mode if it matters to your search.</p>
        </div>
        <div className="form-actions">
          <button className="button button-primary" type="submit" disabled={disabled || busy || !value.trim()}>
            {busy ? <LoaderCircle className="spin" /> : <Search />}
            {busy ? 'Scouting market…' : 'Scout Market'}
          </button>
        </div>
      </form>
    </>
  )
}

export function ClarificationForm({ payload, busy, onResume }: {
  payload: Clarification
  busy: boolean
  onResume: (answer: string) => void
}) {
  const [answer, setAnswer] = useState('')
  const target = [payload.parsed_so_far?.role, payload.parsed_so_far?.location].filter(Boolean).join(' · ')
  return (
    <>
      <header className="workflow-heading">
        <h1>Clarify the hiring request</h1>
        <p>{target || 'A few details will help focus this search.'}</p>
      </header>
      <form className="surface" aria-busy={busy} onSubmit={(event) => { event.preventDefault(); onResume(answer) }}>
        <div className="surface-body">
          <ol className="clarification-questions">
            {payload.questions.map((question, index) => <li key={index}>{question}</li>)}
          </ol>
          <label className="field-label mt-6" htmlFor="clarification-answer">Your answers</label>
          <textarea id="clarification-answer" className="field mt-2 w-full" rows={4} disabled={busy} value={answer}
            placeholder="Add what you know about the role and location" onChange={(event) => setAnswer(event.target.value)} />
          <p className="mt-2 text-sm text-muted">You can continue with the available details if you’re unsure.</p>
        </div>
        <div className="form-actions">
          <button className="button button-primary" type="submit" disabled={busy}>
            {busy ? 'Resuming…' : 'Resume Analysis'}{busy ? <LoaderCircle className="spin" /> : <ArrowRight />}
          </button>
        </div>
      </form>
    </>
  )
}

export function PlanForm({ payload, busy, onResume }: {
  payload: PlanApproval
  busy: boolean
  onResume: (answer: PlanEdits) => void
}) {
  const plan = payload.search_plan
  const [titles, setTitles] = useState(plan.title_variants.join('\n'))
  const [location, setLocation] = useState(plan.location_query)
  const [age, setAge] = useState(String(plan.max_days_old))
  const [error, setError] = useState('')

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const variants = titles.split('\n').map((title) => title.trim()).filter(Boolean)
    if (variants.length < 1 || variants.length > 4) {
      setError('Enter one to four job titles, one per line.')
      return
    }
    setError('')
    onResume({ title_variants: variants, location_query: location.trim(), max_days_old: Number(age) })
  }

  return (
    <>
      <header className="workflow-heading">
        <h1>Review the search plan</h1>
        <p>{plan.rationale}</p>
      </header>
      <form className="surface" onSubmit={submit} aria-busy={busy}>
        <fieldset className="surface-body grid gap-5" disabled={busy}>
          <p className="text-sm text-muted">Adzuna market <strong className="ml-1 font-semibold text-ink">{plan.country_code.toUpperCase()}</strong></p>
          <div>
            <label className="field-label" htmlFor="plan-titles">Title variants</label>
            <textarea id="plan-titles" className="field mt-2 w-full" rows={3} value={titles} required
              aria-describedby="plan-titles-hint" aria-invalid={Boolean(error)}
              onChange={(event) => { setTitles(event.target.value); setError('') }} />
            <p id="plan-titles-hint" className="mt-1.5 text-sm text-muted">One title per line, up to four titles.</p>
            {error && <p className="mt-1.5 text-sm text-error" role="alert">{error}</p>}
          </div>
          <div className="grid gap-5 sm:grid-cols-[minmax(0,1fr)_minmax(9rem,0.5fr)]">
            <div>
              <label className="field-label" htmlFor="plan-location">Search location</label>
              <input id="plan-location" className="field mt-2 w-full" value={location} placeholder="Country-wide"
                onChange={(event) => setLocation(event.target.value)} />
            </div>
            <div>
              <label className="field-label" htmlFor="plan-age">Maximum posting age (days)</label>
              <input id="plan-age" className="field mt-2 w-full" type="number" min={7} max={180} step={1} required
                value={age} onChange={(event) => setAge(event.target.value)} />
            </div>
          </div>
        </fieldset>
        <div className="form-actions">
          <button className="button button-primary" type="submit" disabled={busy}>
            {busy ? 'Fetching postings…' : 'Approve & Fetch Postings'}{busy ? <LoaderCircle className="spin" /> : <ArrowRight />}
          </button>
        </div>
      </form>
    </>
  )
}
