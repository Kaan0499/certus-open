import { lt } from '@/lib/i18n'; /**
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
  BAUMEISTER: lt('Baumeister', 'General builder'),
  ERDBAU: lt('Erdbau', 'Earthworks'),
  ABBRUCH: lt('Abbruch', 'Demolition'),
  BETON: lt('Beton', 'Concrete'),
  MAURER: lt('Maurer', 'Masonry'),
  ZIMMERER: lt('Zimmerer', 'Carpentry'),
  DACHDECKER: lt('Dachdecker', 'Roofing'),
  SPENGLER: lt('Spengler', 'Sheet metal'),
  ABDICHTUNG: lt('Abdichtung', 'Waterproofing'),
  FENSTER: lt('Fenster', 'Windows'),
  TROCKENBAU: lt('Trockenbau', 'Drywall'),
  ESTRICH: lt('Estrich', 'Screed'),
  FLIESEN: lt('Fliesen', 'Tiling'),
  MALER: lt('Maler', 'Painting'),
  BODENBELAG: lt('Bodenbelag', 'Flooring'),
  ELEKTRO: lt('Elektro', 'Electrical'),
  HEIZUNG: lt('Heizung', 'Heating'),
  LUEFTUNG: lt('Lüftung', 'Ventilation'),
  SANITAER: lt('Sanitär', 'Plumbing'),
  AUFZUG: lt('Aufzug', 'Lifts'),
  GERUEST: lt('Gerüst', 'Scaffolding'),
  SONSTIGES: lt('Sonstiges', 'Other'),
  // enum values (pydantic serialization)
  BAUMEISTERARBEITEN: lt('Baumeister', 'General builder'),
  ERDARBEITEN: lt('Erdbau', 'Earthworks'),
  ABBRUCHARBEITEN: lt('Abbruch', 'Demolition'),
  BETONUNDSTAHLBETONARBEITEN: lt('Beton', 'Concrete'),
  MAURERARBEITEN: lt('Maurer', 'Masonry'),
  ZIMMERMEISTERARBEITEN: lt('Zimmerer', 'Carpentry'),
  DACHDECKERARBEITEN: lt('Dachdecker', 'Roofing'),
  SPENGLERARBEITEN: lt('Spengler', 'Sheet metal'),
  ABDICHTUNGSARBEITEN: lt('Abdichtung', 'Waterproofing'),
  FENSTERUNDTUEREN: lt('Fenster', 'Windows'),
  TROCKENBAUARBEITEN: lt('Trockenbau', 'Drywall'),
  ESTRICHARBEITEN: lt('Estrich', 'Screed'),
  FLIESENUNDPLATTENARBEITEN: lt('Fliesen', 'Tiling'),
  MALERUNDANSTRICHARBEITEN: lt('Maler', 'Painting'),
  BODENBELAGSARBEITEN: lt('Bodenbelag', 'Flooring'),
  ELEKTROTECHNIK: lt('Elektro', 'Electrical'),
  HEIZUNGSTECHNIK: lt('Heizung', 'Heating'),
  LUEFTUNGSTECHNIK: lt('Lüftung', 'Ventilation'),
  LUFTUNGSTECHNIK: lt('Lüftung', 'Ventilation'), // umlaut spelling "Lüftungstechnik"
  SANITAERTECHNIK: lt('Sanitär', 'Plumbing'),
  SANITARTECHNIK: lt('Sanitär', 'Plumbing'), // umlaut spelling "Sanitärtechnik"
  AUFZUGSTECHNIK: lt('Aufzug', 'Lifts'),
  GERUESTARBEITEN: lt('Gerüst', 'Scaffolding'),
  GERUSTARBEITEN: lt('Gerüst', 'Scaffolding'), // umlaut spelling "Gerüstarbeiten"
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
  { value: 'Baumeisterarbeiten', label: lt('Baumeister', 'General builder') },
  { value: 'Erdarbeiten', label: lt('Erdbau', 'Earthworks') },
  { value: 'Abbrucharbeiten', label: lt('Abbruch', 'Demolition') },
  { value: 'Beton- und Stahlbetonarbeiten', label: lt('Beton', 'Concrete') },
  { value: 'Maurerarbeiten', label: lt('Maurer', 'Masonry') },
  { value: 'Zimmermeisterarbeiten', label: lt('Zimmerer', 'Carpentry') },
  { value: 'Dachdeckerarbeiten', label: lt('Dachdecker', 'Roofing') },
  { value: 'Spenglerarbeiten', label: lt('Spengler', 'Sheet metal') },
  { value: 'Abdichtungsarbeiten', label: lt('Abdichtung', 'Waterproofing') },
  { value: 'Fenster und Tueren', label: lt('Fenster', 'Windows') },
  { value: 'Trockenbauarbeiten', label: lt('Trockenbau', 'Drywall') },
  { value: 'Estricharbeiten', label: lt('Estrich', 'Screed') },
  { value: 'Fliesen- und Plattenarbeiten', label: lt('Fliesen', 'Tiling') },
  { value: 'Maler- und Anstricharbeiten', label: lt('Maler', 'Painting') },
  { value: 'Bodenbelagsarbeiten', label: lt('Bodenbelag', 'Flooring') },
  { value: 'Elektrotechnik', label: lt('Elektro', 'Electrical') },
  { value: 'Heizungstechnik', label: lt('Heizung', 'Heating') },
  { value: 'Lueftungstechnik', label: lt('Lüftung', 'Ventilation') },
  { value: 'Sanitaertechnik', label: lt('Sanitär', 'Plumbing') },
  { value: 'Aufzugstechnik', label: lt('Aufzug', 'Lifts') },
  { value: 'Geruestarbeiten', label: lt('Gerüst', 'Scaffolding') },
  { value: 'Aussenanlagen', label: lt('Außenanlagen', 'Outdoor works') },
  { value: lt('Sonstiges', 'Other'), label: lt('Sonstiges', 'Other') },
];

const SOURCE_LABELS: Record<string, string> = {
  uploaded_list: lt('Hochgeladene Liste', 'Uploaded list'),
  manual: lt('Manuell', 'Manual'),
  prior_project: lt('Früheres Projekt', 'Earlier project'),
};

/** German label for a SupplierSource value; unknown values pass through. */
export function sourceLabel(source: string | null | undefined): string {
  if (!source) return '—';
  return SOURCE_LABELS[source] ?? source;
}
