import { ChevronDown, Download, ExternalLink, FileText, ListChecks } from 'lucide-react'
import type { ReactNode } from 'react'
import Markdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import type { MarketBrief, Metrics, SamplePosting } from './api'

const outlookTone = { Favourable: 'outlook-favourable', Competitive: 'outlook-competitive', 'Hard to fill': 'outlook-hard' }

function Metric({ label, children }: { label: string; children: ReactNode }) {
  return <div className="metric"><dt>{label}</dt><dd>{children}</dd></div>
}

function download(name: string, contents: string, type: string) {
  const url = URL.createObjectURL(new Blob([contents], { type: `${type};charset=utf-8` }))
  const link = document.createElement('a')
  link.href = url
  link.download = name
  link.click()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}

function postingLink(value: string) {
  try {
    const url = new URL(value)
    return url.protocol === 'http:' || url.protocol === 'https:' ? url.href : null
  } catch {
    return null
  }
}

function EvidenceTrace({ brief, metrics, postings }: { brief: MarketBrief; metrics: Metrics; postings: SamplePosting[] }) {
  const notes = brief.run_notes
  return (
    <details className="surface evidence">
      <summary className="disclosure-heading">
        <span><ListChecks />Evidence &amp; Run Trace</span><ChevronDown className="disclosure-icon" />
      </summary>
      <div className="surface-body grid gap-6 border-t border-line">
        <dl className="grid gap-x-5 gap-y-3 text-sm sm:grid-cols-3">
          <div><dt className="text-muted">Raw postings fetched</dt><dd className="mt-1 font-semibold tabular-nums">{notes.raw_postings_fetched}</dd></div>
          <div><dt className="text-muted">Deduplicated and analyzed</dt><dd className="mt-1 font-semibold tabular-nums">{notes.postings_analyzed}</dd></div>
          <div><dt className="text-muted">Search retries</dt><dd className="mt-1 font-semibold tabular-nums">{notes.retries_used}</dd></div>
        </dl>
        <section>
          <h3 className="field-label">Confidence ceilings</h3>
          <dl className="mt-2 flex flex-wrap gap-x-5 gap-y-2 text-sm">
            {Object.entries(metrics.confidence_ceilings).map(([category, ceiling]) => (
              <div className="flex gap-2" key={category}><dt className="capitalize text-muted">{category.replaceAll('_', ' ')}</dt><dd className="font-semibold">{ceiling}</dd></div>
            ))}
          </dl>
        </section>
        <section>
          <h3 className="field-label">API errors</h3>
          {notes.api_errors.length ? <ul className="mt-2 list-disc space-y-1 pl-5 text-sm text-error">
            {notes.api_errors.map((error) => <li key={error}>{error}</li>)}
          </ul> : <p className="mt-2 text-sm text-muted">None recorded.</p>}
        </section>
        <section>
          <h3 className="field-label">Sample postings</h3>
          {postings.length ? <div className="table-scroll mt-2" tabIndex={0} role="region" aria-label="Sample postings table">
            <table className="evidence-table">
              <thead><tr><th scope="col">Title</th><th scope="col">Employer</th><th scope="col">Location</th></tr></thead>
              <tbody>{postings.map((posting) => {
                const url = postingLink(posting.url)
                return <tr key={posting.id}>
                  <td>{url ? <a className="posting-link" href={url} target="_blank" rel="noreferrer">{posting.title}<ExternalLink /></a> : posting.title}</td>
                  <td>{posting.company}</td><td>{posting.location}</td>
                </tr>
              })}</tbody>
            </table>
          </div> : <p className="mt-2 text-sm text-muted">No relevant postings were available to inspect.</p>}
        </section>
        <details className="raw-json">
          <summary className="cursor-pointer text-sm font-semibold">Raw market brief JSON</summary>
          <pre tabIndex={0}>{JSON.stringify(brief, null, 2)}</pre>
        </details>
      </div>
    </details>
  )
}

export function BriefView({ brief, markdown, metrics, postings }: {
  brief: MarketBrief
  markdown: string
  metrics: Metrics
  postings: SamplePosting[]
}) {
  const salary = metrics.median === null ? 'Unavailable' : `${brief.currency} ${metrics.median.toLocaleString(undefined, { maximumFractionDigits: 2 })}`
  return (
    <>
      <header className="workflow-heading brief-heading">
        <div><h1>{brief.role}</h1><p>{brief.location}</p></div>
        <div className="flex flex-wrap gap-2">
          <button className="button button-secondary" type="button" onClick={() => download('brief.json', `${JSON.stringify(brief, null, 2)}\n`, 'application/json')}><Download />Download JSON</button>
          <button className="button button-secondary" type="button" onClick={() => download('brief.md', markdown, 'text/markdown')}><FileText />Download Markdown</button>
        </div>
      </header>
      <dl className="kpi-strip" aria-label="Market summary">
        <Metric label="Hiring outlook"><span className={`outlook ${outlookTone[brief.hiring_outlook]}`}>{brief.hiring_outlook}</span></Metric>
        <Metric label="Postings analyzed">{brief.run_notes.postings_analyzed.toLocaleString()}</Metric>
        <Metric label="Median annual pay">{salary}</Metric>
        <Metric label="Pay disclosure">{metrics.disclosure_rate_pct.toFixed(1)}%</Metric>
      </dl>
      <EvidenceTrace brief={brief} metrics={metrics} postings={postings} />
      <article className="surface brief-content" aria-label="Market brief">
        <Markdown remarkPlugins={[remarkGfm]} skipHtml components={{
          h1: () => null,
          h2: ({ children }) => <h2>{children}</h2>,
          table: ({ children }) => <div className="table-scroll" tabIndex={0} role="region" aria-label="Brief data table"><table>{children}</table></div>,
        }}>{markdown}</Markdown>
      </article>
    </>
  )
}
