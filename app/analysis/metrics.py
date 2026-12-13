import math
import re
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from statistics import median, quantiles
from typing import Any

from app.graph.state import BatchExtraction, Confidence, HiringRequest, JobPosting

FX_RATES_TO_USD = {
    "USD": 1.0, "GBP": 1.27, "EUR": 1.08, "INR": 0.012, "CAD": 0.74,
    "AUD": 0.66, "NZD": 0.61, "SGD": 0.74, "BRL": 0.20, "PLN": 0.25,
    "ZAR": 0.054, "CHF": 1.12, "MXN": 0.058,
}
PERIOD_MULTIPLIERS = {"hourly": 2080, "daily": 260, "monthly": 12, "annual": 1}
HOURLY_HEURISTIC_CURRENCIES = {"USD", "GBP", "EUR", "CAD", "AUD", "SGD"}
ROLE_STOPWORDS = {"senior", "junior", "lead", "staff", "remote", "the", "and", "of", "ii", "iii", "sr", "jr"}
ROLE_SYNONYMS = {
    "data analyst": {"bi analyst", "analytics specialist", "business intelligence"},
    "software engineer": {"software developer", "programmer"},
    "registered nurse": {"rn"},
}
SKILL_ALIASES = {
    "postgres": "PostgreSQL", "postgresql": "PostgreSQL", "psql": "PostgreSQL",
    "k8s": "Kubernetes", "kubernetes": "Kubernetes", "js": "JavaScript", "javascript": "JavaScript",
    "ts": "TypeScript", "typescript": "TypeScript", "py": "Python", "python3": "Python", "python": "Python",
    "aws": "AWS", "amazon web services": "AWS", "azure": "Microsoft Azure", "ms azure": "Microsoft Azure",
    "gcp": "Google Cloud (GCP)", "google cloud": "Google Cloud (GCP)", "google cloud platform": "Google Cloud (GCP)",
    "powerbi": "Power BI", "power bi": "Power BI", "ms excel": "Excel", "microsoft excel": "Excel", "excel": "Excel",
    "sql server": "SQL Server", "mssql": "SQL Server", "t-sql": "SQL Server", "sql": "SQL",
    "node": "Node.js", "nodejs": "Node.js", "node.js": "Node.js", "react": "React", "reactjs": "React",
    "react.js": "React", "nextjs": "Next.js", "next.js": "Next.js", "golang": "Go", "go": "Go",
    "ci/cd": "CI/CD", "cicd": "CI/CD", "ml": "Machine Learning", "machine learning": "Machine Learning",
    "machine learning engineering": "Machine Learning", "ai": "AI/ML", "artificial intelligence": "AI/ML", "ai/ml": "AI/ML",
    "pytorch": "PyTorch", "tensorflow": "TensorFlow", "langchain": "LangChain", "langgraph": "LangGraph",
    "nlp": "NLP", "rag": "RAG", "mlops": "MLOps", "nosql": "NoSQL", "api": "API", "apis": "APIs",
    "html": "HTML", "css": "CSS", "github": "GitHub", "github actions": "GitHub Actions", "scikit-learn": "scikit-learn",
    "llm": "LLMs", "llms": "LLMs", "large language models": "LLMs", "docker": "Docker", "terraform": "Terraform",
    "snowflake": "Snowflake", "databricks": "Databricks", "spark": "Apache Spark", "pyspark": "Apache Spark",
    "tableau": "Tableau", "looker": "Looker", "dbt": "dbt", "airflow": "Apache Airflow",
}
EXCLUDED_SKILL_PHRASES = {"enterprise intelligence", "data unification", "knowledge platform", "knowledge platforms"}
EMPLOYER_ALIASES = {"gm": "General Motors", "g m": "General Motors", "general motors": "General Motors"}
EMPLOYER_SUFFIX = re.compile(r"(?:[\s,]+(?:pvt\.?\s+ltd|private\s+limited|inc(?:orporated)?|l\.?l\.?c|ltd)\.?)+$", re.IGNORECASE)


def _normalize(text: str) -> str:
    return " ".join(re.findall(r"[^\W_]+", text.casefold()))


def _employer_name(company: str) -> str:
    name = EMPLOYER_SUFFIX.sub("", " ".join(company.split()))
    return EMPLOYER_ALIASES.get(_normalize(name), name)


def _has_api_salary(posting: JobPosting) -> bool:
    return posting.salary_min is not None or posting.salary_max is not None


