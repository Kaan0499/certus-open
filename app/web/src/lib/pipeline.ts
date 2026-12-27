/**
 * Pipeline stage model — the stepper vocabulary.
 *
 * Maps the backend PipelineStage values (core/orchestration/pipeline.py) to
 * the 8 visible steps of the tender pipeline. The order IS information: this
 * is a real sequence the user watches, so numbered steps are truthful here.
 */

import type { DeKey } from '@/lib/i18n';
import { lt } from '@/lib/i18n';

export type StageValue =
  | 'created'
  | 'ingested'
  | 'packaged'
  | 'matched'
  | 'dispatched'
  | 'replies_ingested'
  | 'reconciled'
  | 'compliance_checked'
  | 'human_confirmed'
  | 'exported'
  | 'halted';

/** One stage-dependent next action: body copy, CTA label, target route. */
export interface NextAction {
  bodyKey: DeKey;
  ctaKey: DeKey;
  to: string;
}

const ACTION_PIPELINE: NextAction = {
  bodyKey: 'home.next.pipelineBody',
  ctaKey: 'home.next.pipelineCta',
  to: '/pipeline',
};

/**
 * Stage → the ONE next action. Derived from real pipeline state only: the
 * early stages live in the pipeline screen, the reconciled tender moves to
 * the price review, a passed gate to the release, and an exported tender
 * keeps the Preisspiegel as its evidence. Shared by the Übersicht next-action
 * card and the "Meine Angebote" rows ("Öffnen" follows the SAME routing).
 */
export const STAGE_ACTIONS: Record<StageValue, NextAction> = {
  created: ACTION_PIPELINE,
  ingested: ACTION_PIPELINE,
  packaged: ACTION_PIPELINE,
  matched: ACTION_PIPELINE,
  dispatched: ACTION_PIPELINE,
  replies_ingested: ACTION_PIPELINE,
  reconciled: {
    bodyKey: 'home.next.reviewBody',
    ctaKey: 'home.next.reviewCta',
    to: '/review',
  },
  compliance_checked: {
    bodyKey: 'home.next.gateBody',
    ctaKey: 'home.next.gateCta',
    to: '/compliance',
  },
  human_confirmed: {
    bodyKey: 'home.next.exportBody',
    ctaKey: 'home.next.exportCta',
    to: '/compliance',
  },
  exported: {
    bodyKey: 'home.next.doneBody',
    ctaKey: 'home.next.doneCta',
    to: '/preisspiegel',
  },
  halted: {
    bodyKey: 'home.next.haltedBody',
    ctaKey: 'home.compliance.cta',
    to: '/compliance',
  },
};

export interface PipelineStep {
  id: string;
  label: string;
  description: string;
}

export const PIPELINE_STEPS: PipelineStep[] = [
  {
    id: 'parse',
    label: lt('Parsen', 'Read'),
    description: lt('ONLV einlesen und strukturieren', 'Read the tender file'),
  },
  {
    id: 'package',
    label: lt('Paketieren', 'Bundle'),
    description: lt('Positionen nach Gewerken bündeln', 'Group the lines by trade'),
  },
  {
    id: 'match',
    label: lt('Zuordnen', 'Match'),
    description: lt('Passende Lieferanten finden', 'Find the right suppliers'),
  },
  {
    id: 'dispatch',
    label: lt('Anfragen', 'Request'),
    description: lt('Preisanfragen versenden', 'Ask suppliers for prices'),
  },
  {
    id: 'replies',
    label: lt('Antworten', 'Replies'),
    description: lt('Angebote einlesen und belegen', 'Read the replies and keep the evidence'),
  },
  {
    id: 'preisspiegel',
    label: lt('Preisspiegel', 'Price grid'),
    description: lt('Preise abgleichen und wählen', 'Compare and choose prices'),
  },
  {
    id: 'gate',
    label: lt('Prüfung', 'Check'),
    description: lt('Konformität prüfen', 'Check the rules'),
  },
  {
    id: 'export',
    label: lt('Freigabe & Export', 'Release & export'),
    description: lt('Freigeben und ONLV exportieren', 'Release and export the file'),
  },
] as const;

/** Index of the last COMPLETED step; -1 when nothing has run yet. */
export function lastCompletedStep(stage: StageValue, exportBlocked: boolean): number {
  switch (stage) {
    case 'created':
      return -1;
    case 'ingested':
      return 0;
    case 'packaged':
      return 1;
    case 'matched':
      return 2;
    case 'dispatched':
      return 3;
    case 'replies_ingested':
      return 4;
    case 'reconciled':
      return 5;
    case 'compliance_checked':
      return 6;
    case 'human_confirmed':
      return 6;
    case 'exported':
      return 7;
    case 'halted':
      // A halted pipeline failed at the gate (KO) or at export verification.
      return exportBlocked ? 6 : 7;
  }
}

export type StepState = 'done' | 'current' | 'failed' | 'pending';

/** Step state for a stepper rendered at step index 0..7. */
export function stepState(stage: StageValue, exportBlocked: boolean, index: number): StepState {
  const last = lastCompletedStep(stage, exportBlocked);
  if (stage === 'halted') {
    return index === last ? 'failed' : index < last ? 'done' : 'pending';
  }
  if (index < last) return 'done';
  if (index === last) return 'current';
  return 'pending';
}

/** German stage phrase for status badges, e.g. "Geparst", "Anfragen gesendet". */
export function stageLabel(stage: StageValue): string {
  switch (stage) {
    case 'created':
      return lt('Noch nicht gestartet', 'Not started');
    case 'ingested':
      return lt('Geparst', 'Read');
    case 'packaged':
      return lt('Paketiert', 'Bundled');
    case 'matched':
      return lt('Lieferanten zugeordnet', 'Suppliers matched');
    case 'dispatched':
      return lt('Anfragen gesendet', 'Requests sent');
    case 'replies_ingested':
      return lt('Antworten eingelesen', 'Replies read');
    case 'reconciled':
      return lt('Preisspiegel erstellt', 'Price grid ready');
    case 'compliance_checked':
      return lt('Prüfung bestanden', 'Check passed');
    case 'human_confirmed':
      return lt('Freigegeben', 'Released');
    case 'exported':
      return lt('Exportiert', 'Exported');
    case 'halted':
      return lt('Angehalten — Fehler', 'Stopped: error');
  }
}
