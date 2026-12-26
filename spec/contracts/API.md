# spec/contracts — Real API Signatures

This file is the **only** source of truth for contract method signatures.
Do not guess from memory — always verify here.

---

## base.py

### `CertusModel(BaseModel)`
Base for all Certus contracts. `extra="forbid"`, `validate_assignment=True`.

### `Citation(CertusModel)`
```python
source_document_id: str          # min_length=1
page: Optional[int]              # ge=1
clause: Optional[str]            # max_length=None
snippet: Optional[str]           # max_length=2000
bbox: Optional[tuple[float, float, float, float]]
# Methods
def locator(self) -> str: ...    # "source_document_id:p.N:clause"
```

### Primitives
```python
Confidence = Annotated[float, Field(ge=0.0, le=1.0)]
CurrencyCode = Annotated[str, Field(pattern=r"^[A-Z]{3}$", default="EUR")]
UnitOfMeasure = Annotated[str, Field(min_length=1, max_length=4)]
Kurztext = Annotated[str, Field(min_length=1, max_length=60)]
OenormCode = Annotated[str, Field(pattern=r"^[A-Z0-9]{2}$")]
# Orchestrator-approved widening (correction-wave Task A): the official XSD
# defines hgnr/ognr/lgnr/ulgnr/gtnr as length-2 keystring [A-Z0-9]*; real ULG
# codes are alphanumeric ("TA", "B1", "K1"...). Accepts strictly more.
OenormIndex = Annotated[str, Field(pattern=r"^[A-Z]$")]
Quantity = Annotated[Decimal, ...]   # exactly 3 decimal places
Money = Annotated[Decimal, ...]      # exactly 2 decimal places
UnitPrice = Money
Percent = Annotated[Decimal, ...]    # 2 decimal places
```

### Utility
```python
def utc_now() -> datetime: ...
def new_id(prefix: str = "") -> str: ...   # e.g. "pkg_a1b2c3d4"
```

---

## tender.py

### `HierarchyLevel(IntEnum)`
HAUPTGRUPPE=1, OBERGRUPPE=2, LEISTUNGSGRUPPE=3, UNTERLEISTUNGSGRUPPE=4, POSITION=5

### `ItemType(str, Enum)`
GRUNDPOSITION, EVENTUALPOSITION, ZUSCHLAGSPOSITION, PAUSCHALPOSITION

### `PriceStatus(str, Enum)`
UNPRICED, PRICED

### `HierarchyNode(CertusModel)`
```python
level: HierarchyLevel
path: tuple[OenormCode, ...]    # len(path) == level
bezeichnung: Kurztext
langtext: Optional[str]
citation: Optional[Citation]
# Properties
def code(self) -> str: ...           # path[-1]
def parent_path(self) -> tuple[str, ...]: ...
def dotted(self) -> str: ...         # "01.02.03.04"
```

### `Hierarchy(CertusModel)`
```python
nodes: list[HierarchyNode]
# Methods
def get(self, path: tuple[str, ...]) -> Optional[HierarchyNode]: ...
def contains(self, path: tuple[str, ...]) -> bool: ...
def children(self, path: tuple[str, ...]) -> list[HierarchyNode]: ...
```

### `Position(CertusModel)`
```python
hauptgruppe: OenormCode
obergruppe: OenormCode
leistungsgruppe: OenormCode
unterleistungsgruppe: OenormCode
ordinal: OenormCode
index: Optional[OenormIndex]
kurztext: Kurztext
langtext: Optional[str]
quantity: Quantity
unit: UnitOfMeasure
item_type: ItemType = ItemType.GRUNDPOSITION
is_z_position: bool = False
lb_reference: Optional[str]
zuschlag_basis: Optional[str]
zuschlag_percent: Optional[Percent]
wesentliche_position: bool = False
citation: Optional[Citation]
# Properties
def group_path(self) -> tuple[str, str, str, str]: ...
def position_number(self) -> str: ...        # "Z01.02.03.04.05A"
def oenorm_short_number(self) -> str: ...    # "030405A"
def counts_toward_total(self) -> bool: ...
```

### `StructuredTender(CertusModel)`
```python
tender_id: str                    # default_factory=new_id("tnd")
title: str                        # min_length=1
auftraggeber: Optional[str]
source_document_id: str           # min_length=1
currency: CurrencyCode = "EUR"
price_status: PriceStatus = PriceStatus.UNPRICED
hierarchy: Hierarchy
positions: list[Position]         # min_length=1
onlv_version: Optional[str]
umsatzsteuer_percent: Percent = Decimal("20.00")
# Methods
def by_number(self, position_number: str) -> Optional[Position]: ...
# Properties
def position_numbers(self) -> list[str]: ...
```

