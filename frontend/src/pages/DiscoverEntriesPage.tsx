import { useRef, useState, type ChangeEvent, type DragEvent } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { ErrorAlert } from '../components/common/ErrorAlert';
import { Notice, PageHeader } from '../components/common/PageHeader';
import { ApiError, errorMessage, validationErrorsFrom } from '../services/api';
import { rememberDiscovery } from '../services/discoverySession';
import { masterlistApi } from '../services/masterlistApi';
import type { DiscoveryCategory } from '../types/discovery';
import { formatBytes } from '../utils/format';

export const MAX_DISCOVERY_FILE_BYTES = 20 * 1024 * 1024;

const CATEGORY_OPTIONS: { value: DiscoveryCategory; label: string }[] = [
  { value: 'CPUModel', label: 'CPUModel — processor model' },
  { value: 'instanceType', label: 'instanceType — cloud instance type' },
  { value: 'ServerOEM', label: 'ServerOEM — OEM server model' },
  { value: 'OS', label: 'OS — distribution and version' },
];

export function validateDiscoveryFile(file: File | null): string | null {
  if (!file) return 'Choose an analyst export file first.';
  const lowerName = file.name.toLowerCase();
  if (!lowerName.endsWith('.xlsx') && !lowerName.endsWith('.json')) {
    return 'Only .xlsx and .json files are supported.';
  }
  if (file.size === 0) return 'The selected file is empty.';
  if (file.size > MAX_DISCOVERY_FILE_BYTES) return 'File exceeds the 20 MB limit.';
  return null;
}

export function validateDiscoveryForm(
  file: File | null,
  category: DiscoveryCategory | '',
): string | null {
  const fileProblem = validateDiscoveryFile(file);
  if (fileProblem) return fileProblem;
  if (!category) return 'Select a MasterList category.';
  return null;
}

/**
 * A single-column JSON export (`values` array) needs an explicit field name
 * unless the payload already carries one. Column exports declare their field
 * names as headers/keys, so no extra input is required there.
 */
export function discoveryNeedsFieldName(payload: unknown): boolean {
  if (!payload || typeof payload !== 'object' || Array.isArray(payload)) return false;
  const record = payload as Record<string, unknown>;
  if (!Array.isArray(record.values)) return false;
  const existing = record.field_name;
  return !(typeof existing === 'string' && existing.trim() !== '');
}

async function readFileText(file: File): Promise<string | null> {
  // Blob.text() is missing in some environments (older browsers and test DOMs),
  // so fall back to FileReader before giving up on reading the payload.
  if (typeof file.text === 'function') {
    try {
      return await file.text();
    } catch {
      // fall through to FileReader
    }
  }
  if (typeof FileReader === 'undefined') return null;
  return new Promise<string | null>((resolve) => {
    const reader = new FileReader();
    reader.onload = () => resolve(typeof reader.result === 'string' ? reader.result : null);
    reader.onerror = () => resolve(null);
    reader.readAsText(file);
  });
}

async function fileNeedsFieldName(file: File): Promise<boolean> {
  if (!file.name.toLowerCase().endsWith('.json')) return false;
  const text = await readFileText(file);
  if (text === null) return false;
  try {
    return discoveryNeedsFieldName(JSON.parse(text));
  } catch {
    return false;
  }
}

