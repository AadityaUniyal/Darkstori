import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import React from 'react';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import StockPage from '../features/stock/StockPage';
import BenchmarksPage from '../features/benchmarks/BenchmarksPage';
import { api } from '../services/api';

const batch = {
  id: 7, store_id: 1, store_name: 'HSR Layout', city: 'Bangalore', product_name: 'Toned milk 500 ml', category: 'Dairy',
  batch_code: 'MILK-7', quantity: 12, ledger_quantity: 12, in_sync: true, base_price: 30, current_price: 24,
  expiry_time: '2026-12-05T02:00:00', hours_to_expiry: 4.5, freshness_score: 0.42, last_movement_at: '2026-12-04T15:00:00',
};
const stale = { ...batch, id: 8, product_name: 'Paneer 200 g', category: 'Dairy', batch_code: 'PAN-8', in_sync: false, ledger_quantity: 9, quantity: 10, hours_to_expiry: 30, current_price: 90, base_price: 90 };

// The committed reports themselves, as the API serves them (tests run from frontend/).
const report = (name) => JSON.parse(readFileSync(resolve(process.cwd(), '..', 'docs', 'evaluation', `${name}.json`), 'utf-8'));

vi.mock('../services/api', () => ({
  api: {
    getStock: vi.fn(),
    getStockMovements: vi.fn(),
    getEvidenceIndex: vi.fn(),
    getEvidenceReport: vi.fn(),
    getDecisionImpact: vi.fn(),
    getFocusCities: vi.fn().mockResolvedValue([{ city: 'Bangalore' }]),
  },
}));

vi.mock('../context/CityContext', () => ({ useCity: () => ({ selectedCity: 'Bangalore' }) }));


function renderPage(ui) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>{ui}</MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('Stock page', () => {
  beforeEach(() => vi.clearAllMocks());

  it('lists batches with the recorded summary, flags ledger mismatches and opens the movement ledger', async () => {
    api.getStock.mockResolvedValue({
      batches: [stale, batch],
      summary: { batches: 2, units: 22, value: 1188, expiring_24h: 1, out_of_sync: 1 },
    });
    api.getStockMovements.mockResolvedValue({
      batch,
      movements: [
        { id: 2, type: 'SOLD', quantity: -8, unit_price: 30, source: 'pos', occurred_at: '2026-12-04T15:00:00', recorded_at: '2026-12-04T15:00:00', balance_after: 12 },
        { id: 1, type: 'RECEIVED', quantity: 20, unit_price: null, source: 'manual_csv_upload', occurred_at: '2026-12-03T08:00:00', recorded_at: '2026-12-03T08:00:00', balance_after: 20 },
      ],
    });
    renderPage(<StockPage />);

    expect(await screen.findByText('Toned milk 500 ml')).toBeInTheDocument();
    expect(api.getStock).toHaveBeenCalledWith('Bangalore');
    // Sorted by expiry: the 4.5 h batch comes before the 30 h one.
    const rows = screen.getAllByRole('row').slice(1);
    expect(rows[0]).toHaveTextContent('Toned milk');
    expect(rows[1]).toHaveTextContent('Paneer');
    expect(screen.getAllByText('Mismatch').length).toBe(1);

    fireEvent.click(rows[0]);
    expect(await screen.findByRole('dialog')).toBeInTheDocument();
    expect(await screen.findByText('−8')).toBeInTheDocument();
    expect(screen.getByText('+20')).toBeInTheDocument();
    expect(screen.getByText('manual_csv_upload')).toBeInTheDocument();
    expect(api.getStockMovements).toHaveBeenCalledWith(7);
  });

  it('explains how stock gets in when nothing is recorded', async () => {
    api.getStock.mockResolvedValue({ batches: [], summary: { batches: 0, units: 0, value: 0, expiring_24h: 0, out_of_sync: 0 } });
    renderPage(<StockPage />);
    expect(await screen.findByText(/No stock recorded in Bangalore/)).toBeInTheDocument();
    expect(screen.getByText('/api/v1/ingestion/inventory/batches')).toBeInTheDocument();
  });
});

describe('Evidence page', () => {
  beforeEach(() => vi.clearAllMocks());

  it('shows each committed report with its baseline and caveats', async () => {
    api.getEvidenceIndex.mockResolvedValue({ reports: [] });
    api.getDecisionImpact.mockResolvedValue({ completed_batches: 0 });
    api.getEvidenceReport.mockImplementation(async (name) => ({
      name, source_file: `docs/evaluation/${name}.json`, regenerate: 'python -m x', report: report(name),
    }));
    renderPage(<BenchmarksPage />);

    expect(await screen.findByText('No store has run Darkstori in production yet.')).toBeInTheDocument();
    // Forecast headline computed from the report: LightGBM 33.0% vs 7-day moving average 36.1%.
    await waitFor(() => expect(screen.getAllByText('33.0%').length).toBeGreaterThan(0));
    expect(screen.getAllByText('36.1%').length).toBeGreaterThan(0);
    expect(screen.getByText('Simulation')).toBeInTheDocument();
    expect(screen.getByText('Postgres load test')).toBeInTheDocument();
    // New sections read their own committed reports.
    expect(screen.getAllByText('−21.9%').length).toBeGreaterThan(0); // demand estimate, deviance
    expect(screen.getByText('Evaluating a policy before switching it on')).toBeInTheDocument();
    expect(screen.getByText(/wins 5 of 5 folds/)).toBeInTheDocument();
    expect(screen.getByText('Same markdown apply')).toBeInTheDocument();
    expect(screen.queryByText(/Algorithm timings/i)).not.toBeInTheDocument();
  });
});