---

## extraction.py

### `SourceFormat(str, Enum)`
ONLV, PDF, EXCEL, CSV, EMAIL, IMAGE, OTHER

### `GroundingStatus(str, Enum)`
GROUNDED, NEEDS_REVIEW, UNGROUNDED

### `ExtractedField(CertusModel, Generic[T])`
```python
name: str                         # min_length=1
value: Optional[T]
confidence: Confidence
citation: Optional[Citation]      # None => UNGROUNDED
extractor: Optional[str]
reviewed_by: Optional[str]
notes: Optional[str]              # max_length=2000
# Properties
def status(self) -> GroundingStatus: ...
def is_grounded(self) -> bool: ...     # citation is not None
def is_usable(self) -> bool: ...       # status == GROUNDED
# Methods
def require_grounded(self) -> T: ...   # raises ValueError if ungrounded or None
```

### `ExtractionResult(CertusModel)`
```python
extraction_id: str                # default_factory=new_id("ext")
source_document_id: str
source_format: SourceFormat
extracted_at: datetime
fields: list[ExtractedField[Any]]
extractor: Optional[str]
model: Optional[str]
payload: Optional[dict[str, Any]]
errors: list[str]
# Methods
def get(self, name: str) -> Optional[ExtractedField[Any]]: ...
def grounded(self) -> list[ExtractedField[Any]]: ...      # ONLY these downstream
def ungrounded(self) -> list[ExtractedField[Any]]: ...
def needs_review(self) -> list[ExtractedField[Any]]: ...
def usable_values(self) -> dict[str, Any]: ...            # {name: value}
# Properties
def mean_confidence(self) -> float: ...
def is_fully_grounded(self) -> bool: ...
```

---

## packaging.py

### `Trade(str, Enum)`
BAUMEISTER, ERDBAU, ABBRUCH, BETON, MAURER, ZIMMERER, DACHDECKER, SPENGLER,
ABDICHTUNG, FENSTER, TROCKENBAU, ESTRICH, FLIESEN, MALER, BODENBELAG, ELEKTRO,
HEIZUNG, LUEFTUNG, SANITAER, AUFZUG, GERUEST, AUSSENANLAGEN, SONSTIGES

### `PackageStatus(str, Enum)`
DRAFT, READY, DISPATCHED, QUOTED, PRICED

### `PackageLine(CertusModel)`
```python
position_number: str              # min_length=1
confidence: Confidence = 1.0
rationale: Optional[str]          # max_length=1000
```

### `TradePackage(CertusModel)`
```python
package_id: str                   # default_factory=new_id("pkg")
tender_id: str
trade: Trade
name: str                         # min_length=1, max_length=120
status: PackageStatus = PackageStatus.DRAFT
lines: list[PackageLine]          # min_length=1
los: Optional[str]
currency: CurrencyCode = "EUR"
estimated_value: Optional[Money]
notes: Optional[str]              # max_length=4000
# Properties
def position_numbers(self) -> list[str]: ...
def size(self) -> int: ...
```

### `TradePackageSet(CertusModel)`
```python
tender_id: str
packages: list[TradePackage]
unassigned: list[str]             # position numbers no rule matched
# Properties
def covered_positions(self) -> set[str]: ...
def covers(self, position_numbers: list[str]) -> bool: ...
```

---

## supplier.py

### Constants
```python
TOKEN_MIN_LEN = 32
EMAIL_PATTERN = r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$"
```

### `SupplierSource(str, Enum)`
UPLOADED_LIST, MANUAL, PRIOR_PROJECT

### `Supplier(CertusModel)`
```python
supplier_id: str                  # default_factory=new_id("sup")
name: str                         # min_length=1, max_length=200
source: SupplierSource
email: Optional[Email]
contact_person: Optional[str]     # max_length=120
phone: Optional[str]              # max_length=40
uid_number: Optional[str]         # pattern=r"^ATU\d{8}$"
firmenbuchnummer: Optional[str]   # max_length=20
trades: list[Trade]
postal_code: Optional[str]        # max_length=10
city: Optional[str]               # max_length=120
country: str = "AT"               # pattern=r"^[A-Z]{2}$"
languages: list[str] = ["de"]
active: bool = True
notes: Optional[str]              # max_length=4000
# Properties
def is_contactable(self) -> bool: ...   # active and email
```

### `SupplierMatch(CertusModel)`
```python
package_id: str
supplier_id: str
score: Confidence
reasons: list[str]
```

### `RequestChannel(str, Enum)`
EMAIL, PORTAL_LINK, MANUAL

### `RequestStatus(str, Enum)`
DRAFT, SENT, OPENED, RESPONDED, DECLINED, EXPIRED, FAILED

