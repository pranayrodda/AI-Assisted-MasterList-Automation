import { useRef, useState, type ChangeEvent, type DragEvent } from 'react';
import { useNavigate } from 'react-router-dom';
import { ErrorAlert } from '../components/common/ErrorAlert';
import { Notice, PageHeader } from '../components/common/PageHeader';
import { ApiError, errorMessage } from '../services/api';
import { masterlistApi } from '../services/masterlistApi';
import type { UploadResponse } from '../types/masterlist';
import { formatBytes, generateRequestId } from '../utils/format';

const MAX_FILE_BYTES = 20 * 1024 * 1024;

export function validateMasterlistFile(file: File): string | null {
  const lowerName = file.name.toLowerCase();
  if (!lowerName.endsWith('.xlsx') && !lowerName.endsWith('.json')) {
    return 'Only .xlsx and .json files are supported.';
  }
  if (file.size === 0) return 'The selected file is empty.';
  if (file.size > MAX_FILE_BYTES) return 'File exceeds the 20 MB limit.';
  return null;
}

export function UploadPage() {
  const navigate = useNavigate();
  const inputRef = useRef<HTMLInputElement>(null);
  const requestKeyRef = useRef<string>('');
  const [file, setFile] = useState<File | null>(null);
  const [listType, setListType] = useState('');
  const [validationError, setValidationError] = useState<string | null>(null);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [rejected, setRejected] = useState<UploadResponse | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [dragging, setDragging] = useState(false);

  const chooseFile = (candidate: File | null) => {
    setRejected(null);
    setUploadError(null);
    if (!candidate) return;
    const problem = validateMasterlistFile(candidate);
    if (problem) {
      setFile(null);
      setValidationError(problem);
      requestKeyRef.current = '';
      return;
    }
    setValidationError(null);
    setFile(candidate);
    requestKeyRef.current = generateRequestId();
  };

  const onInputChange = (event: ChangeEvent<HTMLInputElement>) => {
    chooseFile(event.target.files?.[0] ?? null);
    event.target.value = '';
  };

  const onDrop = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    setDragging(false);
    chooseFile(event.dataTransfer.files?.[0] ?? null);
  };

  const submit = async () => {
    if (!file || submitting) return;
    setSubmitting(true);
    setUploadError(null);
    setRejected(null);
    try {
      const response = await masterlistApi.uploadMasterlist(
        file,
        listType || undefined,
        requestKeyRef.current || generateRequestId(),
      );
      navigate(`/batches/${response.batch_id}`, { state: { uploadResult: response } });
    } catch (err) {
      if (err instanceof ApiError && err.status === 422 && err.body && typeof err.body === 'object' && 'batch_id' in err.body) {
        setRejected(err.body as UploadResponse);
        setUploadError('The MasterList was rejected during validation. No batch is available for verification.');
      } else {
        setUploadError(errorMessage(err));
      }
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="mx-auto max-w-3xl">
      <PageHeader
        eyebrow="Step 1"
        title="Upload MasterList"
        description="Upload an XLSX or JSON MasterList up to 20 MB. Files are parsed in memory by the backend; the original file is not modified or saved."
      />

      <div className="card card-body space-y-5">
        <div
          onDragOver={(event) => {
            event.preventDefault();
            setDragging(true);
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={onDrop}
          className={`flex flex-col items-center justify-center rounded-xl border-2 border-dashed px-6 py-10 text-center transition ${
            dragging ? 'border-blue-500 bg-blue-50' : 'border-slate-300 bg-slate-50'
          }`}
          data-testid="dropzone"
        >
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" className="h-10 w-10 text-slate-400" aria-hidden="true">
            <path strokeLinecap="round" strokeLinejoin="round" d="M12 16V4m0 0L7 9m5-5 5 5M4 16v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2" />
          </svg>
          <p className="mt-3 text-sm font-medium text-slate-800">Drag and drop a MasterList here</p>
          <p className="mt-1 text-xs text-slate-500">Supported formats: .xlsx or .json • Maximum 20 MB</p>
          <button type="button" className="btn mt-4" onClick={() => inputRef.current?.click()}>
            Choose file
          </button>
          <input
            ref={inputRef}
            type="file"
            accept=".xlsx,.json"
            className="sr-only"
            aria-label="MasterList file"
            onChange={onInputChange}
          />
        </div>

        {file ? (
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-blue-200 bg-blue-50 px-4 py-3">
            <div>
              <p className="text-sm font-semibold text-slate-900">{file.name}</p>
              <p className="text-xs text-slate-600">{formatBytes(file.size)} • ready to upload</p>
            </div>
            <button type="button" className="btn btn-sm" onClick={() => chooseFile(null)}>
              Remove
            </button>
          </div>
        ) : null}

        {validationError ? (
          <div role="alert" className="rounded-lg border border-red-200 bg-red-50 p-3 text-sm text-red-800">
            {validationError}
          </div>
        ) : null}

        <div>
          <label htmlFor="list-type" className="label">
            List type <span className="font-normal text-slate-500">(optional if auto-detectable)</span>
          </label>
          <select
            id="list-type"
            className="input max-w-sm"
            value={listType}
            onChange={(event) => setListType(event.target.value)}
          >
            <option value="">Auto-detect</option>
            <option value="CPU">CPU</option>
            <option value="Cloud instance">Cloud instance</option>
            <option value="OEM server">OEM server</option>
            <option value="GPU">GPU</option>
            <option value="OS">OS</option>
          </select>
        </div>

        {uploadError ? <ErrorAlert title="Upload failed" message={uploadError} /> : null}

        {rejected ? (
          <div className="rounded-lg border border-red-200 bg-red-50 p-4 text-sm text-red-900">
            <p className="font-semibold">Upload status: Rejected</p>
            <dl className="mt-2 grid gap-1 sm:grid-cols-2">
              <div>
                <dt className="text-xs uppercase text-red-700">Batch ID</dt>
                <dd className="break-all font-mono text-xs">{rejected.batch_id}</dd>
              </div>
              <div>
                <dt className="text-xs uppercase text-red-700">List type</dt>
                <dd>{rejected.list_type || 'Unknown'}</dd>
              </div>
              <div>
                <dt className="text-xs uppercase text-red-700">Record count</dt>
                <dd>{rejected.row_count}</dd>
              </div>
            </dl>
            <p className="mt-3 font-medium">Validation errors</p>
            <ul className="mt-1 list-inside list-disc space-y-1 text-xs">
              {(rejected.validation_errors ?? []).map((item, index) => (
                <li key={`${item}-${index}`}>{item}</li>
              ))}
            </ul>
          </div>
        ) : null}

        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-200 pt-4">
          <Notice tone="info">
            Uploading does not verify sources or approve corrections. Those are separate SME-reviewed steps.
          </Notice>
          <button
            type="button"
            className="btn btn-primary"
            onClick={submit}
            disabled={!file || submitting || Boolean(validationError)}
          >
            {submitting ? 'Uploading…' : 'Upload MasterList'}
          </button>
        </div>
      </div>
    </div>
  );
}
