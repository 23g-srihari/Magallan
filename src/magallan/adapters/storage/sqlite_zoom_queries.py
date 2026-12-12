"""SQLite aggregation queries powering Zoom 1 (repo overview) and Zoom 2 (folder overview)."""

import sqlite3
from datetime import datetime

from magallan.adapters.storage.sqlite_fts import SYMBOL_SELECT_COLUMNS, _row_to_symbol_chunk
from magallan.adapters.storage.sqlite_zoom_graph import fetch_cross_boundary_edges
from magallan.domain.contracts import FileSkeleton, SymbolChunk
from magallan.domain.zoom.budget import is_test_file_path
from magallan.domain.zoom.contracts import (
    FolderStat,
    FolderSummaryInput,
    HubTargetStat,
    LanguageStat,
    OverviewSummaryInput,
)

DOC_MANIFEST_PRIORITY: dict[str, int] = {
    "readme.md": 0,
    "readme.rst": 1,
    "readme.txt": 2,
    "readme": 3,
    "pyproject.toml": 4,
    "package.json": 5,
    "cargo.toml": 6,
    "go.mod": 7,
    "maintainers": 8,
    "build.gn": 9,
    "cmakelists.txt": 10,
}
ENTRYPOINT_NAMES: tuple[str, ...] = (
    "main",
    "cli",
    "app",
    "create_app",
    "serve",
    "run",
    "run_server",
    "start_server",
    "handler",
)
TOP_FOLDER_SQL = (
    "CASE WHEN instr(file_path, '/') > 0 "
    "THEN substr(file_path, 1, instr(file_path, '/') - 1) "
    "ELSE '(root)' END"
)


def _fetch_doc_excerpts(connection: sqlite3.Connection) -> tuple[FileSkeleton, ...]:
    names = tuple(DOC_MANIFEST_PRIORITY)
    placeholders = ", ".join("?" for _ in names)
    rows = connection.execute(
        "SELECT file_path, language, file_hash, skeleton_text, token_count, line_count, indexed_at "
        f"FROM files WHERE lower(file_path) IN ({placeholders})",
        names,
    ).fetchall()
    excerpts = [
        FileSkeleton(
            file_path=str(row[0]),
            language=str(row[1]),
            file_hash=str(row[2]),
            skeleton_text=str(row[3]),
            token_count=int(row[4]),
            line_count=int(row[5]),
            indexed_at=datetime.fromisoformat(str(row[6])),
        )
        for row in rows
    ]
    excerpts.sort(
        key=lambda skel: (DOC_MANIFEST_PRIORITY.get(skel.file_path.lower(), 99), skel.file_path)
    )
    return tuple(excerpts[:3])


def _fetch_top_symbols_for_file(
    connection: sqlite3.Connection,
    file_path: str,
    limit: int = 3,
) -> tuple[SymbolChunk, ...]:
    rows = connection.execute(
        f"SELECT {SYMBOL_SELECT_COLUMNS} FROM symbols WHERE file_path = ? "
        "ORDER BY CASE WHEN kind IN ('class', 'interface', 'struct') THEN 0 "
        "WHEN kind = 'function' THEN 1 ELSE 2 END, token_count DESC, start_line ASC LIMIT ?",
        (file_path, limit),
    ).fetchall()
    return tuple(_row_to_symbol_chunk(row) for row in rows)


def _fetch_hub_targets(connection: sqlite3.Connection) -> tuple[HubTargetStat, ...]:
    rows = connection.execute(
        "SELECT target_file, COUNT(*) AS ref_cnt FROM edges "
        "WHERE target_file IS NOT NULL AND trim(target_file) != '' "
        "GROUP BY target_file ORDER BY ref_cnt DESC, target_file ASC LIMIT 8"
    ).fetchall()
    return tuple(
        HubTargetStat(
            file_path=str(row[0]),
            incoming_edge_count=int(row[1]),
            symbols=_fetch_top_symbols_for_file(connection, str(row[0]), limit=2),
        )
        for row in rows
    )


def _fetch_entrypoints(connection: sqlite3.Connection) -> tuple[SymbolChunk, ...]:
    placeholders = ", ".join("?" for _ in ENTRYPOINT_NAMES)
    rows = connection.execute(
        f"SELECT {SYMBOL_SELECT_COLUMNS} FROM symbols WHERE name IN ({placeholders}) "
        "ORDER BY start_line ASC, file_path ASC LIMIT 24",
        ENTRYPOINT_NAMES,
    ).fetchall()
    candidates = [_row_to_symbol_chunk(row) for row in rows]
    candidates.sort(
        key=lambda sym: (
            1 if is_test_file_path(sym.file_path) else 0,
            sym.file_path,
            sym.start_line,
        )
    )
    return tuple(candidates[:8])


