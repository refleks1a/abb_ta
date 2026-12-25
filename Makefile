.PHONY: up down reset logs check test test-unit types frontend-check

RAG_TEST_DATABASE_URL ?= postgresql+asyncpg://rag_svc:rag_local@127.0.0.1:5433/abb_test
APP_TEST_DATABASE_URL ?= postgresql+asyncpg://app_svc:app_local@127.0.0.1:5433/abb_test

up:            ## Build and start db, rag, api and refresh; wait until all are healthy
	docker compose up -d --build --wait

down:          ## Stop the stack, keep the database volume
	docker compose down

reset:         ## Stop the stack and delete the database volume (reruns db/init)
	docker compose down -v

logs:
	docker compose logs -f --tail=100

check:         ## Format check, lint, strict types for all Python packages
	uv run ruff format --check .
	uv run ruff check .
	uv run mypy

test:          ## Unit and integration tests (needs `docker compose up -d --wait db`)
	RAG_TEST_DATABASE_URL=$(RAG_TEST_DATABASE_URL) APP_TEST_DATABASE_URL=$(APP_TEST_DATABASE_URL) uv run pytest

test-unit:     ## Tests that need no database
	uv run pytest -m "not integration"

types:         ## Regenerate OpenAPI schema and frontend types after an API contract change
	uv run python scripts/export_openapi.py
	cd frontend && npm run gen:api

frontend-check:
	cd frontend && npm run lint && npm run typecheck && npm test && npm run build
