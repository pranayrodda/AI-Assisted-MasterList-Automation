import { screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import { forgetRecentDiscovery, rememberDiscovery } from '../../services/discoverySession';
import { mockFetch, renderApp } from '../../test/utils';

afterEach(() => {
  forgetRecentDiscovery();
});

describe('DiscoveryHistoryPage', () => {
  it('states that the history API is unavailable without fabricating jobs', () => {
    const fetchMock = mockFetch(() => {
      throw new Error('The history page must not call the API.');
    });

    renderApp('/discover/history');

    expect(screen.getByRole('heading', { name: 'Discovery History' })).toBeInTheDocument();
    expect(screen.getByText('History API not available yet')).toBeInTheDocument();
    expect(screen.getByText(/does not invent or display/)).toBeInTheDocument();
    expect(screen.getByText('No discovery run in this session')).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('links to the most recent discovery result held for this session', () => {
    rememberDiscovery({
      discovery_id: 'disc-42',
      category: 'OS',
      filename: 'os_export.json',
      created_at: '2026-01-15T10:00:00.000Z',
    });
    const fetchMock = mockFetch(() => {
      throw new Error('The history page must not call the API.');
    });

    renderApp('/discover/history');

    expect(screen.getByText('disc-42')).toBeInTheDocument();
    expect(screen.getByText(/OS • os_export\.json/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Open latest result' })).toHaveAttribute(
      'href',
      '/discover/disc-42',
    );
    expect(fetchMock).not.toHaveBeenCalled();
  });
});
