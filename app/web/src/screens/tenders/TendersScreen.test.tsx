import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { TooltipProvider } from '@/components/ui/tooltip';
import { TendersScreen } from '@/screens/tenders/TendersScreen';
import { usePipeline } from '@/state/PipelineContext';
import { fetchMyTenders, type MyTenderItem } from '@/api';

vi.mock('@/state/PipelineContext', () => ({
  usePipeline: vi.fn(),
}));

vi.mock('@/api', () => ({
  fetchMyTenders: vi.fn(),
}));

function tenderItem(overrides: Partial<MyTenderItem> = {}): MyTenderItem {
  return {
    tender_id: 'tender-001',
    pipeline_id: 'pipe-001',
    title: 'Neubau Buerogebaeude Linz',
    auftraggeber: 'Stadt Linz - Magistrat',
    stage: 'ingested',
    position_count: 6,
    trade_package_count: null,
    price_status: 'unpriced',
    onlv_version: '3.5',
    source_document_id: 'doc-001',
    created_at: '2026-09-01T08:00:00+00:00',
    last_activity_at: '2026-09-02T14:30:00+00:00',
    ...overrides,
  };
}

const items: MyTenderItem[] = [
  tenderItem(),
  tenderItem({
    tender_id: 'tender-002',
    pipeline_id: 'pipe-002',
    title: 'Umfahrung St. Poelten',
    auftraggeber: 'Land Niederösterreich',
    stage: 'reconciled',
    position_count: 142,
  }),
  tenderItem({
    tender_id: 'tender-003',
    pipeline_id: 'pipe-003',
    title: 'Bahnsteigdach Graz Hbf',
    auftraggeber: null,
    stage: 'exported',
    position_count: 87,
  }),
];

function renderTenders() {
  return render(
    <MemoryRouter initialEntries={['/tenders']}>
      <TooltipProvider>
        <Routes>
          <Route path="/tenders" element={<TendersScreen />} />
          <Route path="/pipeline" element={<p>pipeline-landed</p>} />
          <Route path="/review" element={<p>review-landed</p>} />
          <Route path="/upload" element={<p>upload-landed</p>} />
        </Routes>
      </TooltipProvider>
    </MemoryRouter>,
  );
}

