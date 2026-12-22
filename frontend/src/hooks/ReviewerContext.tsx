import { createContext, useContext, useMemo, useState, type ReactNode } from 'react';

interface ReviewerContextValue {
  reviewerId: string;
  setReviewerId: (value: string) => void;
}

const ReviewerContext = createContext<ReviewerContextValue | null>(null);

export function ReviewerProvider({ children }: { children: ReactNode }) {
  const [reviewerId, setReviewerId] = useState('');
  const value = useMemo(() => ({ reviewerId, setReviewerId }), [reviewerId]);
  return <ReviewerContext.Provider value={value}>{children}</ReviewerContext.Provider>;
}

export function useReviewer(): ReviewerContextValue {
  const context = useContext(ReviewerContext);
  if (!context) {
    throw new Error('useReviewer must be used inside ReviewerProvider');
  }
  return context;
}
