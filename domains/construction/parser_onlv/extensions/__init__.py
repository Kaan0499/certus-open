"""Parser extensions (WS-5) — additive modules beside the validated parser.

The parser core (``parser.py``, ``dialects.py``, ``normalize.py``) is part of
the validated trunk and stays untouched (P1). Extensions import it and add:
synonym expansion, unit conversion, Nachtrag (supplementary LV) deltas and a
bottom-up cost skeleton.
"""

from __future__ import annotations
