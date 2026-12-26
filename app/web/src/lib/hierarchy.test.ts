import { describe, expect, it } from 'vitest';
import { buildHierarchy, parsePositionNumber, positionHealth } from '@/lib/hierarchy';
import type { PricedPosition, Violation } from '@/types/contracts';

const ko: Violation = {
  violation_id: 'v1',
  code: 'COMPLETENESS_UNPRICED',
  severity: 'KO',
  domain: 'completeness',
  message: 'kein Preis',
  position_number: 'Z01.02.03.04.05A',
  rule_reference: 'ÖNORM A 2063',
  remediation: 'Preis eintragen',
};

const priced = (
  pn: string,
  confidence = 0.9,
  origin: PricedPosition['origin'] = 'supplier_quote',
  reviewed_by: string | null = 'ag',
): PricedPosition => ({
  position_number: pn,
  kurztext: 'Beschreibung',
  quantity: 1,
  unit: 'Stk',
  item_type: 'Grundposition',
  unit_price: 10,
  origin,
  confidence,
  reviewed_by,
});

describe('LV hierarchy model', () => {
  it('parses ÖNORM position numbers into groups and leaf', () => {
    expect(parsePositionNumber('Z01.02.03.04.05A')).toEqual({
      prefix: 'Z',
      groups: ['01', '02', '03', '04'],
      leaf: '05A',
    });
    expect(parsePositionNumber('01.02.03')).toEqual({
      prefix: '',
      groups: ['01', '02', '03'],
      leaf: '',
    });
    expect(parsePositionNumber('H7')).toEqual({ prefix: 'H', groups: ['7'], leaf: '' });
    expect(parsePositionNumber('')).toBeNull();
    expect(parsePositionNumber('abc')).toBeNull();
  });

  it('aggregates KO health up the tree and wins over warnings', () => {
    const positions = [
      priced('01.02.03.04.05A'),
      priced('01.02.03.04.06A', 0.4), // low confidence → warn
      priced('01.03.01.01.01A'),
    ];
    const violations: Violation[] = [
      { ...ko, position_number: '01.02.03.04.05A' },
      {
        violation_id: 'v2',
        code: 'X',
        severity: 'WARNING',
        domain: 'completeness',
        message: 'w',
        position_number: '01.03.01.01.01A',
        rule_reference: 'r',
        remediation: 'm',
      },
    ];
    const tree = buildHierarchy(positions, violations);
    expect(tree).toHaveLength(1); // single top group 01
    expect(tree[0].status).toBe('ko');
    expect(tree[0].count).toBe(3);
    const lg03 = tree[0].children.find((c) => c.code === '01.03');
    expect(lg03?.status).toBe('warn');
  });

  it('marks low-confidence or unreviewed non-supplier positions as warn', () => {
    expect(positionHealth(priced('01.01.01.01.01A', 0.9), []).status).toBe('ok');
    expect(positionHealth(priced('01.01.01.01.01A', 0.4), []).status).toBe('warn');
    expect(positionHealth(priced('01.01.01.01.01A', 0.9, 'estimate', null), []).status).toBe(
      'warn',
    );
    expect(positionHealth(priced('01.01.01.01.01A', 0.9, 'estimate', 'ag'), []).status).toBe('ok');
  });
});