def deduplicate_and_filter_postings(
    postings: list[JobPosting], parsed_request: HiringRequest, *, assumptions: list[str] | None = None,
) -> list[JobPosting]:
    """Merge duplicate groups, prefer disclosed pay, then apply a light relevance gate."""
    roots = list(range(len(postings)))
    ids: dict[str, int] = {}
    fingerprints: dict[tuple[str, str, str], int] = {}

    def root(index: int) -> int:
        while roots[index] != index:
            roots[index] = roots[roots[index]]
            index = roots[index]
        return index

    for index, posting in enumerate(postings):
        fingerprint = (_normalize(posting.title), _normalize(_employer_name(posting.company)), _normalize(posting.location))
        matches = (ids.setdefault(posting.id, index), fingerprints.setdefault(fingerprint, index))
        for match in matches:
            groups = sorted((root(match), root(index)))
            roots[groups[1]] = groups[0]

    unique: dict[int, JobPosting] = {}
    for index, posting in enumerate(postings):
        group = root(index)
        saved = unique.get(group)
        if saved is None or (_has_api_salary(posting) and not posting.salary_is_predicted
                             and (not _has_api_salary(saved) or saved.salary_is_predicted)):
            unique[group] = posting

    role = _normalize(parsed_request.role)
    tokens = set(role.split()) - ROLE_STOPWORDS
    terms = tokens | {alias for title, aliases in ROLE_SYNONYMS.items() if title in role for alias in aliases}
    if not terms:
        return list(unique.values())
    pattern = re.compile(r"\b(?:" + "|".join(map(re.escape, sorted(terms))) + r")\b")
    relevant = [posting for posting in unique.values()
                if pattern.search(_normalize(f"{posting.title} {posting.description}"))]
    if len(tokens) >= 3 and len(relevant) < 0.3 * len(unique):
        if assumptions is not None:
            assumptions.append("The niche-role keyword filter excluded over 70% of deduplicated results. "
                               "All deduplicated results were kept, so some may be adjacent to the requested role.")
        return list(unique.values())
    return relevant


def annualize_salary(amount: float, currency: str, period: str | None = None,
                     assumptions: set[str] | None = None) -> float | None:
    if not math.isfinite(amount) or amount <= 0:
        return None
    multiplier = 1
    if period is None:
        if currency in HOURLY_HEURISTIC_CURRENCIES:
            if amount < 250:
                period = "hourly"
            elif amount < 1500:
                period = "daily"
            elif amount < 15000:
                period = "monthly"
        elif currency == "INR":
            if amount < 100:
                multiplier = 100_000
                period = "lakhs per year"
            elif 10_000 <= amount < 150_000:
                period = "monthly"
        if period and assumptions is not None:
            assumptions.add(f"Inferred {period} for some Adzuna {currency} salary values using amount thresholds.")
    annual = amount * PERIOD_MULTIPLIERS.get(period, multiplier)
    if currency == "INR":
        lower, upper = 100_000, 30_000_000
    else:
        rate = FX_RATES_TO_USD.get(currency)
        if rate is None:
            return None
        lower, upper = 5_000 / rate, 1_000_000 / rate
    return annual if lower <= annual <= upper else None


def canonicalize_skill(skill: str) -> str:
    cleaned = " ".join(skill.split())
    if _normalize(cleaned) in EXCLUDED_SKILL_PHRASES:
        return ""
    alias = re.sub(r"\s*/\s*", "/", cleaned.casefold())
    return SKILL_ALIASES.get(alias, cleaned.title())


def compute_confidence_ceilings(total_postings: int, disclosed_count: int,
                                disclosure_rate_pct: float, *, location_broadened: bool = False) -> dict[str, Confidence]:
    volume: Confidence = "High" if total_postings >= 30 else "Medium" if total_postings >= 10 else "Low"
    if disclosed_count >= 15 and disclosure_rate_pct >= 25:
        compensation: Confidence = "High"
    elif disclosed_count >= 5 or (disclosed_count >= 3 and disclosure_rate_pct >= 10):
        compensation = "Medium"
    else:
        compensation = "Low"
    demand: Confidence = "Medium" if location_broadened and volume == "High" else volume
    if location_broadened and compensation == "High":
        compensation = "Medium"
    return {"demand": demand, "skills": volume, "compensation": compensation, "market_dynamics": volume}


def _share(count: int, total: int) -> float:
    return round(100 * count / total, 1) if total else 0.0


def _rounded(value: float | None) -> float | None:
    return round(value, 2) if value is not None else None


def _rank(labels: dict[str, str], counts: Counter, total: int, key: str, limit: int) -> list[dict]:
    ranked = sorted(counts, key=lambda label: (-counts[label], label))[:limit]
    return [{key: labels[label], "count": counts[label], "share_pct": _share(counts[label], total)} for label in ranked]


