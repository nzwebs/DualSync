"""
DualSync Duplicate Finder Module
Detects duplicate files using a two-phase strategy:
  1. Group files by size (fast — no I/O beyond stat)
  2. For groups with more than one file, compute SHA-256 using
     streaming reads so that 100 GB files never exhaust RAM.

Runs in a background thread and reports progress via callbacks.
"""

import hashlib
import os
import threading
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple

from .logger import logger


HASH_CHUNK = 8 * 1024 * 1024   # 8 MB chunks for hashing


@dataclass
class DupFileEntry:
    abs_path: str
    rel_path: str     # relative to scan root (for display)
    size: int
    sha256: Optional[str] = None


@dataclass
class DuplicateGroup:
    size: int
    sha256: str
    files: List[DupFileEntry] = field(default_factory=list)


def _sha256_stream(path: str,
                   progress_cb: Optional[Callable[[int, int], None]] = None,
                   cancel: Optional[threading.Event] = None) -> Optional[str]:
    """Compute SHA-256 of a file using chunked reads. Returns None if cancelled/error."""
    h = hashlib.sha256()
    try:
        total = os.path.getsize(path)
        done  = 0
        with open(path, "rb") as fh:
            while True:
                if cancel and cancel.is_set():
                    return None
                chunk = fh.read(HASH_CHUNK)
                if not chunk:
                    break
                h.update(chunk)
                done += len(chunk)
                if progress_cb:
                    try:
                        progress_cb(done, total)
                    except Exception:
                        pass
        return h.hexdigest()
    except OSError as e:
        logger.error(f"Hash failed: {path}  [{e}]")
        return None


def _collect_files(roots: List[str]) -> List[Tuple[str, str, int]]:
    """
    Walk all roots and return (abs_path, rel_path, size) for every file.
    rel_path is relative to whichever root the file came from.
    """
    results = []
    for root in roots:
        root = os.path.normpath(root)
        for dirpath, _, filenames in os.walk(root, followlinks=False):
            for fn in filenames:
                full = os.path.join(dirpath, fn)
                try:
                    size = os.path.getsize(full)
                    rel  = os.path.relpath(full, root)
                    results.append((full, rel, size))
                except OSError:
                    pass
    return results


class DuplicateFinder:
    """
    Finds duplicate files within one or more folder trees.
    Thread-safe; runs work in a daemon thread.

    Callbacks (all called from the worker thread — use after_idle / queue in UI):
        progress_cb(phase: str, done: int, total: int, current_path: str)
        done_cb(groups: List[DuplicateGroup])
    """

    def __init__(self,
                 roots: List[str],
                 progress_cb: Optional[Callable[[str, int, int, str], None]] = None,
                 done_cb: Optional[Callable[[List[DuplicateGroup]], None]] = None,
                 min_size: int = 1):          # ignore files smaller than this
        self.roots       = roots
        self.progress_cb = progress_cb
        self.done_cb     = done_cb
        self.min_size    = min_size
        self._cancel     = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def cancel(self):
        self._cancel.set()

    def find_async(self):
        """Launch duplicate scan in a daemon thread."""
        self._cancel.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self):
        # ── Phase 1: collect files and group by size ──
        logger.info(f"Duplicate scan started in: {self.roots}")

        if self.progress_cb:
            self.progress_cb("Collecting files…", 0, 1, "")

        all_files = _collect_files(self.roots)
        logger.info(f"Found {len(all_files)} files total.")

        if self._cancel.is_set():
            return

        # Group by size
        by_size: Dict[int, List[Tuple[str, str]]] = {}
        for (abs_p, rel_p, size) in all_files:
            if size < self.min_size:
                continue
            by_size.setdefault(size, []).append((abs_p, rel_p))

        # Keep only sizes with ≥2 files
        candidate_sizes = {sz: paths for sz, paths in by_size.items() if len(paths) >= 2}
        candidate_files = [(abs_p, rel_p, sz)
                           for sz, paths in candidate_sizes.items()
                           for (abs_p, rel_p) in paths]

        logger.info(f"{len(candidate_files)} candidate files to hash.")

        # ── Phase 2: hash candidates ──
        hash_map: Dict[str, List[DupFileEntry]] = {}   # sha256 → entries
        total = len(candidate_files)

        for i, (abs_p, rel_p, sz) in enumerate(candidate_files):
            if self._cancel.is_set():
                return

            if self.progress_cb and i % 5 == 0:
                self.progress_cb("Hashing…", i, total, abs_p)

            digest = _sha256_stream(abs_p, cancel=self._cancel)
            if digest is None:
                continue

            entry = DupFileEntry(abs_path=abs_p, rel_path=rel_p, size=sz, sha256=digest)
            hash_map.setdefault(digest, []).append(entry)

        # ── Phase 3: build groups ──
        groups: List[DuplicateGroup] = []
        for digest, entries in hash_map.items():
            if len(entries) >= 2:
                grp = DuplicateGroup(
                    size=entries[0].size,
                    sha256=digest,
                    files=entries,
                )
                groups.append(grp)

        # Sort: largest duplicates first (most wasted space)
        groups.sort(key=lambda g: g.size * (len(g.files) - 1), reverse=True)

        logger.info(f"Duplicate scan complete. {len(groups)} duplicate groups found.")

        if self.progress_cb:
            self.progress_cb("Done", total, total, "")

        if self.done_cb:
            self.done_cb(groups)
