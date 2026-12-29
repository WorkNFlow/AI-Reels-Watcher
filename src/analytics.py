#!/usr/bin/env python3
"""Auto-updating analytics & trend detector for Instagram Reels (output/analytics.md)."""

from __future__ import annotations

import json
import re
import statistics
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
IDEAS_JSONL = ROOT / "output" / "ideas.jsonl"
ANALYTICS_MD = ROOT / "output" / "analytics.md"
CONFIG_PATH = ROOT / "config.yaml"
CONFIG_EXAMPLE = ROOT / "config.example.yaml"
MANUAL_MARKER = "<!-- MANUAL_NOTES -->"

STOPWORDS = {
    "и", "в", "на", "с", "к", "по", "за", "из", "от", "до", "для", "без", "при", "про", "над", "под",
    "как", "что", "это", "не", "но", "а", "или", "если", "то", "так", "все", "всё", "мой", "твой",
    "его", "их", "мы", "вы", "он", "она", "они", "был", "быть", "есть", "уже", "ещё", "только",
    "чтобы", "когда", "где", "чем", "очень", "просто", "свой", "можно", "нужно", "через", "после",
    "the", "and", "for", "with", "from", "that", "this", "your", "into", "about", "what", "when",
    "how", "why", "who", "are", "was", "will", "just", "make", "top", "part", "one", "two", "three",
    "not", "but", "all", "can", "you", "our", "out", "new", "vs",
}


def load_config() -> dict:
    path = CONFIG_PATH if CONFIG_PATH.exists() else CONFIG_EXAMPLE
    if not path.exists():
        return {}
    try:
        import yaml  # type: ignore

        return yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except Exception:
        return {}


def to_num(val) -> float | None:
    if val is None or val == "":
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def fmt_num(val: float | None) -> str:
    if val is None:
        return "—"
    if val >= 1_000_000:
        return f"{val/1_000_000:.2f}M"
    if val >= 1_000:
        return f"{val/1_000:.1f}K"
    return f"{int(round(val))}"


def load_passing() -> list[dict]:
    if not IDEAS_JSONL.exists():
        return []
    rows = []
    for ln in IDEAS_JSONL.read_text(encoding="utf-8").splitlines():
        ln = ln.strip()
        if not ln:
            continue
        try:
            rec = json.loads(ln)
            if rec.get("passed"):
                rows.append(rec)
        except json.JSONDecodeError:
            continue
    return rows


def extract_keywords(rows: list[dict]) -> list[tuple[str, int, float]]:
    counts: Counter[str] = Counter()
    weights: dict[str, float] = defaultdict(float)
    for r in rows:
        text = str(r.get("title", "")).lower()
        tokens = re.findall(r"[a-zа-яё0-9$%-]{3,}", text)
        uniq = {t for t in tokens if t not in STOPWORDS and not t.isdigit()}
        metric = to_num(r.get("likes")) or to_num(r.get("views")) or 0
        for tok in uniq:
            counts[tok] += 1
            weights[tok] += metric
    ranked = [(tok, counts[tok], weights[tok]) for tok in counts if counts[tok] >= 2 or weights[tok] >= 50_000]
    ranked.sort(key=lambda x: (x[1], x[2]), reverse=True)
    return ranked[:18]


def detect_trends(rows: list[dict], clusters: dict[str, list[str]]) -> list[dict]:
    trends = []
    for name, markers in clusters.items():
        low_markers = [str(m).lower() for m in markers]
        matched = []
        for r in rows:
            blob = f"{r.get('title', '')} {r.get('why', '')} {r.get('adaptation', '')}".lower()
            if any(m in blob for m in low_markers):
                matched.append(r)
        uniq_urls = {m.get("url") for m in matched if m.get("url")}
        if len(uniq_urls) >= 2:
            total_likes = sum(to_num(m.get("likes")) or 0 for m in matched)
            trends.append({"name": name, "count": len(uniq_urls), "total_likes": total_likes, "videos": matched})
    trends.sort(key=lambda t: (t["count"], t["total_likes"]), reverse=True)
    return trends


def extract_manual_notes() -> str:
    if not ANALYTICS_MD.exists():
        return ""
    txt = ANALYTICS_MD.read_text(encoding="utf-8")
    if MANUAL_MARKER in txt:
        return txt.split(MANUAL_MARKER, 1)[1].strip()
    return ""


