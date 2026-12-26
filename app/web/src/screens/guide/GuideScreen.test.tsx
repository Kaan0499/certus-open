import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { GuideScreen } from '@/screens/guide/GuideScreen';

vi.mock('@/state/PipelineContext', () => ({
  usePipeline: () => ({ tender: null, status: null, stage: null }),
}));

function renderGuide() {
  return render(
    <MemoryRouter>
      <GuideScreen />
    </MemoryRouter>,
  );
}

describe('GuideScreen', () => {
  it('renders the headline and the diagram nodes', () => {
    renderGuide();
    expect(screen.getByTestId('guide-screen')).toBeInTheDocument();
    expect(screen.getByText('So arbeitet Certus')).toBeInTheDocument();
    expect(screen.getByTestId('guide-node-onlv')).toBeInTheDocument();
    expect(screen.getByTestId('guide-node-step1')).toBeInTheDocument();
    expect(screen.getByTestId('guide-node-step7')).toBeInTheDocument();
    expect(screen.getByTestId('guide-node-lock')).toBeInTheDocument();
    expect(screen.getByTestId('guide-node-export')).toBeInTheDocument();
    expect(screen.getByTestId('guide-node-vault-in')).toBeInTheDocument();
  });

  it('explains the Preisfindung for non-engineers', () => {
    renderGuide();
    const card = screen.getByTestId('guide-pricing-card');
    expect(card).toBeInTheDocument();
    expect(screen.getByText('Preise mit Beleg: sofort, begründet, ehrlich')).toBeInTheDocument();
    expect(screen.getAllByText('Sofort-Abgleich').length).toBeGreaterThan(0);
    expect(screen.getByText('Vergleichspreise mit Marktkorridor')).toBeInTheDocument();
    expect(screen.getAllByText('Anfrage statt Rateversuch').length).toBeGreaterThan(0);
    expect(screen.getByText(/Hartes Veto/)).toBeInTheDocument();
  });

  it('shows the pricing decision-flow diagram with clickable nodes', async () => {
    const user = userEvent.setup();
    renderGuide();
    expect(screen.getByTestId('pricing-flow-card')).toBeInTheDocument();
    expect(screen.getByTestId('pricing-node-p-input')).toBeInTheDocument();
    expect(screen.getByTestId('pricing-node-p-vault')).toBeInTheDocument();
    expect(screen.getByTestId('pricing-node-p-human')).toBeInTheDocument();
    expect(screen.getByText(/So kommt der Preisvorschlag zustande/)).toBeInTheDocument();
    await user.click(screen.getByTestId('pricing-node-p-rfq'));
    expect(screen.getByText(/Certus rät nicht/)).toBeInTheDocument();
    expect(screen.getByText(/Ein Veto schlägt jede Konfidenz/)).toBeInTheDocument();
  });

  it('shows the overview card when nothing is selected', () => {
    renderGuide();
    expect(screen.getByTestId('guide-detail')).toBeInTheDocument();
    expect(screen.getByText(/Wählen Sie einen Schritt im Diagramm/)).toBeInTheDocument();
  });

  it('shows node details when the Prüfung diamond is clicked', async () => {
    const user = userEvent.setup();
    renderGuide();
    await user.click(screen.getByTestId('guide-node-step7'));
    expect(screen.getByText('Was passiert hier')).toBeInTheDocument();
    expect(screen.getByText(/14 Regeln zu Vollständigkeit/)).toBeInTheDocument();
    expect(screen.getByText(/Offene KO-Verstöße sperren den Export/)).toBeInTheDocument();
  });

  it('shows the vault node details with the plain-language engine rules', async () => {
    const user = userEvent.setup();
    renderGuide();
    await user.click(screen.getByTestId('guide-node-vault-in'));
    expect(screen.getAllByText(/Preisdatenbank \(Vault\)/).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/EBV-Novelle 2023/).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/Certus erfindet keine Preise/).length).toBeGreaterThan(0);
  });

  it('starts the guided tour and advances with Weiter', async () => {
    const user = userEvent.setup();
    renderGuide();
    await user.click(screen.getByRole('button', { name: /Geführte Tour starten/ }));
    const bar = screen.getByTestId('guide-tour');
    expect(bar).toBeInTheDocument();
    expect(screen.getByText('1 / 12')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Weiter' }));
    expect(screen.getByText('2 / 12')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Zurück' }));
    expect(screen.getByText('1 / 12')).toBeInTheDocument();
  });
});
