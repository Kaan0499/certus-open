/**
 * Node model for the interactive product guide ("So arbeitet Certus").
 * Content only — layout and wiring live in GuideScreen.tsx.
 */

import { lt } from '@/lib/i18n';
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
  /** Demo-mode value proposition: "why this matters to you". */
  demoValue?: string;
}

export const KIND_LABEL: Record<GuideNodeKind, string> = {
  input: lt('Eingang', 'Input'),
  step: lt('Verarbeitung', 'Processing'),
  decision: lt('Entscheidung', 'Decision'),
  lock: lt('Sperre', 'Lock'),
  output: lt('Ausgang', 'Output'),
  side: lt('Seiteneingang', 'Side input'),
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
    caption: lt('ONLV nach ÖNORM A 2063 einlesen', 'Read the ONLV (ÖNORM A 2063)'),
    detail: [
      lt(
        'Die ONLV-Datei wird nach ÖNORM A 2063 geparst: Positionen, Mengen, Einheiten und Texte landen strukturiert im Leistungsverzeichnis.',
        'Certus reads the ONLV file (ÖNORM A 2063). Positions, quantities, units and texts go into a clear bill of quantities.',
      ),
      lt(
        'Zuschlagspositionen werden erkannt und gekennzeichnet.',
        'Surcharge positions are found and marked.',
      ),
    ],
    io: [
      lt('in .ONLV-Datei', 'in .ONLV file'),
      lt('out strukturiertes LV', 'out structured bill of quantities'),
      lt('erkannt Zuschlagspositionen', 'finds surcharge positions'),
    ],
    route: '/pipeline',
  },
  {
    caption: lt('Positionen nach Gewerken bündeln', 'Group positions by trade'),
    detail: [
      lt(
        'Die Positionen werden nach Gewerken zusammengefasst (Baumeister, Elektro, Trockenbau und so weiter).',
        'Positions are grouped by trade (builder, electrical, drywall and so on).',
      ),
      lt(
        'Jedes Paket fasst Umfang und Positionszahl zusammen; die Pakete bilden die Einheit für Zuordnung und Anfrage.',
        'Each package shows its scope and number of positions. Matching and requests work per package.',
      ),
    ],
    io: [
      lt('in strukturiertes LV', 'in structured bill of quantities'),
      lt('out Gewerkpakete', 'out trade packages'),
      lt('je Paket Positionszahl, Umfang', 'per package number of positions, scope'),
    ],
    route: '/pipeline',
  },
  {
    caption: lt('Passende Lieferanten finden', 'Find the right suppliers'),
    detail: [
      lt(
        'Jedem Gewerkpaket werden Lieferanten zugeordnet, aus dem Lieferantenverzeichnis oder manuell.',
        'Each trade package gets suppliers, from the supplier directory or by hand.',
      ),
      lt(
        'Die Zuordnung wird erst wirksam, wenn Sie sie bestätigen.',
        'A match only counts once you confirm it.',
      ),
    ],
    io: [
      lt('in Gewerkpakete', 'in trade packages'),
      lt('in Lieferanten & Gewerke', 'in suppliers & trades'),
      lt('out bestätigte Zuordnungen', 'out confirmed matches'),
    ],
    route: '/suppliers',
  },
  {
    caption: lt('Preisanfragen tokenisiert versenden', 'Send price requests by secure link'),
    detail: [
      lt(
        'Pro Paket wird eine Preisanfrage mit den relevanten Positionen vorbereitet.',
        'Certus prepares one price request per package, with the positions that matter.',
      ),
      lt(
        'Der Lieferant öffnet seine Anfrage über einen tokenisierten Link ohne Login und sieht nur die eigenen Gewerke: Preisangaben erscheinen nicht im E-Mail-Body.',
        'The supplier opens the request with a secure link, without a login, and sees only their own trades. The email text never shows prices.',
      ),
    ],
    io: [
      lt('in Paket + Lieferant', 'in package + supplier'),
      lt('out tokenisierter Anfrage-Link', 'out secure request link'),
      lt('ohne Login, ohne Preise im E-Mail-Body', 'no login, no prices in the email text'),
    ],
    route: '/outreach',
  },
  {
    caption: lt('Angebote einlesen und belegen', 'Read offers, add evidence'),
    detail: [
      lt(
        'Die Angebote der Lieferanten werden eingelesen und auf die Positionen gelegt.',
        'Certus reads the supplier offers and links them to the positions.',
      ),
      lt(
        'Jeder übernommene Preis trägt seinen Beleg (Angebot, Seite, Zeile) mit Zuversichtswert; Preise ohne Beleg werden gekennzeichnet.',
        'Each price keeps its evidence (offer, page, line) and a confidence score. Prices without evidence are marked.',
      ),
    ],
    io: [
      lt('in Lieferanten-Angebote', 'in supplier offers'),
      lt('out bepreiste Positionen', 'out priced positions'),
      lt('je Preis Quelle, Konfidenz', 'per price source, confidence'),
    ],
    route: '/pipeline',
    haftung: lt(
      'Nicht belegte Preise werden gekennzeichnet und nie unbemerkt übernommen.',
      'Prices without evidence are marked and never used unnoticed.',
    ),
  },
  {
    caption: lt('Preise abgleichen und wählen', 'Compare and choose prices'),
    detail: [
      lt(
        'Belegte Angebote werden je Position gegenübergestellt.',
        'Offers with evidence are shown side by side for each position.',
      ),
      lt(
        'Das günstigste belegte Angebot wird vorgeschlagen, Ausreißer nach oben und unten werden markiert, jede Preiswahl bleibt über ihren Beleg nachvollziehbar.',
        'Certus suggests the cheapest offer with evidence and marks prices that are unusually high or low. The evidence shows where each chosen price comes from.',
      ),
    ],
    io: [
      lt('in belegte Angebote', 'in offers with evidence'),
      lt('out Preiswahl je Position', 'out chosen price per position'),
      lt('markiert günstigstes, Ausreißer', 'marks cheapest, outliers'),
    ],
    route: '/preisspiegel',
    haftung: lt('Nur belegte Angebote sind wählbar.', 'You can only choose offers with evidence.'),
  },
  {
    caption: lt('Konformität nach 14 Regeln prüfen', 'Check the offer against 14 rules'),
    detail: [
      lt(
        'Das bepreiste Angebot wird gegen die Regeln der Ausschreibung geprüft: 14 Regeln zu Vollständigkeit, Preisen, Belegen und Form.',
        'Certus checks the priced offer against the tender rules: 14 rules on completeness, prices, evidence and form.',
      ),
      lt(
        'Jede Verletzung erscheint als KO, WARNUNG oder HINWEIS, mit Positionsnummer, Regel und Behebung.',
        'Each problem is shown as KO, WARNING or NOTE, with position number, rule and fix.',
      ),
    ],
    io: [
      lt('in bepreistes LV', 'in priced bill of quantities'),
      lt('out Prüfprotokoll', 'out check report'),
      lt('Stufen KO · WARNUNG · HINWEIS', 'levels KO · WARNING · NOTE'),
    ],
    route: '/compliance',
    haftung: lt('Offene KO-Verstöße sperren den Export.', 'Open KO violations lock the export.'),
  },
  {
    caption: lt('Stempeln, dann ONLV ausgeben', 'Stamp, then export the ONLV'),
    detail: [
      lt(
        'Der Kalkulant prüft die Angebotssumme und gibt das Angebot frei, mit Stempel, Name und Zeitstempel.',
        'The estimator checks the total and releases the offer, with stamp, name and time.',
      ),
      lt(
        'Erst danach wird die bepreiste ONLV-Datei erzeugt; die Freigabe steht im Audit-Protokoll.',
        'Only then is the priced ONLV file made. The release is saved in the audit log.',
      ),
    ],
    io: [
      lt('in bepreistes LV', 'in priced bill of quantities'),
      lt('in Freigabe (Stempel)', 'in release (stamp)'),
      lt('out bepreiste .ONLV', 'out priced .ONLV'),
    ],
    route: '/compliance',
    haftung: lt(
      'Nur der Kalkulant gibt frei, mit Stempel im Audit-Protokoll.',
      'Only the estimator can release, with a stamp in the audit log.',
    ),
  },
];

