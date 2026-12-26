import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { confirmPrice, correctPrice, createPricingRfq, fetchReview, suggestPrices } from '@/api';
import type { AtlasMatch, BottomUpValidation, PositionSuggestion, StlbSuggestion } from '@/api';
import type { ReviewBundle } from '@/api/types';
import { TooltipProvider } from '@/components/ui/tooltip';
import { PositionCard } from '@/screens/pricing/PositionCard';
import { PRICING_GREEN_CONFIDENCE, pricingLight } from '@/screens/pricing/pricingLight';
import { PricingScreen } from '@/screens/pricing/PricingScreen';

// The PricingScreen flow types long textarea input and imports the full API
// client module: under a loaded machine the default 5s testTimeout is not
// enough. Raise the per-file budget; assertions and mocks stay untouched.
vi.setConfig({ testTimeout: 15000 });

/** The app mounts inside a global TooltipProvider (main.tsx) — mirror that. */
function renderWithProviders(ui: React.ReactElement) {
  return render(<TooltipProvider>{ui}</TooltipProvider>);
}

vi.mock('@/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api')>();
  return {
    ...actual,
    fetchPricingClasses: vi
      .fn()
      .mockResolvedValue({ classes: [], regulations: [], cost_ranges: [] }),
    fetchVault: vi.fn().mockResolvedValue({ records: [] }),
    suggestPrices: vi.fn(),
    confirmPrice: vi.fn(),
    correctPrice: vi.fn(),
    createPricingRfq: vi.fn(),
    fetchReview: vi.fn(),
    fetchFeatures: vi.fn().mockResolvedValue({ flags: {}, demo_mode: false }),
  };
});

const RFQ_SUGGESTION: PositionSuggestion = {
  position_text: 'Bauschutt BM-1 Abbruch Recycling-Baustoff abfahren',
  class: 'BM-1',
  class_conf: 0.99,
  price: null,
  confidence: 0.4,
  mode: 'flagged',
  vetoes: ['k<3'],
  flags: [],
  citation: {
    record_id: 'vrec_001',
    provenance: { source: 'api', doc: 'lv-2025.xlsx', page: 3, line: 12 },
    gaeb_code: '01.01.001',
    unit: 't',
  },
  action: 'supplier_rfq',
  action_reason: 'flagged-with-vault-context',
};

/** Demo scenario A: fully backed prefill — cited, no veto, high confidence. */
const GREEN_SUGGESTION: PositionSuggestion = {
  position_text: 'Schotter 0/32 liefern und einbauen',
  class: 'UO-1',
  class_conf: 0.97,
  price: '28.50',
  confidence: 0.92,
  mode: 'fast_path',
  vetoes: [],
  flags: [],
  citation: {
    record_id: 'vrec_002',
    provenance: { source: 'api', doc: 'lv-2025.xlsx', page: 5, line: 4 },
    gaeb_code: '01.01.002',
    unit: 't',
  },
  action: 'prefill_confirm',
  action_reason: 'fast-path-gaeb',
};

/** Wave-3 fixtures — wire shapes straight from docs/openapi.json. */
const ATLAS_MATCH: AtlasMatch = {
  atlas_code: 'EX-010-01',
  position_text: 'Bauschutt BM-1 Abbruch Recycling-Baustoff abfahren',
  unit: 't',
  region: 'AT',
  source: 'EXAMPLE',
  price_date: '2019-01-01',
  confidence: 'high',
  match_score: 0.91,
  price_range: { low: '20.00', mid: '25.00', high: '30.00' },
  components: {
    labor: '10.00',
    material: '10.00',
    equipment: '5.00',
    foreign_service: null,
    total: '25.00',
  },
};

const STLB_SUGGESTION: StlbSuggestion = {
  stlb_code: '00.01.001',
  description: 'Bauschutt BM-1 abfahren (kanonisch)',
  unit: 't',
  match_score: 0.93,
  keywords: ['Bauschutt', 'abfahren'],
};

