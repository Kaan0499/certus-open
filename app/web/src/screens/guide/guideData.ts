/**
 * Node model for the interactive product guide ("So arbeitet Certus").
 * Content only — layout and wiring live in GuideScreen.tsx.
 */

import { PIPELINE_STEPS } from '@/lib/pipeline';

export type GuideNodeId =
  | 'onlv'
  | 'step1'
  | 'step2'
  | 'step3'
  | 'step4'
  | 'step5'
  | 'step6'
  | 'step7'
  | 'step8'
  | 'lock'
  | 'export'
  | 'audit'
  | 'suppliers-in'
  | 'outreach-in'
  | 'replies-in'
  | 'vault-in';

export type GuideNodeKind = 'input' | 'step' | 'decision' | 'lock' | 'output' | 'side';

export interface GuideNode {
  id: GuideNodeId;
  kind: GuideNodeKind;
  title: string;
  caption: string;
  detail: string[];
  io: string[];
  route?: string;
  haftung?: string;
  /** Demo-mode value proposition: "why this matters to you" (German). */
  demoValue?: string;
}

export const KIND_LABEL: Record<GuideNodeKind, string> = {
  input: 'Eingang',
  step: 'Verarbeitung',
  decision: 'Entscheidung',
  lock: 'Sperre',
  output: 'Ausgang',
  side: 'Seiteneingang',
};

/** Order of the guided tour — 12 stops from input to outputs. */
export const TOUR: GuideNodeId[] = [
  'onlv',
  'step1',
  'step2',
  'step3',
  'step4',
  'step5',
  'vault-in',
  'step6',
  'step7',
  'step8',
  'export',
  'audit',
];

const STEP_META: Array<Pick<GuideNode, 'caption' | 'detail' | 'io' | 'route' | 'haftung'>> = [
  {
    caption: 'ONLV nach ÖNORM A 2063 einlesen',
    detail: [
      'Die ONLV-Datei wird nach ÖNORM A 2063 geparst: Positionen, Mengen, Einheiten und Texte landen strukturiert im Leistungsverzeichnis.',
      'Zuschlagspositionen werden erkannt und gekennzeichnet.',
    ],
    io: ['in .ONLV-Datei', 'out strukturiertes LV', 'erkannt Zuschlagspositionen'],
    route: '/pipeline',
  },
  {
    caption: 'Positionen nach Gewerken bündeln',
    detail: [
      'Die Positionen werden nach Gewerken zusammengefasst (Baumeister, Elektro, Trockenbau und so weiter).',
      'Jedes Paket fasst Umfang und Positionszahl zusammen; die Pakete bilden die Einheit für Zuordnung und Anfrage.',
    ],
    io: ['in strukturiertes LV', 'out Gewerkpakete', 'je Paket Positionszahl, Umfang'],
    route: '/pipeline',
  },
  {
    caption: 'Passende Lieferanten finden',
    detail: [
      'Jedem Gewerkpaket werden Lieferanten zugeordnet, aus dem Lieferantenverzeichnis oder manuell.',
      'Die Zuordnung wird erst wirksam, wenn Sie sie bestätigen.',
    ],
    io: ['in Gewerkpakete', 'in Lieferanten & Gewerke', 'out bestätigte Zuordnungen'],
    route: '/suppliers',
  },
  {
    caption: 'Preisanfragen tokenisiert versenden',
    detail: [
      'Pro Paket wird eine Preisanfrage mit den relevanten Positionen vorbereitet.',
      'Der Lieferant öffnet seine Anfrage über einen tokenisierten Link ohne Login und sieht nur die eigenen Gewerke: Preisangaben erscheinen nicht im E-Mail-Body.',
    ],
    io: [
      'in Paket + Lieferant',
      'out tokenisierter Anfrage-Link',
      'ohne Login, ohne Preise im E-Mail-Body',
    ],
    route: '/outreach',
  },
  {
    caption: 'Angebote einlesen und belegen',
    detail: [
      'Die Angebote der Lieferanten werden eingelesen und auf die Positionen gelegt.',
      'Jeder übernommene Preis trägt seinen Beleg (Angebot, Seite, Zeile) mit Zuversichtswert; Preise ohne Beleg werden gekennzeichnet.',
    ],
    io: ['in Lieferanten-Angebote', 'out bepreiste Positionen', 'je Preis Quelle, Konfidenz'],
    route: '/pipeline',
    haftung: 'Nicht belegte Preise werden gekennzeichnet und nie unbemerkt übernommen.',
  },
  {
    caption: 'Preise abgleichen und wählen',
    detail: [
      'Belegte Angebote werden je Position gegenübergestellt.',
      'Das günstigste belegte Angebot wird vorgeschlagen, Ausreißer nach oben und unten werden markiert, jede Preiswahl bleibt über ihren Beleg nachvollziehbar.',
    ],
    io: ['in belegte Angebote', 'out Preiswahl je Position', 'markiert günstigstes, Ausreißer'],
    route: '/preisspiegel',
    haftung: 'Nur belegte Angebote sind wählbar.',
  },
  {
    caption: 'Konformität nach 14 Regeln prüfen',
    detail: [
      'Das bepreiste Angebot wird gegen die Regeln der Ausschreibung geprüft: 14 Regeln zu Vollständigkeit, Preisen, Belegen und Form.',
      'Jede Verletzung erscheint als KO, WARNUNG oder HINWEIS, mit Positionsnummer, Regel und Behebung.',
    ],
    io: ['in bepreistes LV', 'out Prüfprotokoll', 'Stufen KO · WARNUNG · HINWEIS'],
    route: '/compliance',
    haftung: 'Offene KO-Verstöße sperren den Export.',
  },
  {
    caption: 'Stempeln, dann ONLV ausgeben',
    detail: [
      'Der Kalkulant prüft die Angebotssumme und gibt das Angebot frei, mit Stempel, Name und Zeitstempel.',
      'Erst danach wird die bepreiste ONLV-Datei erzeugt; die Freigabe steht im Audit-Protokoll.',
    ],
    io: ['in bepreistes LV', 'in Freigabe (Stempel)', 'out bepreiste .ONLV'],
    route: '/compliance',
    haftung: 'Nur der Kalkulant gibt frei, mit Stempel im Audit-Protokoll.',
  },
];

