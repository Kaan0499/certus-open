/**
 * Gewerke (Trade) display helpers for the suppliers screens.
 *
 * The backend contract (spec/contracts/packaging.py) serializes the Trade
 * enum as its string values ("Baumeisterarbeiten", …). The screens also
 * defensively accept the enum member names ("BAUMEISTER", …) and umlaut
 * spellings ("Lüftungstechnik") so that supplier records from any wire form
 * render correct German short labels ("Baumeister", …). Unknown values pass
 * through verbatim — nothing is ever fabricated.
 */

export interface TradeOption {
  /** Canonical serialized Trade value (what the backend stores). */
  value: string;
  /** German short display label. */
  label: string;
}

/** German short labels, keyed by the normalized form of Trade value or name. */
const TRADE_LABELS: Record<string, string> = {
  // enum member names
  BAUMEISTER: 'Baumeister',
  ERDBAU: 'Erdbau',
  ABBRUCH: 'Abbruch',
  BETON: 'Beton',
  MAURER: 'Maurer',
  ZIMMERER: 'Zimmerer',
  DACHDECKER: 'Dachdecker',
  SPENGLER: 'Spengler',
  ABDICHTUNG: 'Abdichtung',
  FENSTER: 'Fenster',
  TROCKENBAU: 'Trockenbau',
  ESTRICH: 'Estrich',
  FLIESEN: 'Fliesen',
  MALER: 'Maler',
  BODENBELAG: 'Bodenbelag',
  ELEKTRO: 'Elektro',
  HEIZUNG: 'Heizung',
  LUEFTUNG: 'Lüftung',
  SANITAER: 'Sanitär',
  AUFZUG: 'Aufzug',
  GERUEST: 'Gerüst',
  SONSTIGES: 'Sonstiges',
  // enum values (pydantic serialization)
  BAUMEISTERARBEITEN: 'Baumeister',
  ERDARBEITEN: 'Erdbau',
  ABBRUCHARBEITEN: 'Abbruch',
  BETONUNDSTAHLBETONARBEITEN: 'Beton',
  MAURERARBEITEN: 'Maurer',
  ZIMMERMEISTERARBEITEN: 'Zimmerer',
  DACHDECKERARBEITEN: 'Dachdecker',
  SPENGLERARBEITEN: 'Spengler',
  ABDICHTUNGSARBEITEN: 'Abdichtung',
  FENSTERUNDTUEREN: 'Fenster',
  TROCKENBAUARBEITEN: 'Trockenbau',
  ESTRICHARBEITEN: 'Estrich',
  FLIESENUNDPLATTENARBEITEN: 'Fliesen',
  MALERUNDANSTRICHARBEITEN: 'Maler',
  BODENBELAGSARBEITEN: 'Bodenbelag',
  ELEKTROTECHNIK: 'Elektro',
  HEIZUNGSTECHNIK: 'Heizung',
  LUEFTUNGSTECHNIK: 'Lüftung',
  LUFTUNGSTECHNIK: 'Lüftung', // umlaut spelling "Lüftungstechnik"
  SANITAERTECHNIK: 'Sanitär',
  SANITARTECHNIK: 'Sanitär', // umlaut spelling "Sanitärtechnik"
  AUFZUGSTECHNIK: 'Aufzug',
  GERUESTARBEITEN: 'Gerüst',
  GERUSTARBEITEN: 'Gerüst', // umlaut spelling "Gerüstarbeiten"
};

/** Normalize any wire form (value, member name, umlauts) to a lookup key. */
export function normalizeTrade(trade: string): string {
  return trade
    .trim()
    .toUpperCase()
    .replace(/Ä/g, 'A')
    .replace(/Ö/g, 'O')
    .replace(/Ü/g, 'U')
    .replace(/ß/g, 'SS')
    .replace(/[^A-Z0-9]/g, '');
}

/** German display label for a single trade; unknown values pass through. */
export function tradeName(trade: string): string {
  return TRADE_LABELS[normalizeTrade(trade)] ?? trade;
}

/** German display labels for a supplier's trade list. */
export function tradeNames(trades: string[] | undefined | null): string[] {
  if (!trades || trades.length === 0) return [];
  return trades.map(tradeName);
}

/** Checkbox options for the form — canonical enum values, German labels. */
export const TRADE_OPTIONS: TradeOption[] = [
  { value: 'Baumeisterarbeiten', label: 'Baumeister' },
  { value: 'Erdarbeiten', label: 'Erdbau' },
  { value: 'Abbrucharbeiten', label: 'Abbruch' },
  { value: 'Beton- und Stahlbetonarbeiten', label: 'Beton' },
  { value: 'Maurerarbeiten', label: 'Maurer' },
  { value: 'Zimmermeisterarbeiten', label: 'Zimmerer' },
  { value: 'Dachdeckerarbeiten', label: 'Dachdecker' },
  { value: 'Spenglerarbeiten', label: 'Spengler' },
  { value: 'Abdichtungsarbeiten', label: 'Abdichtung' },
  { value: 'Fenster und Tueren', label: 'Fenster' },
  { value: 'Trockenbauarbeiten', label: 'Trockenbau' },
  { value: 'Estricharbeiten', label: 'Estrich' },
  { value: 'Fliesen- und Plattenarbeiten', label: 'Fliesen' },
  { value: 'Maler- und Anstricharbeiten', label: 'Maler' },
  { value: 'Bodenbelagsarbeiten', label: 'Bodenbelag' },
  { value: 'Elektrotechnik', label: 'Elektro' },
  { value: 'Heizungstechnik', label: 'Heizung' },
  { value: 'Lueftungstechnik', label: 'Lüftung' },
  { value: 'Sanitaertechnik', label: 'Sanitär' },
  { value: 'Aufzugstechnik', label: 'Aufzug' },
  { value: 'Geruestarbeiten', label: 'Gerüst' },
  { value: 'Aussenanlagen', label: 'Außenanlagen' },
  { value: 'Sonstiges', label: 'Sonstiges' },
];

const SOURCE_LABELS: Record<string, string> = {
  uploaded_list: 'Hochgeladene Liste',
  manual: 'Manuell',
  prior_project: 'Früheres Projekt',
};

/** German label for a SupplierSource value; unknown values pass through. */
export function sourceLabel(source: string | null | undefined): string {
  if (!source) return '—';
  return SOURCE_LABELS[source] ?? source;
}
