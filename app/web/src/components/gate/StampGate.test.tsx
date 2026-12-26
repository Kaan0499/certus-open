import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { StampGate, type OfferTotals } from '@/components/gate/StampGate';
import type { Violation } from '@/types/contracts';

const totals: OfferTotals = { netto: 1000, eventual: 50, ust: 200, brutto: 1200 };

const ko: Violation = {
  violation_id: 'vio_1',
  code: 'COMPLETENESS_UNPRICED',
  severity: 'KO',
  domain: 'completeness',
  message: 'Position Z01.02.03.04.05A hat keinen Preis.',
  position_number: 'Z01.02.03.04.05A',
  rule_reference: 'ÖNORM A 2063 §5',
  remediation: 'Preis eintragen oder Position als Eventualposition kennzeichnen.',
};

function renderGate(props: Partial<React.ComponentProps<typeof StampGate>> = {}) {
  const onConfirm = vi.fn();
  const onRevoke = vi.fn();
  const utils = render(
    <StampGate
      totals={totals}
      umsatzsteuerPercent={20}
      gateRan
      blocked={false}
      kos={[]}
      approvedBy={null}
      approvedAt={null}
      onConfirm={onConfirm}
      onRevoke={onRevoke}
      {...props}
    />,
  );
  return { onConfirm, onRevoke, ...utils };
}

describe('StampGate — liability-critical gate', () => {
  it('shows the red EXPORT GESPERRT lock stamp and the KO list while blocked', () => {
    renderGate({ blocked: true, kos: [ko] });
    expect(screen.getByTestId('stamp-lock')).toBeInTheDocument();
    expect(screen.getByText('EXPORT GESPERRT')).toBeInTheDocument();
    expect(screen.getByTestId('gate-ko-block')).toBeInTheDocument();
    expect(screen.getByText('COMPLETENESS_UNPRICED')).toBeInTheDocument();
    expect(screen.getByText(ko.remediation!)).toBeInTheDocument();
    // no confirm controls while blocked
    expect(screen.queryByTestId('gate-controls')).not.toBeInTheDocument();
    expect(screen.queryByTestId('gate-confirm-button')).not.toBeInTheDocument();
  });

  it('renders the gate as not runnable before the compliance gate ran', () => {
    renderGate({ gateRan: false });
    expect(screen.getByText(/Konformitätsprüfung wurde noch nicht ausgeführt/)).toBeInTheDocument();
    expect(screen.queryByTestId('gate-controls')).not.toBeInTheDocument();
    expect(screen.queryByTestId('stamp-release')).not.toBeInTheDocument();
    expect(screen.queryByTestId('stamp-lock')).not.toBeInTheDocument();
  });

  it('shows the Angebotssumme document that gets stamped', () => {
    renderGate();
    expect(screen.getByTestId('stamp-document')).toBeInTheDocument();
    expect(screen.getByText('Nettosumme')).toBeInTheDocument();
    expect(screen.getByText('€ 1.000,00')).toBeInTheDocument();
    expect(screen.getByText('€ 1.200,00')).toBeInTheDocument();
  });

  it('keeps the confirm button disabled until identity AND checkbox are provided', async () => {
    const user = userEvent.setup();
    const { onConfirm } = renderGate();
    const button = screen.getByTestId('gate-confirm-button');
    expect(button).toBeDisabled();

    await user.type(screen.getByTestId('gate-reviewer'), 'M. Grubon');
    expect(button).toBeDisabled(); // checkbox still missing

    await user.click(screen.getByTestId('gate-confirm-checkbox'));
    expect(button).toBeEnabled();

    await user.click(button);
    expect(onConfirm).toHaveBeenCalledTimes(1);
    expect(onConfirm).toHaveBeenCalledWith('M. Grubon');
  });

  it('does not confirm with a blank reviewer even when the checkbox is set', async () => {
    const user = userEvent.setup();
    const { onConfirm } = renderGate();
    await user.click(screen.getByTestId('gate-confirm-checkbox'));
    expect(screen.getByTestId('gate-confirm-button')).toBeDisabled();
    expect(onConfirm).not.toHaveBeenCalled();
  });

  it('shows the orange FREIGEGEBEN stamp with identity and time after confirmation', () => {
    renderGate({
      approvedBy: 'M. Grubon',
      approvedAt: '2026-08-02T10:30:00Z',
    });
    expect(screen.getByTestId('stamp-release')).toBeInTheDocument();
    expect(screen.getByText('FREIGEGEBEN')).toBeInTheDocument();
    expect(screen.getAllByText(/M\. Grubon/).length).toBeGreaterThan(0);
    expect(screen.queryByTestId('gate-controls')).not.toBeInTheDocument();
  });

  it('supports revoking the release', async () => {
    const user = userEvent.setup();
    const { onRevoke } = renderGate({
      approvedBy: 'M. Grubon',
      approvedAt: '2026-08-02T10:30:00Z',
    });
    await user.click(screen.getByTestId('gate-revoke-button'));
    expect(onRevoke).toHaveBeenCalledTimes(1);
  });

  it('stays locked even when approvedBy is set — the stamp must be the lock', () => {
    renderGate({
      blocked: true,
      kos: [ko],
      approvedBy: 'M. Grubon',
      approvedAt: '2026-08-02T10:30:00Z',
    });
    // blocked wins: the lock stamp is visible, never the release
    expect(screen.getByTestId('stamp-lock')).toBeInTheDocument();
    expect(screen.queryByTestId('stamp-release')).not.toBeInTheDocument();
    expect(screen.getByText('EXPORT GESPERRT')).toBeInTheDocument();
  });
});
