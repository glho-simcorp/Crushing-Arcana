"""
In-memory cache for one run of the terminal.

Everything the terminal calculates or fetches is kept here, so asking for it
again is instant: the model data of a model and date, the analysis of a
portfolio, a performance history. It lives in the memory of the server
process only. Nothing is written to disk, and everything is dropped when the
server stops or clear is called.
"""

import threading
import time
from collections import OrderedDict

# most entries kept per namespace, the least recently used go first
DEFAULT_LIMITS = {'model': 6, 'analysis': 300, 'history': 200}


class SessionCache:
    """Thread safe least recently used cache with a namespace per kind"""

    def __init__(self, limits=None):
        """
        :param limits: dict of namespace -> most entries kept, default
                    DEFAULT_LIMITS. Other namespaces keep 100
        """

        self._limits = dict(DEFAULT_LIMITS, **(limits or {}))
        self._buckets = {}
        self._lock = threading.RLock()
        self._key_locks = {}
        self._hits = 0
        self._misses = 0
        self._saved = 0.0

    def get(self, namespace, key, compute):
        """
        Returns (value, info), computing the value the first time only.
            info is a dict with 'cached', and 'seconds', which is the time
            the value took to compute. Two threads asking for the same key
            at once share one computation

        :param namespace: kind of entry, e.g. 'analysis'
        :param key: hashable key of the entry
        :param compute: function of no arguments returning the value
        """

        found = self._lookup(namespace, key)
        if found is not None:
            return found

        with self._lock:
            key_lock = self._key_locks.setdefault((namespace, key),
                                                  threading.Lock())

        with key_lock:
            found = self._lookup(namespace, key)
            if found is not None:
                return found

            started = time.time()
            value = compute()
            seconds = time.time() - started

            with self._lock:
                bucket = self._buckets.setdefault(namespace, OrderedDict())
                bucket[key] = {'value': value, 'seconds': seconds,
                               'hits': 0, 'created': time.time()}
                limit = self._limits.get(namespace, 100)
                while len(bucket) > limit:
                    bucket.popitem(last=False)
                self._misses += 1
                self._key_locks.pop((namespace, key), None)

        return value, {'cached': False, 'seconds': seconds}

    def _lookup(self, namespace, key):
        """Returns (value, info) of a cached entry, or None"""

        with self._lock:
            bucket = self._buckets.get(namespace)
            if bucket is None or key not in bucket:
                return None

            bucket.move_to_end(key)
            entry = bucket[key]
            entry['hits'] += 1
            self._hits += 1
            self._saved += entry['seconds']

            return entry['value'], {'cached': True,
                                    'seconds': entry['seconds']}

    def peek(self, namespace, key):
        """Returns the cached value or None, without counting a hit"""

        with self._lock:
            entry = self._buckets.get(namespace, {}).get(key)
            return None if entry is None else entry['value']

    def put(self, namespace, key, value):
        """Stores a value that was computed elsewhere"""

        self.get(namespace, key, lambda: value)

    def clear(self, namespace=None):
        """
        Drops every entry, or those of one namespace

        :param namespace: namespace to drop, default all of them
        """

        with self._lock:
            if namespace is None:
                self._buckets.clear()
            else:
                self._buckets.pop(namespace, None)

    def stats(self):
        """Returns dict of entry counts per namespace and hit statistics"""

        with self._lock:
            return {'entries': {ns: len(bucket)
                                for ns, bucket in self._buckets.items()},
                    'hits': self._hits,
                    'misses': self._misses,
                    'seconds_saved': round(self._saved, 1)}