describe('TendersScreen', () => {
  beforeEach(() => {
    vi.mocked(usePipeline).mockReset();
    vi.mocked(usePipeline).mockReturnValue({ openTender: vi.fn() } as never);
    vi.mocked(fetchMyTenders).mockReset();
    vi.mocked(fetchMyTenders).mockResolvedValue({
      items,
      total: items.length,
      limit: 100,
      offset: 0,
    });
  });

  it('renders the ledger rows from the client with stage chip, counts and activity', async () => {
    renderTenders();
    expect(await screen.findByTestId('tenders-screen')).toBeInTheDocument();
    expect(screen.getByText('Neubau Buerogebaeude Linz')).toBeInTheDocument();
    expect(screen.getByText('Umfahrung St. Poelten')).toBeInTheDocument();
    expect(screen.getByText('Stadt Linz - Magistrat')).toBeInTheDocument();
    // German stage labels from the shared pipeline vocabulary
    expect(screen.getByText('Geparst')).toBeInTheDocument();
    expect(screen.getByText('Preisspiegel erstellt')).toBeInTheDocument();
    expect(screen.getByText('Exportiert')).toBeInTheDocument();
    // position counts right-aligned mono
    expect(screen.getByText('142')).toBeInTheDocument();
    // de-AT stamp in the activity column
    expect(screen.getAllByText(/02\.09\.2026/).length).toBeGreaterThan(0);
    // header count summary
    expect(screen.getByTestId('tenders-summary')).toHaveTextContent('3');
    expect(screen.getByTestId('tenders-summary')).toHaveTextContent('Angebote');
    // every row carries its Öffnen action
    expect(screen.getAllByTestId('tenders-open')).toHaveLength(3);
  });

  it('renders the null Auftraggeber as the em-dash null marker', async () => {
    renderTenders();
    await screen.findByText('Bahnsteigdach Graz Hbf');
    expect(screen.getByText('—')).toBeInTheDocument();
  });

  it('filters client-side on title and Auftraggeber', async () => {
    const user = userEvent.setup();
    renderTenders();
    await screen.findByText('Neubau Buerogebaeude Linz');
    await user.type(screen.getByTestId('tenders-search'), 'Linz');
    await waitFor(() => {
      expect(screen.queryByText('Umfahrung St. Poelten')).not.toBeInTheDocument();
    });
    expect(screen.getByText('Neubau Buerogebaeude Linz')).toBeInTheDocument();
    expect(screen.getByTestId('tenders-summary')).toHaveTextContent('1');
  });

  it('shows the blankslate with ONE upload action when the org has no tenders', async () => {
    vi.mocked(fetchMyTenders).mockResolvedValue({ items: [], total: 0, limit: 100, offset: 0 });
    renderTenders();
    expect(await screen.findByTestId('tenders-empty')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'LV hochladen' })).toBeInTheDocument();
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'LV hochladen' }));
    expect(await screen.findByText('upload-landed')).toBeInTheDocument();
  });

  it('shows the error banner with retry and recovers on retry', async () => {
    vi.mocked(fetchMyTenders).mockRejectedValueOnce(new Error('network down'));
    renderTenders();
    expect(await screen.findByText('Angebote konnten nicht geladen werden.')).toBeInTheDocument();
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Erneut versuchen' }));
    expect(await screen.findByText('Neubau Buerogebaeude Linz')).toBeInTheDocument();
  });

  it('opens the tender through the pipeline context with the upload-contract shape', async () => {
    const openTender = vi.fn();
    vi.mocked(usePipeline).mockReturnValue({ openTender } as never);
    const user = userEvent.setup();
    renderTenders();
    await screen.findByText('Neubau Buerogebaeude Linz');
    await user.click(screen.getAllByTestId('tenders-open')[0]);
    expect(openTender).toHaveBeenCalledWith(
      expect.objectContaining({
        pipeline_id: 'pipe-001',
        tender_id: 'pipe-001',
        title: 'Neubau Buerogebaeude Linz',
      }),
    );
    // stage "ingested" routes exactly where HomeScreen's next-action card routes
    expect(await screen.findByText('pipeline-landed')).toBeInTheDocument();
  });

  it('routes a reconciled tender to the review screen on Öffnen', async () => {
    const user = userEvent.setup();
    renderTenders();
    await screen.findByText('Umfahrung St. Poelten');
    await user.click(screen.getAllByTestId('tenders-open')[1]);
    expect(await screen.findByText('review-landed')).toBeInTheDocument();
  });

  it('paginates with Vor/Zurück and a mono page state when more than 20 rows', async () => {
    vi.mocked(fetchMyTenders).mockResolvedValue({
      items: Array.from({ length: 22 }, (_, i) =>
        tenderItem({
          tender_id: `t-${i}`,
          pipeline_id: `pipe-${i}`,
          title: `Bauvorhaben ${i + 1}`,
        }),
      ),
      total: 22,
      limit: 100,
      offset: 0,
    });
    const user = userEvent.setup();
    renderTenders();
    await screen.findByText('Bauvorhaben 1');
    expect(screen.getAllByTestId('tenders-open')).toHaveLength(20);
    expect(screen.getByTestId('pager-position')).toHaveTextContent('Seite 1 / 2');
    await user.click(screen.getByTestId('pager-next'));
    expect(screen.getByText('Bauvorhaben 21')).toBeInTheDocument();
    expect(screen.getAllByTestId('tenders-open')).toHaveLength(2);
    await user.click(screen.getByTestId('pager-prev'));
    expect(screen.getByText('Bauvorhaben 1')).toBeInTheDocument();
  });
});