const steps: Record<string, GuideNode> = {};
PIPELINE_STEPS.forEach((step, i) => {
  steps[`step${i + 1}`] = {
    id: `step${i + 1}` as GuideNodeId,
    kind: 'step',
    title: step.label,
    ...STEP_META[i],
  };
});

export const NODES: Record<GuideNodeId, GuideNode> = {
  ...(steps as Record<GuideNodeId, GuideNode>),
  onlv: {
    id: 'onlv',
    kind: 'input',
    title: 'ONLV-Datei',
    caption: 'AVA-Export aus der Ausschreibung',
    detail: [
      'Die Ausschreibung kommt als ONLV-Datei ins System, dem Austauschformat der AVA-Systeme nach ÖNORM A 2063.',
      'Positionsnummern, Mengen und Einheiten werden unverändert übernommen, damit jede Zeile dem Ausschreibungstext zugeordnet bleibt.',
    ],
    io: [
      'in .ONLV (ÖNORM A 2063)',
      'out strukturiertes Leistungsverzeichnis',
      'bleibt Positionsnummer 1:1',
    ],
    route: '/upload',
  },
  lock: {
    id: 'lock',
    kind: 'lock',
    title: 'EXPORT GESPERRT',
    caption: 'bei offenen KO-Verstößen',
    detail: [
      'Solange ein KO-Verstoß offen ist, bleibt der Export gesperrt, die Sperre lässt sich nicht umgehen.',
      'Weg: Ursache beheben und erneut prüfen, erst dann gibt Certus den Export frei.',
    ],
    io: ['KO offen → Export gesperrt', 'Weg beheben, erneut prüfen'],
    route: '/compliance',
    haftung: 'KO-Verstöße lassen sich nicht wegklicken, nur beheben.',
  },
  export: {
    id: 'export',
    kind: 'output',
    title: 'Bepreister ONLV-Export',
    caption: 'AVA-kompatibel, bepreist',
    detail: [
      'Das Ergebnis der Arbeit: die bepreiste ONLV-Datei im Format des AVA-Systems.',
      'Positionspreise und gewählte Einheitspreise sind enthalten, die Struktur der Ausschreibung bleibt erhalten: das Dokument geht in Ihr Angebot.',
    ],
    io: ['in bepreistes LV (freigegeben)', 'out .ONLV, bepreist', 'Format ÖNORM A 2063 (AVA)'],
    route: '/compliance',
  },
  audit: {
    id: 'audit',
    kind: 'output',
    title: 'Audit-Protokoll',
    caption: 'Jede Aktion im Ledger',
    detail: [
      'Jede Aktion wird im Protokoll festgehalten: Upload, Zuordnung, Antwort, Preiswahl, Freigabe, Export.',
      'Das Protokoll ist als Ledger append-only: nichts wird überschrieben, nichts gelöscht.',
    ],
    io: ['in alle Aktionen', 'out Ledger, append-only', 'im Protokoll Stempel, Name, Zeitstempel'],
    route: '/audit',
  },
  'suppliers-in': {
    id: 'suppliers-in',
    kind: 'side',
    title: 'Lieferanten & Gewerke',
    caption: 'Verzeichnis, optional',
    detail: [
      'Lieferanten werden mit ihren Gewerken geführt, aus dem Lieferantenverzeichnis oder neu angelegt.',
      'Die Zuordnung zu den Paketen speist Schritt 3, die Kontaktdaten tragen die Anfragen in Schritt 4.',
    ],
    io: ['in Lieferantenverzeichnis (optional)', 'out Lieferanten mit Gewerken'],
    route: '/suppliers',
  },
  'outreach-in': {
    id: 'outreach-in',
    kind: 'side',
    title: 'Preisanfragen',
    caption: 'tokenisiert, ohne Login',
    detail: [
      'Die Anfragen laufen über tokenisierte Links: Der Lieferant öffnet seine Anfrage ohne Login und sieht nur die eigenen Gewerke.',
      'Fälligkeit und Erinnerung begleiten die Anfrage, bis eine Antwort vorliegt.',
    ],
    io: [
      'in Anfrage-Link (Token)',
      'out Antwort-Eingang je Lieferant',
      'keine Preise im E-Mail-Body',
    ],
    route: '/outreach',
  },
  'replies-in': {
    id: 'replies-in',
    kind: 'side',
    title: 'Antworten & Belege',
    caption: 'Angebote mit Quellen',
    detail: [
      'Die Angebote der Lieferanten werden über die Antwort-Links eingelesen.',
      'Jede übernommene Zeile erhält ihren Beleg (Angebot, Seite, Zeile) und einen Zuversichtswert.',
    ],
    io: ['in Lieferanten-Angebote', 'out belegte Positionen'],
    route: '/pipeline',
  },
  'vault-in': {
    id: 'vault-in',
    kind: 'side',
    title: 'Preisdatenbank (Vault)',
    caption: 'Ihre belegten Eigenpreise',
    detail: [
      'Ihre eigene Preisbibliothek: bestätigte und korrigierte Preise aus früheren Angeboten, jeder Eintrag mit Herkunft (Beleg, Seite, Zeile) und Datum.',
      'Die Preisfindung schlägt daraus Preise vor: Ein exakter Treffer kommt sofort mit Beleg; sonst dient der Median vergleichbarer Positionen mit Marktkorridor. Kein passender Vergleichspreis? Dann geht eine Anfrage an den Lieferanten statt eines Rateversuchs.',
      'Veraltete Angaben werden verweigert: Ein Preis einer Entsorgungsklasse, die nicht mehr gilt (z. B. Z2 seit der EBV-Novelle 2023), bekommt keinen Vorschlag, Certus leitet zur Lieferantenanfrage.',
      'Jede Bestätigung oder Korrektur wächst in die Preisdatenbank: Das System wird mit jeder Nutzung genauer.',
    ],
    io: [
      'in eigene belegte Preise · bestätigte Vorschläge',
      'out belegte Preisvorschläge mit Herkunft',
      'Veto bei veralteten Entsorgungsklassen',
    ],
    route: '/pricing',
    haftung:
      'Ein Preisvorschlag wird erst durch Ihre Bestätigung gültig. Certus erfindet keine Preise.',
  },
};

