from __future__ import annotations

import threading
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Callable

from mak_converter.converter import convert_file
from mak_converter.video_converter import convert_video

_IMAGE_EXTENSIONS = {".heic", ".heif"}
_VIDEO_EXTENSIONS = {".mov", ".hevc"}


class FileStatus(Enum):
    PENDING = "pending"
    CONVERTING = "converting"
    DONE = "done"
    ERROR = "error"


@dataclass
class ProgressEvent:
    src: Path
    status: FileStatus
    message: str = ""


class ConversionWorker:
    def __init__(
        self,
        files: list[Path],
        dest_dir: Path,
        dest_relative_to: str = "exe",
        fmt: str = "JPEG",
        codec: str = "h264",
        on_progress: Callable[[ProgressEvent], None] | None = None,
        on_done: Callable[[], None] | None = None,
    ) -> None:
        self._files = files
        self._dest_dir = dest_dir
        self._dest_relative_to = dest_relative_to
        self._fmt = fmt
        self._codec = codec
        self._on_progress = on_progress or (lambda e: None)
        self._on_done = on_done or (lambda: None)
        self._cancel_event = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def cancel(self) -> None:
        self._cancel_event.set()

    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _run(self) -> None:
        for src in self._files:
            if self._cancel_event.is_set():
                break
            self._on_progress(ProgressEvent(src=src, status=FileStatus.CONVERTING))
            try:
                ext = src.suffix.lower()

                dest = self._dest_dir
                if not self._dest_dir.is_absolute() and self._dest_relative_to == 'file':
                    dest = src.parent.resolve() / self._dest_dir

                if ext in _IMAGE_EXTENSIONS:
                    convert_file(src, dest, self._fmt)
                elif ext in _VIDEO_EXTENSIONS:
                    convert_video(src, dest, self._codec)
                else:
                    raise ValueError(f"Unsupported file type '{src.suffix}'")
                self._on_progress(ProgressEvent(src=src, status=FileStatus.DONE))
            except Exception as exc:
                self._on_progress(
                    ProgressEvent(src=src, status=FileStatus.ERROR, message=str(exc))
                )
        self._on_done()
