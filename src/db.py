#!/usr/bin/env python3
"""Atomic state, deduplication, and Excel/CSV/Markdown database for Instagram Reels."""

from __future__ import annotations

import argparse
import csv
import fcntl
import json
import os
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATE_DIR = ROOT / "state"
OUTPUT_DIR = ROOT / "output"
BUFFER_READY = ROOT / "buffer" / "ready"
BUFFER_REC = ROOT / "buffer" / "recording"

SEEN_PATH = STATE_DIR / "seen.jsonl"
STATUS_PATH = STATE_DIR / "status.json"
IDEAS_JSONL = OUTPUT_DIR / "ideas.jsonl"
IDEAS_CSV = OUTPUT_DIR / "ideas.csv"
IDEAS_XLSX = OUTPUT_DIR / "ideas.xlsx"
IDEAS_MD = OUTPUT_DIR / "ideas.md"

CSV_FIELDS = [
    "timestamp",
    "account",
    "score",
    "passed",
    "title",
    "url",
    "views",
    "likes",
    "comments",
    "shares",
    "saves",
    "niche",
    "format",
    "visual_style",
    "why",
    "adaptation",
]

XLSX_COLUMNS = [
    ("Название", "title", 34),
    ("Ссылка", "url", 38),
    ("Аккаунт / Язык", "account", 14),
    ("Оценка", "score", 9),
    ("Просмотры", "views", 13),
    ("Лайки", "likes", 11),
    ("Комментарии", "comments", 13),
    ("Shares", "shares", 11),
    ("Saves", "saves", 11),
    ("Ниша", "niche", 16),
    ("Формат", "format", 16),
    ("Описание визуала", "visual_style", 34),
    ("Почему выбрал", "why", 36),
    ("Как адаптировать (идеи / темы роликов)", "adaptation", 46),
    ("Дата", "timestamp", 20),
]


def _lock_file(f) -> None:
    try:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX)
    except Exception:
        pass


def _unlock_file(f) -> None:
    try:
        fcntl.flock(f.fileno(), fcntl.LOCK_UN)
    except Exception:
        pass


def ensure_dirs() -> None:
    for p in (STATE_DIR, OUTPUT_DIR, BUFFER_READY, BUFFER_REC):
        p.mkdir(parents=True, exist_ok=True)


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def load_seen_keys() -> set[str]:
    ensure_dirs()
    keys: set[str] = set()
    if not SEEN_PATH.exists():
        return keys
    with SEEN_PATH.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
                if rec.get("key"):
                    keys.add(str(rec["key"]))
            except json.JSONDecodeError:
                continue
    return keys


def mark_seen(key: str, status: str, url: str = "", metric: int | None = None, reason: str = "") -> None:
    ensure_dirs()
    rec = {
        "timestamp": now_iso(),
        "key": key,
        "status": status,
        "url": url,
        "metric": metric,
        "reason": reason,
    }
    with SEEN_PATH.open("a", encoding="utf-8") as f:
        _lock_file(f)
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        _unlock_file(f)


def update_status(section: str, data: dict) -> None:
    ensure_dirs()
    lock_path = STATE_DIR / "status.lock"
    with lock_path.open("w", encoding="utf-8") as lf:
        _lock_file(lf)
        state: dict = {}
        if STATUS_PATH.exists():
            try:
                state = json.loads(STATUS_PATH.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                state = {}
        merged = state.get(section, {})
        merged.update(data)
        merged["updated_at"] = now_iso()
        state[section] = merged
        tmp = STATE_DIR / f"status.{os.getpid()}.tmp"
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, STATUS_PATH)
        _unlock_file(lf)


