# Connectors — exchange formats in & out of Certus

Certus speaks the Austrian/German construction-exchange dialects through a
uniform **connector** layer (`domains/construction/connectors/`).

## Contract

Every connector is a `Connector(name, detect, import_tender, export_quote?)`:

- `detect(data: bytes) -> float` — confidence in `[0,1]`; highest score wins.
- `import_tender(data, source_document_id) -> ONLVParseResult` — maps the
  external document into the FROZEN internal contracts. Lossless,
  meaning-preserving transforms only; anything the contracts cannot represent
  escalates typed (`ONLVContractEscalationError`) instead of being invented
  or coerced. **This safety line applies to every connector.**
- `export_quote(priced_lv) -> ExportResult` — projects a priced LV into the
  external format (only after the compliance gate + human confirmation have
  released it).

## Registered today

| Name | Import | Export | Notes |
|------|--------|--------|-------|
| `onlv` | ✅ ÖNORM A2063 + legacy `.ONLV` | via pipeline exporter (`export_onlv`) | native format |
| `gaeb` | ✅ GAEB XML (DA83/DA86), GAEB 2000, GAEB 90 fixed-format | ✅ GAEB DA86-style priced offer XML | reuses `parser_onlv/adapter_gaeb.py`; export emits unit prices + line totals per awarded position |

## Usage

```python
from domains.construction.connectors import registry  # side-effect registration
from domains.construction import connectors

fmt = connectors.detect_format(raw_bytes)  # 'onlv' | 'gaeb' | None
result = connectors.import_document(raw_bytes, "doc-001")
out = connectors.export_priced(priced_lv, "gaeb")  # ExportResult(bytes)
```

Unknown bytes raise a typed escalation — never a silent guess.

## Adding a connector

1. Create `connector_<name>.py` implementing the three callables.
2. `register(Connector(...))` at import time; add one import line to
   `registry.py`.
3. Tests: detection routing, import of a minimal real-shape sample, export
   well-formedness + price fidelity. See `tests/test_connectors.py`.

The same pattern extends to ABK/NEVARIS/RIB (they all emit/accept GAEB or
ÖNORM files), so those become configuration + certification work once trial
installs are available — no core changes required.
