"""Trust layer for the Certus LV pipeline.

Deterministic, LLM-independent flagging of positions the system is NOT sure
about, so a human reviewer sees them explicitly (never silently guessed).

Modules:
  * contingent.py  — flags CONDITIONAL/CONTINGENT positions (P1).
  * conformance.py — standard-text conformance gate vs the Austrian LB corpus (P2).
  * flag_report.py — unified per-position flag report + review worksheet (P5).
"""
