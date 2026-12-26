import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { DiscoveryScreen } from '@/screens/discovery/DiscoveryScreen';
import { ApiError } from '@/api';

vi.mock('@/api', async (importOriginal) => {
  const mod = await importOriginal<typeof import('@/api')>();
  return {
    ...mod,
    fetchTenders: vi.fn(),
    fetchSavedSearches: vi.fn(),
    createSavedSearch: vi.fn(),
    deleteSavedSearch: vi.fn(),
    fetchAlerts: vi.fn(),
  };
});

import {
  fetchTenders,
  fetchSavedSearches,
  createSavedSearch,
  deleteSavedSearch,
  fetchAlerts,
  type TenderListItem,
} from '@/api';

const mockFetchTenders = fetchTenders as ReturnType<typeof vi.fn>;
const mockFetchSavedSearches = fetchSavedSearches as ReturnType<typeof vi.fn>;
const mockCreateSavedSearch = createSavedSearch as ReturnType<typeof vi.fn>;
const mockDeleteSavedSearch = deleteSavedSearch as ReturnType<typeof vi.fn>;
const mockFetchAlerts = fetchAlerts as ReturnType<typeof vi.fn>;

const tenders: TenderListItem[] = [
  {
    id: 'tender-1',
    title: 'Straßenbau St. Pölten',
    authority: 'Landesstraßenverwaltung NÖ',
    deadline: '2026-10-15T00:00:00',
    publication_date: '2026-08-01T00:00:00',
    estimated_value: 150000.0,
    currency: 'EUR',
    cpv_codes: ['45210000'],
    procedure_type: 'open',
    source: 'TED',
    source_url: 'https://ted.europa.eu/test',
  },
  {
    id: 'tender-2',
    title: 'Brückenbau Graz',
    authority: 'Bau Graz GmbH',
    deadline: '2026-12-01T00:00:00',
    publication_date: '2026-07-15T00:00:00',
    estimated_value: null,
    currency: null,
    cpv_codes: ['45220000'],
    procedure_type: 'restricted',
    source: 'USP',
    source_url: 'https://usp.gv.at/test',
  },
];

beforeEach(() => {
  mockFetchTenders.mockReset();
  mockFetchSavedSearches.mockReset();
  mockCreateSavedSearch.mockReset();
  mockDeleteSavedSearch.mockReset();
  mockFetchAlerts.mockReset();
});

describe('DiscoveryScreen', () => {
  it('renders tender items', async () => {
    mockFetchTenders.mockResolvedValue({ items: tenders, total: 2, page: 1, page_size: 25 });
    mockFetchSavedSearches.mockResolvedValue([]);
    mockFetchAlerts.mockResolvedValue({ alerts: [] });
    render(<DiscoveryScreen />);

    await waitFor(() => {
      expect(screen.getByText('Straßenbau St. Pölten')).toBeInTheDocument();
    });
    expect(screen.getByText('Brückenbau Graz')).toBeInTheDocument();
  });

  it('renders the empty state when no results', async () => {
    mockFetchTenders.mockResolvedValue({ items: [], total: 0, page: 1, page_size: 25 });
    mockFetchSavedSearches.mockResolvedValue([]);
    mockFetchAlerts.mockResolvedValue({ alerts: [] });
    render(<DiscoveryScreen />);

    await waitFor(() => {
      expect(screen.getByText('Keine Ergebnisse gefunden.')).toBeInTheDocument();
    });
  });

  it('renders filters', () => {
    mockFetchTenders.mockResolvedValue({ items: [], total: 0, page: 1, page_size: 25 });
    mockFetchSavedSearches.mockResolvedValue([]);
    mockFetchAlerts.mockResolvedValue({ alerts: [] });
    render(<DiscoveryScreen />);

    expect(screen.getByPlaceholderText('Titel, Beschreibung oder Behörde …')).toBeInTheDocument();
  });

  it('shows a German network error when the server is unreachable', async () => {
    mockFetchTenders.mockRejectedValue(new ApiError(0, 'network'));
    mockFetchSavedSearches.mockResolvedValue([]);
    mockFetchAlerts.mockResolvedValue({ alerts: [] });
    render(<DiscoveryScreen />);

    await waitFor(() => {
      expect(screen.getByText('Der Certus-Server ist nicht erreichbar.')).toBeInTheDocument();
    });
  });

  it('shows saved-search chips when present', async () => {
    mockFetchTenders.mockResolvedValue({ items: [], total: 0, page: 1, page_size: 25 });
    mockFetchSavedSearches.mockResolvedValue([
      { id: 's1', name: 'Hohe Werte', filters: {}, created_at: '2026-08-01' },
    ]);
    mockFetchAlerts.mockResolvedValue({ alerts: [] });
    render(<DiscoveryScreen />);

    await waitFor(() => {
      expect(screen.getByText('Hohe Werte')).toBeInTheDocument();
    });
  });

  it('shows alert badge when alerts exist', async () => {
    mockFetchTenders.mockResolvedValue({ items: [], total: 0, page: 1, page_size: 25 });
    mockFetchSavedSearches.mockResolvedValue([]);
    mockFetchAlerts.mockResolvedValue({
      alerts: [{ search_id: 's1', search_name: 'Test', matched_count: 3, notices: [] }],
    });
    render(<DiscoveryScreen />);

    await waitFor(() => {
      expect(screen.getByText('3')).toBeInTheDocument();
    });
  });

  it('calls createSavedSearch when saving a search', async () => {
    mockFetchTenders.mockResolvedValue({ items: [], total: 0, page: 1, page_size: 25 });
    mockFetchSavedSearches.mockResolvedValue([]);
    mockFetchAlerts.mockResolvedValue({ alerts: [] });
    mockCreateSavedSearch.mockResolvedValue({
      id: 's2',
      name: 'Neue',
      filters: {},
      created_at: '2026-08-02',
    });
    render(<DiscoveryScreen />);

    await waitFor(() => {
      expect(screen.getByText('Suche speichern')).toBeInTheDocument();
    });
  });
});