export function DiscoverEntriesPage() {
  const navigate = useNavigate();
  const inputRef = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [category, setCategory] = useState<DiscoveryCategory | ''>('');
  const [fieldName, setFieldName] = useState('');
  const [validationError, setValidationError] = useState<string | null>(null);
  const [fieldNameError, setFieldNameError] = useState<string | null>(null);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [validationErrors, setValidationErrors] = useState<string[]>([]);
  const [submitting, setSubmitting] = useState(false);
  const [dragging, setDragging] = useState(false);

  const chooseFile = (candidate: File | null) => {
    setUploadError(null);
    setValidationErrors([]);
    if (!candidate) {
      setFile(null);
      return;
    }
    const problem = validateDiscoveryFile(candidate);
    if (problem) {
      setFile(null);
      setValidationError(problem);
      return;
    }
    setValidationError(null);
    setFile(candidate);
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
    if (submitting) return;
    const problem = validateDiscoveryForm(file, category);
    if (problem) {
      setValidationError(problem);
      return;
    }
    if (!file || !category) return;
    setValidationError(null);
    setUploadError(null);
    setValidationErrors([]);
    setFieldNameError(null);

    if (!fieldName.trim() && (await fileNeedsFieldName(file))) {
      setFieldNameError(
        'Field name is required for single-column exports. Enter the MasterList field these values belong to.',
      );
      return;
    }

    setSubmitting(true);
    try {
      const job = await masterlistApi.uploadDiscovery(file, { category, fieldName });
      rememberDiscovery(job);
      navigate(`/discover/${job.discovery_id}`);
    } catch (err) {
      if (err instanceof ApiError && err.status === 422) {
        setValidationErrors(validationErrorsFrom(err));
        setUploadError(errorMessage(err));
      } else {
        setUploadError(errorMessage(err));
      }
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="mx-auto max-w-4xl">
      <PageHeader
        eyebrow="Primary workflow"
        title="Discover MasterList Entries"
        description="Upload distinct values exported from RStudio to identify missing MasterList references."
        actions={
          <>
            <Link to="/discover/history" className="btn">
              Discovery History
            </Link>
            <Link to="/reference-baseline" className="btn">
              Reference Baseline
            </Link>
          </>
        }
      />

      <div className="card card-body space-y-5">
        <div>
          <h2 className="text-base font-semibold text-slate-900">Upload Extracted Values</h2>
          <p className="mt-1 text-sm text-slate-600">
            XLSX or JSON distinct-value exports from RStudio. Values are compared with the existing MasterList
            reference baseline; no MasterList record is created or changed.
          </p>
        </div>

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
          data-testid="discovery-dropzone"
        >
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" className="h-10 w-10 text-slate-400" aria-hidden="true">
            <path strokeLinecap="round" strokeLinejoin="round" d="M12 16V4m0 0L7 9m5-5 5 5M4 16v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2" />
          </svg>
          <p className="mt-3 text-sm font-medium text-slate-800">Drag and drop the RStudio export here</p>
          <p className="mt-1 text-xs text-slate-500">Supported formats: .xlsx or .json • Maximum 20 MB</p>
          <button type="button" className="btn mt-4" onClick={() => inputRef.current?.click()}>
            Choose file
          </button>
          <input
            ref={inputRef}
            type="file"
            accept=".xlsx,.json"
            className="sr-only"
            aria-label="Discovery export file"
            onChange={onInputChange}
          />
        </div>

        {file ? (
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-blue-200 bg-blue-50 px-4 py-3">
            <div>
              <p className="text-sm font-semibold text-slate-900">{file.name}</p>
              <p className="text-xs text-slate-600">{formatBytes(file.size)} • selected file</p>
            </div>
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => {
                chooseFile(null);
                setFieldNameError(null);
              }}
            >
              Remove
            </button>
          </div>
        ) : null}

        {validationError ? (
          <div role="alert" className="rounded-lg border border-red-200 bg-red-50 p-3 text-sm text-red-800">
            {validationError}
          </div>
        ) : null}

        <div className="grid gap-4 sm:grid-cols-2">
          <div>
            <label htmlFor="discovery-category" className="label">
              MasterList category
            </label>
            <select
              id="discovery-category"
              className="input"
              value={category}
              onChange={(event) => {
                setCategory(event.target.value as DiscoveryCategory | '');
                setUploadError(null);
              }}
            >
              <option value="">Select a category</option>
              {CATEGORY_OPTIONS.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
              <option value="GPU" disabled>
                GPU — not supported yet
              </option>
            </select>
            <p className="mt-1 text-xs text-slate-500">
              GPU discovery has no reliable reference dataset yet, so it is not offered.
            </p>
          </div>

          <div>
            <label htmlFor="discovery-field-name" className="label">
              Field name <span className="font-normal text-slate-500">(required for single-column exports)</span>
            </label>
            <input
              id="discovery-field-name"
              className="input"
              value={fieldName}
              placeholder="e.g. CPUModel"
              onChange={(event) => {
                setFieldName(event.target.value);
                setFieldNameError(null);
              }}
            />
            <p className="mt-1 text-xs text-slate-500">
              Used only when the export has no field-name column. The original field name is preserved in the report.
            </p>
          </div>
        </div>

        {fieldNameError ? (
          <div role="alert" className="rounded-lg border border-red-200 bg-red-50 p-3 text-sm text-red-800">
            {fieldNameError}
          </div>
        ) : null}

        <div className="rounded-lg border border-slate-200 bg-slate-50 p-4 text-sm text-slate-600">
          <p className="font-semibold text-slate-800">Supported analyst export formats</p>
          <ul className="mt-2 list-inside list-disc space-y-1">
            <li>
              <strong>Column export</strong> — headers/keys <code>field_name</code>, <code>raw_value</code>,
              optional <code>frequency</code>, and optional context columns such as <code>CPUManufacturer</code>,
              <code>CloudProvider</code>, <code>Manufacturer</code>, <code>Distribution</code>, or <code>Version</code>.
            </li>
            <li>
              <strong>Single-column export</strong> — one column of distinct values; select the category and enter
              the field name above.
            </li>
          </ul>
          <p className="mt-2">
            JSON examples: <code>{'{"category":"CPUModel","rows":[{"field_name":"CPUModel","raw_value":"AMD EPYC 9654"}]}'}</code>{' '}
            or <code>{'{"category":"CPUModel","field_name":"CPUModel","values":["AMD EPYC 9654"]}'}</code>.
          </p>
          <p className="mt-2">
            This workflow compares values with the existing MasterList reference baseline. It is not the reference-verification
            upload, and it never adds values to the MasterList.
          </p>
        </div>

        {uploadError ? (
          <ErrorAlert title="Discovery upload failed" message={uploadError} />
        ) : null}

        {validationErrors.length > 0 ? (
          <div className="rounded-lg border border-red-200 bg-red-50 p-4 text-sm text-red-900">
            <p className="font-semibold">Validation errors</p>
            <ul className="mt-1 list-inside list-disc space-y-1 text-xs">
              {validationErrors.map((item, index) => (
                <li key={`${item}-${index}`}>{item}</li>
              ))}
            </ul>
          </div>
        ) : null}

        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-200 pt-4">
          <Notice tone="info">
            Discovery is read-only: it classifies values against configured reference workbooks and never edits the
            MasterList or MongoDB records.
          </Notice>
          <button
            type="button"
            className="btn btn-primary"
            onClick={submit}
            disabled={!file || !category || submitting || Boolean(validationError)}
          >
            {submitting ? 'Running discovery…' : 'Run discovery'}
          </button>
        </div>
      </div>
    </div>
  );
}
