import json
import re
from typing import TypeVar

from langchain_core.messages import (
    AIMessage,
    HumanMessage,
    RemoveMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.runnables import RunnableConfig
from langgraph.graph.message import REMOVE_ALL_MESSAGES
from langgraph.store.base import BaseStore
from langgraph.types import interrupt
from pydantic import BaseModel, ValidationError

from app.analysis.geo import is_countrywide_location, resolve_country_and_currency
from app.analysis.metrics import (
    FX_RATES_TO_USD,
    compute_aggregated_metrics,
    deduplicate_and_filter_postings,
)
from app.analysis.renderer import money, render_brief_markdown
from app.config import (
    Settings,
    build_chat_model,
    build_fallback_model,
    get_structured_chain,
)
from app.graph.state import (
    BatchExtraction,
    BatchWorkerInput,
    HiringRequest,
    Insight,
    IntakeAssessment,
    JobPosting,
    MarketBrief,
    MarketScoutState,
    Recommendations,
    RefinedRequestOutput,
    RunNotes,
    SearchPlan,
)
from app.prompts import templates
from app.tools.adzuna import search_adzuna_jobs

Model = TypeVar("Model", bound=BaseModel)
FETCH_CALL_LIMIT = 6
BROAD_LOCATIONS = {"texas", "california", "india", "usa", "us", "united states", "uk", "united kingdom", "canada", "australia"}
GENERIC_ROLES = {"engineer", "analyst", "manager", "developer", "consultant"}
TITLE_SYNONYMS = {"data analyst": "BI Analyst", "software engineer": "Software Developer"}
CURRENCY_NAMES = {
    "us dollars": "USD", "us dollar": "USD", "american dollars": "USD", "british pounds": "GBP",
    "pounds sterling": "GBP", "indian rupees": "INR", "canadian dollars": "CAD",
    "australian dollars": "AUD", "singapore dollars": "SGD", "euros": "EUR", "euro": "EUR",
    "£": "GBP", "€": "EUR", "₹": "INR",
}
CURRENCY_MENTION = re.compile(
    r"\b(?:" + "|".join([*map(str.lower, FX_RATES_TO_USD), *(name for name in CURRENCY_NAMES if name[0].isalpha())])
    + r")\b|[£€₹]",
)
QUANTITATIVE_TEXT = re.compile(
    r"\d|\b(?:one|two|three|four|five|six|seven|eight|nine|ten|dozens?|hundreds?|thousands?|millions?|percent)\b",
    flags=re.IGNORECASE,
)


class ModelInvocationError(RuntimeError):
    """A model request failed before it could supply validated output."""


def _structured(schema: type[Model], prompt: str, data: dict, *, reasoning: bool = False) -> Model:
    try:
        chain = get_structured_chain(schema, use_reasoning=reasoning)
        result = chain.invoke([SystemMessage(content=prompt), HumanMessage(content=json.dumps(data, ensure_ascii=False))])
        return result if isinstance(result, schema) else schema.model_validate(result)
    except Exception as error:
        raise ModelInvocationError("Structured model request failed.") from error


def _preferences_from_text(text: str) -> dict[str, str]:
    currencies = CURRENCY_MENTION.findall(text.casefold())
    modes = re.findall(r"\b(remote|hybrid|on[- ]?site|in[- ]office)\b", text, flags=re.IGNORECASE)
    mode = modes[0].lower() if modes else ""
    return ({"default_currency": CURRENCY_NAMES.get(currencies[-1], currencies[-1].upper())} if currencies else {}) | (
        {"default_work_mode": mode if mode in {"hybrid", "remote"} else "onsite"} if mode else {}
    )


def _fallback_request(text: str) -> HiringRequest:
    parts = re.split(r",|\s+in\s+", text.strip(), maxsplit=1, flags=re.IGNORECASE)
    role, location = parts[0].strip(), parts[1].strip() if len(parts) == 2 else ""
    location = re.split(r",\s*(?:hybrid|on[- ]?site|remote|pay\b|salary\b)", location, maxsplit=1, flags=re.IGNORECASE)[0]
    return HiringRequest(role=role, location=location)


def _questions(request: HiringRequest) -> list[str]:
    questions = []
    role = re.sub(r"^(?:senior|junior|lead|staff)\s+", "", request.role.strip().lower())
    if not role or role in GENERIC_ROLES:
        questions.append("What specific job title or specialty should this search focus on?")
    location = request.location.strip().lower()
    if not location or location == "remote" or (location in BROAD_LOCATIONS and request.work_mode != "remote"):
        questions.append("Which city or metro should this cover, or is it a country-wide remote search?")
    return questions


def _apply_preferences(request: HiringRequest, saved: dict, explicit: dict) -> HiringRequest:
    preferences = saved | explicit
    country, currency = resolve_country_and_currency(
        request.location, request.country_code, request.currency, preferences.get("default_currency"),
    )
    return HiringRequest.model_validate(request.model_dump() | {
        "country_code": country,
        "currency": currency,
        "work_mode": preferences.get("default_work_mode", request.work_mode),
    })


def intake_node(state: MarketScoutState, *, store: BaseStore) -> dict:
    item = store.get((state["user_id"], "preferences"), "defaults")
    saved = item.value if item else {}
    raw = state["raw_input"]
    notes = []
    if isinstance(raw, HiringRequest):
        parsed = raw
        explicit = {f"default_{field}": getattr(raw, field) for field in {"currency", "work_mode"}
                    & raw.model_fields_set if getattr(raw, field) is not None}
        questions = []
    else:
        explicit = _preferences_from_text(raw)
        try:
            result = _structured(IntakeAssessment, templates.INTAKE_SYSTEM_PROMPT,
                                 {"raw_input": raw, "user_preferences": saved})
            parsed = result.parsed_request
            questions = [] if result.is_clear else result.clarifying_questions
        except ModelInvocationError:
            parsed = _fallback_request(raw)
            questions = []
            notes.append("Intake model unavailable. Parsed the request with basic title and location rules.")
    parsed = _apply_preferences(parsed, saved, explicit)
    required_questions = _questions(parsed)
    if not questions:
        questions = required_questions
    return {"parsed_request": parsed, "is_clear": not questions, "clarifying_questions": questions,
            "user_preferences": saved, "explicit_preferences": explicit, "retry_count": 0,
            "plan_approved": False, "location_broadened": False, "assumptions": notes}


def clarify_user_node(state: MarketScoutState) -> dict:
    reply = interrupt({"type": "clarification", "questions": state["clarifying_questions"],
                       "parsed_so_far": state["parsed_request"].model_dump()})
    return {"user_answers": str(reply) if reply is not None else ""}


def refine_request_node(state: MarketScoutState) -> dict:
    original = state["parsed_request"]
    answer = state.get("user_answers") or ""
    explicit = state["explicit_preferences"] | _preferences_from_text(answer)
    vague = not answer.strip() or bool(re.search(r"\b(?:not sure|idk|anything|whatever|no preference)\b", answer.lower()))
    try:
        result = _structured(RefinedRequestOutput, templates.REFINE_REQUEST_SYSTEM_PROMPT, {
            "parsed_request": original.model_dump(), "clarifying_questions": state["clarifying_questions"],
            "user_answers": answer, "user_preferences": state["user_preferences"],
            "raw_input": state["raw_input"] if isinstance(state["raw_input"], str) else original.model_dump(),
        })
        parsed, notes = result.parsed_request, result.assumptions
    except ModelInvocationError:
        supplied = _fallback_request(answer) if not vague else original
        fields = original.model_dump()
        if supplied.location:
            fields.update(supplied.model_dump())
        elif supplied.role and not vague:
            if len(state["clarifying_questions"]) == 1 and original.role.casefold() not in GENERIC_ROLES:
                location_only = _fallback_request(f"{original.role}, {supplied.role}")
                fields.update(location_only.model_dump())
            else:
                fields["role"] = supplied.role
        parsed = HiringRequest.model_validate(fields)
        notes = ["Refinement model unavailable. Applied the available clarification with basic parsing rules."]

    role = parsed.role.strip() or original.role.strip()
    location = parsed.location.strip() or original.location.strip()
    if not role or role.casefold() in GENERIC_ROLES:
        role = {"engineer": "Software Engineer", "developer": "Software Developer", "analyst": "Data Analyst",
                "manager": "Operations Manager", "consultant": "Management Consultant"}.get(role.casefold(), "Software Engineer")
        notes.append(f"Assumed {role} for the unspecified role or specialty.")
    if not location or location.casefold() == "remote":
        location = f"Country-wide ({parsed.country_code.upper()})"
        notes.append(f"Used {location} because the clarification did not identify a metro.")
    elif vague and location.casefold() in BROAD_LOCATIONS:
        notes.append(f"Kept the broad location {location} because the clarification did not identify a metro.")
    if vague and not notes:
        notes.append(f"The clarification was nonspecific. Proceeded with {role} in {location}.")
    parsed = parsed.model_copy(update={"role": role, "location": location})
    return {"parsed_request": _apply_preferences(parsed, state["user_preferences"], explicit),
            "explicit_preferences": explicit, "is_clear": True, "assumptions": notes}


def plan_search_node(state: MarketScoutState) -> dict:
    request = state["parsed_request"]
    plan_notes = []
    if request.work_mode not in {None, "any"}:
        plan_notes.append(f"Requested work mode: {request.work_mode}. Adzuna results may omit work-mode details.")
    try:
        plan = _structured(SearchPlan, templates.PLAN_SEARCH_SYSTEM_PROMPT, {"request": request.model_dump()})
    except ModelInvocationError:
        alternate = next((alias for role, alias in TITLE_SYNONYMS.items() if role in request.role.casefold()), None)
        variants = [request.role] + ([alternate] if alternate else [])
        location = "" if request.location.lower().startswith(("remote", "country-wide")) else request.location.split(",")[0].strip()
        plan = SearchPlan(title_variants=variants, location_query=location, country_code=request.country_code,
                          rationale="Search the requested title and market.")
        plan_notes.append("Planning model unavailable. Used the requested title and market to build the plan.")
    return {"search_plan": plan.model_copy(update={"country_code": request.country_code, "max_days_old": 30,
                                                  "target_postings": 100}), "assumptions": plan_notes}


def approve_plan_node(state: MarketScoutState, config: RunnableConfig) -> dict:
    plan = state["search_plan"]
    notes = []
    if config.get("configurable", {}).get("auto_approve_plan", False):
        return {"plan_approved": True}
    decision = interrupt({"type": "plan_approval", "search_plan": plan.model_dump(),
                          "instructions": "Approve as-is or edit titles, location, and maximum posting age."})
    edits = {key: value for key, value in decision.items() if key in {"title_variants", "location_query", "max_days_old"}} if isinstance(decision, dict) else {}
    try:
        edited = SearchPlan.model_validate(plan.model_dump() | edits)
    except ValidationError:
        edited = plan
        notes.append("The plan edits were invalid. Used the displayed search plan.")
    changed = [f"{key}={getattr(edited, key)!r}" for key in edits if getattr(edited, key) != getattr(plan, key)]
    if changed:
        notes.append(f"Approved search plan edits: {', '.join(changed)}.")
    return {"search_plan": edited, "plan_approved": True, "assumptions": notes}


def _tool_payload(message: ToolMessage) -> dict:
    if message.status == "error":
        return {"error": "The Adzuna search tool could not complete the query."}
    try:
        result = json.loads(message.content) if isinstance(message.content, str) else None
    except json.JSONDecodeError:
        result = None
    return result if isinstance(result, dict) else {"error": "Adzuna tool returned an invalid response."}


def _fetch_model(messages: list, remaining: int, plan: SearchPlan) -> AIMessage:
    history = []
    for message in messages:
        if isinstance(message, ToolMessage):
            result = _tool_payload(message)
            summary = {key: result.get(key) for key in ("status", "query", "total_available", "fetched_count", "error")}
            history.append(ToolMessage(content=json.dumps(summary), tool_call_id=message.tool_call_id))
        else:
            history.append(message)
    prompt = [SystemMessage(content=f"{templates.FETCH_AGENT_SYSTEM_PROMPT}\nRemaining call budget: {remaining}."),
              HumanMessage(content=plan.model_dump_json()), *history]
    settings = Settings()
    try:
        return build_chat_model(settings=settings).bind_tools([search_adzuna_jobs]).invoke(prompt)
    except Exception as primary_error:
        try:
            fallback = build_fallback_model(settings)
            if fallback is not None:
                return fallback.bind_tools([search_adzuna_jobs]).invoke(prompt)
        except Exception as error:
            raise ModelInvocationError("Tool-calling model request failed.") from error
        raise ModelInvocationError("Tool-calling model request failed.") from primary_error


def _search_call(plan: SearchPlan, variant: str, page: int, call_id: str) -> dict:
    return {"name": search_adzuna_jobs.name, "id": call_id, "type": "tool_call", "args": {
        "what": variant, "country_code": plan.country_code, "where": plan.location_query,
        "max_days_old": plan.max_days_old, "page": page, "results_per_page": 50,
    }}


def fetch_agent_node(state: MarketScoutState) -> dict:
    plan = state["search_plan"]
    messages = state.get("fetch_messages", [])
    prior = [call for message in messages if isinstance(message, AIMessage) for call in message.tool_calls]
    used = {(call["args"]["what"], call["args"]["page"]) for call in prior}
    remaining = FETCH_CALL_LIMIT - len(prior)
    if remaining <= 0:
        return {"fetch_messages": [AIMessage(content="Search call limit reached.")]}
    notes = []
    try:
        proposed = _fetch_model(messages, remaining, plan).tool_calls
    except ModelInvocationError:
        proposed = []
        if not prior:
            notes.append("The search planner model was unavailable. Executed the approved variants directly.")
    # Always execute a first page for each approved variant before spending the budget on extra pages.
    required = [(title, 1) for title in plan.title_variants if (title, 1) not in used]
    candidates = list(required)
    for call in proposed:
        args = call.get("args", {})
        title, page = args.get("what"), args.get("page", 1)
        if call.get("name") == search_adzuna_jobs.name and title in plan.title_variants and page in (1, 2):
            candidates.append((title, int(page)))
    primary = plan.title_variants[0]
    results = [_tool_payload(message) for message in messages if isinstance(message, ToolMessage)]
    fetched = sum(data.get("fetched_count", 0) for data in results if isinstance(data.get("fetched_count"), int))
    if fetched < plan.target_postings and any(
        data.get("query", {}).get("what") == primary and data.get("query", {}).get("page") == 1
        and isinstance(data.get("total_available"), int) and data["total_available"] > 50
        and data.get("fetched_count") == 50 for data in results if isinstance(data.get("query"), dict)
    ):
        candidates.append((primary, 2))
    fresh = [pair for pair in dict.fromkeys(candidates) if pair not in used][:remaining]
    calls = [_search_call(plan, title, page, f"search-{state['retry_count']}-{len(prior) + index}")
             for index, (title, page) in enumerate(fresh)]
    return {"fetch_messages": [AIMessage(content="" if calls else "Search finished.", tool_calls=calls)], "assumptions": notes}


def dedupe_filter_node(state: MarketScoutState) -> dict:
    raw = list(state.get("raw_postings", []))
    errors, notes = [], []
    for message in state.get("fetch_messages", []):
        if not isinstance(message, ToolMessage):
            continue
        payload = _tool_payload(message)
        if payload.get("error"):
            errors.append(str(payload["error"]))
        postings = payload.get("postings", [])
        if not isinstance(postings, list):
            errors.append("Adzuna tool returned an invalid postings list.")
            continue
        for row in postings:
            try:
                raw.append(JobPosting.model_validate(row))
            except ValidationError:
                errors.append("Skipped a malformed Adzuna posting.")
    deduped = deduplicate_and_filter_postings(raw, state["parsed_request"], assumptions=notes)
    return {"raw_postings": raw, "deduped_postings": deduped,
            "api_errors": [error for error in dict.fromkeys(errors) if error not in state.get("api_errors", [])],
            "assumptions": [note for note in notes if note not in state.get("assumptions", [])]}


def broaden_plan_node(state: MarketScoutState) -> dict:
    plan = state["search_plan"]
    count = state["retry_count"] + 1
    try:
        proposal = _structured(SearchPlan, templates.BROADEN_PLAN_SYSTEM_PROMPT,
                               {"plan": plan.model_dump(), "retry": count, "request": state["parsed_request"].model_dump()})
    except ModelInvocationError:
        proposal = None
    if count == 1:
        fallback_synonyms = [alias for role, alias in TITLE_SYNONYMS.items() if role in plan.title_variants[0].casefold()]
        proposed = proposal.title_variants if proposal else []
        variants = list(dict.fromkeys([*plan.title_variants, *proposed, *fallback_synonyms]))[:4]
        location = plan.location_query
    else:
        variants = plan.title_variants
        location = proposal.location_query.strip() if proposal else ""
        if location.casefold() == plan.location_query.strip().casefold() or is_countrywide_location(location, plan.country_code):
            location = ""
    location_broadened = count == 2 and not location and not is_countrywide_location(plan.location_query, plan.country_code)
    days = max(plan.max_days_old, 60 if count == 1 else 90)
    scope = location or "country-wide"
    note = f"Retry {count}: {len(state['deduped_postings'])} relevant postings before searching {', '.join(variants)} in {scope} over {days} days."
    expanded = plan.model_copy(update={"title_variants": variants, "location_query": location,
                                       "max_days_old": days, "rationale": note})
    return {"search_plan": expanded, "retry_count": count, "location_broadened": location_broadened, "assumptions": [note],
            "fetch_messages": [RemoveMessage(id=REMOVE_ALL_MESSAGES)]}


def analyze_batch_worker(worker: BatchWorkerInput) -> dict:
    postings = {posting.id: posting for posting in worker["postings"]}
    data = [{"posting_id": posting.id, "title": posting.title, "description": posting.description[:1200],
             "api_salary_missing": posting.salary_min is None and posting.salary_max is None}
            for posting in postings.values()]
    try:
        extraction = _structured(BatchExtraction, templates.BATCH_ANALYSIS_SYSTEM_PROMPT, {
            "batch_id": worker["batch_id"], "target_role": worker["target_role"],
            "target_currency": worker["target_currency"], "postings": data,
        })
    except ModelInvocationError:
        extraction = BatchExtraction(batch_id=worker["batch_id"], posting_count=len(data), extraction_failed=True)
    scoped = extraction.model_copy(update={
        "batch_id": worker["batch_id"], "posting_count": len(data),
        "posting_skills": [row for row in extraction.posting_skills if row.posting_id in postings],
        "text_extracted_salaries": [row for row in extraction.text_extracted_salaries if row.posting_id in postings],
    })
    return {"batch_results": [scoped]}


def aggregate_metrics_node(state: MarketScoutState) -> dict:
    batches = state.get("batch_results", [])
    metrics = compute_aggregated_metrics(state["deduped_postings"], batches, state["parsed_request"],
                                         location_broadened=state.get("location_broadened", False))
    notes = list(metrics["assumptions"])
    if metrics["total_postings"] < Settings().min_postings_threshold:
        notes.append("The relevant posting sample is below the search threshold. Treat market conclusions as directional.")
    missing = sum(batch.posting_count for batch in batches if batch.extraction_failed)
    if missing:
        notes.append(f"Skill and text-pay extraction was unavailable for {missing} postings. API fields were retained.")
    return {"aggregated_metrics": metrics, "assumptions": notes}


def generate_brief_node(state: MarketScoutState) -> dict:
    request, metrics = state["parsed_request"], state["aggregated_metrics"]
    total, paid, currency = metrics["total_postings"], metrics["disclosed_count"], request.currency
    skills = metrics["top_skills"]
    skill_evidence = metrics["postings_with_skills"]
    salary_band = (f"{money(metrics['p25'], currency)} to {money(metrics['p75'], currency)} annually"
                   if paid >= 3 else "Insufficient employer-disclosed pay for an annual salary recommendation")
    scope_note = ""
    target = f"{request.role} in {request.location}"
    posting_count = f"{total:,} relevant {'posting' if total == 1 else 'postings'}"
    if metrics.get("location_broadened", False):
        scope_note = " The search expanded to broader national data because city-level postings were scarce."
        if total:
            demand_summary = (f"The search analyzed {posting_count} using broader national data "
                              f"because city-level postings for {target} were scarce.")
        else:
            demand_summary = (f"No relevant postings were found for {target}, even after expanding to broader national data "
                              "because city-level postings were scarce.")
    else:
        demand_summary = (f"The search analyzed {posting_count} for {target}."
                          if total else f"No relevant postings were found for {target}.")
    pay_summary = (f"Median annual employer-disclosed pay was {money(metrics['median'], currency)}."
                   if paid >= 3 else "Employer-disclosed pay was too sparse to report an annual median.")
    leaders = [row["skill"] for row in skills[:3]]
    if len(leaders) > 1:
        skill_summary = f"The most requested skills were {', '.join(leaders[:-1])} and {leaders[-1]}."
    elif leaders:
        skill_summary = f"The most requested skill was {leaders[0]}."
    else:
        skill_summary = "No concrete skills could be confirmed from the postings."
    summary = f"{demand_summary} {pay_summary} {skill_summary}"

    outlook = "Competitive" if total >= 30 and metrics["distinct_employer_count"] >= 8 else "Favourable"
    reason = ("Multiple employers are advertising the role in the sampled market." if outlook == "Competitive" else
              "Observed posting demand appears limited in this sample." if total else
              "Provisional label because the search returned no postings to classify competition.")
    notes = RunNotes(questions_asked=state.get("clarifying_questions", []), user_answers=state.get("user_answers"),
                     raw_postings_fetched=len(state.get("raw_postings", [])), postings_analyzed=total,
                     retries_used=state["retry_count"], assumptions=state.get("assumptions", []),
                     api_errors=state.get("api_errors", []))
    options: MarketBrief | None = None
    try:
        options = _structured(MarketBrief, templates.GENERATE_BRIEF_SYSTEM_PROMPT, {
            "request": request.model_dump(), "aggregated_metrics": metrics, "run_notes": notes.model_dump(),
        }, reasoning=True)
    except ModelInvocationError:
        notes.assumptions.append("The synthesis model was unavailable. Used the deterministic evidence brief.")
    confidence_rank = {"Low": 0, "Medium": 1, "High": 2}
    proposed_confidence = {item.category: item.confidence for item in options.insights} if options else {}
    findings = [
        ("demand", f"Analyzed {total} relevant postings, including {metrics['posted_last_7_days']} posted in the last 7 days."
         + scope_note, total),
        ("compensation", f"{paid} postings contributed usable employer-disclosed pay ({metrics['disclosure_rate_pct']:.1f}%). "
         + (f"Median annual pay was {money(metrics['median'], currency)}." if paid >= 3 else
            "There is insufficient evidence for a recommended pay band.") + scope_note, paid),
        ("skills", f"{skills[0]['skill']} led the extracted skills with {skills[0]['count']} postings."
         if skills else "No concrete skills were extracted from the available postings.", skill_evidence),
    ]
    insights = []
    for category, finding, count in findings:
        ceiling = metrics["confidence_ceilings"][category]
        if count == 0:
            ceiling = "Low"
        confidence = min(ceiling, proposed_confidence.get(category, ceiling), key=confidence_rank.__getitem__)
        insights.append(Insight(category=category, finding=finding, confidence=confidence, evidence_count=count))

    title = request.role
    recommended_skills = [row["skill"] for row in skills[:7]]
    if options and total:
        # Python composes the executive summary from verified metrics. The outlook reason stays qualitative.
        enough_postings = total >= Settings().min_postings_threshold
        if enough_postings and options.hiring_outlook_reason.strip() and not QUANTITATIVE_TEXT.search(options.hiring_outlook_reason):
            outlook, reason = options.hiring_outlook, options.hiring_outlook_reason
        if options.recommendations.suggested_job_title in state["search_plan"].title_variants:
            title = options.recommendations.suggested_job_title
        chosen = list(dict.fromkeys(skill for skill in options.recommendations.top_skills_to_lead_with if skill in recommended_skills))
        if chosen:
            recommended_skills = list(dict.fromkeys([*chosen, *recommended_skills]))[:max(min(3, len(recommended_skills)), len(chosen))]
    brief = MarketBrief(role=request.role, location=request.location, currency=currency, summary=summary,
                       insights=insights, recommendations=Recommendations(suggested_job_title=title,
                           salary_band=salary_band, top_skills_to_lead_with=recommended_skills),
                       hiring_outlook=outlook, hiring_outlook_reason=reason, run_notes=notes)
    return {"market_brief": brief, "markdown_brief": render_brief_markdown(brief, metrics)}


def save_memory_node(state: MarketScoutState, *, store: BaseStore) -> dict:
    namespace = (state["user_id"], "preferences")
    existing = store.get(namespace, "defaults")
    saved = existing.value if existing else {}
    updated = saved | state["explicit_preferences"]
    if updated != saved:
        store.put(namespace, "defaults", updated)
    return {"user_preferences": updated}
