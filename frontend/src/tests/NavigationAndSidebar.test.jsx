import { describe, it, expect } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import Sidebar from '../components/Sidebar';
import Navbar from '../components/Navbar';
import { NAV_ITEMS } from '../components/navigation';
import { CityProvider } from '../context/CityContext';
import { AuthProvider } from '../context/AuthContext';

function renderWithProviders(ui) {
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter>
        <AuthProvider>
          <CityProvider>{ui}</CityProvider>
        </AuthProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('Navigation and Sidebar', () => {
  it('links every page in workflow order, starting with the markdown queue', () => {
    renderWithProviders(<Sidebar />);

    expect(NAV_ITEMS[0].path).toBe('/decisions');
    for (const item of NAV_ITEMS) {
      expect(screen.getAllByText(item.label).length).toBeGreaterThan(0);
    }
    // Mock-only pages (directory, NOC, holodeck) were removed; their links must not return.
    expect(screen.queryByText('Pan-India Geo-Directory')).not.toBeInTheDocument();
    expect(screen.queryByText('Metro NOC & Pod Mesh')).not.toBeInTheDocument();
  });

  it('orders the evening: tonight’s queue, then stock, then evidence', () => {
    expect(NAV_ITEMS.map((item) => item.path)).toEqual(['/decisions', '/stock', '/benchmarks']);
    expect(NAV_ITEMS.map((item) => item.label)).toEqual(['Markdown queue', 'Stock', 'Evidence']);
  });

  it('marks no page as sample data: every remaining page reads recorded data', () => {
    renderWithProviders(<Sidebar />);

    expect(NAV_ITEMS.length).toBeGreaterThan(0);
    for (const item of NAV_ITEMS) {
      expect(item.data).not.toBe('sample');
    }
    expect(screen.queryByText('Sample')).not.toBeInTheDocument();
  });

  it('renders the Navbar brand', () => {
    renderWithProviders(<Navbar />);

    expect(screen.getAllByLabelText('Darkstori').length).toBeGreaterThan(0);
  });
});
