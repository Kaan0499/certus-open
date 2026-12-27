import { expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { GuideScreen } from '@/screens/guide/GuideScreen';

// The guide texts are chosen at module load, so the locale must be set first.
vi.hoisted(() => window.localStorage.setItem('certus.locale', 'en'));

vi.mock('@/state/PipelineContext', () => ({
  usePipeline: () => ({ tender: null, status: null, stage: null }),
}));

const GERMAN = /[äöüÄÖÜß]|\b(und|der|die|das|nicht|kein|keine|mit|Beleg|Preis|Lieferant|Anfrage)\b/;

it('shows the whole guide in English', async () => {
  const user = userEvent.setup();
  render(
    <MemoryRouter>
      <GuideScreen />
    </MemoryRouter>,
  );
  const guide = screen.getByTestId('guide-screen');
  const expectEnglish = () =>
    expect(guide.textContent?.replaceAll('ÖNORM', '')).not.toMatch(GERMAN);

  expect(screen.getByText('How Certus works')).toBeInTheDocument();
  expectEnglish();

  for (const node of screen.getAllByTestId(/^(guide|pricing)-node-/)) {
    expect(node.getAttribute('aria-label')).toMatch(/: show details$/);
    await user.click(node);
    expectEnglish();
  }

  await user.click(screen.getByRole('button', { name: 'Start guided tour' }));
  await user.click(screen.getByRole('button', { name: 'Next' }));
  expect(screen.getByText('2 / 12')).toBeInTheDocument();
  expect(screen.getByTestId('guide-tour')).toHaveTextContent('Read');
}, 20_000);
