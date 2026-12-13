# OnboardFlow

**Ask questions about any GitHub repository and get answers that cite exact files and lines.**

> **v3 is under active development** on the `v3` branch (not deployed yet).
> The previous version (v2: LangGraph multi-agent Q&A over a Qdrant vector index, with a
> Next.js frontend) is on `main` and at tag [`v2.0.0`](../../tree/v2.0.0).

## What works today
- **A web app**: paste a repo URL (or try the demo repo), watch it download, then ask questions.
  Answers stream in with the agent's search steps, and every `path:line` citation links to those
  exact lines on GitHub at the indexed commit. You can stop an answer midway.
- **Add a repo** by URL. The worker downloads that commit (shallow clone) and catalogues every
  file. Each commit is indexed once; adding it again is free and instant.
- **Ask questions** in a thread. One agent searches the real code with three tools (`grep`,
  `glob`, `read_file`), within fixed budgets (tool calls, turns, tokens, time), and streams a
  cited answer over SSE. It says so when the code doesn't answer the question.
- **Private threads**: a cookie identifies the owner; history lives on the server and is
  summarized when it grows long.
- **Your own OpenAI key**: send it in the `X-OpenAI-Key` header to ask about any repo. It is
  used for that request only and never stored or logged.
- **A free demo**: without a key, the server's key answers questions about one demo repo
  (`psf/requests` by default), with a daily dollar cap and a per-visitor hourly limit. When
  either runs out you get `429 Demo limit reached, add your own key`.
- **Disk cleanup**: repo copies unused for 7 days are deleted and re-downloaded automatically
  the next time someone asks about them.

Not done yet: deployment.

## Results (step 4 evaluation)
249 questions over 5 repos, each system graded by an LLM judge against reference answers.
Brackets are 95% bootstrap confidence intervals. Full report:
[`evals/reports/step04.md`](evals/reports/step04.md).

| System | Answer score, popular repos (0-100) | Answer score, fresh repos (0-100) | Right file in top 5 | Hallucinated when it should abstain | $ / question | p50 latency |
|---|---|---|---|---|---|---|
| no-context (same model, no code) | 91.5 [88.6, 94.0] | 27.4 [25.3, 29.9] | 98.2% | 0% (abstained 68%) | $0.0033 | 15.4 s |
| v2 | 44.3 [40.9, 47.8] | 34.8 [30.8, 39.2] | 87.3% | 65.8% | $0.0045 | 14.5 s |
| **v3** | **96.7** [95.2, 97.9] | **91.9** [90.2, 93.4] | 98.2% | **0%** (abstained 100%) | $0.0234 | 12.5 s |

On the fresh repos, v3 scores 57.1 points [52.8, 61.3] above v2 and 64.5 above the same model
without code.

**Read these numbers with the caveats:**
- **Different models.** v2 runs `gpt-4o-mini`, as shipped; v3 runs `gpt-6.1-terra`. The
  no-context row uses v3's model with no code access, to separate the model from the system.
- **Popular repos are memorized.** The model knows `requests` and `flask` from training, so
  no-context scores 91.5 there. The "fresh" repos are ones it doesn't know (no-context scores
  27.4), so they are the real test. File localization on popular repos is inflated the same way.
- **The judge is an LLM** (`gpt-6.2-sol`) from the same vendor as the answering model.
- **The fresh questions were drafted with AI** from the code and spot-checked by hand.
- **Small abstention set** (38 questions), hence the wide intervals in the full report.
- v3 costs about 5x more per question than v2 (it reads code with tools instead of one
  retrieval call), and 32% of its answers hit a budget and are marked partial.
- Popular-repo questions come from [SWE-QA-Bench](https://github.com/peng-weihan/SWE-QA-Bench)
  (Apache-2.0) and localization items from [SWE-bench](https://github.com/princeton-nlp/SWE-bench).
  The SWE-QA paper's best score (47.8, a ReAct agent on Claude 3.7 Sonnet) used a different
  judge and model, so it is not comparable to the numbers above.

## Run it locally
Requirements: Docker, [uv](https://docs.astral.sh/uv/), make.

```bash
cp .env.example .env    # set DATABASE__URL; OPENAI_API_KEY is optional (see below)
make install            # dependencies (locked)
make up                 # Postgres, waits until healthy
make migrate            # database schema
make dev                # API on http://localhost:8000
make worker             # background worker (in another terminal)
make web-dev            # web app on http://localhost:3000 (in another terminal)
```

Or use the API directly:

```bash
# Add a repo; poll GET /snapshots/{id} until "status": "ready"
curl -s localhost:8000/repos -H 'content-type: application/json' \
  -d '{"url": "https://github.com/psf/requests"}'

# Start a thread (keeps the owner cookie), then ask
curl -s -c jar -b jar localhost:8000/threads -H 'content-type: application/json' \
  -d '{"snapshot_id": "<snapshot id>"}'
curl -N -c jar -b jar localhost:8000/threads/<thread id>/messages \
  -H 'content-type: application/json' -H "X-OpenAI-Key: $MY_OPENAI_KEY" \
  -d '{"content": "How are redirects handled?"}'
```

Without `X-OpenAI-Key`, the server's `OPENAI_API_KEY` answers questions about the demo repo
only (`DEMO__REPO`, `DEMO__DAILY_BUDGET_USD`, `DEMO__QUESTIONS_PER_HOUR`). `GET /demo` shows
whether the demo is available. All settings and their defaults are in `.env.example`.

Checks: `make lint typecheck test` (API, evals and web), `make test-integration` (needs `make up`), `make audit`,
`make secrets-scan`. Evals: `make eval-estimate` (free), `make eval-quick`. Run `make help`
for everything.

## Repository layout
```
apps/api/   FastAPI backend and worker (Python 3.13, package `onboardflow`)
apps/web/   Next.js web app (proxies /api to the backend; API types generated from openapi.json)
evals/      eval harness, datasets, committed runs and reports
infra/      docker compose (Postgres; plus Qdrant only for re-running the v2 baseline)
```
