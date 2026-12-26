import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { NAV_GROUPS, NavGroups } from '@/components/shell/SidebarNav';

function renderNav() {
  return render(
    <MemoryRouter>
      <NavGroups />
    </MemoryRouter>,
  );
}

describe('NavGroups — reduzierte Navigation (Pilot-Demo)', () => {
  it('has exactly two groups: Arbeitsbereich (core path) + Mehr', () => {
    expect(NAV_GROUPS).toHaveLength(2);
    expect(NAV_GROUPS[0].labelKey).toBe('nav.group.workspace');
    expect(NAV_GROUPS[1].labelKey).toBe('nav.group.more');
    expect(NAV_GROUPS[0].items).toHaveLength(7);
    expect(NAV_GROUPS[1].items).toHaveLength(9);
  });

  it('shows the core customer path in the primary group, Start first', () => {
    renderNav();
    const labels = [
      'Start',
      'Meine Angebote',
      'LV hochladen',
      'Verarbeitung',
      'Preisprüfung',
      'Preisspiegel',
      'Preisfindung',
    ];
    for (const label of labels) {
      expect(screen.getByText(label)).toBeInTheDocument();
    }
    // "Mehr" eyebrow renders after every primary item — flattened, not hidden.
    const mehr = screen.getByText('Mehr');
    for (const label of labels) {
      expect(
        mehr.compareDocumentPosition(screen.getByText(label)) & Node.DOCUMENT_POSITION_PRECEDING,
      ).toBeTruthy();
    }
  });

  it('keeps all remaining items reachable under the Mehr group', () => {
    renderNav();
    const labels = [
      'Marktübersicht',
      'Discovery',
      'Lieferanten',
      'Anfragen',
      'Freigabe',
      'Protokoll',
      'Abo',
      'Team',
      'Anleitung',
    ];
    const mehr = screen.getByText('Mehr');
    for (const label of labels) {
      const item = screen.getByText(label);
      expect(item).toBeInTheDocument();
      expect(item.compareDocumentPosition(mehr) & Node.DOCUMENT_POSITION_PRECEDING).toBeTruthy();
    }
    // Total nav shrinks to two group eyebrows — was five.
    expect(screen.getAllByText(/^(Arbeitsbereich|Mehr)$/)).toHaveLength(2);
  });
});
