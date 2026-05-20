"""
ui_app.py
---------
CustomTkinter desktop application for the BOM Rolled-Up Quantity Analyzer.

Run with:
    python ui_app.py

Dependencies:
    pip install customtkinter
"""

import threading 
import tkinter as tk
from tkinter import filedialog, messagebox
from typing import Optional

import customtkinter as ctk

from bom_engine import BOMEngine, BOMRow, TraversalResult, _fmt

# ---------------------------------------------------------------------------
# Global appearance
# ---------------------------------------------------------------------------
ctk.set_appearance_mode("System")          # follows OS dark/light
ctk.set_default_color_theme("blue")

# ---------------------------------------------------------------------------
# Color palette (works in both dark and light modes via CTk internals)
# ---------------------------------------------------------------------------
ACCENT = "#3B82F6"        # vivid blue
ACCENT_HOVER = "#2563EB"
SUCCESS = "#22C55E"
WARNING = "#F59E0B"
DANGER = "#EF4444"
MONO_FONT = ("Consolas", 12)

# ─────────────────────────────────────────────────────────────────────────────
# Helper widgets
# ─────────────────────────────────────────────────────────────────────────────

class SectionLabel(ctk.CTkLabel):
    """Bold uppercase section header label."""
    def __init__(self, master, text, **kw):
        super().__init__(
            master, text=text.upper(),
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"),
            text_color=("gray40", "gray70"),
            **kw,
        )


class Divider(ctk.CTkFrame):
    """Thin horizontal rule."""
    def __init__(self, master, **kw):
        super().__init__(master, height=1, fg_color=("gray80", "gray25"), **kw)


# ─────────────────────────────────────────────────────────────────────────────
# Main Application Window
# ─────────────────────────────────────────────────────────────────────────────

