"""
DualSync File Comparison Module
Recursively scans two folder trees and classifies every file as:
  - NEW_LEFT   : exists only on the left
  - NEW_RIGHT  : exists only on the right
  - UPDATED_LEFT  : both exist, left is newer/different
  - UPDATED_RIGHT : both exist, right is newer/different
  - CONFLICT   : both sides changed since a common baseline (size+mtime differ)
  - IDENTICAL  : same size and modification time — no action needed

The scan runs in a background thread and reports progress via a callback.
"""

import os
import threading
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, Dict, List, Optional, Tuple

from .logger import logger


class SyncStatus(Enum):
    NEW_LEFT       = "new_left"       # only on left  → copy left→right
    NEW_RIGHT      = "new_right"      # only on right → copy right→left
    UPDATED_LEFT   = "updated_left"   # left newer    → copy left→right
    UPDATED_RIGHT  = "updated_right"  # right newer   → copy right→left
    CONFLICT       = "conflict"       # both changed
    IDENTICAL      = "identical"      # no action needed
    DELETED_LEFT   = "deleted_left"   # user wants to delete from left
    DELETED_RIGHT  = "deleted_right"  # user wants to delete from right


# Human-readable reason strings
STATUS_REASON: Dict[SyncStatus, str] = {
    SyncStatus.NEW_LEFT:      "New file (left only)",
    SyncStatus.NEW_RIGHT:     "New file (right only)",
    SyncStatus.UPDATED_LEFT:  "Updated (left is newer)",
    SyncStatus.UPDATED_RIGHT: "Updated (right is newer)",
    SyncStatus.CONFLICT:      "Conflict (both sides changed)",
    SyncStatus.IDENTICAL:     "Identical",
    SyncStatus.DELETED_LEFT:  "Pending deletion (left)",
    SyncStatus.DELETED_RIGHT: "Pending deletion (right)",
}

# Default proposed sync direction per status
DEFAULT_DIRECTION: Dict[SyncStatus, Optional[str]] = {
    SyncStatus.NEW_LEFT:      "left→right",
    SyncStatus.NEW_RIGHT:     "right→left",
    SyncStatus.UPDATED_LEFT:  "left→right",
    SyncStatus.UPDATED_RIGHT: "right→left",
    SyncStatus.CONFLICT:      None,          # user must decide
    SyncStatus.IDENTICAL:     None,
    SyncStatus.DELETED_LEFT:  "delete_left",
    SyncStatus.DELETED_RIGHT: "delete_right",
}


@dataclass
class FileEntry:
    """Metadata for a single file scanned from one side."""
    rel_path: str         # relative path from the root folder
    abs_path: str         # absolute path on disk
    size: int             # bytes
    mtime: float          # modification time (epoch seconds)
    is_dir: bool = False


@dataclass
class CompareResult:
    """A single diff item in the comparison output."""
    rel_path: str
    status: SyncStatus
    left_entry:  Optional[FileEntry] = None
    right_entry: Optional[FileEntry] = None
    direction: Optional[str] = None          # may be overridden by user
    user_override: bool = False              # True if user changed default
    skip: bool = False                       # user chose to skip this item

    @property
    def reason(self) -> str:
        return STATUS_REASON.get(self.status, "Unknown")

    @property
    def size(self) -> int:
        """Return file size from whichever side has the file."""
        if self.left_entry:
            return self.left_entry.size
        if self.right_entry:
            return self.right_entry.size
        return 0

    def set_default_direction(self):
        self.direction = DEFAULT_DIRECTION.get(self.status)


def _scan_folder(root: str) -> Dict[str, FileEntry]:
    """
    Walk a folder tree and return a dict mapping relative paths to FileEntry.
    Skips files/dirs that cannot be accessed.
    """
    entries: Dict[str, FileEntry] = {}
    root = os.path.normpath(root)

    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        # Yield directories themselves so missing subdirs are detected
        for dn in list(dirnames):
            full = os.path.join(dirpath, dn)
            try:
                stat = os.stat(full)
                rel = os.path.relpath(full, root)
                entries[rel] = FileEntry(
                    rel_path=rel,
                    abs_path=full,
                    size=0,
                    mtime=stat.st_mtime,
                    is_dir=True,
                )
            except OSError as e:
                logger.warn(f"Cannot stat dir {full}: {e}")
                dirnames.remove(dn)   # don't descend into inaccessible dirs

        for fn in filenames:
            full = os.path.join(dirpath, fn)
            try:
                stat = os.stat(full)
                rel = os.path.relpath(full, root)
                entries[rel] = FileEntry(
                    rel_path=rel,
                    abs_path=full,
                    size=stat.st_size,
                    mtime=stat.st_mtime,
                    is_dir=False,
                )
            except OSError as e:
                logger.warn(f"Cannot stat file {full}: {e}")

    return entries


