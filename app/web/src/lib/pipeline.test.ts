import { describe, expect, it } from 'vitest';
import { parseAustrianPrice } from '@/lib/format';
import { lastCompletedStep, stageLabel, stepState } from '@/lib/pipeline';

describe('pipeline stepper model', () => {
  it('maps backend stages to completed steps', () => {
    expect(lastCompletedStep('created', false)).toBe(-1);
    expect(lastCompletedStep('ingested', false)).toBe(0);
    expect(lastCompletedStep('packaged', false)).toBe(1);
    expect(lastCompletedStep('matched', false)).toBe(2);
    expect(lastCompletedStep('dispatched', false)).toBe(3);
    expect(lastCompletedStep('replies_ingested', false)).toBe(4);
    expect(lastCompletedStep('reconciled', false)).toBe(5);
    expect(lastCompletedStep('compliance_checked', false)).toBe(6);
    expect(lastCompletedStep('human_confirmed', false)).toBe(6);
    expect(lastCompletedStep('exported', false)).toBe(7);
  });

  it('attributes a halted pipeline to the gate when the report blocks, else to export', () => {
    expect(lastCompletedStep('halted', true)).toBe(6); // gate failed (KO)
    expect(lastCompletedStep('halted', false)).toBe(7); // export verification failed
  });

  it('derives per-step states', () => {
    const states = Array.from({ length: 8 }, (_, i) => i).map((i) =>
      stepState('reconciled', false, i),
    );
    expect(states).toEqual([
      'done',
      'done',
      'done',
      'done',
      'done',
      'current',
      'pending',
      'pending',
    ]);
    const halted = Array.from({ length: 8 }, (_, i) => i).map((i) => stepState('halted', true, i));
    expect(halted[6]).toBe('failed');
    expect(halted[5]).toBe('done');
    expect(halted[7]).toBe('pending');
  });

  it('provides German stage labels for every stage', () => {
    const labels = [
      'created',
      'ingested',
      'packaged',
      'matched',
      'dispatched',
      'replies_ingested',
      'reconciled',
      'compliance_checked',
      'human_confirmed',
      'exported',
      'halted',
    ] as const;
    for (const s of labels) {
      expect(stageLabel(s).length).toBeGreaterThan(0);
    }
    expect(stageLabel('halted')).toContain('Fehler');
    expect(stageLabel('human_confirmed')).toBe('Freigegeben');
  });
});

describe('parseAustrianPrice (shared helper in lib/format)', () => {
  it('treats a lone dot with exactly three digits as a German thousands separator', () => {
    expect(parseAustrianPrice('1.500')).toBe(1500);
    expect(parseAustrianPrice('12.000')).toBe(12000);
    expect(parseAustrianPrice('1.500.000')).toBe(1500000);
  });

  it('treats a lone dot with 1-2 or 4+ decimals as a decimal point', () => {
    expect(parseAustrianPrice('1.50')).toBe(1.5);
    expect(parseAustrianPrice('1.5')).toBe(1.5);
    expect(parseAustrianPrice('1.5000')).toBe(1.5);
  });

  it('keeps comma as the German decimal separator', () => {
    expect(parseAustrianPrice('1,50')).toBe(1.5);
    expect(parseAustrianPrice('92,00')).toBe(92);
    expect(parseAustrianPrice('1.234,56')).toBe(1234.56);
  });

  it('still accepts dot-decimal input when a comma is also present', () => {
    expect(parseAustrianPrice('1,234.56')).toBe(1234.56);
    expect(parseAustrianPrice('1.500.000,50')).toBe(1500000.5);
  });

  it('parses plain numbers and leading separators', () => {
    expect(parseAustrianPrice('1500')).toBe(1500);
    expect(parseAustrianPrice('  28.5  ')).toBe(28.5);
    expect(parseAustrianPrice(',50')).toBe(0.5);
    expect(parseAustrianPrice('.50')).toBe(0.5);
  });

  it('returns null for empty input and non-numbers (nulls discipline)', () => {
    expect(parseAustrianPrice('')).toBeNull();
    expect(parseAustrianPrice('   ')).toBeNull();
    expect(parseAustrianPrice('abc')).toBeNull();
    expect(parseAustrianPrice('-1.500')).toBeNull();
    expect(parseAustrianPrice('1.23.456')).toBeNull();
    expect(parseAustrianPrice('12,34,56')).toBeNull();
  });
});
