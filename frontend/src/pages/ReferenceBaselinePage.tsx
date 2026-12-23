import { Link } from 'react-router-dom';
import { Notice, PageHeader } from '../components/common/PageHeader';
import { StatusBadge } from '../components/common/StatusBadge';

interface BaselineRow {
  category: string;
  workbook: string;
  sheets: string;
  identity: string;
  supported: boolean;
}

const BASELINE_ROWS: BaselineRow[] = [
  {
    category: 'CPUModel',
    workbook: 'sample_data/MasterList_v3_CPUModel.xlsx',
    sheets: 'CPUModel / CPU Model / CPU',
    identity: 'CPU model plus CPU manufacturer when available',
    supported: true,
  },
  {
    category: 'instanceType',
    workbook: 'sample_data/MasterList_v3_instanceType.xlsx',
    sheets: 'instanceType / InstanceType / CloudInstance',
    identity: 'Cloud provider plus instance type',
    supported: true,
  },
  {
    category: 'ServerOEM',
    workbook: 'sample_data/MasterList_v3_OEM_server.xlsx',
    sheets: 'ServerOEM / OEM / Server',
    identity: 'Manufacturer plus server model',
    supported: true,
  },
  {
    category: 'OS',
    workbook: 'sample_data/OS_data.xlsx',
    sheets: 'OS / OS_data / OperatingSystem',
    identity: 'Distribution plus exact version',
    supported: true,
  },
  {
    category: 'GPU',
    workbook: 'No reference configured',
    sheets: '—',
    identity: 'Not defined; values are reported as UNRESOLVED',
    supported: false,
  },
];

export function ReferenceBaselinePage() {
  return (
    <div className="mx-auto max-w-5xl">
      <PageHeader
        eyebrow="Reference"
        title="Reference Baseline"
        description="Read-only summary of the reference sources configured for MasterList discovery matching. The existing MasterList workbooks are the baseline; analysts only upload distinct values to compare against it."
        actions={
          <Link to="/discover" className="btn btn-primary">
            Discover entries
          </Link>
        }
      />

      <div className="space-y-6">
        <Notice tone="warning">
          <p className="font-semibold">Reference approval is not verified</p>
          <p className="mt-1">
            The configured workbooks contain no approval metadata, so every category is reported as
            {' '}<code>approval_not_verified</code>. References are approved by configuration only; no category on
            this page is labeled SME-approved.
          </p>
        </Notice>

        <section className="card" aria-labelledby="baseline-sources-heading">
          <div className="border-b border-slate-200 px-5 py-4">
            <h2 id="baseline-sources-heading" className="text-base font-semibold text-slate-900">
              Configured reference sources
            </h2>
            <p className="text-xs text-slate-500">
              Default workbook locations from the category registry. A configured workbook replaces its default.
            </p>
          </div>
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th scope="col">Category</th>
                  <th scope="col">Reference workbook</th>
                  <th scope="col">Expected sheet</th>
                  <th scope="col">Availability</th>
                  <th scope="col">Approval status</th>
                </tr>
              </thead>
              <tbody>
                {BASELINE_ROWS.map((row) => (
                  <tr key={row.category}>
                    <td className="font-medium text-slate-900">{row.category}</td>
                    <td className="break-all">{row.workbook}</td>
                    <td className="text-xs text-slate-600">{row.sheets}</td>
                    <td>
                      {row.supported ? (
                        <StatusBadge tone="blue" title="Availability is reported by each discovery job">
                          Configuration only
                        </StatusBadge>
                      ) : (
                        <StatusBadge tone="neutral">Not configured</StatusBadge>
                      )}
                    </td>
                    <td>
                      <StatusBadge tone="amber" title="Workbooks carry no approval metadata">
                        approval_not_verified
                      </StatusBadge>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="border-t border-slate-200 px-5 py-4 text-sm text-slate-600">
            <p>
              Reference identity rules: {BASELINE_ROWS.filter((row) => row.supported)
                .map((row) => `${row.category} — ${row.identity}`)
                .join('; ')}.
            </p>
          </div>
        </section>

        <section className="card card-body space-y-3" aria-labelledby="baseline-config-heading">
          <h2 id="baseline-config-heading" className="text-base font-semibold text-slate-900">
            Configuration
          </h2>
          <ul className="list-inside list-disc space-y-2 text-sm text-slate-600">
            <li>
              <code>MASTERLIST_PATH</code> — combined workbook. When a category has no dedicated workbook, its
              sheet in this file is used.
            </li>
            <li>
              <code>MASTERLIST_REFERENCE_FILES</code> — optional JSON object mapping a category to its own read-only
              workbook, for example{' '}
              <code>{'{"CPUModel":"C:/refs/MasterList_v3_CPUModel.xlsx","OS":"C:/refs/OS_data.xlsx"}'}</code>.
            </li>
            <li>
              <code>MASTERLIST_MANUFACTURER_ALIASES</code> — optional JSON object of approved manufacturer aliases,
              for example <code>{'{"Hewlett Packard Enterprise":"HPE"}'}</code>. Legal entity names are never assumed
              equivalent without an alias.
            </li>
          </ul>
          <p className="text-sm text-slate-600">
            Reference workbooks are read-only. Discovery never rewrites, sorts, or promotes workbook values, and no
            discovery run adds analyst values to the MasterList.
          </p>
        </section>

        <section className="card card-body" aria-labelledby="baseline-limits-heading">
          <h2 id="baseline-limits-heading" className="text-base font-semibold text-slate-900">
            What this page does not show
          </h2>
          <ul className="mt-2 list-inside list-disc space-y-2 text-sm text-slate-600">
            <li>
              There is no reference-baseline summary API yet, so this page documents configuration only. It does not
              read the workbooks, count candidates, or display runtime availability.
            </li>
            <li>
              Actual availability, candidate counts, extraction issues, and approval status for a specific run appear
              on the discovery results page for that job.
            </li>
            <li>
              Reference lists uploaded through <Link to="/upload" className="font-medium underline">Upload Reference List</Link>{' '}
              belong to the reference-verification workflow. They are not the discovery baseline and are not shown
              here as approved records.
            </li>
          </ul>
        </section>
      </div>
    </div>
  );
}
