"""
DualSync — Main UI (Sync Tab)
Two-pane folder browser + compare + preview + sync.
Built with Tkinter (standard library, no extra installs).
"""

import os
import queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import Dict, List, Optional

from .comparator import CompareResult, FolderComparator, SyncStatus
from .copy_engine import human_readable_size
from .sync_engine import SyncEngine
from .logger import logger


# ── Color palette ────────────────────────────────────────────────────────────
COLORS = {
    "bg":          "#1a1d23",
    "panel":       "#21252d",
    "header":      "#2a2f3a",
    "border":      "#3a3f4b",
    "accent":      "#4f8ef7",
    "accent2":     "#7c5cbf",
    "text":        "#e2e8f0",
    "text_dim":    "#8892a4",
    "new":         "#3d6b3d",        # dark green
    "new_fg":      "#7fdd7f",
    "updated":     "#5a4a1a",        # amber
    "updated_fg":  "#fbbf24",
    "conflict":    "#6b2020",        # red
    "conflict_fg": "#f87171",
    "delete":      "#4a1a3a",        # purple
    "delete_fg":   "#c084fc",
    "identical":   "#2a3040",
    "identical_fg":"#64748b",
    "ok":          "#22c55e",
    "warn":        "#f59e0b",
    "error":       "#ef4444",
    "row_alt":     "#1e222a",
}

# Tag → (background, foreground)
STATUS_COLORS: Dict[str, tuple] = {
    SyncStatus.NEW_LEFT.value:      (COLORS["new"],      COLORS["new_fg"]),
    SyncStatus.NEW_RIGHT.value:     (COLORS["new"],      COLORS["new_fg"]),
    SyncStatus.UPDATED_LEFT.value:  (COLORS["updated"],  COLORS["updated_fg"]),
    SyncStatus.UPDATED_RIGHT.value: (COLORS["updated"],  COLORS["updated_fg"]),
    SyncStatus.CONFLICT.value:      (COLORS["conflict"], COLORS["conflict_fg"]),
    SyncStatus.DELETED_LEFT.value:  (COLORS["delete"],   COLORS["delete_fg"]),
    SyncStatus.DELETED_RIGHT.value: (COLORS["delete"],   COLORS["delete_fg"]),
    SyncStatus.IDENTICAL.value:     (COLORS["identical"],COLORS["identical_fg"]),
}

DIRECTION_SYMBOLS = {
    "left→right": "→",
    "right→left": "←",
    "delete_left":  "✕L",
    "delete_right": "✕R",
    None: "?",
}


class FolderPane(tk.Frame):
    """
    Single folder browser pane (left or right).
    Shows files in a ttk.Treeview with size and mtime columns.
    """

    def __init__(self, parent, label: str, **kw):
        super().__init__(parent, bg=COLORS["panel"], **kw)
        self.root_path: Optional[str] = None
        self._build(label)

    def _build(self, label: str):
        # Header bar
        hdr = tk.Frame(self, bg=COLORS["header"], pady=6, padx=8)
        hdr.pack(fill="x")

        tk.Label(hdr, text=label, bg=COLORS["header"],
                 fg=COLORS["accent"], font=("Consolas", 10, "bold")).pack(side="left")

        self.path_var = tk.StringVar(value="(no folder selected)")
        tk.Label(hdr, textvariable=self.path_var, bg=COLORS["header"],
                 fg=COLORS["text_dim"], font=("Consolas", 9),
                 anchor="w").pack(side="left", fill="x", expand=True, padx=8)

        btn = tk.Button(hdr, text="Browse…", bg=COLORS["accent"],
                        fg="white", relief="flat", padx=8,
                        font=("Consolas", 9, "bold"),
                        command=self._browse)
        btn.pack(side="right")

        # File tree
        tree_frame = tk.Frame(self, bg=COLORS["panel"])
        tree_frame.pack(fill="both", expand=True, padx=4, pady=4)

        cols = ("name", "size", "modified")
        self.tree = ttk.Treeview(tree_frame, columns=cols, show="headings",
                                 selectmode="browse")
        self.tree.heading("name",     text="Name")
        self.tree.heading("size",     text="Size")
        self.tree.heading("modified", text="Modified")
        self.tree.column("name",     width=260, anchor="w")
        self.tree.column("size",     width=90,  anchor="e")
        self.tree.column("modified", width=140, anchor="w")

        vsb = ttk.Scrollbar(tree_frame, orient="vertical",   command=self.tree.yview)
        hsb = ttk.Scrollbar(tree_frame, orient="horizontal",  command=self.tree.xview)
        self.tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)

        self.tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")
        tree_frame.rowconfigure(0, weight=1)
        tree_frame.columnconfigure(0, weight=1)

    def _browse(self):
        path = filedialog.askdirectory(title="Select Folder")
        if path:
            self.set_path(path)

    def set_path(self, path: str):
        self.root_path = os.path.normpath(path)
        self.path_var.set(self.root_path)
        self._load_tree()

    def _load_tree(self):
        """Populate the treeview from the selected folder (one level only + dirs)."""
        self.tree.delete(*self.tree.get_children())
        if not self.root_path or not os.path.isdir(self.root_path):
            return

        import datetime
        try:
            entries = sorted(os.scandir(self.root_path),
                             key=lambda e: (not e.is_dir(), e.name.lower()))
        except PermissionError:
            return

        for entry in entries:
            try:
                stat = entry.stat()
                size = human_readable_size(stat.st_size) if entry.is_file() else "—"
                mtime = datetime.datetime.fromtimestamp(stat.st_mtime).strftime(
                    "%Y-%m-%d %H:%M")
                icon = "📁 " if entry.is_dir() else "📄 "
                self.tree.insert("", "end",
                                 values=(icon + entry.name, size, mtime))
            except OSError:
                pass