def compute_aggregated_metrics(
    deduped_postings: list[JobPosting], batch_results: list[BatchExtraction], parsed_request: HiringRequest,
    *, now: datetime | None = None, location_broadened: bool = False,
) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    total = len(deduped_postings)
    ids = {posting.id for posting in deduped_postings}
    notes: set[str] = set()
    posting_skills: dict[str, set[str]] = defaultdict(set)
    skill_labels: dict[str, str] = {}
    text_salaries = {}
    for batch in sorted(batch_results, key=lambda result: result.batch_id):
        for extraction in batch.posting_skills:
            if extraction.posting_id in ids:
                for skill in filter(None, map(canonicalize_skill, extraction.skills)):
                    key = skill.casefold()
                    skill_labels.setdefault(key, skill)
                    posting_skills[extraction.posting_id].add(key)
        for salary in batch.text_extracted_salaries:
            text_salaries.setdefault(salary.posting_id, salary)

    employer_counts: Counter[str] = Counter()
    employer_labels: dict[str, str] = {}
    dated = []
    midpoints = []
    predicted = 0
    target_currency = parsed_request.currency
    for posting in deduped_postings:
        company = _employer_name(posting.company)
        if company.casefold() not in {"", "unknown", "confidential"}:
            employer_counts[company.casefold()] += 1
            employer_labels.setdefault(company.casefold(), company)
        try:
            created = datetime.fromisoformat(posting.created_at)
            age = now - (created if created.tzinfo else created.replace(tzinfo=UTC))
            if age >= timedelta(0):
                dated.append(age)
        except ValueError:
            pass

        bounds = (posting.salary_min, posting.salary_max)
        currency, period = posting.currency, None
        if _has_api_salary(posting):
            if posting.salary_is_predicted:
                predicted += 1
                continue
        elif posting.id in text_salaries:
            salary = text_salaries[posting.id]
            bounds, currency, period = (salary.min_amount, salary.max_amount), salary.currency, salary.period
        else:
            continue

        source_rate = FX_RATES_TO_USD.get(currency)
        target_rate = FX_RATES_TO_USD.get(target_currency)
        if not source_rate or not target_rate:
            notes.add(f"Pay in {currency} was excluded because the static FX table cannot normalize {currency} to {target_currency}.")
            continue
        valid = [annualize_salary(amount, currency, period, notes) for amount in bounds if amount is not None]
        valid = [amount for amount in valid if amount is not None]
        if valid:
            if currency != target_currency:
                notes.add(f"Converted {currency} to {target_currency} using static, illustrative FX rates "
                          f"({source_rate:g} USD per {currency} and {target_rate:g} USD per {target_currency}).")
            midpoints.append((sum(valid) / len(valid)) * source_rate / target_rate)

    disclosed = len(midpoints)
    p25, p75 = min(midpoints, default=None), max(midpoints, default=None)
    if disclosed >= 3:
        p25, _, p75 = quantiles(midpoints, method="inclusive")
    skills = Counter(skill for found in posting_skills.values() for skill in found)
    return {
        "total_postings": total,
        **{f"posted_last_{days}_days": sum(age <= timedelta(days=days) for age in dated) for days in (7, 14, 30)},
        "posted_older_than_30_days": sum(age > timedelta(days=30) for age in dated),
        "unknown_recency_count": total - len(dated),
        "top_employers": _rank(employer_labels, employer_counts, total, "company", 8),
        "distinct_employer_count": len(employer_counts),
        "undisclosed_employer_count": total - employer_counts.total(),
        "currency": target_currency,
        "disclosed_count": disclosed,
        "predicted_salary_count": predicted,
        "disclosure_rate_pct": _share(disclosed, total),
        "pay_status": "sufficient_data" if disclosed >= 3 else "insufficient_data",
        "p25": _rounded(p25), "median": _rounded(median(midpoints) if disclosed else None), "p75": _rounded(p75),
        "min_salary": _rounded(min(midpoints, default=None)), "max_salary": _rounded(max(midpoints, default=None)),
        "top_skills": _rank(skill_labels, skills, total, "skill", 15),
        "postings_with_skills": sum(bool(found) for found in posting_skills.values()),
        "location_broadened": location_broadened,
        "confidence_ceilings": compute_confidence_ceilings(total, disclosed, 100 * disclosed / total if total else 0.0,
                                                         location_broadened=location_broadened),
        "assumptions": sorted(notes),
    }
