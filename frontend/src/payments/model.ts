import { request } from '../api';

export const route = '/payment-review';
export const states = {
  new: 'Needs review',
  in_review: 'With finance',
  awaiting_verification: 'Proof received',
  prevented: 'Prevented',
  recovered: 'Recovered',
  dismissed: 'Dismissed',
  superseded: 'Superseded',
} as const;
export type State = keyof typeof states;
export interface Amounts {
  possible: string;
  pending: string;
  prevented: string;
  recovered: string;
}
export interface CaseRow {
  id: string;
  supplier: string;
  invoice_id: string;
  state: State;
  entity: string;
  score: number;
  version: number;
  assignee: string;
  amount: string;
  currency: string;
  open_amount: string;
  prevented: string;
  recovered: string;
  pending: string;
  created_at: string;
  updated_at: string;
}
export interface Posting {
  source: string;
  posting_id: string;
  invoice_id: string;
  amount: string;
  currency: string;
  invoice_date: string;
  status: string;
  entity: string;
  supplier: string;
  supplier_id: string;
  supplier_key: string;
  installment_id: string;
  invoice_total: string | null;
  contract_id: string;
  rows: number[];
  import_id: string;
  lines: Record<string, string>;
}
export interface Proof {
  id: string;
  evidence_type: 'refund' | 'credit' | 'reversal' | 'void';
  source: string;
  import_id: string;
  kind: 'prevented' | 'recovered';
  amount: string;
  state: string;
  reference: string;
  submitted_by: string;
  verified_by?: string;
  at: string;
}
export interface Review extends CaseRow {
  original: Posting;
  extra: Posting;
  reasons: string[];
  rule_version: string;
  outcomes: Proof[];
  history: { at: string; actor: string; action: string; detail: Record<string, string> }[];
}
export interface Receipt {
  id: string;
  at: string;
  rows: number;
  postings: number;
  added: number;
  updated: number;
  unchanged: number;
  new_cases: number;
  replayed: boolean;
  sources: string[];
  totals: Record<string, Record<string, string>>;
  run_id: string | null;
  actor?: string;
}
export interface Queue {
  cases: CaseRow[];
  matched: number;
  total: number;
  open: number;
  counts: Partial<Record<State, number>>;
  currencies: Record<string, Amounts>;
  cash_recovered: Record<string, string>;
  verified_recoveries: Record<string, { refund: string; credit: string; reversal: string }>;
  imports: Receipt[];
  import_count: number;
  independent_approval: boolean;
}
export type Action = 'refer' | 'evidence' | 'dismiss' | 'reopen' | 'verify' | 'dispute' | 'assign';
export interface Change {
  action: Action;
  version: number;
  reason: string;
  outcome_id?: string;
  assignee?: string;
  reference?: string;
  kind?: string;
  amount?: string;
}

export const caseUrl = (id: string) => route + '/cases/' + encodeURIComponent(id);
export function updateCase(id: string, requestBody: Change) {
  return request<Review>(caseUrl(id) + '/decisions', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(requestBody),
  });
}

// Preserve large minor-unit values and all supplied fraction digits.
export function amount(value: string, currency: string) {
  const [whole, fraction] = value.split('.');
  const formatted = BigInt(whole).toLocaleString('en-US') + (fraction ? '.' + fraction : '');
  return currency + ' ' + formatted;
}
export const nonzero = (value: string) => /[1-9]/.test(value);
export const when = (value: string) =>
  new Date(value).toLocaleString(undefined, {
    day: 'numeric',
    month: 'short',
    year: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
  });
export const errorMessage = (error: unknown) =>
  error instanceof Error ? error.message : 'Please try again.';
export const short = (id: string) => id.slice(0, 8).toUpperCase();
