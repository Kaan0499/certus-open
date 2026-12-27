# Canonical development commands for Certus.
#
# CI uses the underlying commands directly; this file is the developer contract.
#
# Targets: demo · dev · test · test-web · lint · format · typecheck · security ·
#          coverage · openapi · contracts · release-check

PY ?= python
WEB := app/web

.PHONY: help demo dev test test-web lint format typecheck security coverage openapi contracts release-check

help:
	@echo "demo           start the demo with made-up data"
	@echo "dev            install editable + web deps"
	@echo "test           backend suite (serial, canonical)"
	@echo "test-web       vitest suite"
	@echo "lint           ruff (+ web eslint when node_modules present)"
	@echo "format         ruff format + prettier write"
	@echo "typecheck      mypy strict (core+domains) + tsc -b"
	@echo "security       gitleaks + bandit + pip-audit"
	@echo "coverage       backend suite with coverage gate"
	@echo "openapi        export current OpenAPI schema to docs/openapi.json"
	@echo "contracts      architecture import-contract check (import-linter)"
	@echo "release-check  everything CI gates, locally"

demo:
	./scripts/demo.sh

dev:
	$(PY) -m pip install -e ".[dev]"
	cd $(WEB) && npm ci

test:
	$(PY) -m pytest -q -p no:cacheprovider

test-web:
	cd $(WEB) && npx vitest run

lint:
	$(PY) -m ruff check app core domains db tests scripts

format:
	$(PY) -m ruff format app core domains db tests scripts
	$(PY) -m ruff check --fix app core domains db tests scripts

typecheck:
	$(PY) -m mypy core domains

security:
	gitleaks detect --config .gitleaks.toml --redact
	$(PY) -m bandit -q -r core domains app
	$(PY) -m pip_audit

coverage:
	$(PY) -m pytest -q -p no:cacheprovider \
	  --cov=core --cov=domains --cov=db --cov=app/api \
	  --cov-report=term-missing:skip-covered \
	  --cov-fail-under=85

openapi:
	$(PY) scripts/export_openapi.py

contracts:
	lint-imports

release-check: lint typecheck security contracts coverage test
	@echo "release-check: all gates green"