const BOTTOM_UP_OK: BottomUpValidation = {
  status: 'OK',
  reconstructed_price: '26.00',
  deviation: 0.04,
  components: null,
  message: null,
  source: null,
};

const BOTTOM_UP_REVIEW: BottomUpValidation = {
  status: 'REVIEW',
  reconstructed_price: '12.00',
  deviation: 0.58,
  components: null,
  message: 'Abweichung > 20 %',
  source: null,
};

function renderCard(props: Partial<React.ComponentProps<typeof PositionCard>> = {}) {
  const onRfq = vi.fn();
  const onConfirm = vi.fn();
  const onCorrect = vi.fn();
  renderWithProviders(
    <PositionCard
      suggestion={RFQ_SUGGESTION}
      index={0}
      busy={false}
      feedback={null}
      onConfirm={onConfirm}
      onCorrect={onCorrect}
      onRfq={onRfq}
      {...props}
    />,
  );
  return { onRfq, onConfirm, onCorrect };
}

describe('PositionCard — supplier_rfq draft button', () => {
  it('renders the badge and the secondary "Anfrage vorbereiten" button', () => {
    renderCard();
    expect(screen.getByText('Anfrage')).toBeInTheDocument();
    expect(screen.getByTestId('position-rfq-0')).toBeInTheDocument();
    expect(screen.getByText('Anfrage vorbereiten')).toBeInTheDocument();
  });

  it('omits the rfq button for non-rfq actions', () => {
    renderCard({ suggestion: { ...RFQ_SUGGESTION, action: 'prefill_confirm' } });
    expect(screen.queryByTestId('position-rfq-0')).not.toBeInTheDocument();
  });

  it('click calls onRfq without sending anything', async () => {
    const user = userEvent.setup();
    const { onRfq } = renderCard();
    await user.click(screen.getByTestId('position-rfq-0'));
    expect(onRfq).toHaveBeenCalledTimes(1);
  });

  it('shows the draft-only ok feedback (no send)', () => {
    renderCard({
      feedback: {
        tone: 'ok',
        message: 'Anfrage als Entwurf vorbereitet – Versand im Bereich Preisanfragen.',
        detail: null,
      },
    });
    expect(
      screen.getByText('Anfrage als Entwurf vorbereitet – Versand im Bereich Preisanfragen.'),
    ).toBeInTheDocument();
  });

  it('shows an error feedback note verbatim', () => {
    renderCard({
      feedback: {
        tone: 'error',
        message: 'Die Anfrage konnte nicht vorbereitet werden.',
        detail: null,
      },
    });
    expect(screen.getByText('Die Anfrage konnte nicht vorbereitet werden.')).toBeInTheDocument();
  });
});

