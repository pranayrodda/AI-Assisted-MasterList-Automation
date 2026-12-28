import { Navigate, Route, Routes } from 'react-router-dom';
import { AppLayout } from './components/layout/AppLayout';
import { ReviewerProvider } from './hooks/ReviewerContext';
import { AuditPage } from './pages/AuditPage';
import { BatchDetailsPage } from './pages/BatchDetailsPage';
import { BatchesPage } from './pages/BatchesPage';
import { CatalogReportPage } from './pages/CatalogReportPage';
import { Dashboard } from './pages/Dashboard';
import { DiscoverEntriesPage } from './pages/DiscoverEntriesPage';
import { DiscoveryHistoryPage } from './pages/DiscoveryHistoryPage';
import { DiscoveryResultsPage } from './pages/DiscoveryResultsPage';
import { ExportPage } from './pages/ExportPage';
import { JobHistoryPage } from './pages/JobHistoryPage';
import { MasterListPage } from './pages/MasterListPage';
import { PendingUpdatesPage } from './pages/PendingUpdatesPage';
import { ProposalsPage } from './pages/ProposalsPage';
import { ReferenceBaselinePage } from './pages/ReferenceBaselinePage';
import { ReviewPage } from './pages/ReviewPage';
import { SourceRegistryPage } from './pages/SourceRegistryPage';
import { UploadPage } from './pages/UploadPage';
import { VerificationPage } from './pages/VerificationPage';
import { WorkspacePickerPage } from './pages/WorkspacePickerPage';

export function AppRoutes() {
  return (
    <AppLayout>
      <Routes>
        {/* Five primary source-driven screens */}
        <Route path="/" element={<Dashboard />} />
        <Route path="/source-registry" element={<SourceRegistryPage />} />
        <Route path="/masterlist" element={<MasterListPage />} />
        <Route path="/pending-updates" element={<PendingUpdatesPage />} />
        <Route path="/job-history" element={<JobHistoryPage />} />

        {/* Legacy routes retained (out of primary navigation) */}
        <Route path="/catalog-report" element={<CatalogReportPage />} />
        <Route path="/discover" element={<DiscoverEntriesPage />} />
        <Route path="/discover/history" element={<DiscoveryHistoryPage />} />
        <Route path="/discover/:discoveryId" element={<DiscoveryResultsPage />} />
        <Route path="/reference-baseline" element={<ReferenceBaselinePage />} />
        <Route path="/proposals" element={<WorkspacePickerPage section="proposals" />} />
        <Route path="/review" element={<WorkspacePickerPage section="review" />} />
        <Route path="/audit" element={<WorkspacePickerPage section="audit" />} />
        <Route path="/export" element={<WorkspacePickerPage section="export" />} />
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