/** English step names, in the order of PIPELINE_STEPS. */
const STEP_TITLE_EN = [
  'Read',
  'Bundle',
  'Match',
  'Request',
  'Replies',
  'Price grid',
  'Check',
  'Release & export',
];

const steps: Record<string, GuideNode> = {};
PIPELINE_STEPS.forEach((step, i) => {
  steps[`step${i + 1}`] = {
    id: `step${i + 1}` as GuideNodeId,
    kind: 'step',
    title: lt(step.label, STEP_TITLE_EN[i]),
    ...STEP_META[i],
  };
});

export const NODES: Record<GuideNodeId, GuideNode> = {
  ...(steps as Record<GuideNodeId, GuideNode>),
  onlv: {
    id: 'onlv',
    kind: 'input',
    title: lt('ONLV-Datei', 'ONLV file'),
    caption: lt('AVA-Export aus der Ausschreibung', 'AVA export of the tender'),
    detail: [
      lt(
        'Die Ausschreibung kommt als ONLV-Datei ins System, dem Austauschformat der AVA-Systeme nach ÖNORM A 2063.',
        'The tender comes in as an ONLV file. This is the exchange format of AVA (tendering) software, set by ÖNORM A 2063.',
      ),
      lt(
        'Positionsnummern, Mengen und Einheiten werden unverändert übernommen, damit jede Zeile dem Ausschreibungstext zugeordnet bleibt.',
        'Position numbers, quantities and units stay the same, so each line still matches the tender text.',
      ),
    ],
    io: [
      lt('in .ONLV (ÖNORM A 2063)', 'in .ONLV (ÖNORM A 2063)'),
      lt('out strukturiertes Leistungsverzeichnis', 'out structured bill of quantities'),
      lt('bleibt Positionsnummer 1:1', 'unchanged position number'),
    ],
    route: '/upload',
  },
  lock: {
    id: 'lock',
    kind: 'lock',
    title: lt('EXPORT GESPERRT', 'EXPORT LOCKED'),
    caption: lt('bei offenen KO-Verstößen', 'if KO violations are open'),
    detail: [
      lt(
        'Solange ein KO-Verstoß offen ist, bleibt der Export gesperrt, die Sperre lässt sich nicht umgehen.',
        'The export stays locked while a KO violation is open. There is no way around the lock.',
      ),
      lt(
        'Weg: Ursache beheben und erneut prüfen, erst dann gibt Certus den Export frei.',
        'What to do: fix the cause and run the check again. Only then does Certus unlock the export.',
      ),
    ],
    io: [
      lt('KO offen → Export gesperrt', 'KO open → export locked'),
      lt('Weg beheben, erneut prüfen', 'to do fix, check again'),
    ],
    route: '/compliance',
    haftung: lt(
      'KO-Verstöße lassen sich nicht wegklicken, nur beheben.',
      'You cannot click KO violations away. You can only fix them.',
    ),
  },
  export: {
    id: 'export',
    kind: 'output',
    title: lt('Bepreister ONLV-Export', 'Priced ONLV export'),
    caption: lt('AVA-kompatibel, bepreist', 'Works with AVA, priced'),
    detail: [
      lt(
        'Das Ergebnis der Arbeit: die bepreiste ONLV-Datei im Format des AVA-Systems.',
        'The result: the priced ONLV file in the format of your AVA software.',
      ),
      lt(
        'Positionspreise und gewählte Einheitspreise sind enthalten, die Struktur der Ausschreibung bleibt erhalten: das Dokument geht in Ihr Angebot.',
        'It holds the position prices and the chosen unit prices. The tender structure stays the same. The file goes into your offer.',
      ),
    ],
    io: [
      lt('in bepreistes LV (freigegeben)', 'in priced bill of quantities (released)'),
      lt('out .ONLV, bepreist', 'out .ONLV, priced'),
      lt('Format ÖNORM A 2063 (AVA)', 'format ÖNORM A 2063 (AVA)'),
    ],
    route: '/compliance',
  },
  audit: {
    id: 'audit',
    kind: 'output',
    title: lt('Audit-Protokoll', 'Audit log'),
    caption: lt('Jede Aktion im Ledger', 'Every action is saved'),
    detail: [
      lt(
        'Jede Aktion wird im Protokoll festgehalten: Upload, Zuordnung, Antwort, Preiswahl, Freigabe, Export.',
        'Every action is saved in the log: upload, match, reply, price choice, release, export.',
      ),
      lt(
        'Das Protokoll ist als Ledger append-only: nichts wird überschrieben, nichts gelöscht.',
        'The log is append-only: nothing is overwritten, nothing is deleted.',
      ),
    ],
    io: [
      lt('in alle Aktionen', 'in all actions'),
      lt('out Ledger, append-only', 'out log, append-only'),
      lt('im Protokoll Stempel, Name, Zeitstempel', 'in the log stamp, name, time'),
    ],
    route: '/audit',
  },
  'suppliers-in': {
    id: 'suppliers-in',
    kind: 'side',
    title: lt('Lieferanten & Gewerke', 'Suppliers & trades'),
    caption: lt('Verzeichnis, optional', 'Directory, optional'),
    detail: [
      lt(
        'Lieferanten werden mit ihren Gewerken geführt, aus dem Lieferantenverzeichnis oder neu angelegt.',
        'Suppliers are listed with their trades, from the supplier directory or newly added.',
      ),
      lt(
        'Die Zuordnung zu den Paketen speist Schritt 3, die Kontaktdaten tragen die Anfragen in Schritt 4.',
        'Step 3 matches them to the packages. Step 4 uses their contact data for the requests.',
      ),
    ],
    io: [
      lt('in Lieferantenverzeichnis (optional)', 'in supplier directory (optional)'),
      lt('out Lieferanten mit Gewerken', 'out suppliers with trades'),
    ],
    route: '/suppliers',
  },
  'outreach-in': {
    id: 'outreach-in',
    kind: 'side',
    title: lt('Preisanfragen', 'Price requests'),
    caption: lt('tokenisiert, ohne Login', 'secure link, no login'),
    detail: [
      lt(
        'Die Anfragen laufen über tokenisierte Links: Der Lieferant öffnet seine Anfrage ohne Login und sieht nur die eigenen Gewerke.',
        'Requests use secure links. The supplier opens the request without a login and sees only their own trades.',
      ),
      lt(
        'Fälligkeit und Erinnerung begleiten die Anfrage, bis eine Antwort vorliegt.',
        'Each request has a due date and reminders until a reply is there.',
      ),
    ],
    io: [
      lt('in Anfrage-Link (Token)', 'in request link (token)'),
      lt('out Antwort-Eingang je Lieferant', 'out reply per supplier'),
      lt('keine Preise im E-Mail-Body', 'no prices in the email text'),
    ],
    route: '/outreach',
  },
  'replies-in': {
    id: 'replies-in',
    kind: 'side',
    title: lt('Antworten & Belege', 'Replies & evidence'),
    caption: lt('Angebote mit Quellen', 'Offers with sources'),
    detail: [
      lt(
        'Die Angebote der Lieferanten werden über die Antwort-Links eingelesen.',
        'Certus reads the supplier offers from the reply links.',
      ),
      lt(
        'Jede übernommene Zeile erhält ihren Beleg (Angebot, Seite, Zeile) und einen Zuversichtswert.',
        'Each line gets its evidence (offer, page, line) and a confidence score.',
      ),
    ],
    io: [
      lt('in Lieferanten-Angebote', 'in supplier offers'),
      lt('out belegte Positionen', 'out positions with evidence'),
    ],
    route: '/pipeline',
  },
  'vault-in': {
    id: 'vault-in',
    kind: 'side',
    title: lt('Preisdatenbank (Vault)', 'Price database (vault)'),
    caption: lt('Ihre belegten Eigenpreise', 'Your own proven prices'),
    detail: [
      lt(
        'Ihre eigene Preisbibliothek: bestätigte und korrigierte Preise aus früheren Angeboten, jeder Eintrag mit Herkunft (Beleg, Seite, Zeile) und Datum.',
        'Your own price library: confirmed and corrected prices from past offers. Each entry has its source (evidence, page, line) and date.',
      ),
      lt(
        'Die Preisfindung schlägt daraus Preise vor: Ein exakter Treffer kommt sofort mit Beleg; sonst dient der Median vergleichbarer Positionen mit Marktkorridor. Kein passender Vergleichspreis? Dann geht eine Anfrage an den Lieferanten statt eines Rateversuchs.',
        'Price finding suggests prices from it. An exact match comes at once, with evidence. If there is none, Certus uses the median of similar positions and shows the market corridor. No similar price? Then a request goes to the supplier instead of a guess.',
      ),
      lt(
        'Veraltete Angaben werden verweigert: Ein Preis einer Entsorgungsklasse, die nicht mehr gilt (z. B. Z2 seit der EBV-Novelle 2023), bekommt keinen Vorschlag, Certus leitet zur Lieferantenanfrage.',
        'Outdated data is refused. A waste class that is no longer valid (e.g. Z2 since the 2023 EBV change) gets no price suggestion. Certus sends you to a supplier request.',
      ),
      lt(
        'Jede Bestätigung oder Korrektur wächst in die Preisdatenbank: Das System wird mit jeder Nutzung genauer.',
        'Each time you confirm or correct a price, it goes into the price database. So the system gets more exact with every use.',
      ),
    ],
    io: [
      lt(
        'in eigene belegte Preise · bestätigte Vorschläge',
        'in own proven prices · confirmed suggestions',
      ),
      lt('out belegte Preisvorschläge mit Herkunft', 'out price suggestions with source'),
      lt('Veto bei veralteten Entsorgungsklassen', 'veto for outdated waste classes'),
    ],
    route: '/pricing',
    haftung: lt(
      'Ein Preisvorschlag wird erst durch Ihre Bestätigung gültig. Certus erfindet keine Preise.',
      'A price suggestion only counts once you confirm it. Certus never makes up prices.',
    ),
  },
};

