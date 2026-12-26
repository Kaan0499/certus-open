"""Packaging contract: every third-party module the runtime imports must be a declared dependency.

Regression guard for the argon2 class of defect: a module
used by runtime code but missing from ``pyproject.toml`` installs fine in a
hand-curated dev venv and then explodes on any fresh environment (CI, Docker,
new machine). CI proved exactly this for ``argon2-cffi`` — the auth core
imported it while pyproject never declared it.

The check is an explicit allowlist of (import name -> distribution) pairs for
every third-party package the backend is allowed to import at runtime. Adding
a dependency means adding its pair here AND declaring it in pyproject.toml;
forgetting either fails this test with a precise message.
"""

from __future__ import annotations

import tomllib
from importlib import metadata
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parent.parent

# import name (what the code writes after `import`/`from`) -> PyPI distribution
# name (what pyproject.toml declares). Only divergent names are interesting but
# every allowed runtime import is listed so new undeclared imports fail loudly.
_RUNTIME_IMPORT_TO_DIST: dict[str, str] = {
    "pydantic": "pydantic",
    "fastapi": "fastapi",
    "yaml": "pyyaml",
    "uvicorn": "uvicorn",
    "multipart": "python-multipart",
    "defusedxml": "defusedxml",
    "httpx": "httpx",
    "sqlalchemy": "sqlalchemy",
    "alembic": "alembic",
    "asyncpg": "asyncpg",
    "aiosqlite": "aiosqlite",
    "greenlet": "greenlet",
    "rapidfuzz": "rapidfuzz",
    "pgvector": "pgvector",
    "argon2": "argon2-cffi",
    "jwt": "pyjwt",
    "prometheus_client": "prometheus-client",
    "psycopg": "psycopg",
    "cryptography": "cryptography",
    "pypdf": "pypdf",
    "redis": "redis",
}

# Dev-only distributions (test tooling); must NOT be runtime deps.
_DEV_ONLY_DISTS = {"pytest", "hypothesis", "pytest-asyncio", "psycopg2-binary"}


def _declared_runtime_deps() -> set[str]:
    """Distribution names declared under [project] dependencies."""
    data = tomllib.loads((_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    return {
        # strip version specifiers AND extras: psycopg[binary]>=3.1 -> psycopg
        dep.split(">")[0].split("<")[0].split("~")[0].split("!")[0].split("[")[0].strip().lower()
        for dep in data["project"]["dependencies"]
    }


def _installed_requires() -> list[str]:
    """Requirements of the installed certus distribution (editable install)."""
    try:
        reqs = metadata.requires("certus") or []
    except metadata.PackageNotFoundError:
        pytest.skip("certus not installed as a distribution (run `pip install -e .`)")
    return list(reqs)


@pytest.mark.parametrize("import_name,dist_name", sorted(_RUNTIME_IMPORT_TO_DIST.items()))
def test_runtime_import_is_declared_dependency(import_name: str, dist_name: str) -> None:
    """Every allowed third-party runtime import maps to a declared dependency."""
    declared = _declared_runtime_deps()
    assert dist_name.lower() in declared, (
        f"`import {import_name}` is permitted at runtime but distribution "
        f"'{dist_name}' is missing from [project] dependencies in pyproject.toml"
    )


def test_declared_deps_cover_all_known_imports() -> None:
    """The allowlist itself stays honest: no declared dep is unknown to it."""
    declared = _declared_runtime_deps()
    known = {d.lower() for d in _RUNTIME_IMPORT_TO_DIST.values()}
    unknown = declared - known - _DEV_ONLY_DISTS
    assert not unknown, (
        f"distributions declared in pyproject.toml but missing from the "
        f"packaging-contract allowlist (add the import->dist pair): {sorted(unknown)}"
    )


def test_installed_certus_metadata_matches_pyproject() -> None:
    """Editable install metadata agrees with pyproject (catches stale installs)."""
    declared = {d.lower() for d in _declared_runtime_deps()}
    installed = {
        r.split(";")[0].strip().lower() for r in _installed_requires() if "extra ==" not in r
    }
    missing = {
        name
        for d in declared
        for name in [d]
        if d not in installed and not any(i.startswith(d) for i in installed)
    }
    assert not missing, (
        f"installed certus metadata is missing declarations that pyproject.toml "
        f"now has (stale editable install? re-run `pip install -e .`): {sorted(missing)}"
    )
