"""
DualSync — Application Entry Point
Assembles the main window with tabbed interface:
  1. Sync        — two-pane compare + preview + sync
  2. Duplicates  — duplicate file finder
  3. Log         — activity log viewer
"""

# Setup Tcl/Tk BEFORE any tkinter imports
import os
import sys
from pathlib import Path

if getattr(sys, 'frozen', False) and hasattr(sys, '_MEIPASS'):
    # Running from bundled EXE
    bundle_dir = Path(sys._MEIPASS)
    tk_data_dir = bundle_dir / "_tk_data"
    if (tk_data_dir / "tcl8.6").exists():
        os.environ['TCL_LIBRARY'] = str(tk_data_dir / "tcl8.6")
    if (tk_data_dir / "tk8.6").exists():
        os.environ['TK_LIBRARY'] = str(tk_data_dir / "tk8.6")

import tkinter as tk
from tkinter import ttk

from dualsync.ui_sync_tab      import SyncTab, COLORS as C
from dualsync.ui_duplicate_tab import DuplicateTab
from dualsync.ui_log_tab       import LogTab
from dualsync.logger           import logger


# ── Apply ttk theme overrides (dark palette) ────────────────────────────────

STYLE_CONF = {
    "TNotebook":              {"background": C["bg"]},
    "TNotebook.Tab":          {"background": C["header"],  "foreground": C["text_dim"],
                               "padding": [14, 6]},
    "TFrame":                 {"background": C["bg"]},
    "Treeview":               {"background": C["panel"],   "foreground": C["text"],
                               "fieldbackground": C["panel"], "rowheight": 22},
    "Treeview.Heading":       {"background": C["header"],  "foreground": C["accent"],
                               "relief": "flat"},
    "Vertical.TScrollbar":    {"background": C["header"],  "troughcolor": C["panel"]},
    "Horizontal.TScrollbar":  {"background": C["header"],  "troughcolor": C["panel"]},
    "TProgressbar":           {"background": C["accent"],  "troughcolor": C["panel"]},
}


def _apply_styles(root: tk.Tk):
    style = ttk.Style(root)
    # Use 'clam' as base — closest cross-platform dark-friendly theme
    style.theme_use("clam")
    for widget, opts in STYLE_CONF.items():
        style.configure(widget, **opts)
    # Notebook tab selected state
    style.map("TNotebook.Tab",
              background=[("selected", C["panel"])],
              foreground=[("selected", C["accent"])])
    style.map("Treeview",
              background=[("selected", C["accent"])],
              foreground=[("selected", "white")])


# ── Main window ──────────────────────────────────────────────────────────────

class DualSyncApp(tk.Tk):
    APP_TITLE   = "DualSync"
    MIN_WIDTH   = 1100
    MIN_HEIGHT  = 700

    def __init__(self):
        super().__init__()
        self.title(self.APP_TITLE)
        self.minsize(self.MIN_WIDTH, self.MIN_HEIGHT)
        self.resizable(True, True)
        self.geometry(f"{self.MIN_WIDTH}x{self.MIN_HEIGHT+100}")
        self.configure(bg=C["bg"])

        _apply_styles(self)
        self._build()
        logger.info("DualSync started.")

    def _build(self):
        # ── Title bar strip ──────────────────────────────────────────────────
        titlebar = tk.Frame(self, bg=C["header"], pady=8, padx=14)
        titlebar.pack(fill="x")

        tk.Label(titlebar, text="⇄  DualSync",
                 bg=C["header"], fg=C["accent"],
                 font=("Consolas", 14, "bold")).pack(side="left")

        tk.Label(titlebar,
                 text="Manual · Safe · Transparent  —  Folder Synchronisation",
                 bg=C["header"], fg=C["text_dim"],
                 font=("Consolas", 9)).pack(side="left", padx=16)

        # Version / OS info
        import platform
        tk.Label(titlebar,
                 text=f"Python {sys.version.split()[0]}  •  {platform.system()}",
                 bg=C["header"], fg=C["text_dim"],
                 font=("Consolas", 8)).pack(side="right")

        # ── Tabbed notebook ──────────────────────────────────────────────────
        self.notebook = ttk.Notebook(self)
        self.notebook.pack(fill="both", expand=True, padx=0, pady=0)

        self.sync_tab  = SyncTab(self.notebook)
        self.dup_tab   = DuplicateTab(self.notebook,
                                      get_paths_cb=self._get_folder_paths)
        self.log_tab   = LogTab(self.notebook)

        self.notebook.add(self.sync_tab,  text="  ⇄  Sync  ")
        self.notebook.add(self.dup_tab,   text="  ⊕  Duplicates  ")
        self.notebook.add(self.log_tab,   text="  ≡  Log  ")

        # ── Status bar ───────────────────────────────────────────────────────
        statusbar = tk.Frame(self, bg=C["header"], pady=3)
        statusbar.pack(fill="x", side="bottom")
        tk.Label(statusbar,
                 text="No automatic sync · No background operations · Manual actions only",
                 bg=C["header"], fg=C["text_dim"],
                 font=("Consolas", 8)).pack(side="left", padx=8)

    def _get_folder_paths(self):
        """Returns (left_path, right_path) from the sync tab's folder panes."""
        return (self.sync_tab.left_pane.root_path,
                self.sync_tab.right_pane.root_path)


# ── Entry point ──────────────────────────────────────────────────────────────

def main():
    app = DualSyncApp()
    app.mainloop()


if __name__ == "__main__":
    main()
