import { useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { PageHeader } from '../components/common/PageHeader';
import { GroupReviewSection } from '../components/review/GroupReviewSection';
import { IndividualReviewSection } from '../components/review/IndividualReviewSection';
import { ReviewerField } from '../components/review/ReviewerField';

export function ReviewPage() {
  const { batchId = '' } = useParams();
  const [refreshSignal, setRefreshSignal] = useState(0);

  return (
    <div>
      <PageHeader
        eyebrow="Step 4"
        title="SME review"
        description={`Review correction proposals and backend-generated groups for batch ${batchId}. Every action is recorded as an append-only decision with a unique request ID.`}
        actions={
          <>
            <Link to={`/batches/${batchId}`} className="btn">
              Back to batch
            </Link>
            <Link to={`/batches/${batchId}/proposals`} className="btn">
              View proposals
            </Link>
            <Link to={`/batches/${batchId}/audit`} className="btn">
              Audit history
            </Link>
          </>
        }
      />

      <div className="space-y-8">
        <ReviewerField />
        <IndividualReviewSection batchId={batchId} refreshSignal={refreshSignal} />
        <div className="border-t border-slate-200 pt-8">
          <GroupReviewSection
            batchId={batchId}
            onDecisionCommitted={() => setRefreshSignal((value) => value + 1)}
          />
        </div>
      </div>
    </div>
  );
}