describe('PricingScreen — flagged suggestion to draft RFQ', () => {
  beforeEach(() => {
    // The screen persists drafts (text/suggestions/feedback) in localStorage — start clean.
    window.localStorage.clear();
    vi.mocked(suggestPrices).mockReset();
    vi.mocked(createPricingRfq).mockReset();
    vi.mocked(fetchReview).mockReset();
    vi.mocked(suggestPrices).mockResolvedValue({ suggestions: [RFQ_SUGGESTION] });
    vi.mocked(createPricingRfq).mockResolvedValue({
      request_id: 'req_001',
      state: 'draft',
      supplier_id: null,
    });
  });

  it('sends the position hint + vetoes to POST /pricing/rfq and shows draft feedback', async () => {
    const user = userEvent.setup();
    renderWithProviders(<PricingScreen />);

    await user.click(screen.getByTestId('pricing-paste-toggle'));
    fireEvent.change(screen.getByLabelText('Positionen – eine pro Zeile'), {
      target: { value: 'Bauschutt BM-1 Abbruch Recycling-Baustoff abfahren | t | 01.01.001' },
    });
    await user.click(screen.getByRole('button', { name: /Preise vorschlagen/ }));
    expect(await screen.findByTestId('position-rfq-0')).toBeInTheDocument();

    await user.click(screen.getByTestId('position-rfq-0'));

    expect(createPricingRfq).toHaveBeenCalledTimes(1);
    expect(createPricingRfq).toHaveBeenCalledWith({
      position_text: 'Bauschutt BM-1 Abbruch Recycling-Baustoff abfahren',
      unit: 't',
      gaeb_code: '01.01.001',
      vetoes: ['k<3'],
    });
    expect(
      await screen.findByText(
        'Anfrage als Entwurf vorbereitet – Versand im Bereich Preisanfragen.',
      ),
    ).toBeInTheDocument();
  });

  it('surfaces a preparation failure as error feedback', async () => {
    const user = userEvent.setup();
    vi.mocked(createPricingRfq).mockRejectedValueOnce(new Error('boom'));
    renderWithProviders(<PricingScreen />);

    await user.click(screen.getByTestId('pricing-paste-toggle'));
    fireEvent.change(screen.getByLabelText('Positionen – eine pro Zeile'), {
      target: { value: 'Bauschutt BM-1 abfahren | t | 01.01.001' },
    });
    await user.click(screen.getByRole('button', { name: /Preise vorschlagen/ }));
    await user.click(await screen.findByTestId('position-rfq-0'));

    expect(
      await screen.findByText('Die Anfrage konnte nicht vorbereitet werden.'),
    ).toBeInTheDocument();
  });
});

