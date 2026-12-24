import { useState, type ReactNode } from 'react';
import { NavLink, useLocation } from 'react-router-dom';
import { useReviewer } from '../../hooks/ReviewerContext';

const navGroups = [
  {
    label: 'Catalog Discovery',
    items: [
      {
        to: '/catalog-report',
        label: 'Catalog Report',
        end: true,
        icon: (
          <path strokeLinecap="round" strokeLinejoin="round" d="M9 17h6M9 13h6M9 9h2m-7 12h14a1 1 0 0 0 1-1V4a1 1 0 0 0-1-1H6a1 1 0 0 0-1 1v14a1 1 0 0 0 1 1Z" />
        ),
      },
      {
        to: '/source-registry',
        label: 'Source Registry',
        end: true,
        icon: (
          <path strokeLinecap="round" strokeLinejoin="round" d="M4 7c0-1.66 3.58-3 8-3s8 1.34 8 3-3.58 3-8 3-8-1.34-8-3Zm0 0v10c0 1.66 3.58 3 8 3s8-1.34 8-3V7" />
        ),
      },
    ],
  },
  {
    label: 'Primary workflow',
    items: [
      {
        to: '/',
        label: 'Dashboard',
        end: true,
        icon: (
          <path strokeLinecap="round" strokeLinejoin="round" d="M4 13h6V4H4v9Zm0 7h6v-5H4v5Zm10 0h6v-9h-6v9Zm0-16v5h6V4h-6Z" />
        ),
      },
      {
        to: '/discover',
        label: 'Discover Entries (analyst upload)',
        end: true,
        icon: (
          <path strokeLinecap="round" strokeLinejoin="round" d="m21 21-4.35-4.35M17 10a7 7 0 1 1-14 0 7 7 0 0 1 14 0Z" />
        ),
      },
      {
        to: '/discover/history',
        label: 'Discovery History',
        end: true,
        icon: (
          <path strokeLinecap="round" strokeLinejoin="round" d="M12 8v4l3 2M3 12a9 9 0 1 0 9-9 9 9 0 0 0-7.5 4M3 4v5h5" />
        ),
      },
    ],
  },
  {
    label: 'Reference verification',
    items: [
      {
        to: '/batches',
        label: 'Batch History',
        end: false,
        icon: (
          <path strokeLinecap="round" strokeLinejoin="round" d="M4 6h16M4 12h16M4 18h16" />
        ),
      },
      {
        to: '/upload',
        label: 'Upload Reference List',
        end: false,
        icon: (
          <path strokeLinecap="round" strokeLinejoin="round" d="M12 16V4m0 0L7 9m5-5 5 5M4 16v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2" />
        ),
      },
      {
        to: '/proposals',
        label: 'Correction Proposals',
        end: true,
        icon: (
          <path strokeLinecap="round" strokeLinejoin="round" d="M9 5H7a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V7a2 2 0 0 0-2-2h-2M9 5a2 2 0 0 0 2 2h2a2 2 0 0 0 2-2M9 5a2 2 0 0 1 2-2h2a2 2 0 0 1 2 2m-6 9 2 2 4-4" />
        ),
      },
      {
        to: '/review',
        label: 'SME Review',
        end: true,
        icon: (
          <path strokeLinecap="round" strokeLinejoin="round" d="M9 12l2 2 4-4m6 2a9 9 0 1 1-18 0 9 9 0 0 1 18 0Z" />
        ),
      },
      {
        to: '/audit',
        label: 'Audit History',
        end: true,
        icon: (
          <path strokeLinecap="round" strokeLinejoin="round" d="M8 6h8M8 12h8M8 18h5M5 4h14a1 1 0 0 1 1 1v14a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1Z" />
        ),
      },
      {
        to: '/export',
        label: 'Export',
        end: true,
        icon: (
          <path strokeLinecap="round" strokeLinejoin="round" d="M12 4v12m0 0-4-4m4 4 4-4M4 20h16" />
        ),
      },
    ],
  },
  {
    label: 'Reference',
    items: [
      {
        to: '/reference-baseline',
        label: 'Reference Baseline',
        end: true,
        icon: (
          <path strokeLinecap="round" strokeLinejoin="round" d="M4 7c0-1.66 3.58-3 8-3s8 1.34 8 3-3.58 3-8 3-8-1.34-8-3Zm0 0v10c0 1.66 3.58 3 8 3s8-1.34 8-3V7" />
        ),
      },
    ],
  },
];

