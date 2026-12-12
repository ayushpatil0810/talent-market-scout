import re
from collections.abc import Iterable
from typing import Any

from app.graph.state import MarketBrief


def markdown_text(value: str) -> str:
    return re.sub(r"([\\`*_{}\[\]<>|])", r"\\\1", " ".join(value.split()))


def money(value: float | None, currency: str) -> str:
    if value is None:
        return "Unavailable"
    digits = f"{value:,.2f}".removesuffix(".00")
    return f"{currency} {digits}"


def _bullets(values: Iterable[str]) -> str:
    return "\n".join(f"- {markdown_text(item)}" for item in values)


def render_brief_markdown(brief: MarketBrief, metrics: dict[str, Any]) -> str:
    notes = brief.run_notes
    recommendations = brief.recommendations
    insights = "\n".join(
        f"- **{item.category.replace('_', ' ').title()}** {markdown_text(item.finding)} "
        f"[{item.confidence} Confidence | {item.evidence_count} postings]"
        for item in brief.insights
    )
    compensation = [
        ("P25", money(metrics["p25"], brief.currency)),
        ("Median (P50)", money(metrics["median"], brief.currency)),
        ("P75", money(metrics["p75"], brief.currency)),
        ("Minimum midpoint", money(metrics["min_salary"], brief.currency)),
        ("Maximum midpoint", money(metrics["max_salary"], brief.currency)),
        ("Employer-disclosed postings used", str(metrics["disclosed_count"])),
        ("Disclosed share", f"{metrics['disclosure_rate_pct']:.1f}%"),
        ("API-predicted salaries excluded", str(metrics["predicted_salary_count"])),
    ]
    compensation_rows = "\n".join(f"| {label} | {value} |" for label, value in compensation)
    skills = "\n".join(f"| {markdown_text(row['skill'])} | {row['count']} | {row['share_pct']:.1f}% |"
                       for row in metrics["top_skills"])
    employers = "\n".join(f"| {markdown_text(row['company'])} | {row['count']} |"
                          for row in metrics["top_employers"])
    skill_table = f"| Skill | Postings | % of Market |\n| --- | ---: | ---: |\n{skills}"
    employer_table = f"| Employer | Active Postings |\n| --- | ---: |\n{employers}"
    lead_skills = ", ".join(map(markdown_text, recommendations.top_skills_to_lead_with))
    return f"""# Talent Market Brief: {markdown_text(brief.role)} — {markdown_text(brief.location)}

**Hiring Outlook:** {brief.hiring_outlook} | **Postings Analyzed:** {notes.postings_analyzed} | **Currency:** {brief.currency}

## Executive Summary

{markdown_text(brief.summary)}

## Hiring Outlook

**{brief.hiring_outlook}** · {markdown_text(brief.hiring_outlook_reason)}

## Key Market Insights

{insights}

## Demand and Recency

The sample includes {metrics['posted_last_7_days']} postings in the last 7 days, {metrics['posted_last_14_days']} in the last 14 days, and {metrics['posted_last_30_days']} in the last 30 days. {metrics['posted_older_than_30_days']} are older and {metrics['unknown_recency_count']} have unavailable dates.

## Compensation Snapshot

| Measure | Annual pay or posting share |
| --- | ---: |
{compensation_rows}

## Top Requested Skills

{skill_table if skills else 'No skills were extracted from the available postings.'}

## Top Hiring Employers

{employer_table if employers else 'No named employers were available.'}

## Recommendations

- **Suggested job title** · {markdown_text(recommendations.suggested_job_title)}
- **Recommended annual salary band** · {markdown_text(recommendations.salary_band)}
- **Top skills to lead with** · {lead_skills or 'Insufficient evidence'}

## Run Notes & Methodology

- **Questions asked** · {markdown_text(' / '.join(notes.questions_asked)) if notes.questions_asked else 'None — request was clear'}
- **User answers** · {markdown_text(notes.user_answers) if notes.user_answers else 'None recorded'}
- **Postings fetched / analyzed** · {notes.raw_postings_fetched} / {notes.postings_analyzed}
- **Search retries** · {notes.retries_used}

### Assumptions and limitations

{_bullets(notes.assumptions) or 'None recorded.'}

### API errors

{_bullets(notes.api_errors) or 'None recorded.'}
"""