/**
 * Demo-mode value proposition per node — "why this matters to you" (German).
 * Woven into the guided tour + node detail so a self-serve demo explains the
 * value of each step, not just what the step does.
 */
export const DEMO_VALUE: Partial<Record<GuideNodeId, string>> = {
  onlv: 'Ihr LV wird automatisch strukturiert — kein manuelles Abtippen von Positionen, Mengen und Einheiten.',
  step1: 'Parst Ihre Ausschreibung fehlerfrei nach ÖNORM A 2063 — die Grundlage für alles Weitere.',
  step2:
    'Gewerkpakete ersetzen die mühsame manuelle Bündelung — Sie sehen sofort Umfang und Positionszahl je Gewerk.',
  step3:
    'Passende Lieferanten werden automatisch vorgeschlagen — Sie sparen die Recherche im Telefonbuch.',
  step4:
    'Tokenisierte Anfragen ohne Login und ohne Preise im E-Mail-Body — Ihre Anfragen sind sauber und sicher.',
  step5:
    'Angebote werden eingelesen und jeder Preis belegt — kein Preis ohne nachvollziehbare Quelle.',
  step6:
    'Alle belegten Angebote nebeneinander — das spart den manuellen Preisvergleich im Tabellenkalkulator.',
  step7:
    '14-Regel-Gate prüft Ihr Angebot — ein KO sperrt den Export, damit Ihr Angebot der Prüfung standhält.',
  step8:
    'Freigabe mit Stempel und Audit — Ihre Kalkulation ist jederzeit nachvollziehbar und belegt.',
  'vault-in':
    'Ihre Preise werden mit jeder Nutzung genauer — Certus lernt aus Ihren bestätigten Preisen.',
  export: 'Der fertige, bepreiste ONLV-Export — AVA-kompatibel und bereit für Ihr Angebot.',
  audit: 'Jede Aktion im append-only Ledger — lückenlose Nachvollziehbarkeit für die Prüfung.',
};

// Merge the demo value-proposition into every node that has one.
for (const [id, value] of Object.entries(DEMO_VALUE)) {
  if (NODES[id as GuideNodeId]) {
    NODES[id as GuideNodeId].demoValue = value;
  }
}
