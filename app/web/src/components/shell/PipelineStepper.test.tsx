import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { PipelineStepper } from '@/components/shell/PipelineStepper';

function renderStepper(stage: string, halted = false, exportBlocked = false) {
  return render(
    <MemoryRouter initialEntries={['/pipeline']}>
      <Routes>
        <Route path="/pricing" element={<p data-testid="pricing-page">Preisfindung</p>} />
        <Route
          path="*"
          element={<PipelineStepper stage={stage} halted={halted} exportBlocked={exportBlocked} />}
        />
      </Routes>
    </MemoryRouter>,
  );
}

describe('PipelineStepper — Preisfindung node', () => {
  it('renders the pricing node between Zuordnen and Anfragen', () => {
    renderStepper('matched');
    const node = screen.getByTestId('stepper-pricing-node');
    const match = screen.getByText('Zuordnen');
    const dispatch = screen.getByText('Anfragen');
    expect(match.compareDocumentPosition(node) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(dispatch.compareDocumentPosition(node) & Node.DOCUMENT_POSITION_PRECEDING).toBeTruthy();
  });

  it('navigates to /pricing on click', async () => {
    const user = userEvent.setup();
    renderStepper('matched');
    await user.click(screen.getByTestId('stepper-pricing-node'));
    expect(screen.getByTestId('pricing-page')).toBeInTheDocument();
  });

  it('carries the "Preisfindung-Engine öffnen" tooltip', () => {
    renderStepper('reconciled');
    expect(screen.getByTestId('stepper-pricing-node')).toHaveAttribute(
      'title',
      'Preisfindung-Engine öffnen',
    );
    expect(screen.getByTestId('stepper-pricing-node')).toHaveAttribute(
      'aria-label',
      'Preisfindung-Engine öffnen',
    );
  });

  it('does not shift the numbered steps — still 8, driver untouched', () => {
    renderStepper('dispatched', false, false);
    const items = screen.getAllByRole('listitem');
    // 8 pipeline steps + 1 pricing node
    expect(items).toHaveLength(9);
    expect(screen.getByText('Parsen')).toBeInTheDocument();
    expect(screen.getByText('Freigabe & Export')).toBeInTheDocument();
    // 'Anfragen' is the current step at stage 'dispatched' — the node did not
    // steal the active state from the stage driver.
    expect(screen.getByTestId('step-running-dispatch')).toBeInTheDocument();
    expect(screen.queryByTestId('step-running-pricing')).not.toBeInTheDocument();
  });
});
