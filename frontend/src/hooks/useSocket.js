import { useEffect, useRef } from 'react';
import { io } from 'socket.io-client';
import { useSocketStore } from '../stores/socketStore';
import { toast } from 'sonner';

export function useSocket() {
  const socketRef = useRef(null);
  const { setConnectionStatus, addNotification } = useSocketStore();

  useEffect(() => {
    // Only connect where a realtime server is known to exist (local dev or an
    // explicit VITE_WS_URL). Otherwise say so instead of claiming "connected".
    const wsUrl = import.meta.env.VITE_WS_URL;
    if (!wsUrl && window.location.hostname !== 'localhost') {
      setConnectionStatus('disconnected');
      return;
    }

    // The server refuses anonymous connections and scopes rooms to the
    // token's organization, so there is nothing to connect to without one.
    const token = localStorage.getItem('auth_token');
    if (!token) {
      setConnectionStatus('disconnected');
      return;
    }

    const connectUrl = wsUrl || 'http://localhost:8000';
    const socket = io(connectUrl, {
      path: '/socket.io',
      // Sent in the handshake body, never the URL (URLs end up in logs).
      auth: (cb) => cb({ token: localStorage.getItem('auth_token') }),
      transports: ['websocket', 'polling'],
      reconnection: true,
      reconnectionAttempts: 3,
      reconnectionDelay: 1500,
      timeout: 8000,
    });

    socketRef.current = socket;

    socket.on('connect', () => {
      setConnectionStatus('connected');
    });

    socket.on('disconnect', () => {
      setConnectionStatus('disconnected');
    });

    socket.on('reconnect_attempt', () => {
      setConnectionStatus('reconnecting');
    });

    socket.on('reconnect_failed', () => {
      setConnectionStatus('polling');
    });

    socket.on('reconnect', () => {
      setConnectionStatus('connected');
      toast.success('Real-time connection restored');
    });

    // Row changes the server pushes for this workspace (see backend/database/realtime_listener.py)
    socket.on('db_event', (data) => {
      const message = data.message || (data.data && data.data.message);
      if (message) {
        toast(message);
        addNotification({ type: data.type || 'info', message });
      }
    });

    // Heartbeat
    socket.on('heartbeat', () => {
      // Server is alive
    });

    return () => {
      socket.disconnect();
      socketRef.current = null;
    };
  }, [setConnectionStatus, addNotification]);

  return socketRef;
}