def generate() -> str:
    cfg = load_config()
    rows = load_passing()
    now = datetime.now().strftime("%Y-%m-%d %H:%M")

    lines = [
        "# Аналитика Instagram Reels (автообновляемый отчёт)",
        "",
        f"> Обновлено: **{now}** | Всего отобрано Reels: **{len(rows)}**",
        "> Пересобирается командой `python3 src/analytics.py` после каждого прогона.",
        "",
        "---",
        "",
        "## 1. По аккаунтам / языкам",
        "",
        "| Аккаунт | Reels | Сред. оценка | Суммарные лайки |",
        "|---|---:|---:|---:|",
    ]

    acc_groups: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        acc_groups[str(r.get("account", "en"))].append(r)
    for acc, grp in sorted(acc_groups.items()):
        avg_sc = f"{statistics.mean([to_num(r.get('score')) or 0 for r in grp]):.1f}"
        likes_sum = fmt_num(sum(to_num(r.get("likes")) or 0 for r in grp))
        lines.append(f"| `{acc}` | {len(grp)} | {avg_sc} | {likes_sum} |")

    target_mix = cfg.get("target_niche_mix") or {}
    if target_mix:
        lines += [
            "",
            "## 2. Баланс ниш (факт vs цель)",
            "",
            "| Ниша | Reels | Факт % | Цель % | Отклонение |",
            "|---|---:|---:|---:|---:|",
        ]
        niche_counts = Counter((r.get("niche") or "other").lower().strip() for r in rows)
        total = max(1, len(rows))
        for niche, target in target_mix.items():
            c = niche_counts.get(str(niche).lower(), 0)
            pct = c * 100 / total
            diff = pct - float(target)
            sign = "+" if diff >= 0 else ""
            lines.append(f"| {niche} | {c} | {pct:.1f}% | {target}% | {sign}{diff:.1f}% |")

    def avg_col(items: list[dict], key: str) -> float | None:
        vals = [to_num(x.get(key)) for x in items]
        vals = [v for v in vals if v is not None]
        return statistics.mean(vals) if vals else None

    lines += [
        "",
        "## 3. Форматы",
        "",
        "| Формат | Кол-во | Сред. лайки | Сред. комменты | Сред. shares | Сред. saves | Share/Like |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    fmt_groups: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        fmt_groups[(r.get("format") or "не указан").strip()].append(r)
    for fmt_name, grp in sorted(fmt_groups.items(), key=lambda x: avg_col(x[1], "likes") or 0, reverse=True):
        al = avg_col(grp, "likes")
        ash = avg_col(grp, "shares")
        ratio = f"{(ash / al) * 100:.1f}%" if (al and ash) else "—"
        lines.append(
            f"| {fmt_name} | {len(grp)} | {fmt_num(al)} | {fmt_num(avg_col(grp, 'comments'))} | "
            f"{fmt_num(ash)} | {fmt_num(avg_col(grp, 'saves'))} | {ratio} |"
        )

    lines += [
        "",
        "## 4. Визуальные стили",
        "",
        "| Описание визуала | Кол-во | Сред. лайки | Сред. комменты | Сред. shares | Сред. saves |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    vis_groups: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        vis_groups[(r.get("visual_style") or "не указан").strip()].append(r)
    for vis_name, grp in sorted(vis_groups.items(), key=lambda x: avg_col(x[1], "likes") or 0, reverse=True):
        lines.append(
            f"| {vis_name} | {len(grp)} | {fmt_num(avg_col(grp, 'likes'))} | {fmt_num(avg_col(grp, 'comments'))} | "
            f"{fmt_num(avg_col(grp, 'shares'))} | {fmt_num(avg_col(grp, 'saves'))} |"
        )

    lines += [
        "",
        "## 5. Слова и триггеры спроса (по названиям)",
        "",
        "| Ключевое слово | Встречаемость | Суммарный вес (лайки) |",
        "|---|---:|---:|",
    ]
    for tok, cnt, weight in extract_keywords(rows):
        lines.append(f"| `{tok}` | {cnt} | {fmt_num(weight)} |")

    lines += ["", "## 6. 🔥 Активные тренды", ""]
    clusters = cfg.get("trend_clusters") or {}
    trends = detect_trends(rows, clusters) if isinstance(clusters, dict) else []
    if not trends:
        lines.append("_Настрой `trend_clusters` в `config.yaml` и накопи больше Reels — повторяющиеся темы появятся здесь автоматически._")
    else:
        for tr in trends:
            lines += [f"### 🔥 {tr['name']} ({tr['count']} Reels | {fmt_num(tr['total_likes'])} likes)"]
            for v in tr["videos"]:
                lines.append(f"  - [{v.get('title')}]({v.get('url')}) (`{v.get('account', 'en')}`, {fmt_num(to_num(v.get('likes')))} likes)")
            lines.append("")

    manual = extract_manual_notes()
    lines += ["---", "", MANUAL_MARKER, "", "## 7. Выводы по сессиям", ""]
    if manual:
        cleaned = re.sub(r"^##\s*7\.\s*Выводы[^\n]*\n+", "", manual).strip()
        lines.append(cleaned)
    else:
        lines.append("_Здесь агент дописывает выводы после каждого прогона._")
    lines.append("")

    ANALYTICS_MD.parent.mkdir(parents=True, exist_ok=True)
    ANALYTICS_MD.write_text("\n".join(lines), encoding="utf-8")
    return str(ANALYTICS_MD)


if __name__ == "__main__":
    print(json.dumps({"ok": True, "analytics_md": generate()}, ensure_ascii=False))
