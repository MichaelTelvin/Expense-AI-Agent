.PHONY: install run playground test lint generate-traces grade init-db local-setup local-up local-down

install:
	uv sync --extra lint

local-setup:
	uv run --no-sync python scripts/configure_local.py

local-up:
	docker compose up -d --wait db
	$(MAKE) init-db

# Stop PostgreSQL while retaining the named volume and study records.
local-down:
	docker compose stop db

# Run ambient web service on port 8080 (serves Pub/Sub push triggers)
run:
	uv run --no-sync python -m uvicorn app.fast_api_app:app --host 0.0.0.0 --port 8080

# Run triggers and inspection UI together, sharing sessions on port 8080
playground:
	ENABLE_DEV_UI=1 uv run --no-sync python -m uvicorn app.fast_api_app:app --host 127.0.0.1 --port 8080

test:
	uv run --no-sync python -m pytest tests

# Initial ledger schema migration; uses EXPENSE_DATABASE_URL.
init-db:
	uv run --no-sync python -m expense_agent.init_db

lint:
	uv run --no-sync python -m ruff check expense_agent app scripts tests .agents/scripts
	uv run --no-sync python -m ruff format --check expense_agent app scripts tests .agents/scripts

# Custom in-process ADK generator automatically resumes HITL interrupts.
generate-traces:
	uv run --no-sync python -m tests.eval.generate_traces

# Regrade saved traces without rerunning workflow/model inference.
# Adapter avoids the SDK's unused GCS client demanding ADC for local files.
# Uses agents-cli's actual grading command and report/verdict implementation.
grade:
	uvx --from google-agents-cli==1.16.0 --with-editable . python tests/eval/grade_local.py
