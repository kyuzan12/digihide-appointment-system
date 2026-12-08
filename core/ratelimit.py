from django.core.cache import cache


def too_many(key, limit, window):
    """Count one attempt for `key`; return True if the limit within `window` seconds has been exceeded.
    Uses Django's cache (per-process by default; switch CACHES to the database/Redis for multi-worker accuracy)."""
    cache.add(key, 0, timeout=window)
    try:
        count = cache.incr(key)
    except ValueError:
        cache.set(key, 1, timeout=window)
        count = 1
    return count > limit