### `PriceRequest(CertusModel)`
```python
request_id: str                   # default_factory=new_id("req")
tender_id: str
package_id: str
supplier_id: str
token: str                        # default_factory=new_token, min_length=TOKEN_MIN_LEN
channel: RequestChannel = RequestChannel.EMAIL
status: RequestStatus = RequestStatus.DRAFT
created_at: datetime
sent_at: Optional[datetime]
due_at: Optional[datetime]
subject: Optional[str]            # max_length=200
body_preview: Optional[str]       # max_length=8000
disclosed_positions: list[str]
# Properties
def is_open(self) -> bool: ...
```

### `QuoteLine(CertusModel)`
```python
position_number: str
unit_price: UnitPrice
quantity: Optional[Quantity]
unit: Optional[UnitOfMeasure]
total_price: Optional[Money]
lead_time_days: Optional[int]    # ge=0
confidence: Confidence
citation: Optional[Citation]
alternative: bool = False
remark: Optional[str]             # max_length=2000
# Properties
def is_grounded(self) -> bool: ...    # citation is not None
```

### `QuoteStatus(str, Enum)`
RECEIVED, PARSED, ACCEPTED, REJECTED, DECLINED

### `SupplierQuote(CertusModel)`
```python
quote_id: str                     # default_factory=new_id("qte")
request_id: str
token: str                        # min_length=TOKEN_MIN_LEN
tender_id: str
package_id: str
supplier_id: str
status: QuoteStatus = QuoteStatus.RECEIVED
received_at: datetime
valid_until: Optional[datetime]
currency: CurrencyCode = "EUR"
lines: list[QuoteLine]
nachlass_percent: Optional[Quantity]
stated_total: Optional[Money]
source_document_id: str
source_format: SourceFormat
extraction_id: Optional[str]
conditions: list[str]
# Properties
def grounded_lines(self) -> list[QuoteLine]: ...   # lines where citation is not None
def priced_position_numbers(self) -> list[str]: ...
```

### Utility
```python
def new_token() -> str: ...   # secrets.token_urlsafe(32)
```

---

## priced.py

### `line_total(quantity: Decimal, unit_price: Decimal) -> Decimal`
Positionspreis = quantity × unit_price, rounded HALF_UP to 2dp. **The single
sanctioned rounding rule in Certus.**

### `PriceOrigin(str, Enum)`
SUPPLIER_QUOTE, HISTORICAL, ESTIMATE, MANUAL

### `PriceComponents(CertusModel)`
```python
lohnanteil: Optional[Money]
sonstiges: Optional[Money]
# Methods
def sum(self) -> Optional[Decimal]: ...
```

### `PricedPosition(CertusModel)`
```python
position_number: str
kurztext: str                     # max_length=60
quantity: Quantity
unit: UnitOfMeasure
item_type: ItemType
unit_price: UnitPrice
components: Optional[PriceComponents]
origin: PriceOrigin
source_quote_id: Optional[str]
source_supplier_id: Optional[str]
citation: Optional[Citation]
confidence: Confidence = 1.0
reviewed_by: Optional[str]
notes: Optional[str]              # max_length=2000
# Properties
def total_price(self) -> Decimal: ...      # line_total(quantity, unit_price)
def counts_toward_total(self) -> bool: ... # False for Eventualposition
```

### `PreisspiegelCell(CertusModel)`
```python
supplier_id: str
quote_id: str
unit_price: Optional[UnitPrice]
confidence: Confidence = 1.0
citation: Optional[Citation]
is_outlier: bool = False
remark: Optional[str]             # max_length=1000
```

### `PreisspiegelRow(CertusModel)`
```python
position_number: str
quantity: Quantity
unit: UnitOfMeasure
cells: list[PreisspiegelCell]
selected_supplier_id: Optional[str]
selection_rationale: Optional[str]  # max_length=1000
# Properties
def quoted_prices(self) -> list[Decimal]: ...
def cheapest(self) -> Optional[PreisspiegelCell]: ...
```

### `Preisspiegel(CertusModel)`
```python
preisspiegel_id: str              # default_factory=new_id("pss")
tender_id: str
package_ids: list[str]
supplier_ids: list[str]
currency: CurrencyCode = "EUR"
generated_at: datetime
rows: list[PreisspiegelRow]
gaps: list[str]                   # position numbers with no usable quote
# Properties
def coverage(self) -> float: ...  # share of rows with selected price [0,1]
```

