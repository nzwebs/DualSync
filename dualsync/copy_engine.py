"""
DualSync Chunked File Copy Module
Copies files using streaming I/O in fixed-size chunks so that:
  - RAM usage stays bounded even for 100 GB files
  - Progress can be reported chunk-by-chunk
  - The UI thread never blocks
  - Partial copies are safe (written to a temp file first, then renamed)

Resume logic:
  If a .part file from a previous interrupted copy exists AND its size
  matches the expected offset, copying continues from that offset.
  Otherwise, the copy starts from the beginning.
"""

import os
import sys
import shutil
import threading
from typing import Callable, Optional

from .logger import logger


# Default chunk size: 8 MB balances throughput vs. progress granularity
DEFAULT_CHUNK_BYTES = 8 * 1024 * 1024   # 8 MB

# Suffix for in-progress partial files
PART_SUFFIX = ".dualsync_part"


class CopyError(Exception):
    pass


class CopyJob:
    """
    Copies a single file from src to dst using chunked streaming.

    progress_cb(bytes_done, total_bytes) — called after each chunk
    """

    def __init__(self,
                 src: str,
                 dst: str,
                 chunk_size: int = DEFAULT_CHUNK_BYTES,
                 progress_cb: Optional[Callable[[int, int], None]] = None):
        self.src        = src
        self.dst        = dst
        self.chunk_size = chunk_size
        self.progress_cb = progress_cb
        self._cancel    = threading.Event()

    def cancel(self):
        self._cancel.set()

    def run(self):
        """Execute the copy.  Raises CopyError on failure."""
        src_size = os.path.getsize(self.src)
        part_path = self.dst + PART_SUFFIX

        # --- Resume detection ---
        start_offset = 0
        if os.path.exists(part_path):
            part_size = os.path.getsize(part_path)
            if 0 < part_size < src_size:
                start_offset = part_size
                logger.info(f"Resuming copy at offset {start_offset:,} — {self.src}")
            else:
                # stale or corrupt partial — start fresh
                os.remove(part_path)

        # Ensure destination directory exists
        dst_dir = os.path.dirname(self.dst)
        if dst_dir:
            os.makedirs(dst_dir, exist_ok=True)

        bytes_done = start_offset

        try:
            # Open source for reading (binary, unbuffered for large files)
            open_mode = "rb"
            append_mode = "ab" if start_offset > 0 else "wb"

            with open(self.src, open_mode) as src_fh:
                if start_offset > 0:
                    src_fh.seek(start_offset)

                with open(part_path, append_mode) as dst_fh:
                    while True:
                        if self._cancel.is_set():
                            logger.warn(f"Copy cancelled: {self.src}")
                            # Leave .part file for potential resume next time
                            raise CopyError("Cancelled")

                        chunk = src_fh.read(self.chunk_size)
                        if not chunk:
                            break  # EOF

                        dst_fh.write(chunk)
                        bytes_done += len(chunk)

                        if self.progress_cb:
                            try:
                                self.progress_cb(bytes_done, src_size)
                            except Exception:
                                pass

            # Atomically replace destination with completed part file
            # On Windows, dst must not exist for os.rename — use replace()
            os.replace(part_path, self.dst)

            # Preserve modification time from source
            try:
                src_mtime = os.path.getmtime(self.src)
                os.utime(self.dst, (src_mtime, src_mtime))
            except OSError:
                pass  # non-critical

            logger.action(f"Copied: {self.src}  →  {self.dst}  ({src_size:,} bytes)")

        except CopyError:
            raise
        except OSError as e:
            logger.error(f"Copy failed: {self.src}  →  {self.dst}  [{e}]")
            raise CopyError(str(e)) from e


def delete_file_safe(path: str) -> None:
    """
    Delete a single file.  Logs the action.
    The caller is responsible for obtaining double confirmation
    BEFORE calling this function — this module never prompts.
    """
    try:
        os.remove(path)
        logger.action(f"Deleted: {path}")
    except OSError as e:
        logger.error(f"Delete failed: {path}  [{e}]")
        raise


def delete_to_recycle_bin(path: str) -> None:
    """
    Move a file to the Recycle Bin (Windows) or Trash (Linux/macOS).
    Logs the action. Raises OSError on failure.
    
    On Windows: Uses Windows API SHFileOperation via ctypes
    On Linux/macOS: Moves to ~/.Trash or ~/.local/share/Trash
    """
    try:
        if sys.platform == "win32":
            # Windows: use ctypes to call SHFileOperation
            import ctypes
            from ctypes import wintypes
            
            abs_path = os.path.abspath(path)
            
            # Verify file exists before attempting delete
            if not os.path.exists(abs_path):
                raise FileNotFoundError(f"Path does not exist: {abs_path}")
            
            # Load shell32.dll and get SHFileOperation function
            shell32 = ctypes.windll.shell32
            
            # SHFILEOPSTRUCT structure
            class SHFILEOPSTRUCT(ctypes.Structure):
                _fields_ = [
                    ("hwnd", wintypes.HWND),
                    ("wFunc", wintypes.UINT),
                    ("pFrom", wintypes.LPCWSTR),
                    ("pTo", wintypes.LPCWSTR),
                    ("fFlags", wintypes.USHORT),
                    ("fAnyOperationsAborted", wintypes.BOOL),
                    ("hNameMappings", wintypes.HANDLE),
                    ("lpszProgressTitle", wintypes.LPCWSTR),
                ]
            
            # Flags for SHFileOperation
            FO_DELETE = 3              # Delete operation
            FOF_ALLOWUNDO = 0x0040     # Allow undo (send to recycle bin)
            FOF_NOCONFIRMATION = 0x0010  # No confirmation dialog
            
            # Prepare the structure
            # Path must be double-null terminated
            pFrom = abs_path + "\0"
            
            op = SHFILEOPSTRUCT()
            op.hwnd = None
            op.wFunc = FO_DELETE
            op.pFrom = pFrom
            op.pTo = None
            op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION
            op.fAnyOperationsAborted = False
            op.hNameMappings = None
            op.lpszProgressTitle = None
            
            # Call SHFileOperation
            result = shell32.SHFileOperationW(ctypes.byref(op))
            
            if result != 0:
                raise OSError(f"SHFileOperation failed with code: {result}")
            
            if op.fAnyOperationsAborted:
                raise OSError("File operation was aborted")
        else:
            # Linux/macOS: move to trash directory
            import pathlib
            home = pathlib.Path.home()
            
            if sys.platform == "darwin":
                # macOS: ~/.Trash
                trash_dir = home / ".Trash"
            else:
                # Linux: ~/.local/share/Trash/files
                trash_dir = home / ".local" / "share" / "Trash" / "files"
            
            if not trash_dir.exists():
                trash_dir.mkdir(parents=True, exist_ok=True)
            
            filename = os.path.basename(path)
            # Handle name collisions
            trash_path = trash_dir / filename
            counter = 1
            base_name, ext = os.path.splitext(filename)
            while trash_path.exists():
                trash_path = trash_dir / f"{base_name}_{counter}{ext}"
                counter += 1
            
            shutil.move(path, str(trash_path))
        
        logger.action(f"Moved to recycle bin: {path}")
    except Exception as e:
        logger.error(f"Recycle bin delete failed: {path}  [{e}]")
        raise


def human_readable_size(size_bytes: int) -> str:
    """Format byte count as human-readable string (e.g. '1.23 GB')."""
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size_bytes < 1024.0 or unit == "TB":
            return f"{size_bytes:.2f} {unit}"
        size_bytes /= 1024.0
    return str(size_bytes)
