import { useState, type FormEvent } from 'react';
import { useMutation } from '@tanstack/react-query';
import { X } from 'lucide-react';
import { ApiError } from '../api';
import Modal from '../components/Modal';
import { amount, errorMessage, updateCase, type Action, type Change, type Proof, type Review } from './model';

const titles: Record<Action, string> = {
  refer: 'Refer to finance',
  dismiss: 'Dismiss match',
  reopen: 'Reopen review',
  evidence: 'Add evidence',
  verify: 'Verify outcome',
  dispute: 'Dispute evidence',
  assign: 'Change assignee',
};

export default function DecisionDialog({
  review,
  action,
  proof,
  close,
  onChanged,
  refresh,
}: {
  review: Review;
  action: Action;
  proof?: Proof;
  close: () => void;
  onChanged: (current: Review) => void;
  refresh: () => void;
}) {
  const proposed = review.extra.status === 'proposed';
  const [assignee, setAssignee] = useState(review.assignee);
  const [reason, setReason] = useState('');
  const [kind, setKind] = useState(proposed ? 'void' : 'refund');
  const [value, setValue] = useState(review.open_amount);
  const [reference, setReference] = useState('');
  const mutation = useMutation({
    mutationFn: (change: Change) => updateCase(review.id, change),
    onSuccess: onChanged,
  });
  const stale = mutation.error instanceof ApiError && mutation.error.status === 409;
  const cancel = () => {
    if (!mutation.isPending) close();
  };
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (mutation.isPending || stale) return;
    mutation.mutate({
      action,
      version: review.version,
      reason,
      ...(action === 'evidence' ? { kind, amount: value, reference } : {}),
      ...(action === 'refer' || action === 'assign' ? { assignee } : {}),
      ...(proof ? { outcome_id: proof.id } : {}),
    });
  }
  return (
    <Modal title={titles[action]} className="ap-dialog" onClose={cancel}>
      <form onSubmit={submit}>
        <div className="ap-flex">
          <div>
            <span className="ap-label">
              {review.supplier} · {review.invoice_id}
            </span>
            <h2>{titles[action]}</h2>
          </div>
          <button
            type="button"
            className="ap-icon"
            aria-label="Close"
            disabled={mutation.isPending}
            onClick={cancel}
          >
            <X size={18} />
          </button>
        </div>
        {action === 'refer' && (
          <p>Send this match to the finance review queue. No payment or external message will be sent.</p>
        )}
        {action === 'dismiss' && (
          <p>The match leaves the open queue. The evidence and reason remain in its history.</p>
        )}
        {action === 'reopen' && (
          <p>
            Reopening removes this case’s verified amounts from the register until the evidence is reviewed
            again.
          </p>
        )}
        {(action === 'refer' || action === 'assign') && (
          <label className="ap-field">
            Assignee
            <input
              value={assignee}
              maxLength={128}
              onChange={(e) => setAssignee(e.target.value)}
              placeholder={action === 'refer' ? 'Default to me' : 'Leave blank to unassign'}
            />
          </label>
        )}
        {action === 'evidence' && (
          <>
            <p>
              Record a correction already made in your accounting system. An approver must verify the evidence
              before it counts.
            </p>
            <label className="ap-field">
              Evidence type
              <select value={kind} onChange={(e) => setKind(e.target.value)}>
                {proposed ? (
                  <option value="void">Payment cancelled</option>
                ) : (
                  <>
                    <option value="refund">Refund received</option>
                    <option value="credit">Credit applied</option>
                    <option value="reversal">Payment reversed</option>
                  </>
                )}
              </select>
            </label>
            <label className="ap-field">
              Evidence reference
              <input
                required
                maxLength={128}
                placeholder="Voucher or refund reference"
                value={reference}
                onChange={(e) => setReference(e.target.value)}
              />
            </label>
            <label className="ap-field">
              Amount ({review.currency})
              <input
                required
                type="text"
                inputMode="decimal"
                value={value}
                onChange={(e) => setValue(e.target.value)}
              />
              <small>Remaining exposure {amount(review.open_amount, review.currency)}</small>
            </label>
          </>
        )}
        {proof && (
          <div className="ap-format">
            <h3>
              {amount(proof.amount, review.currency)} {proof.kind}
            </h3>
            <p>
              {proof.reference} · Submitted by {proof.submitted_by}
            </p>
            {action === 'verify' && (
              <p>Confirm you checked this reference against the underlying financial record.</p>
            )}
          </div>
        )}
        <label className="ap-field">
          Review notes
          <textarea
            required
            minLength={3}
            maxLength={500}
            rows={3}
            value={reason}
            placeholder="What did you check, and why?"
            onChange={(e) => setReason(e.target.value)}
          />
        </label>
        {mutation.isError && <div role="alert">{errorMessage(mutation.error)}</div>}
        <div className="ap-buttons">
          <button type="button" className="btn btn-secondary" disabled={mutation.isPending} onClick={cancel}>
            Cancel
          </button>
          {stale ? (
            <button type="button" className="btn btn-primary" onClick={refresh}>
              Reload case
            </button>
          ) : (
            <button
              type="submit"
              className="btn btn-primary"
              disabled={mutation.isPending || reason.trim().length < 3}
            >
              {mutation.isPending
                ? 'Saving…'
                : action === 'verify'
                  ? 'Confirm verification'
                  : 'Save decision'}
            </button>
          )}
        </div>
      </form>
    </Modal>
  );
}
