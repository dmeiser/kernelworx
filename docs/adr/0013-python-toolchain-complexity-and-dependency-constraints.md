# ADR-0013: Python 3.14 Floor, Dependency Constraints, and Complexity Gates

- **Status**: Accepted
- **Date**: 2026-12-20 (consolidates #403, #532, #768, KW-DEPS-PY-1)

## Context

Python tooling, Lambda runtime, CI, and dependency resolution share tightly coupled version constraints, and both backend and frontend enforce automated cyclomatic-complexity gates.

## Decision

### 1. Python 3.14 pinned floor (#768)

- Python `3.14` is the runtime across AWS Lambda (`tofu/application/modules/lambda/main.tf`), CI `setup-python`, `.python-version`, `pyproject.toml` (`requires-python = ">=3.14"`), and `ruff` (`target-version = "py314"`).
- Pinning `ruff` to `py314` deliberately enables PEP 758 unparenthesized multi-type `except A, B:` clauses. Guarded by `tests/unit/test_python_version_surfaces.py` and `tests/unit/test_except_syntax.py`.
- `tzdata` is an explicit runtime dependency so IANA timezone validation (`src/utils/unit_models.normalize_timezone`) does not depend on the Lambda base image shipping a tz database.

### 2. Python dependency refresh sharp edges (`KW-DEPS-PY-1`)

- Canonical refresh command: `uv lock --upgrade` (CI runs `uv sync --locked --dev`).
- **`ruff` capped `<0.16`**: `ruff 0.16.x` enables default pyupgrade rules (`UP006`/`UP045`/`UP017`/`UP035`/`UP037`, etc.) flagging ~1,600 pre-existing findings across `src/` + `tests/`. Do not lift `<0.16` during routine refreshes; migrate in a dedicated pass.
- **`boto3` coupled to `aiobotocore`**: `aiobotocore` pins `botocore==<X>` and `boto3` requires matching `botocore>=<X>,<X+1.0>`. Advance `aiobotocore` first to move `boto3` forward.
- **Benign `moto[lambda]` warning**: `moto` does not publish a `lambda` extra; the warning during `uv lock`/`uv sync` is harmless and does not gate Lambda mocking.

### 3. Complexity gates

- **Backend (#403)**: CI runs `uv run xenon --max-average A --max-absolute B --exclude '*payment_methods.py,*logging.py' src/`. Average CC must stay Grade A (`<=5`); no block may exceed Grade B (`<=10`). Excluded files hold legacy Grade C blocks (`delete_all_user_qr_codes` in `src/utils/payment_methods.py`, `StructuredLogger._log` in `src/utils/logging.py`). Drop exclusions as functions are refactored to `CC<=10`, then tighten `--max-absolute A`. (`src/handlers/admin_operations.py` was dropped in #457 after #402.)
- **Frontend (#532)**: `frontend/eslint.config.js` enforces `complexity: ['error', { max: 5 }]`. `frontend/scripts/check-complexity-disables.mjs` ratchets `eslint-disable` counts against `frontend/scripts/complexity-disables.baseline` (may only shrink).

## References

- `pyproject.toml`, `.github/workflows/ci.yml`
- `frontend/eslint.config.js`, `frontend/scripts/check-complexity-disables.mjs`, `frontend/scripts/complexity-disables.baseline`
- `tests/unit/test_python_version_surfaces.py`, `tests/unit/test_except_syntax.py`
- `frontend/tests/complexity-disables-ratchet.test.ts`