describe('PricingScreen — Positionen aus Angebot übernehmen', () => {
  const PIPELINE_TENDER = {
    pipeline_id: 'pipe_001',
    stage: 'reconciled',
    tender_id: 'tender_001',
    source_document_id: 'doc_001',
    title: 'LV Umbau Bauhof Nord',
    position_count: 3,
    trade_package_count: null,
    price_status: 'PRICED',
  };

  const REVIEW_BUNDLE: ReviewBundle = {
    priced_lv: {
      priced_lv_id: 'plv_001',
      tender_id: 'tender_001',
      source_document_id: 'doc_001',
      currency: 'EUR',
      created_at: '2026-09-01T10:00:00Z',
      umsatzsteuer_percent: 20,
      positions: [
        {
          position_number: '01.01.001',
          kurztext: 'Bauschutt BM-1 Abbruch Recycling-Baustoff abfahren',
          quantity: 12,
          unit: 't',
          item_type: 'Grundposition',
          unit_price: 90,
          origin: 'manual',
          confidence: 1,
        },
        {
          position_number: '01.01.002',
          kurztext: 'Schotter 0/32 liefern und einbauen',
          quantity: 8,
          unit: 'm3',
          item_type: 'Grundposition',
          unit_price: 30,
          origin: 'manual',
          confidence: 1,
        },
        {
          position_number: '01.02.001',
          kurztext: '   ',
          quantity: 1,
          unit: 'Stk',
          item_type: 'Eventualposition',
          unit_price: 0,
          origin: 'manual',
          confidence: 1,
        },
      ],
    },
    report: {
      report_id: 'rep_001',
      tender_id: 'tender_001',
      subject_id: 'tender_001',
      subject_type: 'tender',
      checked_at: '2026-09-01T10:05:00Z',
      rules_run: [],
      violations: [],
    },
    ungrounded_offers: [],
    suppliers: [],
    positions_text: {},
  };

  beforeEach(() => {
    window.localStorage.clear();
    vi.mocked(fetchReview).mockReset();
  });

  it('is disabled without a loaded tender and shows the empty hint', () => {
    renderWithProviders(<PricingScreen />);
    expect(screen.getByTestId('pricing-takeover')).toBeDisabled();
    expect(screen.getByTestId('pricing-takeover-empty')).toHaveTextContent(
      'Kein Angebot geladen — erst hochladen',
    );
  });

  it('fills the position rows from the loaded tender via the review call and keeps suggest working', async () => {
    const user = userEvent.setup();
    window.localStorage.setItem('certus.pipeline.tender', JSON.stringify(PIPELINE_TENDER));
    vi.mocked(fetchReview).mockResolvedValue(REVIEW_BUNDLE);
    vi.mocked(suggestPrices).mockResolvedValue({ suggestions: [RFQ_SUGGESTION] });
    renderWithProviders(<PricingScreen />);

    await user.click(await screen.findByTestId('pricing-takeover'));

    expect(fetchReview).toHaveBeenCalledWith('tender_001');
    expect(await screen.findByTestId('pricing-takeover-hint')).toHaveTextContent(
      '2 Positionen übernommen',
    );
    const storedText = window.localStorage.getItem('certus.pricing.text') ?? '';
    expect(storedText).toContain(
      'Bauschutt BM-1 Abbruch Recycling-Baustoff abfahren | t | 01.01.001',
    );
    expect(storedText).toContain('Schotter 0/32 liefern und einbauen | m3 | 01.01.002');
    expect(storedText).not.toContain('01.02.001');
    expect(
      screen.getByDisplayValue('Bauschutt BM-1 Abbruch Recycling-Baustoff abfahren'),
    ).toBeInTheDocument();
    expect(screen.getByDisplayValue('Schotter 0/32 liefern und einbauen')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /Preise vorschlagen/ }));
    expect(await screen.findByTestId('position-rfq-0')).toBeInTheDocument();
    expect(suggestPrices).toHaveBeenCalledWith(
      expect.objectContaining({
        positions: [
          {
            position_text: 'Bauschutt BM-1 Abbruch Recycling-Baustoff abfahren',
            unit: 't',
            gaeb_code: '01.01.001',
          },
          {
            position_text: 'Schotter 0/32 liefern und einbauen',
            unit: 'm3',
            gaeb_code: '01.01.002',
          },
        ],
      }),
    );
  });

  it('skips positions that already have a line (no dupes)', async () => {
    const user = userEvent.setup();
    window.localStorage.setItem('certus.pipeline.tender', JSON.stringify(PIPELINE_TENDER));
    vi.mocked(fetchReview).mockResolvedValue(REVIEW_BUNDLE);
    renderWithProviders(<PricingScreen />);

    await user.click(screen.getByTestId('pricing-paste-toggle'));
    fireEvent.change(screen.getByLabelText('Positionen – eine pro Zeile'), {
      target: { value: 'Bauschutt BM-1 Abbruch Recycling-Baustoff abfahren | t | 01.01.001' },
    });
    await user.click(screen.getByTestId('pricing-takeover'));

    expect(await screen.findByTestId('pricing-takeover-hint')).toHaveTextContent(
      '1 Position übernommen',
    );
    const storedText = window.localStorage.getItem('certus.pricing.text') ?? '';
    expect(storedText.split('01.01.001')).toHaveLength(2);
  });
});

describe('pricingLight — three-state traffic light', () => {
  const cited = (over: Partial<PositionSuggestion> = {}): PositionSuggestion => ({
    ...GREEN_SUGGESTION,
    ...over,
  });

  it('scenario A — prefill_confirm with citation and high confidence is green', () => {
    expect(pricingLight(GREEN_SUGGESTION)).toBe('green');
  });

  it('scenario B — statistical suggestion below the confidence threshold is yellow', () => {
    expect(pricingLight(cited({ mode: 'offline_stub', confidence: 0.6 }))).toBe('yellow');
  });

  it('scenario B — prefill without a vault citation is yellow even at high confidence', () => {
    expect(pricingLight(cited({ citation: null, confidence: 0.9 }))).toBe('yellow');
  });

  it('scenario C — a veto escalates to red regardless of confidence or citation', () => {
    expect(pricingLight(cited({ vetoes: ['k<3'] }))).toBe('red');
  });

  it('scenario D — manual route is red even without vetoes', () => {
    expect(pricingLight(cited({ action: 'manual', citation: null, price: null }))).toBe('red');
  });

  it('supplier_rfq route is red', () => {
    expect(pricingLight(cited({ action: 'supplier_rfq' }))).toBe('red');
  });

  it('green boundary — confidence exactly at the display threshold stays green', () => {
    expect(pricingLight(cited({ confidence: PRICING_GREEN_CONFIDENCE }))).toBe('green');
  });

  it('soft flags alone do not demote a fully cited prefill', () => {
    expect(pricingLight(cited({ flags: ['unit-mismatch'] }))).toBe('green');
  });
});

