import { useReviewer } from '../../hooks/ReviewerContext';

export function ReviewerField() {
  const { reviewerId, setReviewerId } = useReviewer();
  return (
    <section className="card card-body" aria-labelledby="reviewer-heading">
      <h2 id="reviewer-heading" className="text-base font-semibold text-slate-900">
        Reviewer identity
      </h2>
      <div className="mt-3 grid gap-4 md:grid-cols-[minmax(0,20rem)_1fr] md:items-end">
        <div>
          <label htmlFor="reviewer-id" className="label">
            Reviewer ID (POC only)
          </label>
          <input
            id="reviewer-id"
            className="input"
            value={reviewerId}
            onChange={(event) => setReviewerId(event.target.value)}
            placeholder="e.g. sme_001"
            autoComplete="off"
            maxLength={200}
          />
        </div>
        <p className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900">
          <span className="font-semibold">POC only:</span> the backend records the reviewer ID supplied in each request without authentication or authorization. Do not treat this UI as production access control.
        </p>
      </div>
    </section>
  );
}
