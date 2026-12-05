import { describe, it, expect } from 'vitest';
import { render, screen } from '@testing-library/react';
import React from 'react';
import { PolicyExplanation } from '../components/DecisionQueue';

const model = {
  assumptions: {
    demand_units_per_hour_full_price: 0.5, sale_intervals: 6, censored_intervals: 2, pooled_stores: 1,
    history_hours: 48, time_of_day_profile: true, elasticity: 1.5,
  },
  expected: {
    dp: { expected_net_inr: 820.5, expected_leftover_units: 1.2 },
    sigmoid: { expected_net_inr: 610, expected_leftover_units: 0.4 },
    no_markdown: { expected_net_inr: 180, expected_leftover_units: 17.9 },
  },
  caveat: 'Model estimate under the stated assumptions, not a forecast of this batch’s result.',
};

describe('PolicyExplanation', () => {
  it('names the active policy, the shadow suggestion and the assumptions behind the estimate', () => {
    render(<PolicyExplanation item={{ policy: 'dp', shadow: { policy: 'sigmoid', discount_pct: 71 }, model }} />);
    expect(screen.getByText('Inventory-aware plan')).toBeInTheDocument();
    expect(screen.getByText(/Freshness rule would suggest 71% off/)).toBeInTheDocument();
    expect(screen.getByText(/17.9 units left/)).toBeInTheDocument();
    expect(screen.getByText(/6 sales reports over 48 h; 2 ended sold out, so counted as at least that; pooled with 1 other store/)).toBeInTheDocument();
  });

  it('says why a plan store fell back to the freshness rule and shows no estimate', () => {
    render(<PolicyExplanation item={{ policy: 'sigmoid', fallback_reason: 'No recorded sales for this product at this or any other store', shadow: null, model: null }} />);
    expect(screen.getByText('Freshness rule')).toBeInTheDocument();
    expect(screen.getByText(/fell back to the freshness rule: No recorded sales/)).toBeInTheDocument();
    expect(screen.queryByText(/Model estimate/)).not.toBeInTheDocument();
  });
});
