import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it } from 'vitest';
import { forgetRecentDiscovery } from '../../services/discoverySession';
import { makeDiscoveryJob } from '../../test/fixtures';
import { jsonResponse, mockFetch, renderApp } from '../../test/utils';
import {
  discoveryNeedsFieldName,
  validateDiscoveryFile,
  validateDiscoveryForm,
} from '../DiscoverEntriesPage';

afterEach(() => {
  forgetRecentDiscovery();
});

describe('DiscoverEntriesPage validation', () => {
  it('validates file extension, emptiness, and the 20 MB limit', () => {
    expect(validateDiscoveryFile(new File(['{}'], 'values.json'))).toBeNull();
    expect(validateDiscoveryFile(new File(['x'], 'values.xlsx'))).toBeNull();
    expect(validateDiscoveryFile(new File(['x'], 'values.csv'))).toMatch(/Only \.xlsx and \.json/);
    expect(validateDiscoveryFile(new File([], 'empty.json'))).toMatch(/empty/i);
    expect(validateDiscoveryFile(null)).toMatch(/Choose an analyst export file/);

    const oversized = new File(['x'], 'large.xlsx');
    Object.defineProperty(oversized, 'size', { value: 20 * 1024 * 1024 + 1 });
    expect(validateDiscoveryFile(oversized)).toMatch(/20 MB/);
  });

  it('requires a supported category before submitting', () => {
    const file = new File(['x'], 'values.xlsx');
    expect(validateDiscoveryForm(file, '')).toMatch(/Select a MasterList category/);
    expect(validateDiscoveryForm(file, 'OS')).toBeNull();
  });

  it('detects single-column JSON payloads that need a field name', () => {
    expect(discoveryNeedsFieldName({ values: ['AMD EPYC 9654'] })).toBe(true);
    expect(discoveryNeedsFieldName({ field_name: 'CPUModel', values: ['AMD EPYC 9654'] })).toBe(false);
    expect(discoveryNeedsFieldName({ rows: [{ field_name: 'CPUModel', raw_value: '9654' }] })).toBe(false);
    expect(discoveryNeedsFieldName(['AMD EPYC 9654'])).toBe(false);
    expect(discoveryNeedsFieldName(null)).toBe(false);
  });
});