class BOMAnalyzerApp(ctk.CTk):

    def __init__(self):
        super().__init__()
        self.title("BOM Rolled-Up Quantity Analyzer")
        self.geometry("980x760")
        self.minsize(800, 600)

        self._engine = BOMEngine()

        self._build_ui()

    # ------------------------------------------------------------------
    # UI Construction
    # ------------------------------------------------------------------

    def _build_ui(self):
        # ── Root grid ──────────────────────────────────────────────────
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)   # output area grows

        # ── Top bar ────────────────────────────────────────────────────
        self._build_header()

        # ── Card 1 – File loader ───────────────────────────────────────
        self._build_file_card()

        # ── Card 2 – Search ────────────────────────────────────────────
        self._build_search_card()

        # ── Output area ────────────────────────────────────────────────
        self._build_output_area()

        # ── Status bar ─────────────────────────────────────────────────
        self._build_statusbar()

    # ── Header ────────────────────────────────────────────────────────

    def _build_header(self):
        bar = ctk.CTkFrame(self, corner_radius=0, height=70, fg_color=ACCENT)
        bar.grid(row=0, column=0, sticky="ew")
        bar.grid_propagate(False)
        bar.grid_columnconfigure(1, weight=1)

        # Main title
        ctk.CTkLabel(
            bar,
            text="⚙  BOM Quantity Roll-Up Analyzer",
            font=ctk.CTkFont(family="Segoe UI", size=17, weight="bold"),
            text_color="white",
        ).grid(row=0, column=0, padx=20, pady=(12, 2), sticky="w")

        # Branding badge
        ctk.CTkLabel(
            bar,
            text="Made by Sankar | v1.0",
            font=ctk.CTkFont(family="Segoe UI", size=10),
            text_color="#E0E7FF",  # Light blue-gray for subtle contrast
        ).grid(row=1, column=0, padx=20, pady=(0, 12), sticky="w")

        # Appearance toggle
        self._mode_var = tk.StringVar(value="System")
        seg = ctk.CTkSegmentedButton(
            bar,
            values=["Light", "Dark", "System"],
            variable=self._mode_var,
            command=lambda v: ctk.set_appearance_mode(v),
            font=ctk.CTkFont(size=12),
            width=200,
        )
        seg.grid(row=0, column=1, rowspan=2, padx=20, pady=12, sticky="e")

    # ── File card ─────────────────────────────────────────────────────

    def _build_file_card(self):
        card = ctk.CTkFrame(self, corner_radius=12)
        card.grid(row=1, column=0, sticky="ew", padx=16, pady=(14, 0))
        card.grid_columnconfigure(1, weight=1)

        SectionLabel(card, "① Load BOM File").grid(
            row=0, column=0, columnspan=3, sticky="w", padx=14, pady=(10, 4)
        )

        ctk.CTkButton(
            card,
            text="  Browse…",
            command=self._browse_file,
            width=120,
            height=36,
            corner_radius=8,
            fg_color=ACCENT,
            hover_color=ACCENT_HOVER,
            font=ctk.CTkFont(size=13),
        ).grid(row=1, column=0, padx=(14, 8), pady=(0, 12), sticky="w")

        self._file_label = ctk.CTkLabel(
            card,
            text="No file loaded",
            font=ctk.CTkFont(family="Consolas", size=12),
            text_color=("gray50", "gray60"),
            anchor="w",
        )
        self._file_label.grid(row=1, column=1, sticky="ew", padx=4, pady=(0, 12))

        self._row_count_label = ctk.CTkLabel(
            card, text="", font=ctk.CTkFont(size=12),
            text_color=(SUCCESS, SUCCESS),
        )
        self._row_count_label.grid(row=1, column=2, padx=14, pady=(0, 12))

    # ── Search card ───────────────────────────────────────────────────

    def _build_search_card(self):
        self._search_outer = ctk.CTkFrame(self, corner_radius=12)
        self._search_outer.grid(row=2, column=0, sticky="nsew", padx=16, pady=(10, 0))
        self._search_outer.grid_columnconfigure(0, weight=1)
        self._search_outer.grid_rowconfigure(2, weight=1)

        # ── Part number entry row ──────────────────────────────────────
        entry_row = ctk.CTkFrame(self._search_outer, fg_color="transparent")
        entry_row.grid(row=0, column=0, sticky="ew", padx=14, pady=(10, 0))
        entry_row.grid_columnconfigure(1, weight=1)

        SectionLabel(entry_row, "② Enter Part Number").grid(
            row=0, column=0, columnspan=3, sticky="w", pady=(0, 6)
        )

        self._part_entry = ctk.CTkEntry(
            entry_row,
            placeholder_text="e.g.  0010-67803",
            height=40,
            font=ctk.CTkFont(family="Consolas", size=14),
            corner_radius=8,
        )
        self._part_entry.grid(row=1, column=0, columnspan=2, sticky="ew", padx=(0, 8))
        self._part_entry.bind("<Return>", lambda _e: self._start_analysis())

        self._analyze_btn = ctk.CTkButton(
            entry_row,
            text="Analyze BOM",
            command=self._start_analysis,
            height=40,
            width=140,
            corner_radius=8,
            fg_color=ACCENT,
            hover_color=ACCENT_HOVER,
            font=ctk.CTkFont(size=13, weight="bold"),
        )
        self._analyze_btn.grid(row=1, column=2)

        self._clear_btn = ctk.CTkButton(
            entry_row,
            text="Clear",
            command=self._clear_output,
            height=40,
            width=80,
            corner_radius=8,
            fg_color=("gray75", "gray30"),
            hover_color=("gray65", "gray40"),
            font=ctk.CTkFont(size=13),
        )
        self._clear_btn.grid(row=1, column=3, padx=(6, 0))

    # ── Output area ───────────────────────────────────────────────────

    def _build_output_area(self):
        out_frame = ctk.CTkFrame(self, corner_radius=12)
        out_frame.grid(row=3, column=0, sticky="nsew", padx=16, pady=(10, 0))
        out_frame.grid_columnconfigure(0, weight=1)
        out_frame.grid_rowconfigure(1, weight=1)
        self.grid_rowconfigure(3, weight=1)

        SectionLabel(out_frame, "③ Audit Trail & Output").grid(
            row=0, column=0, sticky="w", padx=14, pady=(10, 4)
        )

        self._output_box = ctk.CTkTextbox(
            out_frame,
            font=ctk.CTkFont(family="Consolas", size=12),
            corner_radius=8,
            state="disabled",
            wrap="word",
        )
        self._output_box.grid(row=1, column=0, sticky="nsew", padx=14, pady=(0, 12))

    # ── Status bar ────────────────────────────────────────────────────

    def _build_statusbar(self):
        bar = ctk.CTkFrame(self, corner_radius=0, height=28,
                           fg_color=("gray90", "gray15"))
        bar.grid(row=4, column=0, sticky="ew")
        bar.grid_propagate(False)

        self._status_label = ctk.CTkLabel(
            bar,
            text="Ready",
            font=ctk.CTkFont(size=11),
            text_color=("gray50", "gray55"),
            anchor="w",
        )
        self._status_label.pack(side="left", padx=12)

        self._progress = ctk.CTkProgressBar(bar, width=140, height=8)
        self._progress.pack(side="right", padx=12, pady=10)
        self._progress.set(0)

    # ------------------------------------------------------------------
    # UI Helpers
    # ------------------------------------------------------------------

    def _set_status(self, text: str, color: str = ("gray50", "gray55")):
        self._status_label.configure(text=text, text_color=color)

    def _append_output(self, text: str):
        self._output_box.configure(state="normal")
        self._output_box.insert("end", text + "\n")
        self._output_box.configure(state="disabled")
        self._output_box.see("end")

    def _clear_output(self):
        self._output_box.configure(state="normal")
        self._output_box.delete("1.0", "end")
        self._output_box.configure(state="disabled")
        self._set_status("Cleared")

    # ------------------------------------------------------------------
    # Event Handlers
    # ------------------------------------------------------------------

    def _browse_file(self):
        path = filedialog.askopenfilename(
            title="Select BOM File",
            filetypes=[
                ("All supported", "*.csv *.txt *.xls *.xlsx"),
                ("Excel files",   "*.xlsx *.xls"),
                ("CSV files",     "*.csv"),
                ("Text files",    "*.txt"),
                ("All files",     "*.*"),
            ],
        )
        if not path:
            return

        suffix = path.lower().rsplit(".", 1)[-1]
        if suffix == "xls":
            self._set_status("Converting .xls → .xlsx…")
        else:
            self._set_status("Loading file…")

        self._progress.configure(mode="indeterminate")
        self._progress.start()

        def _load():
            ok, msg = self._engine.load_file(path)
            converted = (suffix == "xls" and ok)
            self.after(0, lambda: self._on_file_loaded(ok, msg, path, converted))

        threading.Thread(target=_load, daemon=True).start()

    def _on_file_loaded(self, ok: bool, msg: str, path: str, was_converted: bool = False):
        self._progress.stop()
        self._progress.configure(mode="determinate")
        self._progress.set(1 if ok else 0)

        if ok:
            short = path if len(path) <= 80 else "…" + path[-77:]
            self._file_label.configure(text=short, text_color=("gray20", "gray85"))
            self._row_count_label.configure(
                text=f"{len(self._engine.data_rows):,} rows",
                text_color=(SUCCESS, SUCCESS),
            )
            self._set_status(msg, (SUCCESS, SUCCESS))
            notice = ""
            if was_converted:
                notice = "🔄 .xls detected — automatically converted to .xlsx in memory\n"
            self._append_output(f"{'─'*60}\n{notice}📂 {msg}\n")
        else:
            self._file_label.configure(text="Load failed", text_color=(DANGER, DANGER))
            self._set_status(msg, (DANGER, DANGER))
            messagebox.showerror("Load Error", msg)

    def _start_analysis(self):
        if not self._engine.data_rows:
            messagebox.showwarning("No File", "Please load a BOM CSV file first.")
            return

        part_number = self._part_entry.get().strip()
        if not part_number:
            messagebox.showwarning("No Input", "Please enter a part number.")
            return

        self._set_status(f"Searching for '{part_number}'…")
        self._analyze_btn.configure(state="disabled", text="Analyzing…")
        self._progress.configure(mode="indeterminate")
        self._progress.start()

        def _search():
            matches = self._engine.find_matches(part_number)
            self.after(0, lambda: self._on_search_done(part_number, matches))

        threading.Thread(target=_search, daemon=True).start()

    def _on_search_done(self, part_number: str, matches: list[BOMRow]):
        self._progress.stop()
        self._progress.configure(mode="determinate")
        self._analyze_btn.configure(state="normal", text="Analyze BOM")

        if not matches:
            msg = f"Part number '{part_number}' was not found in the BOM."
            self._set_status(msg, (DANGER, DANGER))
            
            # Find similar part numbers to help the user
            similar = self._engine.find_similar(part_number)
            similar_text = ""
            if similar:
                similar_text = "\n💡 Did you mean:\n"
                for row, reason in similar[:5]:
                    similar_text += f"   • {row.number} ({reason})\n"
            
            self._append_output(
                f"\n{'─'*60}\n🔍 Search: {part_number}\n❌ {msg}\n{similar_text}"
            )
            return

        # Automatically process all matches (single or multiple)
        self._set_status(f"Found {len(matches)} occurrence(s) — running traversal for all")
        self._append_output(
            f"\n{'─'*60}\n🔍 Search: {part_number}\n"
            f"✓ Found {len(matches)} occurrence(s). Processing all...\n"
        )
        self._run_traversal_for_rows(matches)

    def _run_traversal_for_rows(self, rows: list[BOMRow]):
        """Execute traversal for each row sequentially in a thread and aggregate results."""
        self._set_status("Running traversal…")
        self._analyze_btn.configure(state="disabled", text="Traversing…")
        self._progress.configure(mode="indeterminate")
        self._progress.start()

        def _work():
            results: list[tuple[BOMRow, TraversalResult]] = []
            for row in rows:
                r = self._engine.traverse(row)
                results.append((row, r))
            self.after(0, lambda: self._on_traversal_done(results))

        threading.Thread(target=_work, daemon=True).start()

    def _on_traversal_done(self, results: list[tuple[BOMRow, TraversalResult]]):
        self._progress.stop()
        self._progress.configure(mode="determinate")
        self._progress.set(1)
        self._analyze_btn.configure(state="normal", text="Analyze BOM")

        # Render each individual result
        for bom_row, result in results:
            self._render_result(bom_row, result)

        # Calculate and display grand total
        grand_total = sum(result.cumulative_qty for _, result in results)
        self._render_grand_total(grand_total, len(results))

        self._set_status(
            f"Done — {len(results)} traversal(s) completed", (SUCCESS, SUCCESS)
        )

    def _render_result(self, bom_row: BOMRow, result: TraversalResult):
        sep = "═" * 60
        self._append_output(f"\n{sep}")
        self._append_output(f"📦 Part: {bom_row.number}  (Data Row {bom_row.row_index})")
        self._append_output(sep)

        for line in result.audit_lines:
            self._append_output(line)

        self._append_output(sep + "\n")

    def _render_grand_total(self, grand_total: float, count: int):
        """Display the grand total summary banner at the bottom of the output."""
        sep = "═" * 60
        self._append_output(f"\n{sep}")
        self._append_output(f"🏆 GRAND TOTAL CONSOLIDATED QUANTITY")
        self._append_output(sep)
        self._append_output(f"Total Instances Traced: {count}")
        self._append_output(f"Grand Total Consolidated Quantity: {_fmt(grand_total)}")
        self._append_output(sep + "\n")


# ─────────────────────────────────────────────────────────────────────────────
# Entry point
# ─────────────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    app = BOMAnalyzerApp()
    app.mainloop()