def normalize_record(payload: dict) -> dict:
    return {
        "timestamp": payload.get("timestamp") or now_iso(),
        "account": payload.get("account", "en"),
        "score": payload.get("score", 0),
        "passed": bool(payload.get("passed", False)),
        "title": payload.get("title", ""),
        "url": payload.get("url", ""),
        "views": "" if payload.get("views") is None else payload.get("views"),
        "likes": "" if payload.get("likes") is None else payload.get("likes"),
        "comments": "" if payload.get("comments") is None else payload.get("comments"),
        "shares": "" if payload.get("shares") is None else payload.get("shares"),
        "saves": "" if payload.get("saves") is None else payload.get("saves"),
        "niche": payload.get("niche", ""),
        "format": payload.get("format", ""),
        "visual_style": payload.get("visual_style", ""),
        "why": payload.get("why", ""),
        "adaptation": payload.get("adaptation", ""),
    }


def export_xlsx() -> str:
    ensure_dirs()
    import openpyxl  # type: ignore
    from openpyxl.styles import Alignment, Font, PatternFill  # type: ignore
    from openpyxl.utils import get_column_letter  # type: ignore

    rows: list[dict] = []
    if IDEAS_JSONL.exists():
        for ln in IDEAS_JSONL.read_text(encoding="utf-8").splitlines():
            ln = ln.strip()
            if not ln:
                continue
            try:
                rec = normalize_record(json.loads(ln))
                if rec["passed"]:
                    rows.append(rec)
            except json.JSONDecodeError:
                continue

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Reels Ideas"

    header_fill = PatternFill(start_color="1F2937", end_color="1F2937", fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True, size=11)
    link_font = Font(color="2563EB", underline="single")
    wrap_top = Alignment(wrap_text=True, vertical="top")
    center_top = Alignment(horizontal="center", vertical="top", wrap_text=True)

    for col_idx, (label, _key, width) in enumerate(XLSX_COLUMNS, start=1):
        cell = ws.cell(row=1, column=col_idx, value=label)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        ws.column_dimensions[get_column_letter(col_idx)].width = width
    ws.row_dimensions[1].height = 28

    for row_idx, rec in enumerate(rows, start=2):
        for col_idx, (_label, key, _width) in enumerate(XLSX_COLUMNS, start=1):
            val = rec.get(key, "")
            cell = ws.cell(row=row_idx, column=col_idx, value=val)
            if key == "url" and isinstance(val, str) and val.startswith("http"):
                cell.hyperlink = val
                cell.font = link_font
                cell.alignment = wrap_top
            elif key in ("score", "views", "likes", "comments", "shares", "saves", "account"):
                cell.alignment = center_top
            else:
                cell.alignment = wrap_top

    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(XLSX_COLUMNS))}{max(1, len(rows) + 1)}"

    tmp = IDEAS_XLSX.with_suffix(".tmp.xlsx")
    wb.save(tmp)
    os.replace(tmp, IDEAS_XLSX)
    return str(IDEAS_XLSX)


def save_idea(payload: dict) -> None:
    ensure_dirs()
    record = normalize_record(payload)

    with IDEAS_JSONL.open("a", encoding="utf-8") as f:
        _lock_file(f)
        f.write(json.dumps(record, ensure_ascii=False) + "\n")
        _unlock_file(f)

    if record["passed"]:
        write_header = not IDEAS_CSV.exists() or IDEAS_CSV.stat().st_size == 0
        with IDEAS_CSV.open("a", encoding="utf-8", newline="") as f:
            _lock_file(f)
            writer = csv.DictWriter(f, fieldnames=CSV_FIELDS)
            if write_header:
                writer.writeheader()
            writer.writerow(record)
            _unlock_file(f)

        if not IDEAS_MD.exists() or IDEAS_MD.stat().st_size == 0:
            IDEAS_MD.write_text("# База найденных Reels\n\n", encoding="utf-8")

        card = (
            f"## [{record['score']}/10] {record['title']}\n"
            f"- **Аккаунт:** `{record['account']}` | **Ниша:** `{record['niche']}` | **Формат:** `{record['format']}`\n"
            f"- **Визуал:** {record['visual_style']}\n"
            f"- **Метрики:** views=`{record['views']}` | likes=`{record['likes']}` | comments=`{record['comments']}` | shares=`{record['shares']}` | saves=`{record['saves']}`\n"
            f"- **Ссылка:** {record['url']}\n"
            f"- **Дата:** {record['timestamp']}\n"
            f"- **Почему выбрал:** {record['why']}\n"
            f"- **Идеи / темы для адаптации:** {record['adaptation']}\n\n---\n\n"
        )
        with IDEAS_MD.open("a", encoding="utf-8") as f:
            _lock_file(f)
            f.write(card)
            _unlock_file(f)

        try:
            export_xlsx()
        except Exception as e:
            print(f"[db] warning: xlsx export failed: {e}")


