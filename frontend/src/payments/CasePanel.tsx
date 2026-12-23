import { BadgeCheck, CircleCheck, History, UserRound, Scale } from 'lucide-react';
import {
  amount,
  nonzero,
  short,
  states,
  when,
  type Action,
  type Posting,
  type Proof,
  type Review,
} from './model';

function Comparison({ review }: { review: Review }) {
  const { original, extra } = review;
  const same = original.source === extra.source && original.posting_id === extra.posting_id;
  const fields: [string, (p: Posting) => string][] = [
    ['Supplier', (p) => p.supplier],
    ['Supplier key', (p) => p.supplier_key || p.supplier_id],
    ['Invoice', (p) => p.invoice_id],
    ['Invoice date', (p) => p.invoice_date],
    ['Amount', (p) => amount(p.amount, p.currency)],
    ['Invoice total', (p) => (p.invoice_total ? amount(p.invoice_total, p.currency) : '')],
    ['Installment', (p) => p.installment_id],
    ['Contract', (p) => p.contract_id],
    ['Status', (p) => (p.status === 'paid' ? 'Paid' : 'Proposed')],
    ['Source', (p) => p.source],
    ['Posting', (p) => p.posting_id],
  ];
  return (
    <>
      <table className="ap-compare" aria-label="Payment evidence">
        <thead>
          <tr>
            <th scope="col">Evidence</th>
            {!same && <th scope="col">Original {original.status === 'paid' ? 'payment' : 'proposal'}</th>}
            <th scope="col">{extra.status === 'proposed' ? 'Payment batch' : 'Payment under review'}</th>
          </tr>
        </thead>
        <tbody>
          {fields.map(([label, read]) => {
            const left = read(original),
              right = read(extra);
            if (!left && !right) return null;
            return (
              <tr key={label}>
                <th scope="row">{label}</th>
                {!same && <td>{left || '—'}</td>}
                <td className={!same && left !== right ? 'ap-diff' : ''}>{right || '—'}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
      <details className="ap-fold">
        <summary>Source rows and line amounts</summary>
        {(same ? [extra] : [original, extra]).map((p) => (
          <p key={p.import_id + p.posting_id + p.source}>
            <strong>
              {p.source} · {p.posting_id}
            </strong>{' '}
            · Import {short(p.import_id)} · Rows {p.rows.join(', ')}
            {Object.entries(p.lines).map(([id, v]) => (
              <span className="ap-line" key={id}>
                {id} · {amount(v, p.currency)}
              </span>
            ))}
          </p>
        ))}
      </details>
    </>
  );
}

export default function CasePanel({
  review,
  canWrite,
  canApprove,
  actor,
  independent,
  decide,
}: {
  review: Review;
  canWrite: boolean;
  canApprove: boolean;
  actor: string;
  independent: boolean;
  decide: (action: Action, proof?: Proof) => void;
}) {
  const r = review;
  const proposed = r.extra.status === 'proposed';
  const verified = nonzero(r.prevented) || nonzero(r.recovered);
  const resolved = r.state === 'prevented' || r.state === 'recovered';
  const active = r.state === 'new' || r.state === 'in_review';
  const canReopen =
    r.state === 'dismissed' ||
    (canApprove &&
      (resolved ||
        (r.state === 'in_review' &&
          r.outcomes.some((item) => ['disputed', 'verified'].includes(item.state)))));
  return (
    <article className="sota-card ap-detail" aria-label="Case details">
      <div className="ap-flex ap-title">
        <div>
          <span className="ap-label">
            Case {short(r.id)} · {r.entity}
          </span>
          <h2>{r.supplier}</h2>
          <div className="ap-sub">
            <span className={'ap-state ap-' + r.state}>{states[r.state]}</span>
            <UserRound size={13} />
            {r.assignee || 'Unassigned'}
            {canWrite && !resolved && r.state !== 'superseded' && (
              <button className="ap-link" onClick={() => decide('assign')}>
                Change
              </button>
            )}
          </div>
        </div>
        <div className="ap-amount">
          <span>
            {resolved
              ? 'Verified ' + r.state
              : r.state === 'dismissed' || r.state === 'superseded'
                ? 'Original flag'
                : proposed
                  ? 'Possible overpayment'
                  : 'Possible excess paid'}
          </span>
          <strong>{amount(r.amount, r.currency)}</strong>
          {!resolved && (verified || nonzero(r.pending)) && (
            <span>{amount(r.open_amount, r.currency)} outstanding</span>
          )}
        </div>
      </div>
      {canWrite && (active || canReopen) && (
        <div className="ap-buttons ap-actions">
          {r.state === 'new' && (
            <button className="btn btn-primary" onClick={() => decide('refer')}>
              Refer to finance
            </button>
          )}
          {r.state === 'in_review' && nonzero(r.open_amount) && (
            <button className="btn btn-primary" onClick={() => decide('evidence')}>
              Add evidence
            </button>
          )}
          {active && !verified && (
            <button className="btn btn-secondary" onClick={() => decide('dismiss')}>
              Mark as separate bills
            </button>
          )}
          {canReopen && (
            <button className="btn btn-secondary" onClick={() => decide('reopen')}>
              Reopen review
            </button>
          )}
        </div>
      )}
      {r.outcomes.map((proof) => {
        const pending = proof.state === 'pending';
        const own = independent && proof.submitted_by === actor;
        return (
          <div className="ap-proof" key={proof.id}>
            <div className="ap-flex">
              <h3>
                <BadgeCheck size={16} /> {proof.reference}
              </h3>
              <strong>
                {amount(proof.amount, r.currency)} · {proof.state}
              </strong>
            </div>
            <p>
              {
                { void: 'Cancellation', credit: 'Credit', refund: 'Cash refund', reversal: 'Reversal' }[
                  proof.evidence_type
                ]
              }{' '}
              submitted by {proof.submitted_by} · {proof.source} · Import {short(proof.import_id)}{' '}
              {proof.verified_by && ' · Reviewed by ' + proof.verified_by}
            </p>
            {pending &&
              (canApprove && !own ? (
                <div className="ap-buttons ap-actions">
                  <button className="btn btn-primary" onClick={() => decide('verify', proof)}>
                    Verify {amount(proof.amount, r.currency)} {proof.kind}
                  </button>
                  <button className="btn btn-secondary" onClick={() => decide('dispute', proof)}>
                    Dispute evidence
                  </button>
                </div>
              ) : (
                <p>
                  {own
                    ? 'A different approver must verify this evidence.'
                    : 'Waiting for a finance approver.'}
                </p>
              ))}
          </div>
        );
      })}
      <section className="ap-reasons">
        <div className="ap-flex">
          <h3>
            <Scale size={16} /> Why this was flagged
          </h3>
          <span>
            {r.score >= 90 ? 'Strong match' : 'Check manually'} · {r.rule_version}
          </span>
        </div>
        <ul>
          {r.reasons.map((reason) => (
            <li key={reason}>
              <CircleCheck size={13} />
              {reason}
            </li>
          ))}
        </ul>
      </section>
      <Comparison review={r} />
      <details className="ap-fold">
        <summary>
          <History size={15} /> Review history ({r.history.length})
        </summary>
        <ol>
          {[...r.history].reverse().map((event, i) => (
            <li key={i}>
              <div className="ap-flex">
                <strong>{event.action.replaceAll('_', ' ')}</strong>
                <time dateTime={event.at}>{when(event.at)}</time>
              </div>
              {event.actor} {event.detail.reference && ' · ' + event.detail.reference}
              {event.detail.assignee && ' → ' + event.detail.assignee}
              {event.detail.amount && ' · ' + amount(event.detail.amount, event.detail.currency)}
              {event.detail.reason && <p>{event.detail.reason}</p>}
            </li>
          ))}
        </ol>
      </details>
    </article>
  );
}
