import { useAuth } from '../context/AuthContext';
import { useSocket } from '../hooks/useSocket';

function SocketConnection() {
  useSocket();
  return null;
}

/**
 * The realtime server only accepts authenticated connections and joins each
 * one to its organization's room, so connect after sign-in and reconnect
 * (via the key) when the signed-in identity changes.
 */
export default function LiveSocketListener() {
  const { isAuthenticated, user } = useAuth();
  if (!isAuthenticated) return null;
  return <SocketConnection key={user?.id ?? user?.email ?? 'session'} />;
}
