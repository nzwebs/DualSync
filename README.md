# DualSync

**Manual · Safe · Transparent** — Folder synchronisation for humans.

---

## Quick Start

```bash
# 1. Requires Python 3.10+  (Tkinter is bundled with the standard installer)
python --version

# 2. No pip installs needed — only stdlib is used
cd dualsync
python main.py
```

On **Ubuntu / Debian** if Tkinter is missing:
```bash
sudo apt install python3-tk
```

On **macOS** with Homebrew Python:
```bash
brew install python-tk
```

---

## Folder Structure

```
dualsync/
├── main.py                   ← entry point — run this
└── dualsync/
    ├── __init__.py
    ├── logger.py             ← thread-safe logger + callback
    ├── comparator.py         ← recursive folder diff engine
    ├── copy_engine.py        ← chunked streaming copy + safe delete
    ├── sync_engine.py        ← orchestrates all sync actions
    ├── duplicate_finder.py   ← size-bucket → SHA-256 dup detection
    ├── ui_sync_tab.py        ← Sync tab (panes + preview + sync)
    ├── ui_duplicate_tab.py   ← Duplicate Finder tab
    └── ui_log_tab.py         ← Log viewer tab
```

---

## Architecture

### Threading Model

All I/O-heavy work runs in **daemon threads**.  The UI never blocks.
Communication between threads and Tkinter uses a `queue.Queue` that
is drained every 50 ms via `widget.after()`.  This is the idiomatic
Tkinter pattern for safe background work.

### File Copy

`copy_engine.CopyJob` writes to a `.dualsync_part` temp file chunk-by-chunk
(default 8 MB chunks).  On success the temp file is atomically renamed to the
final destination.  If the process is interrupted, the `.part` file is left on
disk and the next copy attempt will **resume from where it stopped** (offset
detection by comparing `.part` size to source size).

### Comparison

`comparator.FolderComparator` uses `os.walk` on both trees, building
`rel_path → FileEntry` dicts.  Each path is classified:

| Status | Condition | Two-Way Mode |
|---|---|---|
| `NEW_LEFT` | only in left tree | Copy left→right AND right→left |
| `NEW_RIGHT` | only in right tree | Copy right→left AND left→right |
| `UPDATED_LEFT` | both exist, left mtime > right mtime + 2 s | Copy left→right AND right→left |
| `UPDATED_RIGHT` | both exist, right mtime > left mtime + 2 s | Copy right→left AND left→right |
| `CONFLICT` | both exist, same mtime window but different size | User must decide |
| `IDENTICAL` | same size and mtime (hidden from preview) | No action |

**Two-Way Sync Mode**: When enabled, automatically syncs in both directions — creates
a true bidirectional merge so both folders end up with all files.

### Duplicate Detection

Two-phase:
1. `os.walk` → group by **file size** (O(n), zero I/O beyond stat).
2. For each size group with ≥2 members, compute **SHA-256** using 8 MB streaming
   reads.  Only files that share a size are ever hashed.

### Deletion Safety

A deletion **never happens** unless:
1. The `direction` field of a `CompareResult` is explicitly set to
   `"delete_left"` or `"delete_right"`, **AND**
2. The user confirms **twice** via separate `messagebox.askyesno` dialogs.

The same double-confirmation applies to duplicate deletions.
At least one file per duplicate group must remain selected for keeping.

For duplicate deletions, users can choose:
- **Recycle Bin** (recoverable) — single confirmation required
- **Permanent Delete** (cannot undo) — double confirmation required

---

## Usage

### Sync Tab

1. **Browse folders** — Click "Browse…" to select left and right folders
2. **Resize panes** — Drag the separator between folder panes and preview to adjust layout
3. **Compare** — Click "⚡ Compare" to scan and diff folders
4. **Review** — Preview shows all differences with color coding
   - Right-click rows to override direction or skip
5. **Optional: Two-Way Sync** — Check "Two-Way Sync" to merge both folders bidirectionally
6. **Sync** — Click "▶ Sync Now" to execute actions
   - Review confirmation dialogs carefully before confirming

### Duplicate Finder Tab

1. **Select scope** — Choose "Left Only", "Right Only", or "Both Folders"
2. **Scan** — Click "🔍 Scan" to find duplicates (groups by size, then SHA-256)
3. **Review** — Groups shown with file count and wasted space
4. **Select files to delete** — Choose files to remove (keep at least one per group)
5. **Delete** — Click "🗑 Delete Selected"
   - Choose recycle bin (recoverable) or permanent delete
   - Confirm the action
6. **Export** — Click "Export…" to save results to file

### Log Viewer Tab

- **Filter by level** — Click buttons to filter by DEBUG, INFO, WARN, ERROR, ACTION
- **Clear** — Remove all log entries
- **Export** — Save log to .txt file for analysis

---

## Features

| Feature | Detail |
|---|---|
| Two-pane browser | Files, size, mtime, folder/file icons |
| Resizable panes | Drag separator to adjust layout (vertical split between folders and preview) |
| Compare | Recursive diff with progress bar |
| Preview | Colour-coded action list (green=new, amber=updated, red=conflict, purple=delete) |
| Override | Right-click any preview row to flip direction or skip |
| Two-Way Sync | Merge both folders — files not on one side get copied from the other |
| Sync Now | Chunked streaming copy, auto-creates missing dirs |
| Resume | Interrupted large-file copies continue from last chunk |
| Duplicate Finder | SHA-256 grouping, scope: left / right / both |
| Recycle Bin Delete | Delete duplicates to recycle bin (recoverable) or permanently |
| Log Viewer | Filter by level, export to .txt |
| No auto-sync | Zero background operations; everything is user-triggered |

---

## Requirements

- Python **3.10+**
- `tkinter` (bundled on Windows/macOS; `python3-tk` package on Linux)
- No third-party libraries required
