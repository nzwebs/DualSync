"""
DualSync — Log Viewer Tab
Scrollable, colour-coded log window that auto-updates as log entries arrive.
Uses a thread-safe queue so the logger callback never touches Tkinter from a
background thread.
"""

import queue
import tkinter as tk
from tkinter import ttk, filedialog
from typing import Optional
import datetime

from .logger import logger, LogEntry, LogLevel


COLORS = {
    "bg":         "#1a1d23",
    "panel":      "#21252d",
    "header":     "#2a2f3a",
    "text":       "#e2e8f0",
    "text_dim":   "#8892a4",
    "accent":     "#4f8ef7",
    "DEBUG":      "#64748b",
    "INFO":       "#94a3b8",
    "WARN":       "#fbbf24",
    "ERROR":      "#f87171",
    "ACTION":     "#7fdd7f",
}


class LogTab(tk.Frame):
    """Log viewer with colour coding, filtering, and export."""

    def __init__(self, parent, **kw):
        super().__init__(parent, bg=COLORS["bg"], **kw)
        self._queue: queue.Queue = queue.Queue()
        self._build()
        # Register with the global logger
        logger.set_callback(self._on_log_entry)
        self._poll()

    # ─────────────────────────────────────────────────────────────────────────

    def _build(self):
        toolbar = tk.Frame(self, bg=COLORS["header"], pady=6, padx=8)
        toolbar.pack(fill="x")

        tk.Label(toolbar, text="Activity Log", bg=COLORS["header"],
                 fg=COLORS["accent"], font=("Consolas", 10, "bold")).pack(side="left")

        # Level filter
        self.filter_var = tk.StringVar(value="ALL")
        for lvl in ("ALL", "ACTION", "INFO", "WARN", "ERROR"):
            rb = tk.Radiobutton(toolbar, text=lvl, variable=self.filter_var, value=lvl,
                                bg=COLORS["header"], fg=COLORS["text"],
                                selectcolor=COLORS["panel"], font=("Consolas", 8),
                                activebackground=COLORS["header"],
                                command=self._refresh_filter)
            rb.pack(side="left", padx=4)

        # Buttons
        tk.Button(toolbar, text="Clear", bg="#444", fg="white",
                  font=("Consolas", 9), relief="flat", padx=8, pady=3,
                  command=self._clear).pack(side="right", padx=4)

        tk.Button(toolbar, text="Export…", bg=COLORS["accent"], fg="white",
                  font=("Consolas", 9), relief="flat", padx=8, pady=3,
                  command=self._export).pack(side="right", padx=4)

        # Text widget
        text_frame = tk.Frame(self, bg=COLORS["panel"])
        text_frame.pack(fill="both", expand=True, padx=8, pady=8)

        self.text = tk.Text(text_frame,
                            bg=COLORS["panel"], fg=COLORS["text"],
                            font=("Consolas", 9),
                            state="disabled", wrap="none",
                            insertbackground=COLORS["text"],
                            selectbackground=COLORS["accent"])

        vsb = ttk.Scrollbar(text_frame, orient="vertical",   command=self.text.yview)
        hsb = ttk.Scrollbar(text_frame, orient="horizontal",  command=self.text.xview)
        self.text.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)

        self.text.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")
        text_frame.rowconfigure(0, weight=1)
        text_frame.columnconfigure(0, weight=1)

        # Tag colours
        for lvl_name, color in COLORS.items():
            if lvl_name in ("DEBUG","INFO","WARN","ERROR","ACTION"):
                self.text.tag_configure(lvl_name, foreground=color)

        self._autoscroll = True

    # ─────────────────────────────────────────────────────────────────────────

    def _on_log_entry(self, entry: LogEntry):
        """Called from any thread — put on queue for UI thread to handle."""
        self._queue.put(entry)

    def _poll(self):
        try:
            while True:
                entry = self._queue.get_nowait()
                self._append(entry)
        except queue.Empty:
            pass
        self.after(100, self._poll)

    def _append(self, entry: LogEntry):
        lvl = entry.level.value
        filt = self.filter_var.get()
        if filt != "ALL" and lvl != filt:
            return

        line = entry.formatted() + "\n"
        self.text.config(state="normal")
        self.text.insert("end", line, (lvl,))
        if self._autoscroll:
            self.text.see("end")
        self.text.config(state="disabled")

    def _refresh_filter(self):
        """Redraw all stored entries with the new filter."""
        self.text.config(state="normal")
        self.text.delete("1.0", "end")
        self.text.config(state="disabled")
        for entry in logger.all_entries():
            self._append(entry)

    def _clear(self):
        logger.clear()
        self.text.config(state="normal")
        self.text.delete("1.0", "end")
        self.text.config(state="disabled")

    def _export(self):
        path = filedialog.asksaveasfilename(
            defaultextension=".txt",
            filetypes=[("Text files", "*.txt"), ("All files", "*.*")],
            title="Export Log",
        )
        if path:
            try:
                with open(path, "w", encoding="utf-8") as fh:
                    for entry in logger.all_entries():
                        fh.write(entry.formatted() + "\n")
            except OSError as e:
                from tkinter import messagebox
                messagebox.showerror("Export Failed", str(e))