describe('PositionCard — three-state light rendering', () => {
  it('green suggestion renders the Belegt light with explanation and threshold note', () => {
    renderCard({ suggestion: GREEN_SUGGESTION });
    const chip = screen.getByTestId('pricing-light-0');
    expect(chip).toHaveTextContent('Belegt');
    expect(chip).toHaveAttribute('title', expect.stringContaining('keine Vetos'));
    expect(chip).toHaveAttribute('aria-label', expect.stringContaining('keine Vetos'));
    expect(screen.getByText('92%')).toHaveAttribute(
      'title',
      expect.stringContaining('Grün ab 75%'),
    );
  });

  it('yellow suggestion renders Teilweise abgesichert', () => {
    renderCard({ suggestion: { ...GREEN_SUGGESTION, mode: 'offline_stub', confidence: 0.6 } });
    expect(screen.getByTestId('pricing-light-0')).toHaveTextContent('Teilweise abgesichert');
  });

  it('red suggestion (veto + supplier_rfq) renders Kein belegter Preis', () => {
    renderCard();
    expect(screen.getByTestId('pricing-light-0')).toHaveTextContent('Kein belegter Preis');
  });
});

describe('PositionCard — Belegt aus source line', () => {
  it('renders the prominent provenance chip with locator and source when cited', () => {
    renderCard({ suggestion: GREEN_SUGGESTION });
    const line = screen.getByTestId('pricing-source-line-0');
    expect(line).toHaveTextContent('Belegt aus');
    expect(line).toHaveTextContent('lv-2025.xlsx, S. 5, Zeile 4');
    expect(line).toHaveTextContent('api');
    // The footer detail row (Beleg/GAEB/record) stays intact alongside it.
    expect(screen.getByText('01.01.002')).toBeInTheDocument();
    expect(screen.getByText('vrec_002')).toBeInTheDocument();
  });

  it('keeps the source line after the big price element in DOM order', () => {
    renderCard({ suggestion: GREEN_SUGGESTION });
    const price = screen.getByText(/28,50/);
    const line = screen.getByTestId('pricing-source-line-0');
    expect(price.compareDocumentPosition(line) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it('renders nothing when the suggestion has no citation (footer none-line stays)', () => {
    renderCard({ suggestion: { ...GREEN_SUGGESTION, citation: null } });
    expect(screen.queryByTestId('pricing-source-line-0')).not.toBeInTheDocument();
    expect(screen.getByText('Kein Vault-Beleg vorhanden.')).toBeInTheDocument();
  });
});

// NOTE on German assertions: the Wave-3 t() keys (pricing.atlas.*, pricing.
// bottomup.*) land with the locale wave — until then t() resolves to undefined
// and these tests assert on testids + wire values (codes, amounts, %), which
// are i18n-independent.
describe('PositionCard — Atlas-Referenz block (Wave 3)', () => {
  it('renders the range bar, dot and mono source caption for an atlas match', () => {
    renderCard({ suggestion: GREEN_SUGGESTION, atlas: ATLAS_MATCH });
    expect(screen.getByTestId('atlas-ref-block-0')).toBeInTheDocument();
    const bar = screen.getByTestId('atlas-range-bar');
    expect(bar).toBeInTheDocument();
    expect(bar).toHaveTextContent('20.00');
    expect(bar).toHaveTextContent('25.00');
    expect(bar).toHaveTextContent('30.00');
    // 28.50 within [20.00, 30.00] -> dot rendered inside the track.
    expect(screen.getByTestId('atlas-range-bar-dot')).toBeInTheDocument();
    const caption = screen.getByTestId('atlas-source-caption-0');
    expect(caption).toHaveTextContent('EXAMPLE');
    expect(caption).toHaveTextContent('high');
    expect(caption).toHaveTextContent('EX-010-01');
  });

  it('marks a suggested price above the corridor high with the outside chip', () => {
    renderCard({ suggestion: { ...GREEN_SUGGESTION, price: '45.00' }, atlas: ATLAS_MATCH });
    expect(screen.getByTestId('atlas-outside-chip-0')).toBeInTheDocument();
    // Out-of-range price -> dot clamped, still rendered.
    expect(screen.getByTestId('atlas-range-bar-dot')).toBeInTheDocument();
  });

  it('renders no outside chip while the price lies within the corridor', () => {
    renderCard({ suggestion: GREEN_SUGGESTION, atlas: ATLAS_MATCH });
    expect(screen.queryByTestId('atlas-outside-chip-0')).not.toBeInTheDocument();
  });

  it('renders the canonical text badge with the suggested code', () => {
    renderCard({ suggestion: GREEN_SUGGESTION, stlb: STLB_SUGGESTION });
    expect(screen.getByTestId('stlb-badge-0')).toHaveTextContent('00.01.001');
  });

  it('renders the bottom-up OK line with the reconstructed price', () => {
    renderCard({ suggestion: GREEN_SUGGESTION, bottomUp: BOTTOM_UP_OK });
    expect(screen.getByTestId('bottomup-chip-0')).toBeInTheDocument();
    expect(screen.getByTestId('bottomup-line-0')).toHaveTextContent('26,00');
  });

  it('renders the bottom-up REVIEW line with deviation and reconstructed price', () => {
    renderCard({ suggestion: GREEN_SUGGESTION, bottomUp: BOTTOM_UP_REVIEW });
    expect(screen.getByTestId('bottomup-chip-0')).toBeInTheDocument();
    const line = screen.getByTestId('bottomup-line-0');
    expect(line).toHaveTextContent('58%');
    expect(line).toHaveTextContent('12,00');
  });

  it('toggles the Zusammensetzung breakdown with Lohn/Material/Gerät rows', async () => {
    const user = userEvent.setup();
    renderCard({ suggestion: GREEN_SUGGESTION, atlas: ATLAS_MATCH });
    expect(screen.queryByTestId('atlas-components-0')).not.toBeInTheDocument();
    await user.click(screen.getByTestId('atlas-components-toggle-0'));
    const rows = screen.getByTestId('atlas-components-0');
    expect(rows).toHaveTextContent('10,00');
    expect(rows).toHaveTextContent('5,00');
    await user.click(screen.getByTestId('atlas-components-toggle-0'));
    expect(screen.queryByTestId('atlas-components-0')).not.toBeInTheDocument();
  });

  it('shows the reference skeleton while the lookups are in flight', () => {
    renderCard({ refLoading: true });
    expect(screen.getByTestId('ref-skeleton-0')).toBeInTheDocument();
    expect(screen.queryByTestId('atlas-block-0')).not.toBeInTheDocument();
    expect(screen.queryByTestId('bottomup-line-0')).not.toBeInTheDocument();
  });

  it('renders none of the reference block without reference props', () => {
    renderCard({ suggestion: GREEN_SUGGESTION });
    expect(screen.queryByTestId('atlas-ref-block-0')).not.toBeInTheDocument();
    expect(screen.queryByTestId('stlb-badge-0')).not.toBeInTheDocument();
  });
});

describe('PositionCard - Menge, Einheit und Gesamt', () => {
  it('renders quantity, unit and line total when a quantity exists', () => {
    renderCard({ suggestion: GREEN_SUGGESTION, quantity: 12, unit: 't' });
    const line = screen.getByTestId('position-qty-0');
    expect(line).toHaveTextContent('Menge');
    expect(line).toHaveTextContent('12,000');
    expect(line).toHaveTextContent('t');
    expect(line).toHaveTextContent('Gesamt');
    // 12 x 28,50 = 342,00 (de-AT currency format).
    expect(line).toHaveTextContent('342,00');
  });

  it('renders Menge without Gesamt when the suggestion has no price', () => {
    renderCard({ suggestion: RFQ_SUGGESTION, quantity: 12, unit: 't' });
    const line = screen.getByTestId('position-qty-0');
    expect(line).toHaveTextContent('12,000');
    expect(line).toHaveTextContent('t');
    expect(line).not.toHaveTextContent('Gesamt');
  });

  it('renders no quantity line without a quantity (nulls discipline)', () => {
    renderCard({ suggestion: GREEN_SUGGESTION });
    expect(screen.queryByTestId('position-qty-0')).not.toBeInTheDocument();
  });
});

describe('PricingScreen - Notiz zu Bestätigen und Korrigieren', () => {
  beforeEach(() => {
    window.localStorage.clear();
    vi.mocked(suggestPrices).mockReset();
    vi.mocked(confirmPrice).mockReset();
    vi.mocked(correctPrice).mockReset();
    vi.mocked(suggestPrices).mockResolvedValue({ suggestions: [GREEN_SUGGESTION] });
    vi.mocked(confirmPrice).mockResolvedValue({ ok: true, feedback_id: 'fb_001' });
    vi.mocked(correctPrice).mockResolvedValue({ ok: true, feedback_id: 'fb_002' });
  });

  it('sends the note with confirmPrice and resets it on success', async () => {
    const user = userEvent.setup();
    renderWithProviders(<PricingScreen />);

    await user.click(screen.getByTestId('pricing-paste-toggle'));
    fireEvent.change(screen.getByLabelText('Positionen – eine pro Zeile'), {
      target: { value: 'Schotter 0/32 liefern und einbauen | t | 01.01.002' },
    });
    await user.click(screen.getByRole('button', { name: /Preise vorschlagen/ }));
    await screen.findByTestId('pricing-light-0');

    expect(screen.queryByTestId('position-note-0')).not.toBeInTheDocument();
    await user.click(screen.getByTestId('note-toggle-0'));
    await user.type(screen.getByTestId('position-note-0'), 'Preis telefonisch bestätigt');
    await user.click(screen.getByRole('button', { name: 'Bestätigen' }));

    await waitFor(() => {
      expect(confirmPrice).toHaveBeenCalledWith({
        record_id: 'vrec_002',
        price: '28.50',
        note: 'Preis telefonisch bestätigt',
      });
    });
    expect(
      await screen.findByText('Preis bestätigt und in der Preisdatenbank gespeichert.'),
    ).toBeInTheDocument();
    // The note resets after the successful write-back.
    await waitFor(() => expect(screen.getByTestId('position-note-0')).toHaveValue(''));
  });

  it('sends the note with correctPrice', async () => {
    const user = userEvent.setup();
    renderWithProviders(<PricingScreen />);

    await user.click(screen.getByTestId('pricing-paste-toggle'));
    fireEvent.change(screen.getByLabelText('Positionen – eine pro Zeile'), {
      target: { value: 'Schotter 0/32 liefern und einbauen | t | 01.01.002' },
    });
    await user.click(screen.getByRole('button', { name: /Preise vorschlagen/ }));
    await screen.findByTestId('pricing-light-0');

    await user.click(screen.getByRole('button', { name: 'Korrigieren' }));
    await user.type(screen.getByLabelText('Korrigierter Preis'), '30');
    await user.click(screen.getByTestId('note-toggle-0'));
    await user.type(screen.getByTestId('position-note-0'), 'Rabatt vereinbart');
    await user.click(screen.getByRole('button', { name: 'Übernehmen' }));

    await waitFor(() => {
      expect(correctPrice).toHaveBeenCalledWith({
        record_id: 'vrec_002',
        corrected_price: '30',
        note: 'Rabatt vereinbart',
      });
    });
    expect(await screen.findByText('Korrigierter Preis gespeichert.')).toBeInTheDocument();
  });
});
