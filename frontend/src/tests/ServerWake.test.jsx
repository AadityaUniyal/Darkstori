import { describe, it, expect, afterEach } from 'vitest';
import { render, screen, act } from '@testing-library/react';
import React from 'react';
import ServerWakeNotice from '../components/ServerWakeNotice';
import { useServerStatus } from '../stores/serverStatusStore';
import { isWakeFailure } from '../services/api';

describe('Server waking notice', () => {
  afterEach(() => act(() => useServerStatus.getState().markAwake()));

  it('treats unreachable or gateway errors as a sleeping server, not app errors', () => {
    expect(isWakeFailure({ code: 'ERR_NETWORK' })).toBe(true);
    expect(isWakeFailure({ code: 'ECONNABORTED' })).toBe(true);
    expect(isWakeFailure({ response: { status: 502 } })).toBe(true);
    expect(isWakeFailure({ response: { status: 404 } })).toBe(false);
    expect(isWakeFailure({ response: { status: 401 } })).toBe(false);
    expect(isWakeFailure({ code: 'ERR_CANCELED' })).toBe(false);
  });

  it('appears while waking and disappears once a request succeeds', () => {
    render(<ServerWakeNotice placement="inline" />);
    expect(screen.queryByText('Server waking up')).not.toBeInTheDocument();
    act(() => useServerStatus.getState().markWaking(true));
    expect(screen.getByText('Server waking up')).toBeInTheDocument();
    expect(screen.getByText(/Retrying automatically/)).toBeInTheDocument();
    act(() => useServerStatus.getState().markAwake());
    expect(screen.queryByText('Server waking up')).not.toBeInTheDocument();
  });
});
