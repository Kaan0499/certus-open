"""T10: FastAPI surface for the orchestrator pipeline.

    from app.api import create_app

``create_app`` wires the pipeline orchestrator (core/orchestration) behind
typed endpoints; the T05 model_call and the T07 rulebook are injected at app
creation so no ML runtime is required.
"""

from .main import create_app

__all__ = ["create_app"]
