"""
DualSync — Duplicate Finder Tab
Allows scanning left folder, right folder, or both for duplicate files.
Displays duplicate groups and allows selective deletion with double-confirmation.
"""

import os
import queue
import threading
import tkinter as tk
from tkinter import messagebox, ttk
from typing import Dict, List, Optional

from .copy_engine import delete_file_safe, delete_to_recycle_bin, human_readable_size
from .duplicate_finder import DuplicateGroup, DuplicateFinder
from .logger import logger

# Reuse color palette from sync tab
COLORS = {
    "bg":       "#1a1d23",
    "panel":    "#21252d",
    "header":   "#2a2f3a",
    "border":   "#3a3f4b",
    "accent":   "#4f8ef7",
    "accent2":  "#7c5cbf",
    "text":     "#e2e8f0",
    "text_dim": "#8892a4",
    "conflict": "#6b2020",
    "conf_fg":  "#f87171",
    "delete":   "#4a1a3a",
    "del_fg":   "#c084fc",
    "ok":       "#22c55e",
    "error":    "#ef4444",
}


class DuplicateTab(tk.Frame):
    """
    UI tab for duplicate detection and optional deletion.
    """

    def __init__(self, parent, get_paths_cb, **kw):
        """
        get_paths_cb() → (left_path, right_path) — retrieves current folder selections
        from the sync tab.
        """
        super().__init__(parent, bg=COLORS["bg"], **kw)
        self._get_paths = get_paths_cb
        self._finder: Optional[DuplicateFinder] = None
        self._groups: List[DuplicateGroup] = []
        self._ui_queue: queue.Queue = queue.Queue()
        # iid → (group_index, file_index)  for individual file rows
        self._iid_to_file: Dict[str, tuple] = {}
        self._build()
        self._poll_queue()

    # ─────────────────────────────────────────────────────────────────────────
    # Build UI
    # ─────────────────────────────────────────────────────────────────────────

    def _build(self):
        # Toolbar
        toolbar = tk.Frame(self, bg=COLORS["header"], pady=7, padx=8)
        toolbar.pack(fill="x")

        tk.Label(toolbar, text="Duplicate Finder", bg=COLORS["header"],
                 fg=COLORS["accent2"], font=("Consolas", 10, "bold")).pack(side="left")

        # Scope selection
        self.scope_var = tk.StringVar(value="both")
        for val, lbl in (("left", "Left Only"), ("right", "Right Only"), ("both", "Both Folders")):
            rb = tk.Radiobutton(toolbar, text=lbl, variable=self.scope_var, value=val,
                                bg=COLORS["header"], fg=COLORS["text"],
                                selectcolor=COLORS["panel"],
                                font=("Consolas", 9), activebackground=COLORS["header"])
            rb.pack(side="left", padx=6)

        self.scan_btn = tk.Button(toolbar, text="🔍 Scan",
                                  bg=COLORS["accent2"], fg="white",
                                  font=("Consolas", 10, "bold"),
                                  relief="flat", padx=12, pady=5,
                                  command=self._start_scan)
        self.scan_btn.pack(side="left", padx=10)

        self.delete_btn = tk.Button(toolbar, text="🗑 Delete Selected",
                                    bg=COLORS["error"], fg="white",
                                    font=("Consolas", 10, "bold"),
                                    relief="flat", padx=12, pady=5,
                                    state="disabled",
                                    command=self._delete_selected)
        self.delete_btn.pack(side="left", padx=4)

        self.cancel_btn = tk.Button(toolbar, text="■ Cancel",
                                    bg="#555", fg="white",
                                    font=("Consolas", 10), relief="flat",
                                    padx=10, pady=5, state="disabled",
                                    command=self._cancel_scan)
        self.cancel_btn.pack(side="left", padx=4)

        # Stats + progress
        stats_frame = tk.Frame(toolbar, bg=COLORS["header"])
        stats_frame.pack(side="right", padx=8)

        self.stats_var = tk.StringVar(value="")
        tk.Label(stats_frame, textvariable=self.stats_var, bg=COLORS["header"],
                 fg=COLORS["text_dim"], font=("Consolas", 9)).pack(anchor="e")

        self.progress = ttk.Progressbar(stats_frame, length=220, mode="determinate")
        self.progress.pack(pady=(2, 0))

        self.status_var = tk.StringVar(value="Ready")
        tk.Label(stats_frame, textvariable=self.status_var, bg=COLORS["header"],
                 fg=COLORS["text_dim"], font=("Consolas", 8)).pack(anchor="e")

        # Help text
        help_frame = tk.Frame(self, bg=COLORS["panel"], pady=4)
        help_frame.pack(fill="x", padx=8, pady=(4, 0))
        tk.Label(help_frame,
                 text="Select files to delete (keep at least one per group). "
                      "Right-click for options. Deletions require double confirmation.",
                 bg=COLORS["panel"], fg=COLORS["text_dim"],
                 font=("Consolas", 8)).pack(anchor="w", padx=6)

        # Duplicate tree
        tree_frame = tk.Frame(self, bg=COLORS["panel"])
        tree_frame.pack(fill="both", expand=True, padx=8, pady=8)

        cols = ("name", "path", "size", "sha256")
        self.tree = ttk.Treeview(tree_frame, columns=cols, show="tree headings",
                                 selectmode="extended")
        self.tree.heading("#0",    text="")
        self.tree.heading("name",  text="Filename")
        self.tree.heading("path",  text="Full Path")
        self.tree.heading("size",  text="Size")
        self.tree.heading("sha256",text="SHA-256 (truncated)")

        self.tree.column("#0",    width=28,  stretch=False)
        self.tree.column("name",  width=200, anchor="w")
        self.tree.column("path",  width=380, anchor="w")
        self.tree.column("size",  width=90,  anchor="e")
        self.tree.column("sha256",width=160, anchor="w")

        vsb = ttk.Scrollbar(tree_frame, orient="vertical",   command=self.tree.yview)
        hsb = ttk.Scrollbar(tree_frame, orient="horizontal",  command=self.tree.xview)
        self.tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)

        self.tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")
        tree_frame.rowconfigure(0, weight=1)
        tree_frame.columnconfigure(0, weight=1)

        # Tag styling
        self.tree.tag_configure("group",   background=COLORS["header"],  foreground=COLORS["accent2"])
        self.tree.tag_configure("file",    background=COLORS["panel"],   foreground=COLORS["text"])
        self.tree.tag_configure("file_alt",background=COLORS["bg"],      foreground=COLORS["text"])

        # Context menu
        self.menu = tk.Menu(self, tearoff=0, bg=COLORS["panel"], fg=COLORS["text"],
                            activebackground=COLORS["accent"])
        self.menu.add_command(label="Select All in Group", command=self._select_all_in_group)
        self.menu.add_command(label="Deselect All in Group", command=self._deselect_group)
        self.menu.add_separator()
        self.menu.add_command(label="Open in File Manager", command=self._open_location)
        self.tree.bind("<Button-3>", self._show_menu)
        self.tree.bind("<Button-2>", self._show_menu)

    # ─────────────────────────────────────────────────────────────────────────
    # Scan logic
    # ─────────────────────────────────────────────────────────────────────────

    def _start_scan(self):
        left, right = self._get_paths()
        scope = self.scope_var.get()

        roots = []
        if scope in ("left", "both") and left and os.path.isdir(left):
            roots.append(left)
        if scope in ("right", "both") and right and os.path.isdir(right):
            roots.append(right)

        if not roots:
            messagebox.showwarning("DualSync",
                                   "No valid folder selected for the chosen scope.")
            return

        self._groups.clear()
        self._iid_to_file.clear()
        self.tree.delete(*self.tree.get_children())
        self.stats_var.set("")
        self.delete_btn.config(state="disabled")
        self._set_busy(True)

        self._finder = DuplicateFinder(
            roots,
            progress_cb=self._on_progress,
            done_cb=self._on_done,
        )
        self._finder.find_async()

    def _on_progress(self, phase, done, total, path):
        self._ui_queue.put(("progress", phase, done, total, path))

    def _on_done(self, groups):
        self._ui_queue.put(("done", groups))

    def _cancel_scan(self):
        if self._finder:
            self._finder.cancel()

    # ─────────────────────────────────────────────────────────────────────────
    # Delete selected
    # ─────────────────────────────────────────────────────────────────────────

    def _delete_selected(self):
        selected_iids = self.tree.selection()
        # Resolve to file paths (skip group rows)
        to_delete = []
        for iid in selected_iids:
            if iid in self._iid_to_file:
                gi, fi = self._iid_to_file[iid]
                entry = self._groups[gi].files[fi]
                to_delete.append((iid, entry))

        if not to_delete:
            messagebox.showinfo("DualSync", "No files selected for deletion.")
            return

        # Validate: must keep at least one per group
        from collections import defaultdict
        grp_sel: dict = defaultdict(list)
        for iid, entry in to_delete:
            gi, _ = self._iid_to_file[iid]
            grp_sel[gi].append(iid)

        for gi, iids in grp_sel.items():
            if len(iids) >= len(self._groups[gi].files):
                messagebox.showwarning("DualSync",
                    f"You must keep at least one file per group.\n"
                    f"Deselect at least one file from group {gi+1}.")
                return

        paths_preview = "\n".join(e.abs_path for _, e in to_delete[:10])
        more = f"\n…and {len(to_delete)-10} more" if len(to_delete) > 10 else ""

        # First confirmation
        if not messagebox.askyesno(
            "DualSync — Confirm Delete Duplicates",
            f"Delete {len(to_delete)} file(s)?\n\n{paths_preview}{more}",
            icon="warning"
        ):
            return

        # Ask about recycle bin
        use_recycle = messagebox.askyesno(
            "DualSync — Delete Method",
            f"Send {len(to_delete)} file(s) to Recycle Bin?\n\n"
            f"Yes: Send to Recycle Bin (recoverable)\n"
            f"No: Permanently delete (cannot undo)",
            icon="question"
        )

        # Second confirmation (only for permanent delete)
        if not use_recycle:
            if not messagebox.askyesno(
                "DualSync — FINAL Confirmation",
                f"PERMANENTLY delete {len(to_delete)} file(s)? This cannot be undone.",
                icon="warning"
            ):
                return

        # Execute deletions
        failed = []
        delete_func = delete_to_recycle_bin if use_recycle else delete_file_safe
        for iid, entry in to_delete:
            try:
                delete_func(entry.abs_path)
                self.tree.delete(iid)
            except Exception as e:
                failed.append(f"{entry.abs_path}: {e}")

        if failed:
            messagebox.showerror("DualSync — Delete Errors",
                                 "\n".join(failed[:10]))
        else:
            method = "moved to recycle bin" if use_recycle else "permanently deleted"
            messagebox.showinfo("DualSync", f"Successfully {method} {len(to_delete)} file(s).")

    # ─────────────────────────────────────────────────────────────────────────
    # Context menu actions
    # ─────────────────────────────────────────────────────────────────────────

    def _get_focused_group_iid(self):
        """Return the group-level iid that contains the currently focused row."""
        iid = self.tree.focus()
        if not iid:
            return None
        parent = self.tree.parent(iid)
        return parent if parent else iid   # if focused on group row itself

    def _select_all_in_group(self):
        giid = self._get_focused_group_iid()
        if giid:
            children = self.tree.get_children(giid)
            self.tree.selection_add(*children)

    def _deselect_group(self):
        giid = self._get_focused_group_iid()
        if giid:
            children = self.tree.get_children(giid)
            self.tree.selection_remove(*children)

    def _open_location(self):
        iid = self.tree.focus()
        if iid in self._iid_to_file:
            gi, fi = self._iid_to_file[iid]
            path = self._groups[gi].files[fi].abs_path
            folder = os.path.dirname(path)
            import subprocess, sys
            try:
                if sys.platform == "darwin":
                    subprocess.Popen(["open", folder])
                elif sys.platform == "win32":
                    subprocess.Popen(["explorer", folder])
                else:
                    subprocess.Popen(["xdg-open", folder])
            except Exception:
                pass

    def _show_menu(self, event):
        iid = self.tree.identify_row(event.y)
        if iid:
            self.tree.focus(iid)
            self.menu.post(event.x_root, event.y_root)

    # ─────────────────────────────────────────────────────────────────────────
    # Queue + helpers
    # ─────────────────────────────────────────────────────────────────────────

    def _set_busy(self, busy: bool):
        state = "disabled" if busy else "normal"
        self.scan_btn.config(state=state)
        self.cancel_btn.config(state="normal" if busy else "disabled")
        if not busy:
            self.progress["value"] = 0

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

        if kind == "progress":
            _, phase, done, total, path = msg
            pct = int(done / total * 100) if total else 0
            self.progress["value"] = pct
            self.status_var.set(f"{phase}  {os.path.basename(path)[:50]}")

        elif kind == "done":
            _, groups = msg
            self._groups = groups
            self._render_groups(groups)
            wasted = sum(g.size * (len(g.files) - 1) for g in groups)
            self.stats_var.set(
                f"{len(groups)} groups  •  {human_readable_size(wasted)} wasted")
            self.status_var.set("Scan complete.")
            self._set_busy(False)
            if groups:
                self.delete_btn.config(state="normal")

    def _render_groups(self, groups: List[DuplicateGroup]):
        self.tree.delete(*self.tree.get_children())
        self._iid_to_file.clear()

        for gi, grp in enumerate(groups):
            wasted = grp.size * (len(grp.files) - 1)
            group_label = (f"Group {gi+1}  —  "
                           f"{len(grp.files)} files  ×  "
                           f"{human_readable_size(grp.size)}  "
                           f"({human_readable_size(wasted)} wasted)")
            giid = self.tree.insert("", "end",
                                    text="",
                                    values=(group_label, "", "", grp.sha256[:24] + "…"),
                                    tags=("group",),
                                    open=True)

            for fi, entry in enumerate(grp.files):
                tag = "file" if fi % 2 == 0 else "file_alt"
                fiid = self.tree.insert(giid, "end",
                                        text="",
                                        values=(os.path.basename(entry.abs_path),
                                                entry.abs_path,
                                                human_readable_size(entry.size),
                                                entry.sha256[:24] + "…" if entry.sha256 else ""),
                                        tags=(tag,))
                self._iid_to_file[fiid] = (gi, fi)
