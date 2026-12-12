# Talent Market Scout architecture

## Architecture

The agent starts by parsing a hiring request and reading saved settings from the LangGraph Store under the user ID. A typed `StateGraph` routes the request to clarification or directly to search planning. The plan defines title variants, an Adzuna country and location, and an age window. A bound LangChain tool fetches the postings. The graph caps tool calls per round and expands the search at most twice when the relevant sample is small. Each round retains the previous postings and filters the combined sample by role relevance.

Python deduplicates the postings using IDs and normalized title, employer, and location, preferring records with employer-disclosed salary. LangGraph `Send()` passes chunks of up to 40 postings to independent extraction workers. For 240 postings, six workers can run in parallel, and the `operator.add` reducer preserves their results for aggregation. Each worker reads a bounded description excerpt and produces skills and any explicit text pay from postings without API salary values. Pydantic validates structured model outputs, and the model chain retries and can switch to a configured fallback.

Python computes posting counts, recency, employer and skill shares, annualized salary midpoints, quartiles, and confidence ceilings. The reasoning model supplies qualitative interpretation and selects grounded recommendations. The final node uses the Python metrics for quantified findings and attaches the run notes from graph state. A deterministic brief is available when the synthesis provider fails. The CLI emits JSON, Markdown, and a run log with the final plan and metrics.

## Human-in-the-Loop

For an ambiguous request, `interrupt()` sends one to three questions and the parsed fields to the client. Both the CLI and FastAPI resume with `Command(resume=...)` on the original `thread_id`. FastAPI holds one compiled graph with the SQLite checkpointer and Store for its lifespan and runs blocking calls in a threadpool. React reads the saved thread from browser session storage and restores its checkpoint through the API after a refresh. Refinement records assumptions for vague replies and moves forward after one clarification. The run notes preserve the questions and the answer. Search plan approval uses a second checkpoint and accepts edits to titles, location, and maximum posting age. The optional auto-approval flag bypasses that pause. The Store retains explicitly chosen currency and work mode across threads.

## Failure Modes (Be Honest)

Adzuna coverage varies by geography and excludes postings from boards outside its index. Employer-disclosed pay can skew toward regions with pay transparency rules or employers that choose to publish certain bands. Salary period inference and illustrative static exchange rates can affect normalized ranges. API-predicted salary stays outside disclosed-pay statistics, and the brief withholds a recommended band when it has fewer than three usable disclosures. Exact fingerprints miss some cross-board copies when job titles or employer names are reworded. A light relevance gate can also admit adjacent roles, particularly after a niche query broadens. Language models can miss rare acronyms or conflate similar tools. Job posting activity measures one side of the hiring market, so conclusions about available candidates require other data. Provider errors and partial extraction appear in the run notes.

## What's Next

Add independent public sources to improve geographic coverage and allow agreement checks across providers. Evaluate semantic deduplication on labeled examples, focusing on the cost of merging distinct jobs. Persist dated aggregates after defining stable market segments so that users can compare hiring and disclosure trends over time. Build prompt and output evaluations for ambiguity, role relevance, unusual skills, and text salaries, with reference cases that can be rerun on every model change.
