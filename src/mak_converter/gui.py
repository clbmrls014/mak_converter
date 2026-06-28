from __future__ import annotations

import queue
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from tkinterdnd2 import DND_FILES, TkinterDnD

from mak_converter.worker import ConversionWorker, FileStatus, ProgressEvent

_ACCEPTED = {".heic", ".heif", ".mov", ".hevc"}
_STATUS_ICONS = {
    FileStatus.PENDING: "·",
    FileStatus.CONVERTING: "⟳",
    FileStatus.DONE: "✓",
    FileStatus.ERROR: "✗",
}


def _parse_drop_data(data: str) -> list[Path]:
    """Parse tkinterdnd2 drop event data into Paths.

    Paths with spaces are brace-enclosed; multiple paths are space-separated.
    """
    paths: list[Path] = []
    current: list[str] = []
    in_braces = False
    for ch in data:
        if ch == "{":
            in_braces = True
        elif ch == "}":
            in_braces = False
            if current:
                paths.append(Path("".join(current)))
                current = []
        elif ch == " " and not in_braces:
            if current:
                paths.append(Path("".join(current)))
                current = []
        else:
            current.append(ch)
    if current:
        paths.append(Path("".join(current)))
    return paths


def _collect_files(paths: list[Path]) -> list[Path]:
    """Expand directories; keep only accepted file types."""
    files: list[Path] = []
    for p in paths:
        if p.is_dir():
            files.extend(
                f for f in sorted(p.iterdir())
                if f.is_file() and f.suffix.lower() in _ACCEPTED
            )
        elif p.is_file() and p.suffix.lower() in _ACCEPTED:
            files.append(p)
    return files