describe('DiscoverEntriesPage', () => {
  it('offers the four supported categories and disables GPU', () => {
    mockFetch(() => jsonResponse({}, { status: 500 }));
    renderApp('/discover');

    expect(screen.getByRole('heading', { name: 'Discover MasterList Entries' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Upload Extracted Values' })).toBeInTheDocument();
    expect(screen.getByText(/distinct-value exports from RStudio/)).toBeInTheDocument();
    expect(screen.getByRole('option', { name: /CPUModel/ })).toBeEnabled();
    expect(screen.getByRole('option', { name: /instanceType/ })).toBeEnabled();
    expect(screen.getByRole('option', { name: /ServerOEM/ })).toBeEnabled();
    expect(screen.getByRole('option', { name: /OS/ })).toBeEnabled();
    expect(screen.getByRole('option', { name: /GPU/ })).toBeDisabled();
    expect(screen.getByText(/Supported analyst export formats/)).toBeInTheDocument();
  });

  it('shows an unsupported file error without calling the API', async () => {
    const user = userEvent.setup({ applyAccept: false });
    const fetchMock = mockFetch(() => jsonResponse({}, { status: 500 }));
    renderApp('/discover');

    await user.upload(
      screen.getByLabelText('Discovery export file'),
      new File(['a,b'], 'values.csv', { type: 'text/csv' }),
    );

    expect(await screen.findByText('Only .xlsx and .json files are supported.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Run discovery' })).toBeDisabled();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('requires a field name for a single-column JSON export before uploading', async () => {
    const user = userEvent.setup();
    const fetchMock = mockFetch(() => jsonResponse({}, { status: 500 }));
    renderApp('/discover');

    await user.upload(
      screen.getByLabelText('Discovery export file'),
      new File(['{"category":"CPUModel","values":["AMD EPYC 9654"]}'], 'values.json', {
        type: 'application/json',
      }),
    );
    await user.selectOptions(screen.getByLabelText('MasterList category'), 'CPUModel');
    await user.click(screen.getByRole('button', { name: 'Run discovery' }));

    expect(
      await screen.findByText(/Field name is required for single-column exports/),
    ).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('uploads the analyst export and opens the discovery result', async () => {
    const user = userEvent.setup();
    const fetchMock = mockFetch((url, init) => {
      if (url.pathname === '/masterlist/discovery/upload' && init.method === 'POST') {
        return jsonResponse(makeDiscoveryJob({ discovery_id: 'disc-7' }), { status: 201 });
      }
      if (url.pathname === '/masterlist/discovery/disc-7') {
        return jsonResponse(makeDiscoveryJob({ discovery_id: 'disc-7' }));
      }
      throw new Error(`Unexpected request ${init.method ?? 'GET'} ${url.pathname}`);
    });

    renderApp('/discover');
    const file = new File(['{"rows":[]}'], 'cpu_export.xlsx', {
      type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    });
    await user.upload(screen.getByLabelText('Discovery export file'), file);
    await user.selectOptions(screen.getByLabelText('MasterList category'), 'CPUModel');
    await user.type(screen.getByLabelText(/Field name/), 'CPUModel');

    expect(screen.getByText('cpu_export.xlsx')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Run discovery' }));

    expect(await screen.findByRole('heading', { name: 'Discovery results' })).toBeInTheDocument();
    expect(await screen.findByText('disc-7')).toBeInTheDocument();

    const uploadCall = fetchMock.mock.calls.find(([input]) =>
      String(input).includes('/masterlist/discovery/upload'),
    );
    expect(uploadCall).toBeTruthy();
    const [, init] = uploadCall as unknown as [RequestInfo, RequestInit];
    expect(init.method).toBe('POST');
    expect(init.body).toBeInstanceOf(FormData);
    const form = init.body as FormData;
    expect((form.get('file') as File).name).toBe('cpu_export.xlsx');
    expect(form.get('category')).toBe('CPUModel');
    expect(form.get('field_name')).toBe('CPUModel');
    expect(
      fetchMock.mock.calls.some(([input]) => String(input).includes('/masterlist/upload')),
    ).toBe(false);
  });

  it('shows structured 422 validation errors from the discovery endpoint', async () => {
    const user = userEvent.setup();
    mockFetch((url, init) => {
      if (url.pathname === '/masterlist/discovery/upload' && init.method === 'POST') {
        return jsonResponse(
          {
            detail: {
              message: 'Analyst export validation failed.',
              validation_errors: ['row 1: missing_field_name', 'missing_category'],
            },
          },
          { status: 422 },
        );
      }
      throw new Error(`Unexpected request ${url.pathname}`);
    });

    renderApp('/discover');
    await user.upload(
      screen.getByLabelText('Discovery export file'),
      new File(['x'], 'values.xlsx'),
    );
    await user.selectOptions(screen.getByLabelText('MasterList category'), 'OS');
    await user.click(screen.getByRole('button', { name: 'Run discovery' }));

    expect(await screen.findByText('Analyst export validation failed.')).toBeInTheDocument();
    expect(screen.getByText('row 1: missing_field_name')).toBeInTheDocument();
    expect(screen.getByText('missing_category')).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Discovery results' })).not.toBeInTheDocument();
  });

  it('renders API failures without navigating', async () => {
    const user = userEvent.setup();
    mockFetch((url, init) => {
      if (url.pathname === '/masterlist/discovery/upload' && init.method === 'POST') {
        return jsonResponse({ detail: 'MasterList discovery is unavailable.' }, { status: 503 });
      }
      throw new Error(`Unexpected request ${url.pathname}`);
    });

    renderApp('/discover');
    await user.upload(
      screen.getByLabelText('Discovery export file'),
      new File(['x'], 'values.xlsx'),
    );
    await user.selectOptions(screen.getByLabelText('MasterList category'), 'ServerOEM');
    await user.click(screen.getByRole('button', { name: 'Run discovery' }));

    expect(await screen.findByText('Discovery upload failed')).toBeInTheDocument();
    expect(screen.getByText('MasterList discovery is unavailable.')).toBeInTheDocument();
    await waitFor(() =>
      expect(screen.queryByRole('heading', { name: 'Discovery results' })).not.toBeInTheDocument(),
    );
  });
});