# Tolerance: treat timestamps within 2 s as identical (FAT32 / cross-OS clocks)
MTIME_TOLERANCE = 2.0


def _classify(rel: str,
              left: Optional[FileEntry],
              right: Optional[FileEntry]) -> CompareResult:
    """Compare one path that exists on at least one side."""

    if left and not right:
        status = SyncStatus.NEW_LEFT
    elif right and not left:
        status = SyncStatus.NEW_RIGHT
    else:
        # Both exist — compare size and mtime
        size_diff  = left.size  != right.size
        mtime_diff = abs(left.mtime - right.mtime) > MTIME_TOLERANCE

        if not size_diff and not mtime_diff:
            status = SyncStatus.IDENTICAL
        elif size_diff or mtime_diff:
            if left.mtime > right.mtime + MTIME_TOLERANCE:
                status = SyncStatus.UPDATED_LEFT
            elif right.mtime > left.mtime + MTIME_TOLERANCE:
                status = SyncStatus.UPDATED_RIGHT
            else:
                # Same mtime but different size → conflict
                status = SyncStatus.CONFLICT
        else:
            status = SyncStatus.IDENTICAL

    result = CompareResult(
        rel_path=rel,
        status=status,
        left_entry=left,
        right_entry=right,
    )
    result.set_default_direction()
    return result


class FolderComparator:
    """
    Manages the recursive comparison of two folder trees.
    Designed to run in a background thread.
    """

    def __init__(self,
                 left_root: str,
                 right_root: str,
                 progress_cb: Optional[Callable[[int, int, str], None]] = None,
                 done_cb: Optional[Callable[[List[CompareResult]], None]] = None):
        """
        progress_cb(scanned, total, current_path) — called periodically
        done_cb(results)                           — called when finished
        """
        self.left_root  = os.path.normpath(left_root)
        self.right_root = os.path.normpath(right_root)
        self.progress_cb = progress_cb
        self.done_cb = done_cb
        self._cancel = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def cancel(self):
        self._cancel.set()

    def compare_async(self):
        """Launch comparison in a daemon thread."""
        self._cancel.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self):
        logger.info(f"Starting comparison: {self.left_root}  ↔  {self.right_root}")

        # Phase 1: scan both sides
        if self.progress_cb:
            self.progress_cb(0, 1, "Scanning left folder…")
        left_map  = _scan_folder(self.left_root)

        if self._cancel.is_set():
            return

        if self.progress_cb:
            self.progress_cb(0, 1, "Scanning right folder…")
        right_map = _scan_folder(self.right_root)

        if self._cancel.is_set():
            return

        logger.info(f"Left:  {len(left_map)} entries")
        logger.info(f"Right: {len(right_map)} entries")

        # Phase 2: classify
        all_keys = set(left_map) | set(right_map)
        total    = len(all_keys)
        results: List[CompareResult] = []

        for i, rel in enumerate(sorted(all_keys)):
            if self._cancel.is_set():
                return
            if self.progress_cb and i % 50 == 0:
                self.progress_cb(i, total, rel)

            left_entry  = left_map.get(rel)
            right_entry = right_map.get(rel)

            # Skip directory entries from the diff list (folders are created automatically)
            if (left_entry and left_entry.is_dir) or (right_entry and right_entry.is_dir):
                continue

            result = _classify(rel, left_entry, right_entry)
            if result.status != SyncStatus.IDENTICAL:
                results.append(result)

        logger.info(f"Comparison complete. {len(results)} differences found.")

        if self.progress_cb:
            self.progress_cb(total, total, "Done")

        if self.done_cb:
            self.done_cb(results)
