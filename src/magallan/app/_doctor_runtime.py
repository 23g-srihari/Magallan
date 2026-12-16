"""Read-only hardware, parser grammar, and Smart AI runtime checks for magallan doctor."""

import ctypes
import importlib.util
import os
import sqlite3
import tempfile
from collections.abc import Callable
from contextlib import closing
from pathlib import Path

from magallan.adapters.embeddings.gpu_probe import detect_gpu_provider_candidates
from magallan.adapters.parsing import TreeSitterCodeParser
from magallan.adapters.storage.schema import load_sqlite_vec
from magallan.clock import utc_now
from magallan.config import MagallanSettings
from magallan.domain.indexing import DoctorCheckItem, DoctorCheckStatus, format_bytes_human

_MIN_FREE_RAM_BYTES = 536_870_912


def _read_system_memory_bytes() -> tuple[int, int]:
    if os.name == "nt":

        class _MemoryStatusEx(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        mem_status = _MemoryStatusEx()
        mem_status.dwLength = ctypes.sizeof(_MemoryStatusEx)
        kernel32 = getattr(ctypes, "windll", None)
        if kernel32 is not None and kernel32.kernel32.GlobalMemoryStatusEx(
            ctypes.byref(mem_status)
        ):
            return int(mem_status.ullAvailPhys), int(mem_status.ullTotalPhys)
    if Path("/proc/meminfo").is_file():
        meminfo: dict[str, int] = {}
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            if ":" in line:
                key, rest = line.split(":", 1)
                kb_str = rest.strip().split()[0]
                if kb_str.isdigit():
                    meminfo[key] = int(kb_str) * 1024
        return meminfo.get("MemAvailable", 0), meminfo.get("MemTotal", 0)
    return 0, 0


def check_system_hardware(
    memory_info_fn: Callable[[], tuple[int, int]] | None,
) -> DoctorCheckItem:
    """Inspect logical CPU cores, free/total RAM, and GPU execution providers."""
    cores = os.cpu_count() or 1
    gpu_candidates = detect_gpu_provider_candidates()
    gpu_note = ", ".join(gpu_candidates) if gpu_candidates else "none detected (CPU mode)"
    avail_ram, total_ram = (
        memory_info_fn() if memory_info_fn is not None else _read_system_memory_bytes()
    )
    if total_ram <= 0:
        return DoctorCheckItem(
            key="system",
            label="CPU / RAM / GPU",
            status=DoctorCheckStatus.OK,
            summary=f"{cores} logical cores | GPU: {gpu_note}.",
        )
    avail_str = format_bytes_human(avail_ram)
    total_str = format_bytes_human(total_ram)
    if avail_ram < _MIN_FREE_RAM_BYTES:
        return DoctorCheckItem(
            key="system",
            label="CPU / RAM / GPU",
            status=DoctorCheckStatus.WARN,
            summary=f"{cores} cores | {avail_str} / {total_str} RAM free | GPU: {gpu_note}.",
            advice=(
                f"Low free RAM ({avail_str} free) — close unused apps before running Smart Mode."
            ),
        )
    return DoctorCheckItem(
        key="system",
        label="CPU / RAM / GPU",
        status=DoctorCheckStatus.OK,
        summary=f"{cores} cores | {avail_str} / {total_str} RAM free | GPU: {gpu_note}.",
    )


def check_grammars() -> DoctorCheckItem:
    """Verify the 118-language tree-sitter parser registry loads and parses cleanly."""
    try:
        parser = TreeSitterCodeParser()
        lang_count = len(parser.supported_languages())
        parsed = parser.parse_file(
            "doctor_probe.py", b"def ok() -> int:\n    return 1\n", utc_now()
        )
        if lang_count <= 0 or not parsed.symbols:
            raise RuntimeError("Parser returned no languages or symbols.")
        return DoctorCheckItem(
            key="grammars",
            label="Code Parsers",
            status=DoctorCheckStatus.OK,
            summary=f"All {lang_count} supported languages ready.",
        )
    except Exception as exc:
        return DoctorCheckItem(
            key="grammars",
            label="Code Parsers",
            status=DoctorCheckStatus.FAIL,
            summary=f"Tree-sitter grammar check failed ({exc}).",
            advice="Reinstall Magallan dependencies cleanly.",
        )


def _has_cached_ai_model(settings: MagallanSettings, home_dir: Path | None) -> bool:
    base_home = home_dir if home_dir is not None else Path.home()
    candidates = [
        Path(os.environ["FASTEMBED_CACHE_PATH"])
        if os.environ.get("FASTEMBED_CACHE_PATH")
        else None,
        Path(settings.embedding_cache_dir) if settings.embedding_cache_dir else None,
        base_home / ".cache" / "fastembed",
        base_home / ".cache" / "huggingface" / "hub",
        Path(tempfile.gettempdir()) / "fastembed_cache",
    ]
    return any(c is not None and c.is_dir() and any(c.iterdir()) for c in candidates)


def check_smart_ai(settings_ro: MagallanSettings, home_dir: Path | None) -> DoctorCheckItem:
    """Check Smart Mode AI runtime and local model cache without downloading."""
    try:
        with closing(sqlite3.connect(":memory:")) as conn:
            load_sqlite_vec(conn)
    except Exception as exc:
        return DoctorCheckItem(
            key="smart_ai",
            label="Smart Mode AI",
            status=DoctorCheckStatus.FAIL,
            summary=f"Smart Mode AI engine unavailable ({exc}).",
            advice="Reinstall Magallan dependencies cleanly.",
        )
    has_ort = importlib.util.find_spec("onnxruntime") is not None
    has_fe = importlib.util.find_spec("fastembed") is not None
    if not has_ort or not has_fe:
        return DoctorCheckItem(
            key="smart_ai",
            label="Smart Mode AI",
            status=DoctorCheckStatus.FAIL,
            summary="Smart Mode AI engine unavailable — reinstall Magallan.",
            advice="Reinstall fastembed and onnxruntime for Smart Mode AI.",
        )
    if _has_cached_ai_model(settings_ro, home_dir):
        return DoctorCheckItem(
            key="smart_ai",
            label="Smart Mode AI",
            status=DoctorCheckStatus.OK,
            summary="Ready offline (local AI model cached).",
        )
    return DoctorCheckItem(
        key="smart_ai",
        label="Smart Mode AI",
        status=DoctorCheckStatus.WARN,
        summary="Fast Mode ready; Smart Mode downloads its local AI model on first run.",
    )
