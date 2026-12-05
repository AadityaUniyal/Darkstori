import { describe, it, expect } from 'vitest';
import { render, screen } from '@testing-library/react';
import React from 'react';
import { PolicyExplanation } from '../components/DecisionQueue';
import { interval, points } from '../features/decisions/PolicyEvaluation';

describe('policy evaluation formatting', () => {
  it('shows reward shares as points of batch value with their interval', () => {
    expect(points(0.3405)).toBe('34.1');
    expect(points(null)).toBe('—');
    expect(interval({ estimate: 0.34, ci95: [0.3, 0.38] })).toBe('34.0 (30.0–38.0)');
    expect(interval({ estimate: 0.34, ci95: null })).toBe('34.0');
    expect(interval(null)).toBe('—');
  });

  it('tells the operator when a discount was drawn for exploration', () => {
    render(<PolicyExplanation item={{ policy: 'sigmoid', explored: true }} />);
    expect(screen.getByText(/drawn at random from the allowed range/)).toBeInTheDocument();
  });
});
