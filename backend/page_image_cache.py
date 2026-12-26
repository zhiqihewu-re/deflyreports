"""One event loop per review. Lookups and fills never yield to another role."""

import hashlib
import os
import sys
from time import perf_counter

from .v4_images import JPEG_QUALITY, PAGE_SIZE


class SourceChanged(Exception):
    pass


def fingerprint(path):
    st = path.stat()
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


class Originals:
    def __init__(self, paths, hashes):
        self.hashes = dict(zip(paths, hashes, strict=True))
        self.changed = False
        self.stats = {"verifySeconds": 0.0}
        try:
            self.baseline = {p: fingerprint(p) for p in paths}
        except OSError as exc:
            raise SourceChanged("原件发生变化") from exc
        self.check(paths)

    def check(self, verify=()):
        start = perf_counter()
        try:
            if self.changed:
                raise SourceChanged("原件发生变化")
            for path in set(verify):
                with path.open("rb") as src:
                    if (
                        hashlib.file_digest(src, "sha256").hexdigest()
                        != self.hashes[path]
                    ):
                        raise SourceChanged("原件发生变化")
            if any(fingerprint(p) != st for p, st in self.baseline.items()):
                raise SourceChanged("原件发生变化")
        except (OSError, SourceChanged) as exc:
            self.changed = True
            raise SourceChanged("原件发生变化") from exc
        finally:
            self.stats["verifySeconds"] += perf_counter() - start


class PageImages:
    def __init__(self, originals, general_only):
        self.originals = originals
        try:
            mib = int(os.getenv("METRA_PAGE_CACHE_MIB", "16"))
        except ValueError:
            mib = 0
        self.limit = max(0, mib) * 2**20 if originals and not general_only else 0
        self.entries = {}
        self.used = 0
        self.stats = {
            "hits": 0,
            "misses": 0,
            "skipped": 0,
            "peakBytes": 0,
            "crops": 0,
            "renders": 0,
        }
        if originals:
            self.stats["source"] = originals.stats

    def close(self):
        self.entries.clear()
        self.used = self.limit = 0

    def get(self, path, page, clip, generate):
        if path.suffix.lower() != ".pdf":
            return generate()
        if not self.limit or clip is not None:
            self.stats["crops"] += int(clip is not None)
            self.stats["renders"] += 1
            return generate()
        key = (self.originals.hashes[path], page, PAGE_SIZE, JPEG_QUALITY)
        if key in self.entries:
            self.stats["hits"] += 1
            return self.entries[key]
        self.stats["misses"] += 1
        self.stats["renders"] += 1
        result = generate()
        # Charge for the string, tuple objects, integers and dictionary slots.
        charge = sys.getsizeof(result[0]) + 768
        if len(self.entries) < 512 and self.used + charge <= self.limit:
            self.entries[key] = result
            self.used += charge
            self.stats["peakBytes"] = self.used
        else:
            self.stats["skipped"] += 1
        return result
