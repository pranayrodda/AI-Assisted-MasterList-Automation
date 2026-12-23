/**
 * Keeps the most recent discovery run available during the current SPA session.
 *
 * The backend has no discovery listing endpoint (GET /masterlist/discovery does
 * not exist), so this is an in-memory convenience only: nothing is written to
 * localStorage/sessionStorage, and a reload starts with no recent discovery.
 */

export interface RecentDiscovery {
  discovery_id: string;
  category: string | null;
  filename: string | null;
  created_at: string | null;
}

let recent: RecentDiscovery | null = null;

export function rememberDiscovery(discovery: {
  discovery_id: string;
  category?: string | null;
  filename?: string | null;
  created_at?: string | null;
}): void {
  recent = {
    discovery_id: discovery.discovery_id,
    category: discovery.category ?? null,
    filename: discovery.filename ?? null,
    created_at: discovery.created_at ?? null,
  };
}

export function getRecentDiscovery(): RecentDiscovery | null {
  return recent;
}

export function forgetRecentDiscovery(): void {
  recent = null;
}
