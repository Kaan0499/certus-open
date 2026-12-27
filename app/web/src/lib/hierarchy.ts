/**
 * LV hierarchy — derived from position numbers.
 *
 * The position number IS the structure (ÖNORM A 2063): "Z01.02.03.04.05A" is
 * Hauptgruppe 01, Obergruppe 02, Leistungsgruppe 03, Unterleistungsgruppe 04,
 * Ordinal 05, Index A. The left rail renders this real hierarchy with health
 * dots — structural navigation, not decoration.
 */

import {
  REVIEW_CONFIDENCE_THRESHOLD,
  type PricedPosition,
  type Violation,
} from '@/types/contracts';
import { lt } from '@/lib/i18n';

export interface ParsedPositionNumber {
  prefix: string;
  groups: string[]; // hierarchy groups (up to 4)
  leaf: string; // ordinal + index, e.g. "05A"
}

export function parsePositionNumber(pn: string): ParsedPositionNumber | null {
  const m = /^([A-Za-z]*)([\d.]+)([A-Za-z]?)$/.exec(pn.trim());
  if (!m) return null;
  const numeric = m[2].split('.').filter(Boolean);
  if (numeric.length === 0) return null;
  const groups = numeric.slice(0, 4);
  const leaf = numeric.slice(4).join('.') + m[3];
  return { prefix: m[1], groups, leaf };
}

export type NodeStatus = 'ko' | 'warn' | 'ok' | 'none';

export interface LvNode {
  code: string; // dotted group code, e.g. "01" or "01.02.03"
  count: number; // descendant positions
  status: NodeStatus;
  children: LvNode[];
}

export interface PositionHealth {
  status: NodeStatus;
  reason: string | null;
}

export function positionHealth(p: PricedPosition, violations: Violation[]): PositionHealth {
  const ko = violations.find((v) => v.severity === 'KO' && v.position_number === p.position_number);
  if (ko) return { status: 'ko', reason: ko.message };
  const warn = violations.find(
    (v) => v.severity === 'WARNING' && v.position_number === p.position_number,
  );
  if (warn) return { status: 'warn', reason: warn.message };
  const lowConfidence = p.confidence < REVIEW_CONFIDENCE_THRESHOLD;
  const unconfirmed = (p.origin === 'estimate' || p.origin === 'historical') && !p.reviewed_by;
  if (lowConfidence || unconfirmed) {
    return {
      status: 'warn',
      reason: lt(
        'Niedrige Konfidenz oder unbestätigte Herkunft',
        'Low confidence or unconfirmed source',
      ),
    };
  }
  return { status: 'ok', reason: null };
}

const RANK: Record<NodeStatus, number> = { ko: 3, warn: 2, ok: 1, none: 0 };

function mergeStatus(a: NodeStatus, b: NodeStatus): NodeStatus {
  return RANK[a] >= RANK[b] ? a : b;
}

/** Build the hierarchy tree with aggregate health for the LV rail. */
export function buildHierarchy(positions: PricedPosition[], violations: Violation[]): LvNode[] {
  const root = new Map<string, LvNode>();
  const counts = new Map<string, { status: NodeStatus; count: number }>();

  for (const p of positions) {
    const parsed = parsePositionNumber(p.position_number);
    if (!parsed || parsed.groups.length === 0) continue;
    const health = positionHealth(p, violations).status;
    const acc = new Map<string, { status: NodeStatus; count: number }>();
    let code = '';
    for (const g of parsed.groups) {
      code = code ? `${code}.${g}` : g;
      const cur = acc.get(code) ?? { status: 'none' as NodeStatus, count: 0 };
      cur.count += 1;
      cur.status = mergeStatus(cur.status, health);
      acc.set(code, cur);
    }
    for (const [c, v] of acc) {
      const existing = counts.get(c);
      if (existing) {
        existing.count += v.count;
        existing.status = mergeStatus(existing.status, v.status);
      } else {
        counts.set(c, v);
      }
    }
  }

  for (const [code, v] of counts) {
    root.set(code, { code, count: v.count, status: v.status, children: [] });
  }
  const hasParent = new Set<string>();
  for (const code of root.keys()) {
    const parentCode = code.includes('.') ? code.slice(0, code.lastIndexOf('.')) : '';
    if (parentCode && root.has(parentCode)) {
      root.get(parentCode)!.children.push(root.get(code)!);
      hasParent.add(code);
    }
  }

  const top = [...root.values()].filter((n) => !hasParent.has(n.code));
  for (const node of top) sortNode(node);
  return top;
}

function sortNode(node: LvNode) {
  node.children.sort((a, b) => a.code.localeCompare(b.code, 'de', { numeric: true }));
  for (const c of node.children) sortNode(c);
}