def _fetch_folder_highlights(
    connection: sqlite3.Connection,
    folder_path: str,
    limit: int = 2,
) -> tuple[SymbolChunk, ...]:
    if folder_path == "(root)":
        clause = "instr(file_path, '/') = 0"
        query_args: tuple[object, ...] = (limit,)
    else:
        clause = "(file_path = ? OR file_path LIKE ?)"
        query_args = (folder_path, f"{folder_path}/%", limit)
    sql = (
        f"SELECT {SYMBOL_SELECT_COLUMNS} FROM symbols WHERE {clause} "
        "ORDER BY CASE WHEN kind IN ('class', 'interface', 'struct') THEN 0 "
        "WHEN kind = 'function' THEN 1 ELSE 2 END, token_count DESC, start_line ASC LIMIT ?"
    )
    rows = connection.execute(sql, query_args).fetchall()
    return tuple(_row_to_symbol_chunk(row) for row in rows)


def _fetch_top_folders(
    connection: sqlite3.Connection,
    max_folders: int,
) -> tuple[tuple[FolderStat, ...], int]:
    file_rows = connection.execute(
        f"SELECT {TOP_FOLDER_SQL} AS folder, COUNT(*) AS cnt, COALESCE(SUM(line_count), 0) "
        "FROM files GROUP BY folder ORDER BY cnt DESC, folder ASC"
    ).fetchall()
    sym_rows = connection.execute(
        f"SELECT {TOP_FOLDER_SQL} AS folder, COUNT(*) FROM symbols GROUP BY folder"
    ).fetchall()
    lang_rows = connection.execute(
        f"SELECT {TOP_FOLDER_SQL} AS folder, language, COUNT(*) AS cnt "
        "FROM files GROUP BY folder, language ORDER BY cnt DESC, language ASC"
    ).fetchall()
    sym_counts = {str(row[0]): int(row[1]) for row in sym_rows}
    langs_by_folder: dict[str, list[str]] = {}
    for folder, language, _ in lang_rows:
        langs_by_folder.setdefault(str(folder), []).append(str(language))
    top_stats: list[FolderStat] = []
    for folder_raw, file_cnt, line_cnt in file_rows[:max_folders]:
        folder_name = str(folder_raw)
        label = "(root)" if folder_name == "(root)" else f"{folder_name}/"
        highlights = _fetch_folder_highlights(connection, folder_name, limit=2)
        top_stats.append(
            FolderStat(
                folder_path=label,
                file_count=int(file_cnt),
                symbol_count=sym_counts.get(folder_name, 0),
                line_count=int(line_cnt),
                languages=tuple(langs_by_folder.get(folder_name, ())[:4]),
                highlights=highlights,
            )
        )
    return tuple(top_stats), len(file_rows)


def query_repo_overview_data(
    connection: sqlite3.Connection,
    *,
    max_folders: int = 16,
) -> OverviewSummaryInput:
    """Aggregate repo-wide stats, docs, hubs, entrypoints, and folder highlights via SQLite."""
    totals_row = connection.execute(
        "SELECT COUNT(*), COALESCE(SUM(line_count), 0) FROM files"
    ).fetchone()
    total_files = int(totals_row[0]) if totals_row else 0
    total_lines = int(totals_row[1]) if totals_row else 0
    if total_files == 0:
        return OverviewSummaryInput()
    sym_row = connection.execute("SELECT COUNT(*) FROM symbols").fetchone()
    total_symbols = int(sym_row[0]) if sym_row else 0
    lang_rows = connection.execute(
        "SELECT language, COUNT(*) AS cnt, COALESCE(SUM(line_count), 0) "
        "FROM files GROUP BY language ORDER BY cnt DESC, language ASC LIMIT 24"
    ).fetchall()
    lang_stats = tuple(
        LanguageStat(language=str(r[0]), file_count=int(r[1]), line_count=int(r[2]))
        for r in lang_rows
    )
    folders, total_folders = _fetch_top_folders(connection, max_folders)
    return OverviewSummaryInput(
        total_files=total_files,
        total_symbols=total_symbols,
        total_lines=total_lines,
        language_stats=lang_stats,
        doc_excerpts=_fetch_doc_excerpts(connection),
        hub_files=_fetch_hub_targets(connection),
        entrypoints=_fetch_entrypoints(connection),
        folder_stats=folders,
        total_folder_count=total_folders,
    )


