import { screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { mockFetch, renderApp } from '../../test/utils';

describe('ReferenceBaselinePage', () => {
  it('documents the configured reference sources without fabricating counts', () => {
    const fetchMock = mockFetch(() => {
      throw new Error('The reference baseline page must not call the API.');
    });

    renderApp('/reference-baseline');

    expect(screen.getByRole('heading', { name: 'Reference Baseline' })).toBeInTheDocument();
    expect(screen.getByText('sample_data/MasterList_v3_CPUModel.xlsx')).toBeInTheDocument();
    expect(screen.getByText('sample_data/MasterList_v3_instanceType.xlsx')).toBeInTheDocument();
    expect(screen.getByText('sample_data/MasterList_v3_OEM_server.xlsx')).toBeInTheDocument();
    expect(screen.getByText('sample_data/OS_data.xlsx')).toBeInTheDocument();
    expect(screen.getByText('No reference configured')).toBeInTheDocument();

    expect(screen.getAllByText('approval_not_verified').length).toBeGreaterThanOrEqual(5);
    expect(screen.getByText('Reference approval is not verified')).toBeInTheDocument();
    expect(screen.getByText(/no category on\s+this page is labeled SME-approved/)).toBeInTheDocument();
    expect(
      screen.getByText(/There is no reference-baseline summary API yet/),
    ).toBeInTheDocument();
    expect(screen.getAllByText('Configuration only').length).toBe(4);
    expect(screen.queryByText(/\b120\b/)).not.toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
  });
});
