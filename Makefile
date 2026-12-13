# OnboardFlow v3 developer commands. Run `make help` for the list.

API      := apps/api
UV       := uv --directory $(API)
UVE      := uv --directory evals
WEB      := apps/web
NPM      := npm --prefix $(WEB)
API_URL  ?= http://localhost:8000
EVAL     := $(UVE) run of-eval
RUN      ?= baseline
COMPOSE  := docker compose -f infra/docker-compose.yml

.DEFAULT_GOAL := help
.PHONY: help install up up-baseline down logs dev worker migrate db-check lint format typecheck \
        test test-integration check env-example audit secrets-scan eval-prepare eval-estimate eval-run eval-judge \
        eval-report eval-baseline eval-quick web-dev web-build web-types

help: ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-18s %s\n", $$1, $$2}'

install: ## Install backend, eval-harness and web dependencies (locked)
	$(UV) sync --locked
	$(UVE) sync --locked
	$(NPM) ci --no-audit --no-fund

up: ## Start Postgres and wait until healthy
	$(COMPOSE) up -d --wait

up-baseline: ## Start the Qdrant used only by the v2 baseline
	$(COMPOSE) --profile baseline up -d --wait qdrant-v2

down: ## Stop services (data volumes are kept)
	$(COMPOSE) --profile baseline down

logs: ## Tail service logs
	$(COMPOSE) logs -f

dev: ## Run the API with auto-reload on :8000
	$(UV) run uvicorn onboardflow.main:create_app --factory --reload --port 8000

worker: ## Run a background worker (ingest jobs)
	$(UV) run python -m onboardflow.worker

web-dev: ## Run the web app on :3000 (proxies /api to API_URL, default the local API)
	cd $(WEB) && API_URL=$(API_URL) npm run dev

web-build: ## Production build of the web app
	$(NPM) run build

web-types: ## Regenerate the web app's API types after changing the API
	$(UV) run python -m onboardflow.openapi > $(WEB)/openapi.json
	$(NPM) run gen:api

migrate: ## Apply database migrations
	$(UV) run alembic upgrade head

db-check: ## Fail if the models and the migrations have drifted apart
	$(UV) run alembic check

lint: ## Ruff lint + format check; ESLint for the web app
	$(UV) run ruff check .
	$(UV) run ruff format --check .
	$(UVE) run ruff check .
	$(UVE) run ruff format --check .
	$(NPM) run lint

format: ## Auto-format and fix lint where safe
	$(UV) run ruff format .
	$(UV) run ruff check --fix .
	$(UVE) run ruff format .
	$(UVE) run ruff check --fix .

typecheck: ## mypy (strict); tsc for the web app
	$(UV) run mypy
	$(UVE) run mypy
	$(NPM) run typecheck

test: ## Unit tests (no services, no network, no model calls)
	$(UV) run pytest
	$(UVE) run pytest
	$(NPM) test

test-integration: ## Integration + network tests (needs `make up` and internet)
	$(UV) run pytest -m "integration or network"

check: lint typecheck test ## Everything CI runs, except integration and security

env-example: ## Regenerate .env.example from the settings schema
	$(UV) run python -m onboardflow.settings > .env.example

# orjson (via langgraph/langsmith, not called by our code) has advisories with no fixed release
# yet. Drop these once a fix ships: `uv lock --upgrade-package orjson`.
AUDIT_IGNORE := PYSEC-2026-4403 PYSEC-2026-4404 PYSEC-2026-4405 PYSEC-2026-4406

audit: ## Scan locked dependencies for known vulnerabilities
	$(UV) export --frozen --no-dev --no-emit-project --format requirements-txt -o /tmp/onboardflow-requirements.txt
	uvx pip-audit --strict --disable-pip --require-hashes $(addprefix --ignore-vuln ,$(AUDIT_IGNORE)) -r /tmp/onboardflow-requirements.txt
	$(UVE) export --frozen --no-dev --no-emit-project --format requirements-txt -o /tmp/onboardflow-evals-requirements.txt
	uvx pip-audit --strict --disable-pip --require-hashes -r /tmp/onboardflow-evals-requirements.txt
	$(NPM) audit

secrets-scan: ## Scan the git history for committed secrets (gitleaks via Docker)
	docker run --rm -v "$(CURDIR):/repo" zricethezav/gitleaks:v8.30.1 git /repo --redact -v

eval-prepare: ## Rebuild public eval datasets (SWE-QA, SWE-bench) from pinned sources
	$(EVAL) prepare

eval-estimate: ## Print the cost estimate for run RUN (spends nothing)
	$(EVAL) estimate --run $(RUN)

eval-run: ## Run SYSTEM (no-context|v2) over all suites in run RUN
	$(EVAL) run --run $(RUN) --system $(SYSTEM) $(ARGS)

eval-judge: ## Judge every system's outputs in run RUN
	$(EVAL) judge --run $(RUN) $(ARGS)

eval-report: ## Write evals/reports/RUN.md
	$(EVAL) report --run $(RUN)

eval-baseline: up-baseline ## Step 2 baseline: no-context + v2, judged, reported
	$(EVAL) baseline --run $(RUN) $(ARGS)

eval-quick: ## Small cached subset (20 answer items) used as the PR gate
	$(EVAL) quick $(ARGS)