class PreviewPane(tk.Frame):
    """
    Displays the list of proposed sync actions from the comparator.
    Allows the user to:
      - See color-coded status for each file
      - Override direction per row
      - Mark rows to skip
    """

    def __init__(self, parent, **kw):
        super().__init__(parent, bg=COLORS["panel"], **kw)
        self._results: List[CompareResult] = []
        self._iid_map: Dict[str, CompareResult] = {}   # treeview item id → result
        self._build()

    def _build(self):
        toolbar = tk.Frame(self, bg=COLORS["header"], pady=5, padx=8)
        toolbar.pack(fill="x")

        tk.Label(toolbar, text="Sync Preview", bg=COLORS["header"],
                 fg=COLORS["accent"], font=("Consolas", 10, "bold")).pack(side="left")

        self.count_var = tk.StringVar(value="0 actions")
        tk.Label(toolbar, textvariable=self.count_var, bg=COLORS["header"],
                 fg=COLORS["text_dim"], font=("Consolas", 9)).pack(side="left", padx=12)

        # Legend
        for status_val, (bg, fg) in [
            ("new",      (COLORS["new"],      COLORS["new_fg"])),
            ("updated",  (COLORS["updated"],  COLORS["updated_fg"])),
            ("conflict", (COLORS["conflict"], COLORS["conflict_fg"])),
            ("delete",   (COLORS["delete"],   COLORS["delete_fg"])),
        ]:
            tk.Label(toolbar, text=f" {status_val} ", bg=bg, fg=fg,
                     font=("Consolas", 8), padx=4, pady=1).pack(side="right", padx=2)

        # Treeview
        tree_frame = tk.Frame(self, bg=COLORS["panel"])
        tree_frame.pack(fill="both", expand=True, padx=4, pady=4)

        cols = ("path", "dir", "reason", "size", "skip")
        self.tree = ttk.Treeview(tree_frame, columns=cols, show="headings",
                                 selectmode="extended")
        self.tree.heading("path",   text="Relative Path")
        self.tree.heading("dir",    text="Direction")
        self.tree.heading("reason", text="Reason")
        self.tree.heading("size",   text="Size")
        self.tree.heading("skip",   text="Skip")
        self.tree.column("path",   width=340, anchor="w")
        self.tree.column("dir",    width=90,  anchor="center")
        self.tree.column("reason", width=200, anchor="w")
        self.tree.column("size",   width=90,  anchor="e")
        self.tree.column("skip",   width=50,  anchor="center")

        vsb = ttk.Scrollbar(tree_frame, orient="vertical",   command=self.tree.yview)
        hsb = ttk.Scrollbar(tree_frame, orient="horizontal",  command=self.tree.xview)
        self.tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)

        self.tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")
        tree_frame.rowconfigure(0, weight=1)
        tree_frame.columnconfigure(0, weight=1)

        # Configure row tag colors
        for status_val, (bg, fg) in STATUS_COLORS.items():
            self.tree.tag_configure(status_val, background=bg, foreground=fg)
        self.tree.tag_configure("skip", foreground=COLORS["text_dim"])

        # Right-click context menu
        self.menu = tk.Menu(self, tearoff=0, bg=COLORS["panel"],
                            fg=COLORS["text"], activebackground=COLORS["accent"])
        self.menu.add_command(label="Override: copy →",  command=lambda: self._override("left→right"))
        self.menu.add_command(label="Override: copy ←",  command=lambda: self._override("right→left"))
        self.menu.add_separator()
        self.menu.add_command(label="Toggle Skip",        command=self._toggle_skip)
        self.tree.bind("<Button-3>", self._show_menu)
        self.tree.bind("<Button-2>", self._show_menu)   # macOS

    def load(self, results: List[CompareResult]):
        self._results = results
        self._iid_map.clear()
        self.tree.delete(*self.tree.get_children())

        actionable = [r for r in results if r.status != SyncStatus.IDENTICAL]
        self.count_var.set(f"{len(actionable)} actions")

        for r in actionable:
            size_str = human_readable_size(r.size) if r.size else "—"
            dir_sym  = DIRECTION_SYMBOLS.get(r.direction, "?")
            skip_str = "✓ skip" if r.skip else ""
            tag      = r.status.value

            iid = self.tree.insert("", "end",
                                   values=(r.rel_path, dir_sym, r.reason,
                                           size_str, skip_str),
                                   tags=(tag,))
            self._iid_map[iid] = r

    def get_results(self) -> List[CompareResult]:
        return self._results

    def _selected_results(self) -> List[CompareResult]:
        return [self._iid_map[iid]
                for iid in self.tree.selection()
                if iid in self._iid_map]

    def _override(self, direction: str):
        for r in self._selected_results():
            r.direction      = direction
            r.user_override  = True
        self._refresh_selected()

    def _toggle_skip(self):
        for r in self._selected_results():
            r.skip = not r.skip
        self._refresh_selected()

    def _refresh_selected(self):
        for iid in self.tree.selection():
            r = self._iid_map.get(iid)
            if r is None:
                continue
            dir_sym  = DIRECTION_SYMBOLS.get(r.direction, "?")
            skip_str = "✓ skip" if r.skip else ""
            tag      = "skip" if r.skip else r.status.value
            self.tree.item(iid,
                           values=(r.rel_path, dir_sym, r.reason,
                                   human_readable_size(r.size) if r.size else "—",
                                   skip_str),
                           tags=(tag,))

    def _show_menu(self, event):
        iid = self.tree.identify_row(event.y)
        if iid:
            if iid not in self.tree.selection():
                self.tree.selection_set(iid)
            self.menu.post(event.x_root, event.y_root)


