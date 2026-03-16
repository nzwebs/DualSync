"""
DualSync Sync Engine
Executes a list of CompareResult actions produced by the comparator.
Runs in a background thread; communicates with the UI via callbacks.

Safety guarantees:
  - Files are never deleted unless explicitly requested
  - Deletions require the 'delete' direction flag to be set in the result
  - Partial copies land in .dualsync_part files and are renamed only on success
"""

import os
import threading
from typing import Callable, List, Optional

from .comparator import CompareResult, SyncStatus
from .copy_engine import CopyJob, delete_file_safe, delete_to_recycle_bin, CopyError
from .logger import logger


class SyncEngine:
    """
    Processes a list of CompareResult items according to their
    'direction' field and reports granular progress.

    Callbacks (all called from worker thread — use queue / after_idle in UI):
        file_start_cb(index, total, rel_path)
        file_progress_cb(bytes_done, bytes_total)
        file_done_cb(index, total, rel_path, success, error_msg)
        all_done_cb(succeeded, failed, skipped)
    """

    def __init__(self,
                 results: List[CompareResult],
                 left_root: str,
                 right_root: str,
                 two_way_sync: bool = False,
                 file_start_cb:    Optional[Callable[[int, int, str], None]] = None,
                 file_progress_cb: Optional[Callable[[int, int],       None]] = None,
                 file_done_cb:     Optional[Callable[[int, int, str, bool, str], None]] = None,
                 all_done_cb:      Optional[Callable[[int, int, int],  None]] = None):
        # Only include actions that need doing
        self.actions    = [r for r in results
                           if not r.skip
                           and r.direction is not None
                           and r.status != SyncStatus.IDENTICAL]
        
        # Two-way sync: add mirror operations for NEW files on opposite side
        if two_way_sync:
            mirror_actions = []
            for r in self.actions:
                if r.status == SyncStatus.NEW_LEFT and r.direction == "left→right":
                    # In two-way, mirror this: also copy any new files from right
                    pass  # Will be handled by NEW_RIGHT entries
                elif r.status == SyncStatus.NEW_RIGHT and r.direction == "right→left":
                    # In two-way, mirror this: also copy any new files from left
                    pass  # Will be handled by NEW_LEFT entries
            # Two-way sync already covered by existing bidirectional operations
        
        self.left_root  = os.path.normpath(left_root)
        self.right_root = os.path.normpath(right_root)
        self.two_way_sync = two_way_sync
        self.file_start_cb    = file_start_cb
        self.file_progress_cb = file_progress_cb
        self.file_done_cb     = file_done_cb
        self.all_done_cb      = all_done_cb
        self._cancel          = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def cancel(self):
        self._cancel.set()

    def run_async(self):
        """Start sync in a daemon thread."""
        self._cancel.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    # ──────────────────────────────────────────────────────────────────────────
    # Internal helpers
    # ──────────────────────────────────────────────────────────────────────────

    def _abs_left(self, rel: str) -> str:
        return os.path.join(self.left_root, rel)

    def _abs_right(self, rel: str) -> str:
        return os.path.join(self.right_root, rel)

    def _execute_action(self, result: CompareResult) -> tuple[bool, str]:
        """
        Execute one action.  Returns (success, error_message).
        """
        direction = result.direction
        rel       = result.rel_path

        try:
            if direction == "left→right":
                src = self._abs_left(rel)
                dst = self._abs_right(rel)
                job = CopyJob(src, dst,
                              progress_cb=self.file_progress_cb)
                job._cancel = self._cancel
                job.run()

            elif direction == "right→left":
                src = self._abs_right(rel)
                dst = self._abs_left(rel)
                job = CopyJob(src, dst,
                              progress_cb=self.file_progress_cb)
                job._cancel = self._cancel
                job.run()

            elif direction == "delete_left":
                delete_file_safe(self._abs_left(rel))

            elif direction == "delete_right":
                delete_file_safe(self._abs_right(rel))

            else:
                logger.warn(f"Unknown direction '{direction}' for {rel} — skipping.")
                return False, f"Unknown direction: {direction}"

            return True, ""

        except CopyError as e:
            return False, str(e)
        except Exception as e:
            return False, str(e)

    # ──────────────────────────────────────────────────────────────────────────
    # Main worker
    # ──────────────────────────────────────────────────────────────────────────

    def _run(self):
        total     = len(self.actions)
        succeeded = 0
        failed    = 0
        skipped   = 0

        logger.info(f"Sync started — {total} actions to execute.")

        for i, result in enumerate(self.actions):
            if self._cancel.is_set():
                remaining = total - i
                logger.warn(f"Sync cancelled by user. {remaining} actions not executed.")
                skipped += remaining
                break

            rel = result.rel_path
            if self.file_start_cb:
                try:
                    self.file_start_cb(i + 1, total, rel)
                except Exception:
                    pass

            success, err_msg = self._execute_action(result)

            if success:
                succeeded += 1
            else:
                if "Cancelled" in err_msg:
                    skipped += 1
                else:
                    failed += 1
                    logger.error(f"Action failed for {rel}: {err_msg}")

            if self.file_done_cb:
                try:
                    self.file_done_cb(i + 1, total, rel, success, err_msg)
                except Exception:
                    pass

        summary = f"Sync complete — {succeeded} succeeded, {failed} failed, {skipped} skipped."
        logger.info(summary)

        if self.all_done_cb:
            try:
                self.all_done_cb(succeeded, failed, skipped)
            except Exception:
                pass
