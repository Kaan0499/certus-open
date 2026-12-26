# Architecture Decision Records (ADRs)

This directory holds the citable, org-grade record of architect-level decisions for
Certus. Each carries a Status, Date, Deciders, Context, Decision, and Consequences. Number 0020
covered internal branch handling and was left out of the open-source release.

ADRs are **Accepted** unless a later ADR supersedes them. `spec/contracts/` is frozen
(decision D11); no ADR may require editing it. To propose a new decision, write
`ADR-00NN.md` following the MADR template (Status/Date/Deciders/Context/Decision/
Consequences), and open a PR — do not edit
existing ADRs; supersede with a new one.

## Index

| # | Title | Status |
|---|-------|--------|
| 0001 | Contract freeze at v0-contracts and escalation discipline | Accepted |
| 0002 | ÖNORM A 2063 five-level hierarchy and Position invariants | Accepted |
| 0003 | Money and rounding discipline | Accepted |
| 0004 | Grounding discipline: citation=None → UNGROUNDED → excluded | Accepted |
| 0005 | Append-only JSONL ledger as audit trail | Accepted |
| 0006 | CertusModel strictness and rejection of EmailStr | Accepted |
| 0007 | Suppliers never authenticate | Accepted |
| 0008 | T05 separation boundary and untrusted-output envelope | Accepted |
| 0009 | Compliance backstop rules are first-class | Accepted |
| 0010 | One persistence layer: db/ wins | Accepted |
| 0011 | argon2id and DB-backed users replace PBKDF2/JSON | Accepted |
| 0012 | RLS keyed on app.tenant_id GUC; users excluded | Accepted |
| 0013 | GDPR erasure as owner-gated DELETE org with FK CASCADE | Accepted |
| 0014 | Durable pipeline surface: snapshots, outbox, audit mirror | Accepted |
| 0015 | uuid4 minting for concurrent uploads | Accepted |
| 0016 | EU-only model hosting guard without explicit opt-in | Accepted |
| 0017 | Mandatory human confirmation gate from authenticated identity | Accepted |
| 0018 | Stdlib-only LLM HTTP, DeepSeek v4 Flash dev model, max_tokens 16384 | Accepted |
| 0019 | Native Windows stack and M3 hardening decisions | Accepted |
| 0021 | Typed error hierarchies per domain; bare Exception forbidden | Accepted |
| 0022 | Ruff as the single lint and format authority | Accepted |
| 0023 | Mypy strictness scope: core+domains strict, pydantic.mypy required | Accepted |
| 0024 | Dependency-update policy: Dependabot over Renovate, pip-audit blocking | Accepted |
