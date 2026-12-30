.PHONY: help test test-frontend test-e2e test-all \
	lint lint-python lint-frontend lint-infra spellcheck typecheck \
	format format-python format-frontend tflint kics all ci ci-full \
	test-guards clean local

PORT ?= 4173

# Default target
help:
	@echo "KernelWorx - Build & Test Commands"
	@echo ""
	@echo "Testing:"
	@echo "  make test              - Run Python unit tests (pytest)"
	@echo "  make test-frontend     - Run TypeScript unit tests (vitest)"
	@echo "  make test-e2e          - Run Python E2E smoke tests (pytest-playwright)"
	@echo "  make test-all          - Run all tests (unit + guards + frontend + e2e)"
	@echo ""
	@echo "Linting & Type Checking:"
	@echo "  make lint              - Run all linters (Python + TypeScript)"
	@echo "  make lint-python       - Run Python linters (ruff + mypy)"
	@echo "  make lint-frontend     - Run TypeScript linters (eslint + tsc)"
	@echo "  make spellcheck        - Run spell check across the repo"
	@echo "  make typecheck         - Run type checkers (mypy + tsc)"
	@echo ""
	@echo "Formatting:"
	@echo "  make format            - Format all code (Python + TypeScript)"
	@echo "  make format-python     - Format Python code (ruff import sort + format)"
	@echo "  make format-frontend   - Format TypeScript code (prettier)"
	@echo ""
	@echo "Infrastructure Scanning:"
	@echo "  make lint-infra        - Run infrastructure checks (tflint + kics)"
	@echo "  make tflint            - Run tflint on OpenTofu code"
	@echo "  make kics              - Run KICS security scan"
	@echo ""
	@echo "Local Development:"
	@echo "  make local             - Start Floci, apply OpenTofu, build frontend, seed demo data, and serve http://localhost:4173 (RESET=1 to re-seed, PORT=4173)"
	@echo ""
	@echo "Comprehensive:"
	@echo "  make all               - Run everything (format + lint + typecheck + test + test-frontend)"
	@echo "  make ci                - Run CI pipeline (lint + typecheck + spellcheck + test + test-frontend + test-guards)"
	@echo "  make clean             - Clean generated files"

# Python unit tests
test:
	@echo "Running Python unit tests..."
	uv run pytest tests/unit --cov=src --cov-fail-under=100 -v

# TypeScript unit tests
test-frontend:
	@echo "Running TypeScript unit tests..."
	cd frontend && npm run test:coverage

# Python E2E smoke tests (pytest-playwright)
test-e2e:
	@echo "Running Python E2E smoke tests..."
	uv run pytest tests/e2e/ -v

# TypeScript guard tests
test-guards:
	@echo "Running TypeScript guard tests..."
	npm run test:guards

# Run all tests
test-all: test test-guards test-frontend test-e2e

# Python linting and type checking
lint-python:
	@echo "Running mypy..."
	uv run mypy src/
	@echo "Running ruff check..."
	uv run ruff check src/ tests/

# TypeScript linting and type checking
lint-frontend:
	@echo "Running eslint..."
	cd frontend && npm run lint
	@echo "Running TypeScript type check..."
	cd frontend && npm run typecheck

# Spell check across the repository
spellcheck:
	@echo "Running cspell..."
	frontend/node_modules/.bin/cspell --config cspell.json .

# All linting
lint: lint-python lint-frontend

# Type checking only
typecheck:
	@echo "Running mypy..."
	uv run mypy src/
	@echo "Running TypeScript type check..."
	cd frontend && npm run typecheck

# Format Python code
format-python:
	@echo "Formatting Python code..."
	uv run ruff check --select I --fix src/ tests/
	uv run ruff format src/ tests/

# Format TypeScript code
format-frontend:
	@echo "Formatting TypeScript code..."
	cd frontend && npm run format

# Format all code
format: format-python format-frontend

# Run tflint on infrastructure code
tflint:
	@echo "Running tflint on OpenTofu code..."
	cd tofu && tflint --init
	cd tofu && tflint --recursive

# Run KICS security scan
kics:
	@echo "Pulling KICS image..."
	docker pull checkmarx/kics:v2.1.20
	@echo "Running KICS security scan..."
	@mkdir -p tofu/kics-results
	docker run -t \
		-v "$(PWD)/tofu":/path:ro,z \
		-v "$(PWD)/tofu/kics-results":/results:z \
		checkmarx/kics:v2.1.20 scan \
		-p /path \
		--config /path/.kics.yml \
		--fail-on high,medium \
		-o /results \
		--report-formats json
	@echo "KICS results saved to tofu/kics-results/"

# All infrastructure checks (linting only, no deployment)
lint-infra: tflint kics

# Run everything (development workflow)
all: format lint typecheck test test-frontend

# Local CI pipeline (no live AWS required)
ci: lint typecheck spellcheck test test-frontend test-guards

# CI plus live E2E smoke tests (requires AWS credentials)
ci-full: ci test-e2e

# Start a complete local Floci environment with seeded demo data
local:
	uv run python scripts/local_env.py --port $(PORT) $(if $(filter 1,$(RESET)),--reset) $(if $(filter 1,$(SKIP_APPLY)),--skip-apply) $(if $(filter 1,$(NO_SERVE)),--no-serve)

# Clean generated files
clean:
	@echo "Cleaning generated files..."
	rm -rf htmlcov/
	rm -rf .coverage
	rm -rf .pytest_cache/
	rm -rf .mypy_cache/
	rm -rf .ruff_cache/
	rm -rf frontend/coverage/
	rm -rf frontend/playwright-report/
	rm -rf frontend/test-results/
	rm -rf tofu/kics-results/
	find . -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true
	find . -type d -name ".vitest" -exec rm -rf {} + 2>/dev/null || true
	@echo "Clean complete!"