class ConverterApp(TkinterDnD.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("mak converter")
        self.resizable(True, True)
        self.minsize(500, 580)

        self._queued: list[Path] = []
        self._event_queue: queue.Queue[ProgressEvent | None] = queue.Queue()
        self._worker: ConversionWorker | None = None
        self._row_ids: dict[Path, str] = {}

        self._fmt = tk.StringVar(value="JPEG")
        self._codec = tk.StringVar(value="h264")
        self._output_dir = tk.StringVar(value="./converted")
        self._output_relative_to = tk.StringVar(value="exe")

        self._build_ui()

    def _build_ui(self) -> None:
        pad = {"padx": 10, "pady": 5}

        # Drop zone
        drop_frame = tk.Frame(self, relief="groove", bd=2, bg="#eef2ff", height=90)
        drop_frame.pack(fill="x", **pad)
        drop_frame.pack_propagate(False)

        self._drop_label = tk.Label(
            drop_frame,
            text="Drop files or folders here\n(or click to browse)",
            bg="#eef2ff",
            fg="#555",
            font=("Segoe UI", 11),
            cursor="hand2",
        )
        self._drop_label.pack(expand=True, fill="both")
        self._drop_label.bind("<Button-1>", self._browse_files)

        for widget in (drop_frame, self._drop_label):
            widget.drop_target_register(DND_FILES)
            widget.dnd_bind("<<Drop>>", self._on_drop)

        # File list
        list_outer = tk.Frame(self)
        list_outer.pack(fill="x", **pad)

        tk.Label(list_outer, text="Queued files:", anchor="w").pack(fill="x")

        list_inner = tk.Frame(list_outer)
        list_inner.pack(fill="x")

        list_scroll = tk.Scrollbar(list_inner, orient="vertical")
        self._file_listbox = tk.Listbox(
            list_inner, height=4, yscrollcommand=list_scroll.set, selectmode="extended"
        )
        list_scroll.config(command=self._file_listbox.yview)
        self._file_listbox.pack(side="left", fill="x", expand=True)
        list_scroll.pack(side="left", fill="y")

        tk.Button(list_inner, text="Remove", command=self._remove_selected).pack(
            side="left", padx=(6, 0), anchor="n"
        )
        tk.Button(list_inner, text="Clear", command=self._clear_files).pack(
            side="left", padx=(4, 0), anchor="n"
        )

        # Options
        opt_frame = tk.LabelFrame(self, text="Options", padx=8, pady=4)
        opt_frame.pack(fill="x", **pad)

        fmt_row = tk.Frame(opt_frame)
        fmt_row.pack(fill="x", pady=2)
        tk.Label(fmt_row, text="Format:", width=8, anchor="w").pack(side="left")
        for val, label in (("JPEG", "JPEG"), ("PNG", "PNG")):
            tk.Radiobutton(fmt_row, text=label, variable=self._fmt, value=val).pack(side="left")

        codec_row = tk.Frame(opt_frame)
        codec_row.pack(fill="x", pady=2)
        tk.Label(codec_row, text="Codec:", width=8, anchor="w").pack(side="left")
        for val, label in (("h264", "H.264"), ("h265", "H.265")):
            tk.Radiobutton(codec_row, text=label, variable=self._codec, value=val).pack(side="left")

        out_row = tk.Frame(opt_frame)
        out_row.pack(fill="x", pady=2)
        tk.Label(out_row, text="Output:", width=8, anchor="w").pack(side="left")
        tk.Entry(out_row, textvariable=self._output_dir).pack(side="left", fill="x", expand=True)
        tk.Button(out_row, text="Browse", command=self._browse_output).pack(
            side="left", padx=(4, 0)
        )

        destrel_row = tk.Frame(opt_frame)
        destrel_row.pack(fill="x", pady=2)
        tk.Label(destrel_row, text="Output relative to:", width=8, anchor="w").pack(side="left")
        for val, label in (("exe", "executable"), ("file", "source file")):
            tk.Radiobutton(destrel_row, text=label, variable=self._output_relative_to, value=val).pack(side="left")

        # Convert button
        self._convert_btn = tk.Button(
            self,
            text="Convert",
            command=self._on_convert_click,
            font=("Segoe UI", 11, "bold"),
            bg="#3a7bd5",
            fg="white",
            activebackground="#2d5fa3",
            activeforeground="white",
            relief="flat",
            pady=6,
        )
        self._convert_btn.pack(fill="x", padx=10, pady=(4, 8))

        # Results treeview
        results_frame = tk.LabelFrame(self, text="Results", padx=4, pady=4)
        results_frame.pack(fill="both", expand=True, **pad)

        cols = ("file", "status")
        self._tree = ttk.Treeview(results_frame, columns=cols, show="headings", height=8)
        self._tree.heading("file", text="File")
        self._tree.heading("status", text="Status")
        self._tree.column("file", stretch=True, minwidth=140)
        self._tree.column("status", width=220, minwidth=80, stretch=True)

        tree_scroll = tk.Scrollbar(results_frame, orient="vertical", command=self._tree.yview)
        self._tree.configure(yscrollcommand=tree_scroll.set)
        self._tree.pack(side="left", fill="both", expand=True)
        tree_scroll.pack(side="right", fill="y")

        self._tree_menu = tk.Menu(self, tearoff=0)
        self._tree_menu.add_command(label="Copy status", command=self._copy_status)
        self._tree.bind("<Button-3>", self._show_tree_menu)
        self._tree.bind("<Control-c>", lambda _e: self._copy_status())

        self._tree.tag_configure("done", foreground="#1a7a1a")
        self._tree.tag_configure("error", foreground="#c0392b")
        self._tree.tag_configure("converting", foreground="#2471a3")

    # ── Event handlers ────────────────────────────────────────────────────

    def _show_tree_menu(self, event: tk.Event) -> None:
        iid = self._tree.identify_row(event.y)
        if iid:
            self._tree.selection_set(iid)
            self._tree_menu.tk_popup(event.x_root, event.y_root)

    def _copy_status(self) -> None:
        selected = self._tree.selection()
        if not selected:
            return
        lines = [self._tree.set(iid, "status") for iid in selected]
        self.clipboard_clear()
        self.clipboard_append("\n".join(lines))

    def _on_drop(self, event: tk.Event) -> None:
        self._add_files(_collect_files(_parse_drop_data(event.data)))

    def _browse_files(self, _event: object = None) -> None:
        paths = filedialog.askopenfilenames(
            title="Select files",
            filetypes=[
                ("Supported files", "*.heic *.heif *.mov *.hevc"),
                ("All files", "*.*"),
            ],
        )
        self._add_files(_collect_files([Path(p) for p in paths]))

    def _browse_output(self) -> None:
        d = filedialog.askdirectory(title="Select output folder")
        if d:
            self._output_dir.set(d)

    def _add_files(self, files: list[Path]) -> None:
        for f in files:
            if f not in self._queued:
                self._queued.append(f)
                self._file_listbox.insert("end", f.name)

    def _remove_selected(self) -> None:
        for idx in reversed(self._file_listbox.curselection()):
            self._queued.pop(idx)
            self._file_listbox.delete(idx)

    def _clear_files(self) -> None:
        self._queued.clear()
        self._file_listbox.delete(0, "end")

    # ── Conversion ────────────────────────────────────────────────────────

    def _on_convert_click(self) -> None:
        if self._worker and self._worker.is_running():
            self._worker.cancel()
            self._convert_btn.config(text="Cancelling…", state="disabled")
            return

        if not self._queued:
            messagebox.showinfo("No files", "Add some files to convert first.")
            return

        dest_dir = Path(self._output_dir.get() or "./converted")

        for item in self._tree.get_children():
            self._tree.delete(item)

        self._row_ids = {}
        for f in self._queued:
            iid = self._tree.insert("", "end", values=(f.name, "· pending"))
            self._row_ids[f] = iid

        self._convert_btn.config(
            text="Cancel", bg="#c0392b", activebackground="#922b21", state="normal"
        )

        self._worker = ConversionWorker(
            files=list(self._queued),
            dest_dir=dest_dir,
            dest_relative_to=self._output_relative_to.get(),
            fmt=self._fmt.get(),
            codec=self._codec.get(),
            on_progress=self._event_queue.put,
            on_done=lambda: self._event_queue.put(None),
        )
        self._worker.start()
        self.after(100, self._poll_queue)

    def _poll_queue(self) -> None:
        try:
            while True:
                item = self._event_queue.get_nowait()
                if item is None:
                    self._on_conversion_done()
                    return
                self._handle_event(item)
        except queue.Empty:
            pass
        self.after(100, self._poll_queue)

    def _handle_event(self, event: ProgressEvent) -> None:
        iid = self._row_ids.get(event.src)
        if iid is None:
            return
        icon = _STATUS_ICONS.get(event.status, "·")
        tag = event.status.value
        msg = event.message or event.status.value
        self._tree.item(iid, values=(event.src.name, f"{icon} {msg}"), tags=(tag,))
        self._tree.see(iid)

    def _on_conversion_done(self) -> None:
        self._convert_btn.config(
            text="Convert", bg="#3a7bd5", activebackground="#2d5fa3", state="normal"
        )


def run_gui() -> None:
    app = ConverterApp()
    app.mainloop()


if __name__ == "__main__":
    run_gui()