def _fetch_child_symbol_counts(
    connection: sqlite3.Connection,
    prefix: str,
) -> dict[str, int]:
    rows = connection.execute(
        "SELECT file_path, COUNT(*) FROM symbols WHERE file_path LIKE ? GROUP BY file_path",
        (f"{prefix}%",),
    ).fetchall()
    counts: dict[str, int] = {}
    for raw_path, cnt in rows:
        rel = str(raw_path)[len(prefix) :]
        if "/" in rel:
            child = f"{prefix}{rel.split('/', maxsplit=1)[0]}/"
            counts[child] = counts.get(child, 0) + int(str(cnt))
    return counts


def _collect_immediate_children(
    folder_clean: str,
    file_rows: list[tuple[object, ...]],
    sym_counts: dict[str, int],
) -> tuple[FolderStat, ...]:
    prefix = f"{folder_clean}/"
    counts: dict[str, list[int]] = {}
    langs: dict[str, set[str]] = {}
    for row in file_rows:
        fpath, lang, lines = str(row[0]), str(row[1]), int(str(row[5]))
        if not fpath.startswith(prefix):
            continue
        rel = fpath[len(prefix) :]
        if "/" not in rel:
            continue
        child = f"{prefix}{rel.split('/', maxsplit=1)[0]}/"
        bucket = counts.setdefault(child, [0, 0])
        bucket[0] += 1
        bucket[1] += lines
        langs.setdefault(child, set()).add(lang)
    stats = [
        FolderStat(
            folder_path=child_path,
            file_count=vals[0],
            symbol_count=sym_counts.get(child_path, 0),
            line_count=vals[1],
            languages=tuple(sorted(langs[child_path])[:3]),
        )
        for child_path, vals in counts.items()
    ]
    stats.sort(key=lambda entry: (-entry.file_count, entry.folder_path))
    return tuple(stats[:12])


def query_folder_overview_data(
    connection: sqlite3.Connection,
    folder_path: str,
    *,
    max_items: int = 16,
) -> FolderSummaryInput:
    """Aggregate scoped stats, files, symbols, and cross-module edges for one prefix."""
    clean = folder_path.replace("\\", "/").strip("/")
    prefix_like = f"{clean}/%"
    file_rows = connection.execute(
        "SELECT file_path, language, file_hash, skeleton_text, token_count, line_count, indexed_at "
        "FROM files WHERE file_path = ? OR file_path LIKE ? "
        "ORDER BY line_count DESC, file_path ASC",
        (clean, prefix_like),
    ).fetchall()
    if not file_rows:
        return FolderSummaryInput(folder_path=clean or folder_path)
    lang_map: dict[str, list[int]] = {}
    total_lines = 0
    for row in file_rows:
        lang, lines = str(row[1]), int(str(row[5]))
        total_lines += lines
        bucket = lang_map.setdefault(lang, [0, 0])
        bucket[0] += 1
        bucket[1] += lines
    lang_stats = tuple(
        LanguageStat(language=lang, file_count=vals[0], line_count=vals[1])
        for lang, vals in sorted(lang_map.items(), key=lambda pair: (-pair[1][0], pair[0]))
    )
    sym_cnt_row = connection.execute(
        "SELECT COUNT(*) FROM symbols WHERE file_path = ? OR file_path LIKE ?",
        (clean, prefix_like),
    ).fetchone()
    sym_rows = connection.execute(
        f"SELECT {SYMBOL_SELECT_COLUMNS} FROM symbols WHERE file_path = ? OR file_path LIKE ? "
        "ORDER BY CASE WHEN kind IN ('class', 'interface', 'struct') THEN 0 "
        "WHEN kind = 'function' THEN 1 ELSE 2 END, token_count DESC, start_line ASC LIMIT ?",
        (clean, prefix_like, max_items),
    ).fetchall()
    external_in, external_out = fetch_cross_boundary_edges(connection, clean, prefix_like)
    child_sym_counts = _fetch_child_symbol_counts(connection, f"{clean}/")
    skeletons = tuple(
        FileSkeleton(
            file_path=str(r[0]),
            language=str(r[1]),
            file_hash=str(r[2]),
            skeleton_text=str(r[3]),
            token_count=int(str(r[4])),
            line_count=int(str(r[5])),
            indexed_at=datetime.fromisoformat(str(r[6])),
        )
        for r in file_rows[:max_items]
    )
    return FolderSummaryInput(
        folder_path=clean,
        file_count=len(file_rows),
        symbol_count=int(sym_cnt_row[0]) if sym_cnt_row else 0,
        line_count=total_lines,
        language_stats=lang_stats,
        child_folders=_collect_immediate_children(clean, file_rows, child_sym_counts),
        file_skeletons=skeletons,
        key_symbols=tuple(_row_to_symbol_chunk(r) for r in sym_rows),
        external_incoming=external_in,
        external_outgoing=external_out,
    )