/**
 * Demo-mode value proposition per node — "why this matters to you".
 * Woven into the guided tour + node detail so a self-serve demo explains the
 * value of each step, not just what the step does.
 */
export const DEMO_VALUE: Partial<Record<GuideNodeId, string>> = {
  onlv: lt(
    'Ihr LV wird automatisch strukturiert — kein manuelles Abtippen von Positionen, Mengen und Einheiten.',
    'Your bill of quantities is set up for you. No typing of positions, quantities and units.',
  ),
  step1: lt(
    'Parst Ihre Ausschreibung fehlerfrei nach ÖNORM A 2063 — die Grundlage für alles Weitere.',
    'Reads your tender without errors (ÖNORM A 2063). Everything else builds on this.',
  ),
  step2: lt(
    'Gewerkpakete ersetzen die mühsame manuelle Bündelung — Sie sehen sofort Umfang und Positionszahl je Gewerk.',
    'No more grouping by hand. You see the scope and number of positions per trade at once.',
  ),
  step3: lt(
    'Passende Lieferanten werden automatisch vorgeschlagen — Sie sparen die Recherche im Telefonbuch.',
    'Certus suggests the right suppliers. You do not have to search the phone book.',
  ),
  step4: lt(
    'Tokenisierte Anfragen ohne Login und ohne Preise im E-Mail-Body — Ihre Anfragen sind sauber und sicher.',
    'Secure links, no login and no prices in the email text. Your requests are clean and safe.',
  ),
  step5: lt(
    'Angebote werden eingelesen und jeder Preis belegt — kein Preis ohne nachvollziehbare Quelle.',
    'Certus reads the offers and adds evidence to each price. No price without a clear source.',
  ),
  step6: lt(
    'Alle belegten Angebote nebeneinander — das spart den manuellen Preisvergleich im Tabellenkalkulator.',
    'All offers with evidence side by side. You do not have to compare prices in a spreadsheet.',
  ),
  step7: lt(
    '14-Regel-Gate prüft Ihr Angebot — ein KO sperrt den Export, damit Ihr Angebot der Prüfung standhält.',
    '14 rules check your offer. A KO locks the export, so your offer holds up when it is reviewed.',
  ),
  step8: lt(
    'Freigabe mit Stempel und Audit — Ihre Kalkulation ist jederzeit nachvollziehbar und belegt.',
    'Release with stamp and audit log. You can always show how you got your prices.',
  ),
  'vault-in': lt(
    'Ihre Preise werden mit jeder Nutzung genauer — Certus lernt aus Ihren bestätigten Preisen.',
    'Your prices get more exact with every use. Certus learns from the prices you confirm.',
  ),
  export: lt(
    'Der fertige, bepreiste ONLV-Export — AVA-kompatibel und bereit für Ihr Angebot.',
    'The finished, priced ONLV export. It works with AVA software and is ready for your offer.',
  ),
  audit: lt(
    'Jede Aktion im append-only Ledger — lückenlose Nachvollziehbarkeit für die Prüfung.',
    'Every action is in the log and stays there. A full record for any review.',
  ),
};

// Merge the demo value-proposition into every node that has one.
for (const [id, value] of Object.entries(DEMO_VALUE)) {
  if (NODES[id as GuideNodeId]) {
    NODES[id as GuideNodeId].demoValue = value;
  }
}
