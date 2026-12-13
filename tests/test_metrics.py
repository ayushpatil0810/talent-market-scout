from datetime import UTC, datetime, timedelta

import pytest

from app.analysis.metrics import (
    annualize_salary,
    compute_aggregated_metrics,
    compute_confidence_ceilings,
    deduplicate_and_filter_postings,
)
from app.graph.state import BatchExtraction, HiringRequest, JobPosting

REQUEST = HiringRequest(role="Data Analyst", location="Austin")


def posting(index, **overrides):
    fields = {"id": str(index), "title": "Data Analyst", "company": f"Employer {index}",
              "location": "Austin", "description": "SQL and Python"}
    return JobPosting(**(fields | overrides))


def test_deduplication_prefers_disclosed_salary_and_filters_off_target():
    first = posting(1)
    bridge = posting(1, company="Other Co.")
    best = posting(2, company="other co", title="Data-Analyst", salary_min=80_000)
    off_topic = posting(3, title="Chef", description="Professional kitchen")
    assert deduplicate_and_filter_postings([first, bridge, best, off_topic], REQUEST) == [best]


def test_niche_filter_keeps_results_and_records_limitation():
    notes = []
    request = HiringRequest(role="Quantum Compiler Engineer", location="Boise")
    sample = [posting(index) for index in range(4)]
    assert deduplicate_and_filter_postings(sample, request, assumptions=notes) == sample
    assert "70%" in notes[0]


@pytest.mark.parametrize(("amount", "currency", "period", "expected"), [
    (50, "USD", "hourly", 104_000), (100_000, "INR", "monthly", 1_200_000),
    (50, "USD", None, 104_000), (100_000, "INR", None, 1_200_000),
    (800, "USD", "daily", 208_000), (12, "INR", None, 1_200_000),
    (4_999, "USD", "annual", None), (30_000_001, "INR", "annual", None),
])
def test_salary_annualization(amount, currency, period, expected):
    assert annualize_salary(amount, currency, period) == expected


def test_quartiles_and_disclosure_exclude_predicted_pay():
    postings = [posting(i, salary_min=value - 10_000, salary_max=value + 10_000)
                for i, value in enumerate([60_000, 80_000, 100_000, 120_000, 140_000])]
    postings.append(posting(5, salary_min=999_999, salary_is_predicted=True))
    metrics = compute_aggregated_metrics(postings, [], REQUEST)
    assert (metrics["p25"], metrics["median"], metrics["p75"]) == (80_000, 100_000, 120_000)
    assert (metrics["min_salary"], metrics["max_salary"]) == (60_000, 140_000)
    assert metrics["disclosed_count"] == 5
    assert metrics["predicted_salary_count"] == 1
    assert metrics["disclosure_rate_pct"] == 83.3


def test_no_disclosed_pay():
    metrics = compute_aggregated_metrics([posting(1)], [], REQUEST)
    assert metrics["pay_status"] == "insufficient_data"
    assert metrics["median"] is None
    assert metrics["disclosure_rate_pct"] == 0.0
    assert metrics["confidence_ceilings"]["compensation"] == "Low"


def test_extractions_are_scoped_and_aliases_count_once_per_posting():
    batch = BatchExtraction(batch_id=0, posting_count=2, posting_skills=[
        {"posting_id": "1", "skills": ["Postgres", "PostgreSQL", "psql", "Python", "python3"]},
        {"posting_id": "2", "skills": ["psql"]},
        {"posting_id": "missing", "skills": ["Kubernetes"]},
    ], text_extracted_salaries=[
        {"posting_id": "1", "min_amount": 100_000, "currency": "GBP"},
        {"posting_id": "2", "min_amount": 500_000, "currency": "USD"},
    ])
    metrics = compute_aggregated_metrics([posting(1), posting(2, salary_min=73_000)], [batch], REQUEST)
    assert metrics["top_skills"] == [
        {"skill": "PostgreSQL", "count": 2, "share_pct": 100.0},
        {"skill": "Python", "count": 1, "share_pct": 50.0},
    ]
    assert (metrics["p25"], metrics["median"], metrics["p75"]) == (73_000, 100_000, 127_000)
    assert any("static" in note for note in metrics["assumptions"])


def test_recency_and_employer_aggregates():
    now = datetime(2026, 12, 12, tzinfo=UTC)
    sample = [posting(i, company=name, created_at=(now - timedelta(days=age)).isoformat())
              for i, (name, age) in enumerate([("Company", 7), (" company ", 14), ("Confidential", 31)])]
    sample.append(posting(4, created_at="unknown"))
    metrics = compute_aggregated_metrics(sample, [], REQUEST, now=now)
    assert [metrics[f"posted_last_{days}_days"] for days in (7, 14, 30)] == [1, 2, 2]
    assert metrics["posted_older_than_30_days"] == metrics["unknown_recency_count"] == 1
    assert metrics["top_employers"][0] == {"company": "Company", "count": 2, "share_pct": 50.0}
    assert metrics["undisclosed_employer_count"] == 1


def test_employer_aliases_and_suffixes_share_a_canonical_name():
    first = posting(1, company="GM LLC")
    duplicate = posting(2, company="General Motors, Inc.", salary_min=80_000)
    another = posting(3, company="General Motors Pvt. Ltd.", location="Detroit")
    deduped = deduplicate_and_filter_postings([first, duplicate, another], REQUEST)
    assert deduped == [duplicate, another]
    metrics = compute_aggregated_metrics(deduped, [], REQUEST)
    assert metrics["top_employers"] == [{"company": "General Motors", "count": 2, "share_pct": 100.0}]


def test_ai_skills_merge_once_per_posting_and_marketing_phrases_are_excluded():
    batch = BatchExtraction(batch_id=0, posting_count=2, posting_skills=[
        {"posting_id": "1", "skills": ["AI", "Artificial Intelligence", "AI / ML", "enterprise intelligence",
                                       "machine learning engineering", "pytorch", "data unification"]},
        {"posting_id": "2", "skills": ["AI/ML", "PyTorch", "machine learning", "Knowledge Platforms"]},
    ])
    metrics = compute_aggregated_metrics([posting(1), posting(2)], [batch], REQUEST)
    assert metrics["top_skills"] == [
        {"skill": skill, "count": 2, "share_pct": 100.0} for skill in ("AI/ML", "Machine Learning", "PyTorch")
    ]


def test_countrywide_broadening_caps_demand_and_pay_without_raising_low_confidence():
    sample = [posting(index, salary_min=80_000) for index in range(35)]
    metrics = compute_aggregated_metrics(sample, [], REQUEST, location_broadened=True)
    assert metrics["location_broadened"] is True
    assert metrics["confidence_ceilings"] == {
        "demand": "Medium", "compensation": "Medium", "skills": "High", "market_dynamics": "High",
    }
    sparse = compute_aggregated_metrics(sample[:2], [], REQUEST, location_broadened=True)
    assert sparse["confidence_ceilings"]["demand"] == sparse["confidence_ceilings"]["compensation"] == "Low"


@pytest.mark.parametrize(("total", "paid", "share", "volume", "compensation"), [
    (50, 15, 30, "High", "High"), (30, 3, 10, "High", "Medium"),
    (15, 2, 13.3, "Medium", "Low"), (4, 0, 0, "Low", "Low"),
    (150, 5, 3.3, "High", "Medium"),
])
def test_confidence_rules(total, paid, share, volume, compensation):
    assert compute_confidence_ceilings(total, paid, share) == {
        "demand": volume, "skills": volume, "market_dynamics": volume, "compensation": compensation,
    }
