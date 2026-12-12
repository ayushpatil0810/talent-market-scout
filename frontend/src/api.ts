const baseUrl = (import.meta.env.VITE_API_BASE_URL ?? 'http://localhost:8000').replace(/\/+$/, '')

export type RunOptions = {
  user_id: string
  auto_approve_plan: boolean
}

export type PlanEdits = {
  title_variants: string[]
  location_query: string
  max_days_old: number
}

type SearchPlan = PlanEdits & {
  country_code: string
  target_postings: number
  rationale: string
}

export type Clarification = {
  type: 'clarification'
  questions: string[]
  parsed_so_far: { role: string; location: string } | null
}

export type PlanApproval = {
  type: 'plan_approval'
  search_plan: SearchPlan
  instructions: string
}

export type MarketBrief = {
  role: string
  location: string
  currency: string
  summary: string
  hiring_outlook: 'Favourable' | 'Competitive' | 'Hard to fill'
  hiring_outlook_reason: string
  insights: Array<{
    category: 'demand' | 'compensation' | 'skills' | 'market_dynamics'
    finding: string
    confidence: 'High' | 'Medium' | 'Low'
    evidence_count: number
  }>
  recommendations: {
    suggested_job_title: string
    salary_band: string
    top_skills_to_lead_with: string[]
  }
  run_notes: {
    questions_asked: string[]
    user_answers: string | null
    raw_postings_fetched: number
    postings_analyzed: number
    retries_used: number
    assumptions: string[]
    api_errors: string[]
  }
}

export type Metrics = {
  median: number | null
  disclosure_rate_pct: number
  confidence_ceilings: Record<string, 'High' | 'Medium' | 'Low'>
}

export type SamplePosting = { id: string; title: string; company: string; location: string; url: string }

export type RunResponse = {
  thread_id: string
  status: 'paused_clarify' | 'paused_plan' | 'complete' | 'error'
  interrupt_payload: Clarification | PlanApproval | null
  market_brief: MarketBrief | null
  markdown_brief: string | null
  aggregated_metrics: Metrics | null
  sample_postings: SamplePosting[]
}

type PreferencesResponse = {
  user_id: string
  preferences: { default_currency?: string; default_work_mode?: string }
}

export class ApiError extends Error {
  constructor(public readonly status: number, message: string) {
    super(message)
  }
}

async function request<T>(path: string, options?: RequestInit): Promise<T> {
  const response = await fetch(`${baseUrl}/api${path}`, { ...options, cache: 'no-store' })
  if (!response.ok) {
    const body = await response.json().catch(() => null)
    throw new ApiError(response.status, typeof body?.detail === 'string' ? body.detail : 'The market scout could not complete the request.')
  }
  return response.json() as Promise<T>
}

function postRun(path: string, data: object) {
  return request<RunResponse>(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(data),
  })
}

export const readPreferences = (userId: string, signal: AbortSignal) =>
  request<PreferencesResponse>(`/preferences/${encodeURIComponent(userId)}`, { signal })

export const readRun = (threadId: string, signal?: AbortSignal) =>
  request<RunResponse>(`/runs/${encodeURIComponent(threadId)}`, { signal })

export const startRun = (rawInput: string, options: RunOptions) => postRun('/runs', { raw_input: rawInput, ...options })

export const resumeRun = (threadId: string, response: string | PlanEdits, options: RunOptions) =>
  postRun(`/runs/${encodeURIComponent(threadId)}/resume`, { response, ...options })
