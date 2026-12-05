"""Utility functions."""

import functools
import inspect
import sys
import time
from collections.abc import Callable


def memoize(func: Callable) -> Callable:
    """Quick memoize decorator for class instance methods.

    Results are cached per method, keyed on the call's arguments matched to the method's parameters (defaults
    filled in), so `search("x", 5)`, `search("x", results=5)` and `search("x", 5, False)` share one entry. Each
    method keeps at most `cache_size` results; when it's full, the least recently used result is dropped.

    Note:
        This assumes that the class of the memoized methods has a `memoized` dict and a `config` with
        `use_cache`, `refresh_interval` and `cache_size` settings.
    """
    signature = inspect.signature(func)
    name = getattr(func, "__name__", repr(func))  # the cache's key for this method

    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        """Wrap it up and store info in a cache."""
        obj = args[0]
        if obj.config.use_cache is False:
            return func(*args, **kwargs)

        try:
            bound = signature.bind(*args, **kwargs)
        except TypeError:
            return func(*args, **kwargs)  # not a valid call: let the method raise its usual error
        bound.apply_defaults()
        key = tuple(list(bound.arguments.items())[1:])  # (name, value) pairs, without self
        try:
            hash(key)
        except TypeError:
            return func(*args, **kwargs)  # an argument can't be part of a key; don't cache this call

        cache = obj.memoized.setdefault(name, {})
        refresh = obj.config.refresh_interval
        entry = cache.get(key)
        if entry is None or (refresh is not None and time.time() - entry[0] > refresh):
            entry = (time.time(), func(*args, **kwargs))  # if this raises, the cache is left as it was
        cache.pop(key, None)
        cache[key] = entry  # (re-)inserting marks it as the most recently used
        trim_cache(cache, obj.config.cache_size)
        return entry[1]

    return wrapper


def trim_cache(cache: dict, limit: int | None) -> None:
    """Drop the least recently used entries until `cache` holds at most `limit`; `None` means no limit.

    Entries are kept in use order, oldest first: a cache hit moves its entry to the end.
    """
    if limit is None:
        return
    while len(cache) > limit:
        del cache[next(iter(cache))]


def str_or_unicode(text: str) -> str:
    """Return text that is safe to print on the current stdout; unencodable characters are escaped."""
    encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
    try:
        return text.encode(encoding, errors="backslashreplace").decode(encoding)
    except LookupError:  # unknown codec name
        return text


def is_relative_url(url: str) -> bool | None:
    """Simple method to determine if a url is relative or absolute."""
    return url.find("://") <= 0 and not url.startswith("//") if not url.startswith("#") else None