class SyncTab(tk.Frame):
    """
    The main sync tab:  folder panes + compare + preview + sync.
    """

    def __init__(self, parent, **kw):
        super().__init__(parent, bg=COLORS["bg"], **kw)
        self._comparator: Optional[FolderComparator] = None
        self._sync_engine: Optional[SyncEngine] = None
        self._ui_queue: queue.Queue = queue.Queue()
        self._build()
        self._poll_queue()

    def _build(self):
        # ── Vertical split: top section (folder panes + controls) / preview ──
        main_paned = tk.PanedWindow(self, bg=COLORS["bg"], orient="vertical",
                                     sashwidth=5, sashrelief="flat",
                                     handlepad=5, handlesize=8)
        main_paned.pack(fill="both", expand=True, padx=8, pady=8)

        # ── Top container: folder panes + controls ───────────────────────────
        top_container = tk.Frame(self, bg=COLORS["bg"])
        main_paned.add(top_container, height=300, stretch="always")

        # Left and right panes side by side (fixed, centered)
        pane_row = tk.Frame(top_container, bg=COLORS["bg"])
        pane_row.pack(fill="both", expand=True, pady=(0, 4))

        self.left_pane  = FolderPane(pane_row, "LEFT FOLDER")
        self.right_pane = FolderPane(pane_row, "RIGHT FOLDER")
        self.left_pane.pack(side="left", fill="both", expand=True, padx=(0, 4))
        self.right_pane.pack(side="right", fill="both", expand=True, padx=(4, 0))

        # ── Middle: action buttons + progress ────────────────────────────────
        ctrl = tk.Frame(top_container, bg=COLORS["header"], pady=6, padx=8)
        ctrl.pack(fill="x")

        self.compare_btn = tk.Button(ctrl, text="⚡ Compare",
                                     bg=COLORS["accent2"], fg="white",
                                     font=("Consolas", 10, "bold"),
                                     relief="flat", padx=14, pady=5,
                                     command=self._start_compare)
        self.compare_btn.pack(side="left", padx=(0, 8))

        self.sync_btn = tk.Button(ctrl, text="▶ Sync Now",
                                  bg=COLORS["accent"], fg="white",
                                  font=("Consolas", 10, "bold"),
                                  relief="flat", padx=14, pady=5,
                                  state="disabled",
                                  command=self._start_sync)
        self.sync_btn.pack(side="left", padx=(0, 8))

        self.cancel_btn = tk.Button(ctrl, text="■ Cancel",
                                    bg="#555", fg="white",
                                    font=("Consolas", 10), relief="flat",
                                    padx=10, pady=5, state="disabled",
                                    command=self._cancel_op)
        self.cancel_btn.pack(side="left")

        # Options: two-way sync
        options_frame = tk.Frame(ctrl, bg=COLORS["header"])
        options_frame.pack(side="left", padx=16)

        self.two_way_var = tk.BooleanVar(value=False)
        tk.Checkbutton(options_frame, text="Two-Way Sync",
                       variable=self.two_way_var,
                       bg=COLORS["header"], fg=COLORS["text"],
                       selectcolor=COLORS["panel"], font=("Consolas", 9),
                       activebackground=COLORS["header"]).pack(side="left", padx=4)

        # Progress
        prog_frame = tk.Frame(ctrl, bg=COLORS["header"])
        prog_frame.pack(side="right", padx=8)

        self.status_var = tk.StringVar(value="Ready")
        tk.Label(prog_frame, textvariable=self.status_var,
                 bg=COLORS["header"], fg=COLORS["text_dim"],
                 font=("Consolas", 9)).pack(anchor="e")

        self.progress = ttk.Progressbar(prog_frame, length=260,
                                         mode="determinate")
        self.progress.pack(pady=(2, 0))

        # ── Bottom: preview pane ──────────────────────────────────────────────
        self.preview = PreviewPane(self)
        main_paned.add(self.preview, height=300, stretch="always")

    # ── Compare ──────────────────────────────────────────────────────────────

    def _start_compare(self):
        left  = self.left_pane.root_path
        right = self.right_pane.root_path
        if not left or not os.path.isdir(left):
            messagebox.showwarning("DualSync", "Please select a valid LEFT folder first.")
            return
        if not right or not os.path.isdir(right):
            messagebox.showwarning("DualSync", "Please select a valid RIGHT folder first.")
            return

        self._set_busy(True, "Comparing…")
        self.preview.load([])

        self._comparator = FolderComparator(
            left, right,
            progress_cb=self._on_compare_progress,
            done_cb=self._on_compare_done,
        )
        self._comparator.compare_async()

    def _on_compare_progress(self, done: int, total: int, path: str):
        self._ui_queue.put(("compare_progress", done, total, path))

    def _on_compare_done(self, results: List[CompareResult]):
        self._ui_queue.put(("compare_done", results))

    # ── Sync ─────────────────────────────────────────────────────────────────

    def _start_sync(self):
        results = self.preview.get_results()
        # Collect deletions — require double confirmation
        deletions = [r for r in results
                     if not r.skip
                     and r.direction in ("delete_left", "delete_right")]
        if deletions:
            paths = "\n".join(r.rel_path for r in deletions[:10])
            more  = f"\n…and {len(deletions)-10} more" if len(deletions) > 10 else ""
            if not messagebox.askyesno(
                "DualSync — Confirm Deletions",
                f"The following {len(deletions)} file(s) are marked for deletion:\n\n"
                f"{paths}{more}\n\nAre you sure you want to delete them?",
                icon="warning"
            ):
                return
            # Second confirmation
            if not messagebox.askyesno(
                "DualSync — Final Deletion Confirmation",
                f"FINAL WARNING: This will permanently delete "
                f"{len(deletions)} file(s). This cannot be undone.\n\n"
                f"Proceed with deletion?",
                icon="warning"
            ):
                return

        actionable = [r for r in results
                      if not r.skip and r.direction is not None
                      and r.status not in (None,)]
        if not actionable:
            messagebox.showinfo("DualSync", "Nothing to sync — all items are skipped or identical.")
            return

        self._set_busy(True, "Syncing…")
        self.progress["value"] = 0

        self._sync_engine = SyncEngine(
            results,
            self.left_pane.root_path,
            self.right_pane.root_path,
            two_way_sync     = self.two_way_var.get(),
            file_start_cb    = self._on_sync_file_start,
            file_progress_cb = self._on_sync_file_progress,
            file_done_cb     = self._on_sync_file_done,
            all_done_cb      = self._on_sync_all_done,
        )
        self._sync_engine.run_async()

    def _on_sync_file_start(self, idx, total, path):
        self._ui_queue.put(("sync_file_start", idx, total, path))

    def _on_sync_file_progress(self, done, total):
        self._ui_queue.put(("sync_file_progress", done, total))

    def _on_sync_file_done(self, idx, total, path, success, err):
        self._ui_queue.put(("sync_file_done", idx, total, path, success, err))

    def _on_sync_all_done(self, succeeded, failed, skipped):
        self._ui_queue.put(("sync_all_done", succeeded, failed, skipped))

    # ── Cancel ───────────────────────────────────────────────────────────────

    def _cancel_op(self):
        if self._comparator:
            self._comparator.cancel()
        if self._sync_engine:
            self._sync_engine.cancel()

    # ── UI helpers ────────────────────────────────────────────────────────────

    def _set_busy(self, busy: bool, label: str = "Ready"):
        self.status_var.set(label)
        state = "disabled" if busy else "normal"
        self.compare_btn.config(state=state)
        self.sync_btn.config(state=("disabled" if busy else "normal"))
        self.cancel_btn.config(state=("normal" if busy else "disabled"))
        if not busy:
            self.progress["value"] = 0

    # ── Queue polling (keeps UI responsive) ───────────────────────────────────

    def _poll_queue(self):
        try:
            while True:
                msg = self._ui_queue.get_nowait()
                self._handle_msg(msg)
        except queue.Empty:
            pass
        self.after(50, self._poll_queue)

    def _handle_msg(self, msg):
        kind = msg[0]

        if kind == "compare_progress":
            _, done, total, path = msg
            pct = int(done / total * 100) if total else 0
            self.progress["value"] = pct
            short = os.path.basename(path)[:50]
            self.status_var.set(f"Scanning… {short}")

        elif kind == "compare_done":
            _, results = msg
            self.preview.load(results)
            actionable = [r for r in results if r.status != SyncStatus.IDENTICAL]
            self.status_var.set(f"Done — {len(actionable)} differences found.")
            self._set_busy(False, f"{len(actionable)} differences found.")
            if actionable:
                self.sync_btn.config(state="normal")

        elif kind == "sync_file_start":
            _, idx, total, path = msg
            pct = int((idx - 1) / total * 100) if total else 0
            self.progress["value"] = pct
            self.status_var.set(f"[{idx}/{total}] {os.path.basename(path)}")

        elif kind == "sync_file_progress":
            _, done, total = msg
            if total:
                self.progress["value"] = int(done / total * 100)

        elif kind == "sync_file_done":
            _, idx, total, path, success, err = msg
            if not success and err and "Cancelled" not in err:
                messagebox.showerror("Sync Error",
                                     f"Failed: {path}\n{err}",
                                     parent=self)

        elif kind == "sync_all_done":
            _, succeeded, failed, skipped = msg
            msg_text = (f"Sync complete!\n\n"
                        f"✓ {succeeded} succeeded\n"
                        f"✗ {failed} failed\n"
                        f"⊘ {skipped} skipped")
            messagebox.showinfo("DualSync — Sync Complete", msg_text)
            self._set_busy(False, "Sync complete.")
            # Refresh folder panes
            self.left_pane._load_tree()
            self.right_pane._load_tree()
