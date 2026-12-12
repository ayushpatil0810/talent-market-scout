import html
import json
import math
import re
from typing import Any

import httpx
from langchain_core.tools import tool
from pydantic import BaseModel, Field
from tenacity import retry, retry_if_exception, stop_after_attempt, wait_exponential

from app.config import Settings
from app.graph.state import JobPosting

COUNTRY_CURRENCY_MAP = {
    "us": "USD", "gb": "GBP", "in": "INR", "ca": "CAD", "au": "AUD",
    "de": "EUR", "fr": "EUR", "nl": "EUR", "es": "EUR", "it": "EUR",
    "at": "EUR", "be": "EUR", "sg": "SGD", "nz": "NZD", "br": "BRL",
    "pl": "PLN", "za": "ZAR", "ch": "CHF", "mx": "MXN",
}


class AdzunaSearchInput(BaseModel):
    what: str = Field(min_length=1, description="Job title or keyword query")
    country_code: str = Field(default="us", description="Two-letter Adzuna country code")
    where: str = Field(default="", description="City or region, or empty for a country-wide search")
    max_days_old: int = Field(default=30, ge=1, le=180)
    page: int = Field(default=1, ge=1, le=10)
    results_per_page: int = Field(default=50, ge=10, le=50)


def _should_retry(error: BaseException) -> bool:
    if isinstance(error, (httpx.TimeoutException, httpx.ConnectError)):
        return True
    if isinstance(error, httpx.HTTPStatusError):
        status = error.response.status_code
        return status == 429 or 500 <= status < 600
    return False


@retry(retry=retry_if_exception(_should_retry), stop=stop_after_attempt(3),
       wait=wait_exponential(multiplier=1, min=1, max=8), reraise=True)
def _fetch_page(client: httpx.Client, url: str, params: dict[str, str | int]) -> Any:
    response = client.get(url, params=params)
    response.raise_for_status()
    return response.json()


def _salary(value: Any) -> float | None:
    try:
        amount = float(value)
    except (ValueError, TypeError, OverflowError):
        return None
    return amount if math.isfinite(amount) and amount > 0 else None


def _nested_text(record: dict, key: str) -> str:
    nested = record.get(key)
    return str(nested.get("display_name") or "Unknown") if isinstance(nested, dict) else "Unknown"


def _compact_posting(record: dict, currency: str, variant: str) -> JobPosting:
    description = re.sub(r"<[^>]+>", " ", html.unescape(str(record.get("description") or "")))
    url = str(record.get("redirect_url") or "")
    return JobPosting(
        id=str(record["id"]), title=str(record["title"]),
        company=_nested_text(record, "company"), location=_nested_text(record, "location"),
        description=" ".join(description.split())[:1500],
        salary_min=_salary(record.get("salary_min")), salary_max=_salary(record.get("salary_max")),
        salary_is_predicted=str(record.get("salary_is_predicted", "0")).lower() in {"1", "true"},
        currency=currency, created_at=str(record.get("created") or ""),
        url=url if url.startswith(("https://", "http://")) else "", search_variant=variant,
    )


@tool(args_schema=AdzunaSearchInput)
def search_adzuna_jobs(what: str, country_code: str = "us", where: str = "",
                       max_days_old: int = 30, page: int = 1, results_per_page: int = 50) -> str:
    """Search Adzuna for job postings and return a compact JSON page or error."""
    country = country_code.strip().lower()
    query = {"what": what, "where": where, "country_code": country, "page": page}
    result = {"status": "error", "query": query, "total_available": 0,
              "fetched_count": 0, "postings": [], "error": None}
    if country not in COUNTRY_CURRENCY_MAP:
        result["error"] = f"Unsupported Adzuna country. Supported codes: {', '.join(sorted(COUNTRY_CURRENCY_MAP))}."
        return json.dumps(result)

    settings = Settings()
    key = settings.adzuna_app_key.get_secret_value()
    if not settings.adzuna_app_id or not key:
        result["error"] = "Configure ADZUNA_APP_ID and ADZUNA_APP_KEY to search Adzuna."
        return json.dumps(result)

    params = {"app_id": settings.adzuna_app_id, "app_key": key, "what": what,
              "results_per_page": results_per_page, "max_days_old": max_days_old,
              "sort_by": "relevance", "content-type": "application/json"}
    if where:
        params["where"] = where
    try:
        with httpx.Client(timeout=httpx.Timeout(10.0, connect=5.0)) as client:
            data = _fetch_page(client, f"https://api.adzuna.com/v1/api/jobs/{country}/search/{page}", params)
        if not isinstance(data, dict) or not isinstance(data.get("results"), list):
            raise ValueError("Invalid Adzuna results")
        postings = [
            _compact_posting(record, COUNTRY_CURRENCY_MAP[country], what).model_dump()
            for record in data["results"] if isinstance(record, dict) and record.get("id") and record.get("title")
        ]
        result.update(status="ok", total_available=int(data.get("count", len(postings))),
                      fetched_count=len(postings), postings=postings)
    except httpx.HTTPStatusError as error:
        status = error.response.status_code
        suffix = " after 3 attempts" if _should_retry(error) else ""
        result["error"] = f"Adzuna returned HTTP {status}{suffix}."
    except (httpx.TimeoutException, httpx.ConnectError):
        result["error"] = "Adzuna could not be reached after 3 attempts."
    except httpx.HTTPError:
        result["error"] = "Adzuna returned a network error."
    except (ValueError, TypeError, OverflowError):
        result["error"] = "Adzuna returned an invalid search response."
    return json.dumps(result, ensure_ascii=False)
