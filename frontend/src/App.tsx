import { Navigate, Route, Routes } from 'react-router-dom';
import { AppLayout } from './components/layout/AppLayout';
import { ReviewerProvider } from './hooks/ReviewerContext';
import { AuditPage } from './pages/AuditPage';
import { BatchDetailsPage } from './pages/BatchDetailsPage';
import { BatchesPage } from './pages/BatchesPage';
import { Dashboard } from './pages/Dashboard';
import { ExportPage } from './pages/ExportPage';
import { ProposalsPage } from './pages/ProposalsPage';
import { ReviewPage } from './pages/ReviewPage';
import { UploadPage } from './pages/UploadPage';
import { VerificationPage } from './pages/VerificationPage';

export function AppRoutes() {
  return (
    <AppLayout>
      <Routes>
        <Route path="/" element={<Dashboard />} />
        <Route path="/upload" element={<UploadPage />} />
        <Route path="/batches" element={<BatchesPage />} />
        <Route path="/batches/:batchId" element={<BatchDetailsPage />} />
        <Route path="/batches/:batchId/verify" element={<VerificationPage />} />
        <Route path="/batches/:batchId/proposals" element={<ProposalsPage />} />
        <Route path="/batches/:batchId/review" element={<ReviewPage />} />
        <Route path="/batches/:batchId/audit" element={<AuditPage />} />
        <Route path="/batches/:batchId/export" element={<ExportPage />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </AppLayout>
  );
}

export default function App() {
  return (
    <ReviewerProvider>
      <AppRoutes />
    </ReviewerProvider>
  );
}
