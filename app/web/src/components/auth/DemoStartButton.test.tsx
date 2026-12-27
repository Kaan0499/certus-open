import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { authRegister, fetchMyTenders } from '@/api';
import { DemoStartButton } from '@/components/auth/DemoStartButton';

const navigate = vi.fn();
const openTender = vi.fn();

vi.mock('react-router-dom', async (importOriginal) => ({
  ...(await importOriginal<typeof import('react-router-dom')>()),
  useNavigate: () => navigate,
}));
vi.mock('@/state/PipelineContext', () => ({ usePipeline: () => ({ openTender }) }));
vi.mock('@/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api')>()),
  authRegister: vi.fn(),
  fetchMyTenders: vi.fn(),
}));

function start() {
  render(
    <MemoryRouter>
      <DemoStartButton />
    </MemoryRouter>,
  );
  fireEvent.click(screen.getByTestId('demo-start'));
}

describe('DemoStartButton', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(authRegister).mockResolvedValue({} as never);
  });

  it('creates a throwaway account and opens the example tender', async () => {
    vi.mocked(fetchMyTenders).mockResolvedValue({
      items: [{ pipeline_id: 'p1', title: 'Beispiel', stage: 'compliance_checked' }],
    } as never);
    start();
    await waitFor(() => expect(navigate).toHaveBeenCalledWith('/review'));
    expect(openTender).toHaveBeenCalledWith(expect.objectContaining({ tender_id: 'p1' }));
    const body = vi.mocked(authRegister).mock.calls[0][0];
    expect(body.email).toMatch(/^demo-[0-9a-f]{10}@example\.com$/);
    // Same rules as the backend: 8+ characters, upper case, lower case, digit.
    expect(body.password).toMatch(/^(?=.*[a-z])(?=.*[A-Z])(?=.*\d).{8,}$/);
  });

  it('shows the empty list when there is no example', async () => {
    vi.mocked(fetchMyTenders).mockResolvedValue({ items: [] } as never);
    start();
    await waitFor(() => expect(navigate).toHaveBeenCalledWith('/tenders'));
    expect(openTender).not.toHaveBeenCalled();
  });

  it('says so when the server does not answer', async () => {
    vi.mocked(authRegister).mockRejectedValue(new Error('network'));
    start();
    expect(await screen.findByRole('alert')).toBeInTheDocument();
    expect(navigate).not.toHaveBeenCalled();
  });
});
