import asyncio
import logging
from typing import Any, Dict, Optional
try:
    import redis.asyncio as redis
except ImportError:
    redis = None
from backend.core.config import settings

logger = logging.getLogger(__name__)

# Compare-and-delete: release a lock only if this caller still owns it.
_DELETE_IF_EQUAL = "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) else return 0 end"

class FeatureCache:
    """Redis-backed feature caching layer with local dictionary fallback."""
    
    def __init__(self):
        self.redis_client = None
        self._local_cache: Dict[str, Dict[str, Any]] = {}
        self._is_connected = False

    @property
    def redis(self):
        return self.redis_client
        
    async def init(self):
        """Initialize the Redis connection."""
        try:
            # For remote Redis (like Upstash rediss://), allow sufficient TLS handshake timeout
            is_remote = not ("localhost" in settings.REDIS_URL or "127.0.0.1" in settings.REDIS_URL)
            connect_timeout = 3.0 if is_remote else 0.5
            socket_timeout = 2.0 if is_remote else 0.5

            self.redis_client = redis.from_url(
                settings.REDIS_URL, 
                encoding="utf-8", 
                decode_responses=True,
                socket_connect_timeout=connect_timeout,
                socket_timeout=socket_timeout,
            )
            # Ping to verify connection
            await self.redis_client.ping()
            self._is_connected = True
            safe_url = settings.REDIS_URL.split('@')[-1] if '@' in settings.REDIS_URL else settings.REDIS_URL
            logger.info(f"Connected to Redis at {safe_url}")
        except Exception as e:
            logger.warning(f"Failed to connect to Redis. Falling back to local dict cache. Error: {e}")
            self._is_connected = False
            self.redis_client = None
            
        return self

    async def close(self):
        """Close the Redis connection safely without blocking shutdown."""
        if self.redis_client:
            try:
                close_fn = getattr(self.redis_client, "aclose", None) or getattr(self.redis_client, "close")
                await asyncio.wait_for(close_fn(), timeout=1.5)
            except Exception as e:
                logger.debug(f"Redis close timeout or ignore: {e}")
            finally:
                self.redis_client = None
                self._is_connected = False
            
    async def get(self, key: str) -> Optional[str]:
        """Get value from cache."""
        if self._is_connected and self.redis_client:
            try:
                return await self.redis_client.get(key)
            except Exception as e:
                logger.error(f"Redis get error: {e}")
                # Fall through to local cache if Redis fails
                
        # Local fallback
        import time
        if key in self._local_cache:
            entry = self._local_cache[key]
            if entry["expire_at"] is None or entry["expire_at"] > time.time():
                return entry["value"]
            else:
                del self._local_cache[key]
        return None

    async def set(self, key: str, value: str, ttl: Optional[int] = None) -> None:
        """Set value in cache with optional TTL in seconds."""
        if self._is_connected and self.redis_client:
            try:
                await self.redis_client.set(key, value, ex=ttl)
                return
            except Exception as e:
                logger.error(f"Redis set error: {e}")
                # Fall through to local cache if Redis fails
                
        # Local fallback
        import time
        expire_at = time.time() + ttl if ttl else None
        self._local_cache[key] = {
            "value": value,
            "expire_at": expire_at
        }

    async def set_nx(self, key: str, value: str, ttl: int) -> bool:
        """Set ``key`` only if it does not exist; True if this call set it.

        One atomic ``SET key value NX EX ttl`` on Redis, so exactly one of any
        number of concurrent callers, across processes and machines, wins. The
        in-process fallback is atomic within one event loop (no await between
        the check and the write) but is per-process: without Redis, workers do
        not see each other's keys.
        """
        if self._is_connected and self.redis_client:
            try:
                return bool(await self.redis_client.set(key, value, nx=True, ex=ttl))
            except Exception as e:
                logger.error(f"Redis set_nx error: {e}")
        import time
        entry = self._local_cache.get(key)
        if entry is not None and (entry["expire_at"] is None or entry["expire_at"] > time.time()):
            return False
        self._local_cache[key] = {"value": value, "expire_at": time.time() + ttl}
        return True

    async def delete_if(self, key: str, value: str) -> bool:
        """Delete ``key`` only if it still holds ``value`` (a lock its owner releases)."""
        if self._is_connected and self.redis_client:
            try:
                return bool(await self.redis_client.eval(_DELETE_IF_EQUAL, 1, key, value))
            except Exception as e:
                logger.error(f"Redis delete_if error: {e}")
        entry = self._local_cache.get(key)
        if entry is not None and entry["value"] == value:
            del self._local_cache[key]
            return True
        return False

    @property
    def shared(self) -> bool:
        """True when keys are shared across processes (Redis connected)."""
        return bool(self._is_connected and self.redis_client)

    async def delete(self, key: str) -> None:
        """Delete key from cache."""
        if self._is_connected and self.redis_client:
            try:
                await self.redis_client.delete(key)
            except Exception as e:
                logger.error(f"Redis delete error: {e}")
        self._local_cache.pop(key, None)

# Global cache instance
cache = FeatureCache()


def cached_json(key_prefix: str, ttl: int = 30):
    """Decorator to cache async function results as JSON with given TTL in seconds."""
    import json
    from functools import wraps

    def decorator(func):
        @wraps(func)
        async def wrapper(*args, **kwargs):
            # Build cache key from prefix and stringified kwargs
            sorted_kwargs = sorted([(k, str(v)) for k, v in kwargs.items() if k not in ("db", "payload", "request")])
            args_repr = "_".join(str(a) for a in args if not hasattr(a, "execute"))
            cache_key = f"api_cache:{key_prefix}:{args_repr}:{sorted_kwargs}"
            
            try:
                cached_data = await cache.get(cache_key)
                if cached_data:
                    return json.loads(cached_data)
            except Exception as e:
                logger.debug(f"Cache get error for {cache_key}: {e}")

            result = await func(*args, **kwargs)

            try:
                if result is not None:
                    await cache.set(cache_key, json.dumps(result, default=str), ttl=ttl)
            except Exception as e:
                logger.debug(f"Cache set error for {cache_key}: {e}")

            return result
        return wrapper
    return decorator