def list_ready() -> list[dict]:
    ensure_dirs()
    items = []
    for meta_path in sorted(BUFFER_READY.glob("*.json")):
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            meta["meta_path"] = str(meta_path)
            items.append(meta)
        except Exception:
            continue
    return items


def stats() -> dict:
    ensure_dirs()
    seen_count = len(load_seen_keys())
    ready_count = len(list(BUFFER_READY.glob("*.mp4")))
    ideas_total = 0
    ideas_passed = 0
    if IDEAS_JSONL.exists():
        for ln in IDEAS_JSONL.read_text(encoding="utf-8").splitlines():
            if not ln.strip():
                continue
            try:
                rec = json.loads(ln)
                ideas_total += 1
                if rec.get("passed"):
                    ideas_passed += 1
            except json.JSONDecodeError:
                pass

    status = {}
    if STATUS_PATH.exists():
        try:
            status = json.loads(STATUS_PATH.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            pass

    return {
        "seen_count": seen_count,
        "ready_buffer": ready_count,
        "ideas_analyzed": ideas_total,
        "ideas_passed": ideas_passed,
        "xlsx_exists": IDEAS_XLSX.exists(),
        "status": status,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Instagram Reels database helper")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("stats")
    sub.add_parser("list-ready")
    sub.add_parser("export-xlsx")

    p_save = sub.add_parser("save-idea")
    p_save.add_argument("--json", required=True, help="JSON string or @path/to/file.json")

    p_seen = sub.add_parser("mark-seen")
    p_seen.add_argument("--key", required=True)
    p_seen.add_argument("--status", required=True)
    p_seen.add_argument("--url", default="")
    p_seen.add_argument("--reason", default="")

    p_rm = sub.add_parser("cleanup-clip")
    p_rm.add_argument("--path", required=True, action="append", help="File path(s) inside buffer/")

    args = parser.parse_args()

    if args.cmd == "stats":
        print(json.dumps(stats(), ensure_ascii=False, indent=2))
    elif args.cmd == "list-ready":
        print(json.dumps(list_ready(), ensure_ascii=False, indent=2))
    elif args.cmd == "export-xlsx":
        out = export_xlsx()
        print(json.dumps({"ok": True, "xlsx": out}, ensure_ascii=False))
    elif args.cmd == "save-idea":
        raw = args.json
        payload = json.loads(Path(raw[1:]).read_text(encoding="utf-8")) if raw.startswith("@") else json.loads(raw)
        save_idea(payload)
        print(json.dumps({"ok": True, "passed": bool(payload.get("passed", False))}, ensure_ascii=False))
    elif args.cmd == "mark-seen":
        mark_seen(args.key, args.status, url=args.url, reason=args.reason)
        print(json.dumps({"ok": True}, ensure_ascii=False))
    elif args.cmd == "cleanup-clip":
        buffer_root = (ROOT / "buffer").resolve()
        removed = []
        for p_str in args.path:
            p = Path(p_str).resolve()
            if buffer_root in p.parents and p.exists() and p.is_file():
                p.unlink()
                removed.append(str(p))
        print(json.dumps({"ok": True, "removed": removed}, ensure_ascii=False))


if __name__ == "__main__":
    main()
