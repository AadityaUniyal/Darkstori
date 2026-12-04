import { create } from 'zustand';

/**
 * Whether the API looks asleep. The backend runs on a host that idles out, so
 * the first request after a quiet spell can take most of a minute. The axios
 * client in services/api.js sets `waking` when a request has been pending a
 * few seconds or failed without reaching the app, and clears it on the next
 * successful response. `retrying` is true while it is retrying a request.
 */
export const useServerStatus = create((set) => ({
  waking: false,
  retrying: false,
  since: null,
  markWaking: (retrying = false) => set((state) => ({
    waking: true,
    retrying: state.retrying || retrying,
    since: state.since ?? Date.now(),
  })),
  markAwake: () => set({ waking: false, retrying: false, since: null }),
}));