function pageTitle(pathname: string): string {
  if (pathname === '/') return 'Dashboard';
  if (pathname === '/catalog-report') return 'Catalog Report';
  if (pathname === '/source-registry') return 'Source Registry';
  if (pathname === '/discover') return 'Discover MasterList Entries';
  if (pathname === '/discover/history') return 'Discovery History';
  if (/^\/discover\/[^/]+/.test(pathname)) return 'Discovery Results';
  if (pathname === '/reference-baseline') return 'Reference Baseline';
  if (pathname === '/proposals') return 'Correction Proposals';
  if (pathname === '/review') return 'SME Review';
  if (pathname === '/audit') return 'Audit History';
  if (pathname === '/export') return 'MasterList Export';
  if (pathname.startsWith('/upload')) return 'Upload Reference List';
  if (pathname === '/batches') return 'Batch History';
  if (/^\/batches\/[^/]+\/verify/.test(pathname)) return 'Source Verification';
  if (/^\/batches\/[^/]+\/proposals/.test(pathname)) return 'Correction Proposals';
  if (/^\/batches\/[^/]+\/review/.test(pathname)) return 'SME Review';
  if (/^\/batches\/[^/]+\/audit/.test(pathname)) return 'Audit History';
  if (/^\/batches\/[^/]+\/export/.test(pathname)) return 'MasterList Export';
  if (/^\/batches\/[^/]+/.test(pathname)) return 'Batch Details';
  return 'MasterList Automation';
}

export function AppLayout({ children }: { children: ReactNode }) {
  const [mobileOpen, setMobileOpen] = useState(false);
  const location = useLocation();
  const { reviewerId } = useReviewer();

  const linkClass = ({ isActive }: { isActive: boolean }) =>
    `flex items-center gap-3 rounded-lg px-3 py-2.5 text-sm font-medium transition ${
      isActive
        ? 'bg-blue-600 text-white shadow-sm'
        : 'text-slate-300 hover:bg-white/10 hover:text-white'
    }`;

  const sidebar = (
    <div className="flex h-full flex-col">
      <div className="flex items-center gap-3 border-b border-white/10 px-5 py-5">
        <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-blue-600 text-sm font-bold text-white">
          ML
        </div>
        <div>
          <p className="text-sm font-bold tracking-tight text-white">MasterList</p>
          <p className="text-xs text-slate-400">Automation POC</p>
        </div>
      </div>
      <nav aria-label="Main navigation" className="flex-1 space-y-4 overflow-y-auto px-3 py-4">
        {navGroups.map((group) => (
          <div key={group.label}>
            <p className="px-3 pb-1 text-[11px] font-semibold uppercase tracking-wider text-slate-500">
              {group.label}
            </p>
            <div className="space-y-1">
              {group.items.map((item) => (
                <NavLink
                  key={item.to}
                  to={item.to}
                  end={item.end}
                  className={linkClass}
                  onClick={() => setMobileOpen(false)}
                >
                  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" className="h-4 w-4" aria-hidden="true">
                    {item.icon}
                  </svg>
                  {item.label}
                </NavLink>
              ))}
            </div>
          </div>
        ))}
      </nav>
      <div className="border-t border-white/10 px-5 py-4 text-xs leading-relaxed text-slate-400">
        <p className="font-medium text-slate-300">Local POC workspace</p>
        <p className="mt-1">No production database writes. Discovery reports and exports are generated locally.</p>
      </div>
    </div>
  );

  return (
    <div className="flex min-h-screen bg-slate-100">
      <aside className="hidden w-64 shrink-0 bg-navy-950 lg:block">
        <div className="sticky top-0 h-screen">{sidebar}</div>
      </aside>

      {mobileOpen ? (
        <div className="fixed inset-0 z-40 lg:hidden">
          <button
            type="button"
            aria-label="Close navigation"
            className="absolute inset-0 bg-slate-900/60"
            onClick={() => setMobileOpen(false)}
          />
          <aside className="relative h-full w-64 bg-navy-950 shadow-xl">{sidebar}</aside>
        </div>
      ) : null}

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-30 flex h-16 items-center justify-between gap-4 border-b border-slate-200 bg-white/95 px-4 backdrop-blur sm:px-6">
          <div className="flex min-w-0 items-center gap-3">
            <button
              type="button"
              className="btn btn-sm lg:hidden"
              aria-label="Open navigation"
              onClick={() => setMobileOpen(true)}
            >
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" className="h-4 w-4" aria-hidden="true">
                <path strokeLinecap="round" d="M4 7h16M4 12h16M4 17h16" />
              </svg>
            </button>
            <p className="truncate text-sm font-semibold text-slate-800">{pageTitle(location.pathname)}</p>
          </div>
          <div className="flex items-center gap-3">
            <span className="hidden items-center gap-2 rounded-full bg-slate-100 px-3 py-1 text-xs font-medium text-slate-600 sm:inline-flex">
              <span className="h-2 w-2 rounded-full bg-emerald-500" aria-hidden="true" />
              Local API
            </span>
            <span
              className="max-w-[12rem] truncate rounded-full bg-amber-50 px-3 py-1 text-xs font-medium text-amber-800 ring-1 ring-amber-200"
              title="Reviewer ID is request-supplied and unauthenticated in this POC"
            >
              POC reviewer: {reviewerId || 'not set'}
            </span>
          </div>
        </header>
        <main className="mx-auto w-full max-w-7xl flex-1 px-4 py-6 sm:px-6 lg:px-8">{children}</main>
      </div>
    </div>
  );
}