### `PricedLV(CertusModel)`
```python
priced_lv_id: str                 # default_factory=new_id("plv")
tender_id: str
source_document_id: str
currency: CurrencyCode = "EUR"
created_at: datetime
positions: list[PricedPosition]   # min_length=1
preisspiegel_id: Optional[str]
umsatzsteuer_percent: Percent = Decimal("20.00")
nachlass_percent: Optional[Percent]
approved_by: Optional[str]
approved_at: Optional[datetime]
# Properties
def nettosumme(self) -> Decimal: ...              # excludes Eventualposition
def eventual_summe(self) -> Decimal: ...
def nettosumme_nach_nachlass(self) -> Decimal: ...
def umsatzsteuer(self) -> Decimal: ...
def bruttosumme(self) -> Decimal: ...
def is_approved(self) -> bool: ...
```

---

## compliance.py

### `Severity(str, Enum)`
KO, WARNING, INFO

### `RuleDomain(str, Enum)`
SCHEMA, OENORM, COMPLETENESS, ARITHMETIC, PROVENANCE, ROUNDTRIP, COMMERCIAL

### `Violation(CertusModel)`
```python
violation_id: str                 # default_factory=new_id("vio")
code: str                         # pattern=r"^[A-Z0-9_.]+$", max_length=64
severity: Severity
domain: RuleDomain = RuleDomain.OENORM
message: str                      # min_length=1, max_length=2000
position_number: Optional[str]
field_path: Optional[str]
rule_reference: Optional[str]
observed: Optional[str]           # max_length=2000
expected: Optional[str]           # max_length=2000
remediation: Optional[str]        # max_length=2000
citation: Optional[Citation]
acknowledged_by: Optional[str]
# Properties
def is_blocking(self) -> bool: ...
```

### `ComplianceReport(CertusModel)`
```python
report_id: str                    # default_factory=new_id("cmp")
tender_id: str
subject_id: str
subject_type: str
checked_at: datetime
validator_version: Optional[str]
rules_run: list[str]
violations: list[Violation]
# Methods
def by_severity(self, severity: Severity) -> list[Violation]: ...
def assert_exportable(self) -> None: ...   # raises if any KO
def summary(self) -> dict[str, int]: ...   # {"KO": N, "WARNING": N, "INFO": N}
# Properties
def ko_violations(self) -> list[Violation]: ...
def warnings(self) -> list[Violation]: ...
def export_blocked(self) -> bool: ...       # any KO present
def passed(self) -> bool: ...               # not export_blocked
def unacknowledged_warnings(self) -> list[Violation]: ...
```

---

## ledger.py

### `Role(str, Enum)`
ARCHITECT, WORKER, REVIEWER, INTEGRATOR, HUMAN

### `Status(str, Enum)`
PENDING, READY, IN_PROGRESS, BLOCKED, IN_REVIEW, COMPLETED, FAILED, CANCELLED

### `Event(str, Enum)`
STARTED, PROGRESS, DECISION, BLOCKED, HANDOFF, REVIEW_REQUESTED, REVIEW_PASSED,
REVIEW_FAILED, COMPLETED, FAILED, ESCALATED, HUMAN_OVERRIDE

### `ModelTier(str, Enum)`
LIGHT, STANDARD, HEAVY

### `TaskNode(CertusModel)`
```python
id: str                           # pattern=r"^T\d{2}$"
title: str                        # min_length=1, max_length=200
description: Optional[str]        # max_length=8000
role: Role = Role.WORKER
status: Status = Status.PENDING
model_tier: ModelTier = ModelTier.STANDARD
depends_on: list[str]
file_scope: list[str]
reads: list[str]
acceptance_criteria: list[str]    # min_length=1
contracts: list[str]
produces: list[str]
owner: Optional[str]
# Properties
def is_terminal(self) -> bool: ...
```

### `TaskGraph(CertusModel)`
```python
version: str = "v0-contracts"
project: str = "certus"
tasks: list[TaskNode]
# Methods
def get(self, task_id: str) -> Optional[TaskNode]: ...
def ready(self) -> list[TaskNode]: ...
```

### `LedgerEntry(CertusModel)`
```python
id: str                           # default_factory=new_id("led")
ts: datetime
task_id: str
agent_id: str
model: str
role: Role
event: Event
summary: str                      # min_length=1, max_length=8000
decisions: list[str]
artifacts: list[str]
errors: list[str]
next_actions: list[str]
confidence: Confidence
citations: list[str]
duration_ms: Optional[int]        # ge=0
parent_entry_id: Optional[str]
# Methods
def to_jsonl(self) -> str: ...
@classmethod
def from_jsonl(cls, line: str) -> LedgerEntry: ...
```

### Utility
```python
def append_entry(path: Any, entry: LedgerEntry) -> None: ...
def read_entries(path: Any) -> list[LedgerEntry]: ...
```
