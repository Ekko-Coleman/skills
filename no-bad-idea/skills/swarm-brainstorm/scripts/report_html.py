"""Stage 6 self-contained HTML run-report generator.

Reads a swarm-brainstorm run directory (``seeds.json``, ``ideas.json``,
``baseline.json``, ``outliers.json``, ``ledger.json``, ``calibration.json``,
and the newer ``filter_detail.json`` / ``council.json``) and renders a single
self-contained ``report.html``: run summary, council decision, inline-SVG
charts, and a sortable full data grid.

Every input file is optional-tolerant: older runs predate ``model``
provenance, ``by_model`` yield telemetry, ``filter_detail.json``, and
``council.json`` entirely, and a missing/unreadable file must never crash the
build — it renders a visible "not produced this run" note in the section
that needed it instead. This lets the same script run against both a
brand-new tiered/council run and a legacy pre-U-whatever run dir.

Determinism: no wall clock, no randomness, and JSON dict/list iteration
order is preserved as read from disk, so two builds of the same immutable
run directory produce byte-identical output. Anywhere this module itself
introduces ordering (legend entries, model columns, etc.) it sorts on a
fixed key rather than relying on set/dict iteration order.

The only external surface is one inline ``<style>`` block and one inline
vanilla-JS ``<script>`` used exclusively for client-side table sorting —
charts are pre-rendered server-side as inline SVG. There are no external
URLs of any kind: no ``http://``/``https://``, no ``<script src>``, no
``<link href>``, no web fonts, no images.
"""

from __future__ import annotations

import argparse
import html
import json
import math
import sys
from pathlib import Path
from typing import Any, Iterable

# --- Tunable display constants ---------------------------------------------
# Config, not hardcoded law: page/chart geometry, snippet lengths. None of
# these affect the pipeline's data — only how this report renders it.
IDEA_SNIPPET_LEN = 220
PERSONA_SNIPPET_LEN = 90
TITLE_SNIPPET_LEN = 70
ARGUMENT_SNIPPET_LEN = 240

CHART_MARGIN = {"top": 36, "right": 24, "bottom": 48, "left": 56}
SCATTER_SIZE = (640, 380)
BAR_ROW_HEIGHT = 28
GROUPED_YIELD_SIZE = (640, 320)
FLEET_SIZE = (480, 300)
HIST_SIZE = (640, 300)
HIST_BINS = 10
POINT_RADIUS = 4.2

# Model color assignment — fixed categorical hues (dataviz reference
# palette), used identically across every chart AND the data grid, per the
# task's consistency requirement. "unknown" (missing/unrecognized model
# provenance, incl. all legacy runs) gets the neutral gray.
MODEL_COLORS: dict[str, str] = {
    "opus": "#4a3aa7",  # violet - categorical slot 5
    "sonnet": "#1baf7a",  # aqua - categorical slot 2
    "haiku": "#2a78d6",  # blue - categorical slot 1
    "unknown": "#8a8a86",  # neutral gray - not a themed categorical slot
}
# Fixed legend/bar ordering — never derived from dict/set iteration order.
DISPLAY_MODEL_ORDER: tuple[str, ...] = ("opus", "sonnet", "haiku", "unknown")

# Display-only mirror of the plan's tier table (opus/sonnet/haiku counts),
# used solely to *label* a fleet composition that happens to match a known
# tier. This is deliberately NOT imported from estimate.py (this module is
# stdlib-only and intentionally decoupled from that concurrently-edited
# file) — if the two ever drift, this label just stops matching and the
# report falls back to "custom fleet" rather than asserting something wrong.
_TIER_FLEETS_DISPLAY: dict[str, dict[str, int]] = {
    "s": {"opus": 1, "sonnet": 3, "haiku": 10},
    "m": {"opus": 2, "sonnet": 6, "haiku": 20},
    "l": {"opus": 4, "sonnet": 12, "haiku": 40},
    "xl": {"opus": 8, "sonnet": 24, "haiku": 80},
}
_TIER_LABELS = {"s": "small", "m": "medium", "l": "large", "xl": "huge"}

DISPOSITIONS = ("consensus", "outlier", "gated", "isolated_below_topn", "duplicate")


# --- Small utilities ---------------------------------------------------------
def esc(value: Any) -> str:
    """HTML-escape any value by way of ``str()`` first. Never render raw text."""
    return html.escape(str(value), quote=True)


def truncate(text: str, limit: int) -> str:
    text = " ".join(str(text).split())  # collapse whitespace/newlines
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)].rstrip() + "…"


def fmt_num(value: Any, digits: int = 3) -> str:
    if value is None:
        return "—"
    if isinstance(value, bool):
        return "—"
    if isinstance(value, (int, float)):
        if isinstance(value, float) and math.isnan(value):
            return "—"
        return f"{value:.{digits}f}"
    return esc(value)


def as_number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        if isinstance(value, float) and math.isnan(value):
            return None
        return float(value)
    return None


def normalize_model(model: Any) -> str:
    if isinstance(model, str):
        lowered = model.strip().lower()
        if lowered in ("opus", "sonnet", "haiku"):
            return lowered
    return "unknown"


def model_color(model: Any) -> str:
    return MODEL_COLORS[normalize_model(model)]


def _as_list(value: Any) -> list:
    """Best-effort coercion of a JSON value into a list, for shapes that
    might arrive as a bare list or as a dict keyed by id (council.json's
    exact internal shapes beyond the pinned top-level keys are not frozen).
    """
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, dict):
        # Preserve insertion order (dict order is deterministic given a
        # fixed input file) rather than sorting by key, which could reorder
        # non-lexical ids unpredictably.
        return list(value.values())
    return [value]


def _first_present(d: dict, *keys: str) -> Any:
    for key in keys:
        if isinstance(d, dict) and key in d and d[key] is not None:
            return d[key]
    return None


# --- Loading -----------------------------------------------------------------
class LoadedFile:
    __slots__ = ("data", "note")

    def __init__(self, data: Any, note: str | None):
        self.data = data
        self.note = note

    @property
    def ok(self) -> bool:
        return self.data is not None


def load_json_file(path: Path) -> LoadedFile:
    if not path.exists():
        return LoadedFile(None, f"`{path.name}` not produced this run.")
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        return LoadedFile(None, f"`{path.name}` could not be read ({esc(exc)}).")
    if not text.strip():
        return LoadedFile(None, f"`{path.name}` is empty.")
    try:
        return LoadedFile(json.loads(text), None)
    except json.JSONDecodeError as exc:
        return LoadedFile(None, f"`{path.name}` is not valid JSON ({esc(exc)}).")


class RunData:
    """All inputs for one run, each optional-tolerant."""

    def __init__(self, run_dir: Path):
        self.run_dir = run_dir
        self.run_id = run_dir.name

        self.seeds = load_json_file(run_dir / "seeds.json")
        self.ideas = load_json_file(run_dir / "ideas.json")
        self.baseline = load_json_file(run_dir / "baseline.json")
        self.outliers = load_json_file(run_dir / "outliers.json")
        self.ledger = load_json_file(run_dir / "ledger.json")
        self.calibration = load_json_file(run_dir / "calibration.json")
        self.filter_detail = load_json_file(run_dir / "filter_detail.json")
        self.council = load_json_file(run_dir / "council.json")
        self.eval = load_json_file(run_dir / "eval.json")

        self.problem_statement = self._derive_problem_statement()

    def _derive_problem_statement(self) -> str:
        """report.md's H1 carries the problem statement verbatim
        (`# Swarm Brainstorm Report — <problem>`); fall back to a humanized
        run-id when report.md is absent, since no dedicated meta.json with
        the raw problem statement exists in the pinned schema.
        """
        report_path = self.run_dir / "report.md"
        if report_path.exists():
            try:
                for line in report_path.read_text(encoding="utf-8").splitlines():
                    stripped = line.strip()
                    if stripped.startswith("#"):
                        heading = stripped.lstrip("#").strip()
                        for sep in ("—", "--", ":"):
                            if sep in heading:
                                candidate = heading.split(sep, 1)[1].strip()
                                if candidate:
                                    return candidate
                        if heading:
                            return heading
                        break
            except OSError:
                pass
        # Humanize "<timestamp>-<slug>" -> "<slug words>".
        parts = self.run_id.split("-")
        if len(parts) >= 3 and parts[0].isdigit() and parts[1].isdigit():
            words = " ".join(parts[2:])
        else:
            words = self.run_id
        return f"(problem statement unavailable — inferred from run id: {words})" if words else \
            "(problem statement unavailable)"

    def seed_lookup(self) -> dict[str, dict]:
        seeds = self.seeds.data
        lookup: dict[str, dict] = {}
        if isinstance(seeds, list):
            for seed in seeds:
                if isinstance(seed, dict) and "id" in seed:
                    lookup[str(seed["id"])] = seed
        elif isinstance(seeds, dict) and isinstance(seeds.get("seeds"), list):
            for seed in seeds["seeds"]:
                if isinstance(seed, dict) and "id" in seed:
                    lookup[str(seed["id"])] = seed
        return lookup

    def seed_list(self) -> list[dict]:
        seeds = self.seeds.data
        if isinstance(seeds, list):
            return [s for s in seeds if isinstance(s, dict)]
        if isinstance(seeds, dict) and isinstance(seeds.get("seeds"), list):
            return [s for s in seeds["seeds"] if isinstance(s, dict)]
        return []

    def calibration_block(self) -> dict | None:
        if isinstance(self.calibration.data, dict):
            return self.calibration.data
        seeds = self.seeds.data
        if isinstance(seeds, dict) and isinstance(seeds.get("calibration"), dict):
            return seeds["calibration"]
        return None


# --- SVG primitives ------------------------------------------------------------
def svg_open(width: int, height: int, title: str, desc: str) -> str:
    # No `xmlns` attribute: this SVG is always embedded inline in an HTML
    # document (never served/opened as standalone .svg), and HTML5 parses
    # inline <svg> in the SVG namespace automatically. Omitting it also
    # avoids the literal substring "http://" the namespace URI would
    # otherwise introduce, which the no-external-URLs invariant forbids.
    return (
        f'<svg viewBox="0 0 {width} {height}" width="100%" '
        f'style="max-width:{width}px;height:auto" role="img" focusable="false">'
        f'<title>{esc(title)}</title><desc>{esc(desc)}</desc>'
    )


def svg_close() -> str:
    return "</svg>"


def scale(value: float, dmin: float, dmax: float, rmin: float, rmax: float) -> float:
    if dmax - dmin < 1e-12:
        return (rmin + rmax) / 2
    frac = (value - dmin) / (dmax - dmin)
    return rmin + frac * (rmax - rmin)


def nice_ticks(dmin: float, dmax: float, count: int = 5) -> list[float]:
    if dmax - dmin < 1e-12:
        dmax = dmin + 1.0
    step = (dmax - dmin) / max(1, count - 1)
    return [dmin + i * step for i in range(count)]


def chart_wrap(title: str, body: str, note: str | None = None) -> str:
    extra = f'<p class="chart-note">{esc(note)}</p>' if note else ""
    return f'<figure class="chart"><figcaption>{esc(title)}</figcaption>{body}{extra}</figure>'


def missing_chart(title: str, reason: str) -> str:
    return chart_wrap(title, f'<p class="not-available">Data not available: {esc(reason)}</p>')


def legend_html(entries: Iterable[tuple[str, str]]) -> str:
    """entries: iterable of (label, color)."""
    items = "".join(
        f'<span class="legend-item"><span class="swatch" style="background:{color}"></span>{esc(label)}</span>'
        for label, color in entries
    )
    return f'<div class="legend">{items}</div>'


def marker_svg(shape: str, cx: float, cy: float, r: float, color: str) -> str:
    if shape == "square":
        s = r * 1.7
        return (
            f'<rect x="{cx - s / 2:.1f}" y="{cy - s / 2:.1f}" width="{s:.1f}" height="{s:.1f}" '
            f'fill="{color}" fill-opacity="0.85" stroke="#2b2b28" stroke-width="0.75"/>'
        )
    if shape == "triangle":
        s = r * 1.9
        pts = f"{cx:.1f},{cy - s:.1f} {cx - s:.1f},{cy + s * 0.75:.1f} {cx + s:.1f},{cy + s * 0.75:.1f}"
        return (
            f'<polygon points="{pts}" fill="{color}" fill-opacity="0.85" '
            f'stroke="#2b2b28" stroke-width="0.75"/>'
        )
    return (
        f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r:.1f}" fill="{color}" fill-opacity="0.85" '
        f'stroke="#2b2b28" stroke-width="0.75"/>'
    )


# --- Chart: scatter isolation vs surprisal -----------------------------------
def chart_scatter(data: RunData) -> str:
    title = "Isolation vs. surprisal, by model and disposition"
    rows: list[dict] = []
    note: str | None = None

    detail = data.filter_detail.data
    detail_rows = detail if isinstance(detail, list) else (
        detail.get("rows") if isinstance(detail, dict) else None
    )
    if isinstance(detail_rows, list) and detail_rows:
        for row in detail_rows:
            if not isinstance(row, dict):
                continue
            iso = as_number(row.get("isolation"))
            sur = as_number(row.get("surprisal"))
            if iso is None or sur is None:
                continue
            disposition = row.get("disposition") if row.get("disposition") in DISPOSITIONS else "other"
            rows.append({"isolation": iso, "surprisal": sur, "model": row.get("model"), "disposition": disposition})
    elif isinstance(data.outliers.data, dict) and isinstance(data.outliers.data.get("outliers"), list):
        for row in data.outliers.data["outliers"]:
            if not isinstance(row, dict):
                continue
            iso = as_number(row.get("isolation"))
            sur = as_number(row.get("surprisal"))
            if iso is None or sur is None:
                continue
            rows.append({"isolation": iso, "surprisal": sur, "model": row.get("model"), "disposition": "outlier"})
        note = (
            "filter_detail.json not produced this run — showing only the outlier "
            "candidates recorded in outliers.json (consensus/gated/duplicate points unavailable)."
        )
    else:
        return missing_chart(title, "neither filter_detail.json nor outliers.json produced usable isolation/surprisal data.")

    if not rows:
        return missing_chart(title, "no rows had both isolation and surprisal values.")

    width, height = SCATTER_SIZE
    m = CHART_MARGIN
    plot_w = width - m["left"] - m["right"]
    plot_h = height - m["top"] - m["bottom"]

    iso_vals = [r["isolation"] for r in rows]
    sur_vals = [r["surprisal"] for r in rows]
    x_lo, x_hi = min(iso_vals), max(iso_vals)
    y_lo, y_hi = min(sur_vals), max(sur_vals)
    pad_x = (x_hi - x_lo) * 0.08 or 0.1
    pad_y = (y_hi - y_lo) * 0.08 or 0.1
    x_lo, x_hi = x_lo - pad_x, x_hi + pad_x
    y_lo, y_hi = y_lo - pad_y, y_hi + pad_y

    parts = [svg_open(width, height, title, f"{len(rows)} ideas plotted by isolation and surprisal.")]

    x_ticks = nice_ticks(x_lo, x_hi)
    y_ticks = nice_ticks(y_lo, y_hi)
    for t in x_ticks:
        px = scale(t, x_lo, x_hi, m["left"], m["left"] + plot_w)
        parts.append(f'<line x1="{px:.1f}" y1="{m["top"]}" x2="{px:.1f}" y2="{m["top"] + plot_h}" stroke="#e6e5e0" stroke-width="1"/>')
        parts.append(f'<text x="{px:.1f}" y="{m["top"] + plot_h + 18}" class="tick" text-anchor="middle">{fmt_num(t, 2)}</text>')
    for t in y_ticks:
        py = scale(t, y_lo, y_hi, m["top"] + plot_h, m["top"])
        parts.append(f'<line x1="{m["left"]}" y1="{py:.1f}" x2="{m["left"] + plot_w}" y2="{py:.1f}" stroke="#e6e5e0" stroke-width="1"/>')
        parts.append(f'<text x="{m["left"] - 8}" y="{py + 3:.1f}" class="tick" text-anchor="end">{fmt_num(t, 2)}</text>')

    parts.append(
        f'<line x1="{m["left"]}" y1="{m["top"] + plot_h}" x2="{m["left"] + plot_w}" y2="{m["top"] + plot_h}" stroke="#8a8a86"/>'
    )
    parts.append(f'<line x1="{m["left"]}" y1="{m["top"]}" x2="{m["left"]}" y2="{m["top"] + plot_h}" stroke="#8a8a86"/>')
    parts.append(
        f'<text x="{m["left"] + plot_w / 2:.1f}" y="{height - 8}" class="axis-label" text-anchor="middle">Isolation</text>'
    )
    parts.append(
        f'<text x="14" y="{m["top"] + plot_h / 2:.1f}" class="axis-label" text-anchor="middle" '
        f'transform="rotate(-90 14 {m["top"] + plot_h / 2:.1f})">Surprisal</text>'
    )

    shape_map = {"outlier": "circle", "consensus": "square"}
    for row in rows:
        cx = scale(row["isolation"], x_lo, x_hi, m["left"], m["left"] + plot_w)
        cy = scale(row["surprisal"], y_lo, y_hi, m["top"] + plot_h, m["top"])
        shape = shape_map.get(row["disposition"], "triangle")
        parts.append(marker_svg(shape, cx, cy, POINT_RADIUS, model_color(row["model"])))

    parts.append(svg_close())

    models_present = sorted({normalize_model(r["model"]) for r in rows}, key=DISPLAY_MODEL_ORDER.index)
    color_legend = legend_html((m_.capitalize(), MODEL_COLORS[m_]) for m_ in models_present)
    shape_legend = (
        '<div class="legend shape-legend">'
        '<span class="legend-item"><span class="shape-swatch">●</span>outlier</span>'
        '<span class="legend-item"><span class="shape-swatch">■</span>consensus</span>'
        '<span class="legend-item"><span class="shape-swatch">▲</span>other</span>'
        "</div>"
    )
    return chart_wrap(title, "".join(parts) + color_legend + shape_legend, note)


# --- Chart: cluster weight horizontal bars -----------------------------------
def chart_cluster_weight(data: RunData) -> str:
    title = "Baseline cluster weight"
    baseline = data.baseline.data
    if not isinstance(baseline, dict) or not isinstance(baseline.get("clusters"), list) or not baseline["clusters"]:
        reason = "baseline.json not produced this run." if not data.baseline.ok else "baseline has no clusters (no_consensus / empty run)."
        return missing_chart(title, reason)

    clusters = [c for c in baseline["clusters"] if isinstance(c, dict)]
    # Stable order: by cluster_id ascending (falls back to input order for
    # missing ids), never dict/set iteration order.
    clusters = sorted(enumerate(clusters), key=lambda pair: (pair[1].get("cluster_id") is None, pair[1].get("cluster_id", pair[0]), pair[0]))
    clusters = [c for _, c in clusters]

    weights = []
    for c in clusters:
        w = as_number(_first_present(c, "count", "member_count")) or 0.0
        weights.append(w)
    max_weight = max(weights) if weights else 1.0
    max_weight = max_weight or 1.0

    width = 720
    m = {"top": 30, "right": 60, "bottom": 40, "left": 260}
    plot_w = width - m["left"] - m["right"]
    row_h = BAR_ROW_HEIGHT
    height = m["top"] + m["bottom"] + row_h * len(clusters)

    parts = [svg_open(width, height, title, f"{len(clusters)} baseline consensus clusters by idea weight.")]
    parts.append(
        f'<text x="{m["left"] + plot_w / 2:.1f}" y="{height - 12}" class="axis-label" text-anchor="middle">Idea weight (count)</text>'
    )

    for i, c in enumerate(clusters):
        y = m["top"] + i * row_h
        label_id = c.get("cluster_id", i)
        rep = truncate(c.get("representative_text", ""), 46)
        label = f"#{label_id}: {rep}" if rep else f"#{label_id}"
        parts.append(
            f'<text x="{m["left"] - 8}" y="{y + row_h / 2 + 4:.1f}" class="tick" text-anchor="end">{esc(label)}</text>'
        )
        weight = weights[i]
        bar_w = scale(weight, 0, max_weight, 0, plot_w)
        models = c.get("models")
        x = float(m["left"])
        if isinstance(models, dict) and models:
            model_items = sorted(models.items(), key=lambda kv: DISPLAY_MODEL_ORDER.index(normalize_model(kv[0])))
            total = sum(as_number(v) or 0.0 for _, v in model_items) or 1.0
            for mname, mcount in model_items:
                seg_w = scale(as_number(mcount) or 0.0, 0, total, 0, bar_w)
                if seg_w <= 0:
                    continue
                parts.append(
                    f'<rect x="{x:.1f}" y="{y + 4}" width="{seg_w:.1f}" height="{row_h - 8}" '
                    f'fill="{model_color(mname)}" fill-opacity="0.85"/>'
                )
                x += seg_w
        else:
            parts.append(
                f'<rect x="{x:.1f}" y="{y + 4}" width="{bar_w:.1f}" height="{row_h - 8}" '
                f'fill="{MODEL_COLORS["unknown"]}" fill-opacity="0.85"/>'
            )
        parts.append(
            f'<text x="{m["left"] + bar_w + 6:.1f}" y="{y + row_h / 2 + 4:.1f}" class="tick">{fmt_num(weight, 0)}</text>'
        )

    parts.append(svg_close())
    has_models = any(isinstance(c.get("models"), dict) and c.get("models") for c in clusters)
    note = None if has_models else "per-model breakdown not available (clusters carry no “models” field) — bars shown in neutral color."
    legend = legend_html((m_.capitalize(), MODEL_COLORS[m_]) for m_ in DISPLAY_MODEL_ORDER) if has_models else ""
    return chart_wrap(title, "".join(parts) + legend, note)


# --- Chart: grouped per-model scheduled-vs-returned yield --------------------
def chart_yield(data: RunData) -> str:
    title = "Scheduled vs. returned, by model"
    ideas = data.ideas.data
    by_model = ideas.get("by_model") if isinstance(ideas, dict) else None

    if not isinstance(by_model, dict) or not by_model:
        if isinstance(ideas, dict) and ("scheduled" in ideas or "returned" in ideas):
            scheduled = as_number(ideas.get("scheduled")) or 0.0
            returned = as_number(ideas.get("returned")) or 0.0
            by_model = {"unknown": {"scheduled": scheduled, "returned": returned}}
            note = "per-model yield not available (“by_model” not produced this run) — showing run totals only."
        else:
            return missing_chart(title, "ideas.json not produced (or has neither by_model nor scheduled/returned).")
    else:
        note = None

    models = sorted(by_model.keys(), key=lambda m_: DISPLAY_MODEL_ORDER.index(normalize_model(m_)))
    width, height = GROUPED_YIELD_SIZE
    m = CHART_MARGIN
    plot_w = width - m["left"] - m["right"]
    plot_h = height - m["top"] - m["bottom"]

    max_val = 1.0
    for mname in models:
        rec = by_model.get(mname) or {}
        max_val = max(max_val, as_number(rec.get("scheduled")) or 0.0, as_number(rec.get("returned")) or 0.0)

    group_w = plot_w / max(1, len(models))
    bar_w = group_w * 0.32
    gap = group_w * 0.06

    parts = [svg_open(width, height, title, f"Scheduled vs returned agent yield across {len(models)} model(s).")]
    y_ticks = nice_ticks(0, max_val)
    for t in y_ticks:
        py = scale(t, 0, max_val, m["top"] + plot_h, m["top"])
        parts.append(f'<line x1="{m["left"]}" y1="{py:.1f}" x2="{m["left"] + plot_w}" y2="{py:.1f}" stroke="#e6e5e0" stroke-width="1"/>')
        parts.append(f'<text x="{m["left"] - 8}" y="{py + 3:.1f}" class="tick" text-anchor="end">{fmt_num(t, 0)}</text>')
    parts.append(f'<line x1="{m["left"]}" y1="{m["top"] + plot_h}" x2="{m["left"] + plot_w}" y2="{m["top"] + plot_h}" stroke="#8a8a86"/>')
    parts.append(f'<text x="{m["left"] + plot_w / 2:.1f}" y="{height - 8}" class="axis-label" text-anchor="middle">Model</text>')
    parts.append(
        f'<text x="14" y="{m["top"] + plot_h / 2:.1f}" class="axis-label" text-anchor="middle" '
        f'transform="rotate(-90 14 {m["top"] + plot_h / 2:.1f})">Agents</text>'
    )

    for i, mname in enumerate(models):
        rec = by_model.get(mname) or {}
        scheduled = as_number(rec.get("scheduled")) or 0.0
        returned = as_number(rec.get("returned")) or 0.0
        gx = m["left"] + i * group_w
        color = model_color(mname)

        sched_h = scale(scheduled, 0, max_val, 0, plot_h)
        sx = gx + gap
        sy = m["top"] + plot_h - sched_h
        parts.append(
            f'<rect x="{sx:.1f}" y="{sy:.1f}" width="{bar_w:.1f}" height="{sched_h:.1f}" '
            f'fill="white" stroke="{color}" stroke-width="1.5"/>'
        )

        ret_h = scale(returned, 0, max_val, 0, plot_h)
        rx = gx + gap * 2 + bar_w
        ry = m["top"] + plot_h - ret_h
        parts.append(f'<rect x="{rx:.1f}" y="{ry:.1f}" width="{bar_w:.1f}" height="{ret_h:.1f}" fill="{color}" fill-opacity="0.9"/>')

        parts.append(
            f'<text x="{gx + group_w / 2:.1f}" y="{m["top"] + plot_h + 18}" class="tick" text-anchor="middle">{esc(mname.capitalize())}</text>'
        )

    parts.append(svg_close())
    shape_legend = (
        '<div class="legend shape-legend">'
        '<span class="legend-item"><span class="swatch outline"></span>scheduled</span>'
        '<span class="legend-item"><span class="swatch"></span>returned</span>'
        "</div>"
    )
    return chart_wrap(title, "".join(parts) + shape_legend, note)


# --- Chart: fleet composition -------------------------------------------------
def chart_fleet(data: RunData) -> str:
    title = "Fleet composition"
    seeds = data.seed_list()
    if not seeds:
        return missing_chart(title, "seeds.json not produced this run (or has no readable seed list).")

    counts: dict[str, int] = {}
    for seed in seeds:
        mname = normalize_model(seed.get("model"))
        counts[mname] = counts.get(mname, 0) + 1

    if set(counts.keys()) == {"unknown"}:
        return missing_chart(title, "seeds carry no “model” field (legacy run, predates mixed-model fleets).")

    models = [m_ for m_ in DISPLAY_MODEL_ORDER if counts.get(m_)]
    width, height = FLEET_SIZE
    m = CHART_MARGIN
    plot_w = width - m["left"] - m["right"]
    plot_h = height - m["top"] - m["bottom"]
    max_count = max(counts.values())

    bar_w = plot_w / max(1, len(models)) * 0.55
    slot_w = plot_w / max(1, len(models))

    parts = [svg_open(width, height, title, f"Fleet of {sum(counts.values())} agents across {len(models)} model(s).")]
    y_ticks = nice_ticks(0, max_count)
    for t in y_ticks:
        py = scale(t, 0, max_count, m["top"] + plot_h, m["top"])
        parts.append(f'<line x1="{m["left"]}" y1="{py:.1f}" x2="{m["left"] + plot_w}" y2="{py:.1f}" stroke="#e6e5e0" stroke-width="1"/>')
        parts.append(f'<text x="{m["left"] - 8}" y="{py + 3:.1f}" class="tick" text-anchor="end">{fmt_num(t, 0)}</text>')
    parts.append(f'<line x1="{m["left"]}" y1="{m["top"] + plot_h}" x2="{m["left"] + plot_w}" y2="{m["top"] + plot_h}" stroke="#8a8a86"/>')
    parts.append(f'<text x="{m["left"] + plot_w / 2:.1f}" y="{height - 8}" class="axis-label" text-anchor="middle">Model</text>')
    parts.append(
        f'<text x="14" y="{m["top"] + plot_h / 2:.1f}" class="axis-label" text-anchor="middle" '
        f'transform="rotate(-90 14 {m["top"] + plot_h / 2:.1f})">Agent count</text>'
    )

    for i, mname in enumerate(models):
        count = counts[mname]
        bh = scale(count, 0, max_count, 0, plot_h)
        x = m["left"] + i * slot_w + (slot_w - bar_w) / 2
        y = m["top"] + plot_h - bh
        parts.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{bar_w:.1f}" height="{bh:.1f}" fill="{model_color(mname)}" fill-opacity="0.9"/>')
        parts.append(f'<text x="{x + bar_w / 2:.1f}" y="{y - 6:.1f}" class="tick" text-anchor="middle">{count}</text>')
        parts.append(
            f'<text x="{m["left"] + i * slot_w + slot_w / 2:.1f}" y="{m["top"] + plot_h + 18}" class="tick" text-anchor="middle">{esc(mname.capitalize())}</text>'
        )

    parts.append(svg_close())

    total = sum(counts.values())
    tier_label = None
    for tier, fleet in _TIER_FLEETS_DISPLAY.items():
        if {k: v for k, v in fleet.items()} == {m_: counts.get(m_, 0) for m_ in ("opus", "sonnet", "haiku")}:
            tier_label = f"tier {tier} ({_TIER_LABELS[tier]})"
            break
    note = f"Matches {tier_label}." if tier_label else f"Custom fleet ({total} agents) — does not match a known tier exactly."
    return chart_wrap(title, "".join(parts), note)


# --- Chart: rank_score histogram ----------------------------------------------
def chart_rank_histogram(data: RunData) -> str:
    title = "Rank score distribution"
    values: list[tuple[float, str]] = []  # (rank_score, model)

    detail = data.filter_detail.data
    detail_rows = detail if isinstance(detail, list) else (
        detail.get("rows") if isinstance(detail, dict) else None
    )
    source_note = None
    if isinstance(detail_rows, list) and detail_rows:
        for row in detail_rows:
            if not isinstance(row, dict):
                continue
            rs = as_number(row.get("rank_score"))
            if rs is None:
                continue
            values.append((rs, row.get("model")))
    elif isinstance(data.outliers.data, dict) and isinstance(data.outliers.data.get("outliers"), list):
        for row in data.outliers.data["outliers"]:
            if not isinstance(row, dict):
                continue
            rs = as_number(row.get("rank_score"))
            if rs is None:
                continue
            values.append((rs, row.get("model")))
        source_note = "filter_detail.json not produced this run — showing outliers.json rank scores only."
    else:
        return missing_chart(title, "neither filter_detail.json nor outliers.json produced usable rank_score data.")

    if not values:
        return missing_chart(title, "no rows had a numeric rank_score.")

    bins: list[dict[str, float]] = [{} for _ in range(HIST_BINS)]
    for rs, mname in values:
        clamped = min(max(rs, 0.0), 1.0)
        idx = min(HIST_BINS - 1, int(clamped * HIST_BINS))
        key = normalize_model(mname)
        bins[idx][key] = bins[idx].get(key, 0) + 1

    width, height = HIST_SIZE
    m = CHART_MARGIN
    plot_w = width - m["left"] - m["right"]
    plot_h = height - m["top"] - m["bottom"]
    max_count = max((sum(b.values()) for b in bins), default=1) or 1

    bin_w = plot_w / HIST_BINS

    parts = [svg_open(width, height, title, f"Distribution of rank_score across {len(values)} ideas, in {HIST_BINS} bins.")]
    y_ticks = nice_ticks(0, max_count)
    for t in y_ticks:
        py = scale(t, 0, max_count, m["top"] + plot_h, m["top"])
        parts.append(f'<line x1="{m["left"]}" y1="{py:.1f}" x2="{m["left"] + plot_w}" y2="{py:.1f}" stroke="#e6e5e0" stroke-width="1"/>')
        parts.append(f'<text x="{m["left"] - 8}" y="{py + 3:.1f}" class="tick" text-anchor="end">{fmt_num(t, 0)}</text>')
    parts.append(f'<line x1="{m["left"]}" y1="{m["top"] + plot_h}" x2="{m["left"] + plot_w}" y2="{m["top"] + plot_h}" stroke="#8a8a86"/>')
    parts.append(f'<text x="{m["left"] + plot_w / 2:.1f}" y="{height - 8}" class="axis-label" text-anchor="middle">rank_score</text>')
    parts.append(
        f'<text x="14" y="{m["top"] + plot_h / 2:.1f}" class="axis-label" text-anchor="middle" '
        f'transform="rotate(-90 14 {m["top"] + plot_h / 2:.1f})">Idea count</text>'
    )

    for i in range(HIST_BINS):
        lo = i / HIST_BINS
        x = m["left"] + i * bin_w
        y_cursor = m["top"] + plot_h
        model_items = sorted(bins[i].items(), key=lambda kv: DISPLAY_MODEL_ORDER.index(kv[0]))
        for mname, count in model_items:
            seg_h = scale(count, 0, max_count, 0, plot_h)
            y_cursor -= seg_h
            parts.append(
                f'<rect x="{x + 1:.1f}" y="{y_cursor:.1f}" width="{bin_w - 2:.1f}" height="{seg_h:.1f}" '
                f'fill="{MODEL_COLORS[mname]}" fill-opacity="0.85"/>'
            )
        if i % 2 == 0:
            parts.append(
                f'<text x="{x + bin_w / 2:.1f}" y="{m["top"] + plot_h + 18}" class="tick" text-anchor="middle">{fmt_num(lo, 1)}</text>'
            )

    parts.append(svg_close())
    models_present = sorted({normalize_model(m_) for _, m_ in values}, key=DISPLAY_MODEL_ORDER.index)
    legend = legend_html((m_.capitalize(), MODEL_COLORS[m_]) for m_ in models_present)
    return chart_wrap(title, "".join(parts) + legend, source_note)


# --- Section: run summary -----------------------------------------------------
def build_summary_section(data: RunData) -> str:
    parts = ['<section id="summary"><h2>1. Run summary</h2>']
    parts.append(f'<p class="problem-statement">{esc(data.problem_statement)}</p>')
    parts.append(f'<p class="run-id">Run <code>{esc(data.run_id)}</code></p>')

    # Fleet composition.
    seeds = data.seed_list()
    if seeds:
        counts: dict[str, int] = {}
        for seed in seeds:
            mname = normalize_model(seed.get("model"))
            counts[mname] = counts.get(mname, 0) + 1
        if set(counts.keys()) == {"unknown"}:
            parts.append('<p class="note">Fleet composition by model not available (seeds carry no <code>model</code> field — legacy run).</p>')
            parts.append(f"<p>Fleet size: {len(seeds)} agents.</p>")
        else:
            total = sum(counts.values())
            breakdown = ", ".join(
                f'<span class="model-badge" style="background:{MODEL_COLORS[m_]}"></span>{counts[m_]} {m_}'
                for m_ in DISPLAY_MODEL_ORDER
                if counts.get(m_)
            )
            tier_label = None
            for tier, fleet in _TIER_FLEETS_DISPLAY.items():
                if fleet == {m_: counts.get(m_, 0) for m_ in ("opus", "sonnet", "haiku")}:
                    tier_label = f"{tier} / {_TIER_LABELS[tier]}"
                    break
            tier_text = f"Tier <strong>{esc(tier_label)}</strong> — " if tier_label else ""
            parts.append(f'<p>{tier_text}{total} agents: {breakdown}</p>')
    else:
        parts.append(f'<p class="note">{esc(data.seeds.note or "seeds.json not produced this run.")}</p>')

    # Yield.
    ideas = data.ideas.data
    if isinstance(ideas, dict):
        scheduled = ideas.get("scheduled")
        returned = ideas.get("returned")
        if scheduled is not None or returned is not None:
            parts.append(f"<p>Yield: {esc(returned)}/{esc(scheduled)} ideas returned.</p>")
        by_model = ideas.get("by_model")
        if isinstance(by_model, dict) and by_model:
            rows = "".join(
                f"<tr><td>{esc(mname.capitalize())}</td><td>{esc(_first_present(by_model[mname], 'scheduled') if isinstance(by_model[mname], dict) else '—')}</td>"
                f"<td>{esc(_first_present(by_model[mname], 'returned') if isinstance(by_model[mname], dict) else '—')}</td></tr>"
                for mname in sorted(by_model.keys(), key=lambda m_: DISPLAY_MODEL_ORDER.index(normalize_model(m_)))
            )
            parts.append(
                '<div class="table-wrap"><table><thead><tr><th>Model</th><th>Scheduled</th><th>Returned</th></tr></thead>'
                f"<tbody>{rows}</tbody></table></div>"
            )
    else:
        parts.append(f'<p class="note">{esc(data.ideas.note or "ideas.json not produced this run.")}</p>')

    # Ledger.
    ledger = data.ledger.data
    if isinstance(ledger, dict):
        count = ledger.get("count")
        ceiling = ledger.get("ceiling")
        if ceiling is not None:
            parts.append(f"<p>Ledger: {esc(count)}/{esc(ceiling)} agents spent.</p>")
        else:
            parts.append(f'<p>Ledger total: {esc(count)} agents spent. <span class="note-inline">(hard ceiling not recorded in ledger.json)</span></p>')
        spends = ledger.get("spends")
        if isinstance(spends, list) and spends:
            rows = "".join(
                f"<tr><td>{esc(s.get('stage'))}</td><td>{esc(s.get('n'))}</td><td>{esc(s.get('count_after'))}</td></tr>"
                for s in spends
                if isinstance(s, dict)
            )
            parts.append(
                '<div class="table-wrap"><table><thead><tr><th>Stage</th><th>Spent</th><th>Running total</th></tr></thead>'
                f"<tbody>{rows}</tbody></table></div>"
            )
    else:
        parts.append(f'<p class="note">{esc(data.ledger.note or "ledger.json not produced this run.")}</p>')

    # Calibration endpoint.
    calib = data.calibration_block()
    if calib:
        cleared = calib.get("cleared")
        best_score = calib.get("best_score")
        floor = calib.get("floor")
        parts.append(
            f"<p>Calibration: cleared={esc(cleared)}, best_score={fmt_num(best_score)} "
            f"(floor {fmt_num(floor)}), constraint_level={esc(calib.get('constraint_level'))}.</p>"
        )
        if calib.get("note"):
            parts.append(f'<p class="note-inline">{esc(calib["note"])}</p>')
    else:
        parts.append('<p class="note">Calibration endpoint not derivable this run (no calibration.json and no embedded calibration block in seeds.json).</p>')

    parts.append("</section>")
    return "".join(parts)


# --- Section: council decision ------------------------------------------------
def _council_candidate_lookup(council: dict) -> dict[str, dict]:
    lookup: dict[str, dict] = {}
    for cand in _as_list(council.get("candidates")):
        if isinstance(cand, dict):
            cid = _first_present(cand, "id", "candidate_id")
            if cid is not None:
                lookup[str(cid)] = cand
    return lookup


def _candidate_text(cid: Any, lookup: dict[str, dict]) -> str:
    cand = lookup.get(str(cid)) if cid is not None else None
    if isinstance(cand, dict):
        text = _first_present(cand, "text", "title", "representative_text")
        if text:
            return str(text)
    return str(cid) if cid is not None else "—"


def _normalize_justifications(raw: Any) -> list[tuple[str, str]]:
    """Return list of (councilor_label, justification_text)."""
    out: list[tuple[str, str]] = []
    if isinstance(raw, dict):
        for councilor in sorted(raw.keys()):
            out.append((councilor, str(raw[councilor])))
    elif isinstance(raw, list):
        for i, item in enumerate(raw):
            if isinstance(item, dict):
                label = str(_first_present(item, "councilor", "agent", "id") or f"councilor {i + 1}")
                text = str(_first_present(item, "justification", "text", "argument") or "")
                out.append((label, text))
            elif item is not None:
                out.append((f"councilor {i + 1}", str(item)))
    elif isinstance(raw, str) and raw:
        out.append(("councilor", raw))
    return out


def build_council_section(data: RunData) -> str:
    parts = ['<section id="council"><h2>2. Council decision</h2>']
    council = data.council.data

    if not isinstance(council, dict):
        parts.append(f'<p class="note">Council was not run this run ({esc(data.council.note or "council.json not produced")}).</p>')
        parts.append("</section>")
        return "".join(parts)

    warnings = council.get("warnings")
    if isinstance(warnings, list) and warnings:
        items = "".join(f"<li>{esc(w)}</li>" for w in warnings)
        parts.append(f'<div class="note"><strong>Council warnings:</strong><ul>{items}</ul></div>')

    lookup = _council_candidate_lookup(council)
    top3 = _as_list(council.get("top3"))

    if not top3:
        parts.append('<p class="note">Council did not complete: no top3 recorded in council.json.</p>')
    else:
        cards = []
        for i, item in enumerate(top3):
            if not isinstance(item, dict):
                continue
            cid = _first_present(item, "id", "candidate_id", "candidate")
            rank = _first_present(item, "rank") or (i + 1)
            borda = _first_present(item, "borda", "points", "score")
            title = _first_present(item, "title", "text") or _candidate_text(cid, lookup)
            justifications = _normalize_justifications(
                _first_present(item, "justifications", "justification")
            )
            just_html = "".join(
                f"<li><strong>{esc(label)}:</strong> {esc(truncate(text, ARGUMENT_SNIPPET_LEN))}</li>"
                for label, text in justifications
            ) or "<li class=\"note-inline\">no per-councilor justification recorded</li>"
            cards.append(
                '<div class="council-card">'
                f'<div class="council-rank">#{esc(rank)}</div>'
                f'<h3>{esc(truncate(str(title), TITLE_SNIPPET_LEN))}</h3>'
                f'<p class="council-meta"><code>{esc(cid)}</code> &middot; Borda {esc(borda) if borda is not None else "—"}</p>'
                f"<ul class=\"justifications\">{just_html}</ul>"
                "</div>"
            )
        parts.append(f'<div class="council-cards">{"".join(cards)}</div>')

    round1 = council.get("round1")
    round1_rows: list[tuple[str, str, Any, str]] = []  # councilor, candidate_id, rank, argument
    for entry in _as_list(round1):
        if not isinstance(entry, dict):
            continue
        councilor = str(_first_present(entry, "councilor", "agent", "id") or "—")
        noms = entry.get("nominations")
        if isinstance(noms, list) and noms:
            for nom in noms:
                if isinstance(nom, dict):
                    round1_rows.append((
                        councilor,
                        str(_first_present(nom, "id", "candidate_id") or "—"),
                        _first_present(nom, "rank"),
                        str(_first_present(nom, "argument", "justification") or ""),
                    ))
        else:
            top3_ids = entry.get("top3") if isinstance(entry.get("top3"), list) else []
            arguments = entry.get("arguments") if isinstance(entry.get("arguments"), dict) else {}
            for rank, cid in enumerate(top3_ids, start=1):
                round1_rows.append((councilor, str(cid), rank, str(arguments.get(cid, ""))))

    if round1_rows:
        rows_html = "".join(
            f"<tr><td>{esc(councilor)}</td><td><code>{esc(cid)}</code></td><td>{esc(rank) if rank is not None else '—'}</td>"
            f"<td>{esc(truncate(arg, ARGUMENT_SNIPPET_LEN))}</td></tr>"
            for councilor, cid, rank, arg in round1_rows
        )
        parts.append(
            '<h3>Round 1 nominations</h3><div class="table-wrap"><table>'
            "<thead><tr><th>Councilor</th><th>Candidate</th><th>Rank</th><th>Argument</th></tr></thead>"
            f"<tbody>{rows_html}</tbody></table></div>"
        )
    elif round1 is not None:
        parts.append('<p class="note-inline">Round 1 nominations present in council.json but not in a recognized shape.</p>')

    method = council.get("method")
    if method:
        parts.append(f'<p class="note-inline">Tally method: {esc(method)}</p>')

    parts.append("</section>")
    return "".join(parts)


# --- Section: charts -----------------------------------------------------------
def build_charts_section(data: RunData) -> str:
    parts = ['<section id="charts"><h2>3. Charts</h2>']
    parts.append(chart_scatter(data))
    parts.append(chart_cluster_weight(data))
    parts.append(chart_yield(data))
    parts.append(chart_fleet(data))
    parts.append(chart_rank_histogram(data))
    parts.append("</section>")
    return "".join(parts)


# --- Section: full data grid ---------------------------------------------------
GRID_COLUMNS = [
    ("index", "Index", "num"),
    ("text", "Idea", "text"),
    ("model", "Model", "text"),
    ("persona", "Persona", "text"),
    ("constraint_id", "Constraint", "text"),
    ("cluster_id", "Cluster", "num"),
    ("disposition", "Disposition", "text"),
    ("duplicate_of", "Duplicate of", "num"),
    ("isolation", "Isolation", "num"),
    ("surprisal", "Surprisal", "num"),
    ("rank_score", "Rank score", "num"),
]


def build_grid_rows(data: RunData) -> tuple[list[dict], str | None]:
    seed_lookup = data.seed_lookup()

    def persona_snippet(pid: Any) -> str:
        seed = seed_lookup.get(str(pid)) if pid is not None else None
        if isinstance(seed, dict) and seed.get("persona"):
            return truncate(seed["persona"], PERSONA_SNIPPET_LEN)
        return "—"

    detail = data.filter_detail.data
    detail_rows = detail if isinstance(detail, list) else (
        detail.get("rows") if isinstance(detail, dict) else None
    )
    if isinstance(detail_rows, list) and detail_rows:
        rows = []
        for i, row in enumerate(detail_rows):
            if not isinstance(row, dict):
                continue
            rows.append({
                "index": row.get("index", i),
                "text": row.get("text", ""),
                "model": row.get("model"),
                "persona": persona_snippet(row.get("persona_id")),
                "constraint_id": row.get("constraint_id"),
                "cluster_id": row.get("cluster_id"),
                "disposition": row.get("disposition"),
                "duplicate_of": row.get("duplicate_of"),
                "isolation": row.get("isolation"),
                "surprisal": row.get("surprisal"),
                "rank_score": row.get("rank_score"),
            })
        return rows, None

    ideas = data.ideas.data
    idea_list = ideas.get("ideas") if isinstance(ideas, dict) else None
    if isinstance(idea_list, list) and idea_list:
        rows = []
        for i, idea in enumerate(idea_list):
            if not isinstance(idea, dict):
                continue
            rows.append({
                "index": i,
                "text": idea.get("text", ""),
                "model": idea.get("model"),
                "persona": persona_snippet(idea.get("persona_id")),
                "constraint_id": idea.get("constraint_id"),
                "cluster_id": None,
                "disposition": None,
                "duplicate_of": None,
                "isolation": None,
                "surprisal": None,
                "rank_score": None,
            })
        return rows, "filter_detail.json not produced this run — showing raw ideas.json with blank filter columns."

    return [], data.filter_detail.note or data.ideas.note or "no idea data available (neither filter_detail.json nor ideas.json produced usable rows)."


def build_grid_section(data: RunData) -> str:
    rows, note = build_grid_rows(data)
    parts = ['<section id="grid"><h2>4. Full data grid</h2>']
    if note:
        parts.append(f'<p class="note">{esc(note)}</p>')
    if not rows:
        parts.append('<p class="not-available">No idea rows available for this run.</p>')
        parts.append("</section>")
        return "".join(parts)

    parts.append(f"<p>{len(rows)} row(s).</p>")

    header_cells = "".join(
        f'<th data-type="{dtype}">{esc(label)}<span class="sort-arrow"></span></th>'
        for _, label, dtype in GRID_COLUMNS
    )
    body_rows = []
    for row in rows:
        cells = []
        for key, _, dtype in GRID_COLUMNS:
            value = row.get(key)
            if key == "model":
                mname = normalize_model(value)
                display = f'<span class="model-badge" style="background:{MODEL_COLORS[mname]}"></span>{esc(value) if value else "unknown"}'
                cells.append(f'<td data-sort="{esc(mname)}">{display}</td>')
            elif key == "text":
                cells.append(f'<td class="idea-cell" title="{esc(value)}">{esc(truncate(value, IDEA_SNIPPET_LEN))}</td>')
            elif dtype == "num":
                num = as_number(value)
                sort_val = "" if num is None else repr(num)
                cells.append(f'<td data-sort="{esc(sort_val)}">{fmt_num(num) if num is not None else "—"}</td>')
            else:
                display = esc(value) if value not in (None, "") else "—"
                cells.append(f"<td>{display}</td>")
        body_rows.append(f"<tr>{''.join(cells)}</tr>")

    parts.append(
        '<div class="table-wrap"><table class="sortable" id="idea-grid">'
        f"<thead><tr>{header_cells}</tr></thead><tbody>{''.join(body_rows)}</tbody></table></div>"
    )
    parts.append("</section>")
    return "".join(parts)


# --- Page assembly --------------------------------------------------------------
STYLE = """
:root {
  color-scheme: light;
  --surface: #fcfcfb;
  --surface-2: #f5f4f0;
  --text-primary: #16160f;
  --text-secondary: #52514e;
  --border: #e0dfd9;
}
* { box-sizing: border-box; }
body {
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", system-ui, Roboto, Helvetica, Arial, sans-serif;
  color: var(--text-primary);
  background: var(--surface);
  margin: 0;
  line-height: 1.5;
}
.report {
  max-width: 1200px;
  margin: 0 auto;
  padding: 32px 24px 80px;
}
h1 { font-size: 1.6rem; margin: 0 0 4px; }
h2 { font-size: 1.25rem; border-bottom: 1px solid var(--border); padding-bottom: 8px; margin-top: 48px; }
h3 { font-size: 1.05rem; margin-bottom: 6px; }
p { color: var(--text-secondary); }
code { background: var(--surface-2); padding: 1px 5px; border-radius: 4px; font-size: 0.92em; color: var(--text-primary); }
.problem-statement { font-size: 1.05rem; color: var(--text-primary); }
.run-id { font-size: 0.85rem; }
.note { background: var(--surface-2); border-left: 3px solid #8a8a86; padding: 10px 14px; border-radius: 4px; font-size: 0.92rem; }
.note-inline { font-size: 0.85rem; font-style: italic; }
.not-available { font-style: italic; color: var(--text-secondary); }
.table-wrap { overflow-x: auto; margin: 12px 0; }
table { border-collapse: collapse; width: 100%; font-size: 0.92rem; }
th, td { text-align: left; padding: 6px 10px; border-bottom: 1px solid var(--border); vertical-align: top; }
th { color: var(--text-primary); font-weight: 600; white-space: nowrap; }
table.sortable th { cursor: pointer; user-select: none; }
table.sortable th:hover { background: var(--surface-2); }
.sort-arrow { font-size: 0.75em; margin-left: 3px; }
.idea-cell { max-width: 420px; }
.model-badge { display: inline-block; width: 9px; height: 9px; border-radius: 2px; margin-right: 6px; vertical-align: middle; }
.chart { margin: 20px 0 32px; }
.chart figcaption { font-weight: 600; margin-bottom: 8px; }
.chart-note { font-size: 0.85rem; font-style: italic; color: var(--text-secondary); }
svg .tick { font-size: 10px; fill: var(--text-secondary); }
svg .axis-label { font-size: 11px; fill: var(--text-primary); font-weight: 600; }
.legend { display: flex; flex-wrap: wrap; gap: 12px; margin-top: 8px; font-size: 0.85rem; }
.legend-item { display: inline-flex; align-items: center; gap: 6px; }
.legend .swatch { display: inline-block; width: 11px; height: 11px; border-radius: 2px; background: #4a3aa7; }
.legend .swatch.outline { background: white; border: 1.5px solid #4a3aa7; }
.shape-swatch { font-size: 12px; }
.council-cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 16px; margin: 16px 0; }
.council-card { border: 1px solid var(--border); border-radius: 8px; padding: 14px 16px; background: var(--surface-2); }
.council-rank { font-weight: 700; color: var(--text-secondary); font-size: 0.85rem; }
.council-meta { font-size: 0.85rem; margin: 2px 0 8px; }
.justifications { margin: 0; padding-left: 18px; font-size: 0.88rem; }
.justifications li { margin-bottom: 4px; }
footer { margin-top: 48px; font-size: 0.8rem; color: var(--text-secondary); }
"""

SORT_SCRIPT = """
(function () {
  function cellSortValue(cell, type) {
    var raw = cell.getAttribute('data-sort');
    if (raw === null) { raw = cell.textContent.trim(); }
    if (type === 'num') {
      var n = parseFloat(raw);
      return isNaN(n) ? Number.NEGATIVE_INFINITY : n;
    }
    return raw.toLowerCase();
  }
  function sortTable(table, colIndex, type, dir) {
    var tbody = table.tBodies[0];
    var rows = Array.prototype.slice.call(tbody.rows);
    rows.sort(function (a, b) {
      var av = cellSortValue(a.cells[colIndex], type);
      var bv = cellSortValue(b.cells[colIndex], type);
      if (av < bv) { return dir === 'asc' ? -1 : 1; }
      if (av > bv) { return dir === 'asc' ? 1 : -1; }
      return 0;
    });
    for (var i = 0; i < rows.length; i++) { tbody.appendChild(rows[i]); }
  }
  var tables = document.querySelectorAll('table.sortable');
  for (var t = 0; t < tables.length; t++) {
    (function (table) {
      var headerCells = table.tHead.rows[0].cells;
      for (var i = 0; i < headerCells.length; i++) {
        (function (th, colIndex) {
          var type = th.getAttribute('data-type') || 'text';
          th.addEventListener('click', function () {
            var dir = th.getAttribute('data-dir') === 'asc' ? 'desc' : 'asc';
            for (var j = 0; j < headerCells.length; j++) {
              headerCells[j].removeAttribute('data-dir');
              var arrow = headerCells[j].querySelector('.sort-arrow');
              if (arrow) { arrow.textContent = ''; }
            }
            th.setAttribute('data-dir', dir);
            var thisArrow = th.querySelector('.sort-arrow');
            if (thisArrow) { thisArrow.textContent = dir === 'asc' ? ' \\u25B2' : ' \\u25BC'; }
            sortTable(table, colIndex, type, dir);
          });
        })(headerCells[i], i);
      }
    })(tables[t]);
  }
})();
"""


# --- Section: offline evaluation ---------------------------------------------
def build_eval_section(data: RunData) -> str:
    """Render eval.json (semantic entropy + multi-agent judge), optional-tolerant.

    eval.json is produced separately by eval/run_eval.py, never on the hot path,
    so a run without it renders a 'not produced this run' note rather than
    crashing — same discipline as every other section here.
    """
    parts = ['<section id="eval"><h2>5. Offline evaluation</h2>']
    ev = data.eval.data

    if not isinstance(ev, dict):
        parts.append(
            f'<p class="note">Offline eval not run this run ({esc(data.eval.note or "eval.json not produced")}). '
            "Produced separately by <code>eval/run_eval.py</code>, never on the hot path.</p>"
        )
        parts.append("</section>")
        return "".join(parts)

    verdict = ev.get("verdict")
    if verdict is not None:
        parts.append(f'<p><strong>Verdict:</strong> <code>{esc(verdict)}</code></p>')

    diversity = ev.get("diversity") if isinstance(ev.get("diversity"), dict) else {}
    swarm = diversity.get("swarm") if isinstance(diversity.get("swarm"), dict) else {}
    if swarm:
        parts.append("<h3>Semantic diversity (swarm ideas)</h3>")
        parts.append(
            "<ul>"
            f'<li>Raw entropy: <strong>{esc(fmt_num(swarm.get("entropy"), 3))}</strong></li>'
            f'<li>Normalized entropy: <strong>{esc(fmt_num(swarm.get("normalized_entropy"), 3))}</strong> (1.0 = maximal)</li>'
            f'<li>Semantic classes: <strong>{esc(swarm.get("num_clusters"))}</strong> across {esc(swarm.get("n"))} ideas</li>'
            "</ul>"
        )
    reliability = ev.get("entropy_reliability") if isinstance(ev.get("entropy_reliability"), dict) else {}
    if reliability:
        rel = reliability.get("reliable")
        parts.append(
            f'<p class="note-inline">Entropy reliability: <strong>{"reliable" if rel else "unreliable"}</strong> '
            f'(coherence {esc(fmt_num(reliability.get("coherence_signal"), 3))} vs floor '
            f'{esc(fmt_num(reliability.get("coherence_floor"), 3))}).</p>'
        )

    backend = diversity.get("entailment_backend") if isinstance(diversity.get("entailment_backend"), dict) else {}
    baseline = diversity.get("baseline") if isinstance(diversity.get("baseline"), dict) else {}
    caveats = []
    if backend:
        caveats.append(
            f'Entailment backend: <code>{esc(backend.get("kind"))}</code> '
            f'(threshold {esc(backend.get("threshold"))}). {esc(backend.get("note", ""))}'
        )
    if baseline.get("status") == "skipped":
        caveats.append(f'Baseline head-to-head skipped: {esc(baseline.get("reason", ""))}')
    if caveats:
        parts.append(
            '<div class="note"><strong>Method caveats:</strong><ul>'
            + "".join(f"<li>{c}</li>" for c in caveats)
            + "</ul></div>"
        )

    judge = ev.get("judge") if isinstance(ev.get("judge"), dict) else {}
    mean = judge.get("mean") if isinstance(judge.get("mean"), dict) else {}
    if mean:
        parts.append("<h3>Multi-agent judge (means over outliers)</h3>")
        parts.append(
            "<ul>"
            + "".join(f'<li>{esc(str(k).capitalize())}: <strong>{esc(fmt_num(v, 3))}</strong></li>' for k, v in mean.items())
            + "</ul>"
        )

    judged = judge.get("outliers") if isinstance(judge.get("outliers"), list) else []
    if judged:
        crit_keys = list((judge.get("criteria") or {}).keys()) or ["feasibility", "effectiveness", "realism"]

        def composite(row: dict) -> float:
            vals = [as_number(row.get(k)) for k in crit_keys]
            vals = [v for v in vals if v is not None]
            return sum(vals) / len(vals) if vals else 0.0

        judged_sorted = sorted((r for r in judged if isinstance(r, dict)), key=composite, reverse=True)
        crit_head = "".join(
            f'<th data-type="number">{esc(str(k).capitalize())}<span class="sort-arrow"></span></th>' for k in crit_keys
        )
        rows_html = []
        for row in judged_sorted:
            crit_cells = "".join(f"<td>{esc(fmt_num(row.get(k), 2))}</td>" for k in crit_keys)
            rows_html.append(
                f'<tr><td><code>{esc(row.get("persona_id"))}</code></td>'
                f'<td>{esc(fmt_num(composite(row), 2))}</td>'
                f"{crit_cells}"
                f'<td>{esc(truncate(str(row.get("text", "")), ARGUMENT_SNIPPET_LEN))}</td></tr>'
            )
        parts.append(
            "<h3>Per-outlier judge scores</h3><div class=\"table-wrap\"><table>"
            '<thead><tr><th data-type="text">Persona<span class="sort-arrow"></span></th>'
            '<th data-type="number">Composite<span class="sort-arrow"></span></th>'
            f"{crit_head}"
            '<th data-type="text">Idea<span class="sort-arrow"></span></th></tr></thead>'
            f'<tbody>{"".join(rows_html)}</tbody></table></div>'
        )

    tel = ev.get("health_telemetry") if isinstance(ev.get("health_telemetry"), dict) else {}
    if tel:
        parts.append(
            '<p class="note-inline">Health telemetry: yield '
            f'{esc(fmt_num(tel.get("yield_ratio"), 2))} '
            f'({esc(tel.get("returned"))}/{esc(tel.get("scheduled"))}), '
            f'schema rejections {esc(tel.get("schema_rejections"))}.</p>'
        )

    parts.append("</section>")
    return "".join(parts)


def build_html(data: RunData) -> str:
    parts = [
        f"<title>Swarm Brainstorm Report — {esc(truncate(data.problem_statement, 80))}</title>",
        f"<style>{STYLE}</style>",
        '<div class="report">',
        "<h1>Swarm Brainstorm Report</h1>",
        build_summary_section(data),
        build_council_section(data),
        build_charts_section(data),
        build_grid_section(data),
        build_eval_section(data),
        f'<footer>Generated by <code>report_html.py</code> from <code>{esc(data.run_dir.name)}</code>.</footer>',
        "</div>",
        f"<script>{SORT_SCRIPT}</script>",
    ]
    return "\n".join(parts)


# --- CLI -------------------------------------------------------------------
def cmd_build(run_dir: Path, out: Path | None) -> Path:
    data = RunData(run_dir)
    output_path = out if out is not None else run_dir / "report.html"
    html_text = build_html(data)
    output_path.write_text(html_text, encoding="utf-8")
    return output_path


def run_selftest() -> int:
    """A quick in-process smoke test (mirrors sibling scripts' --selftest):
    builds a report against a synthetic full-featured run dir and a legacy
    (pre-model-provenance) run dir, in a scratch directory, and asserts the
    basic invariants this module promises. Exits non-zero on failure.
    """
    import tempfile

    failures: list[str] = []

    def check(condition: bool, message: str) -> None:
        if not condition:
            failures.append(message)

    with tempfile.TemporaryDirectory(prefix="report_html_selftest_") as tmp:
        run_dir = Path(tmp) / "run"
        run_dir.mkdir()
        (run_dir / "seeds.json").write_text(json.dumps([
            {"id": "p01", "persona": "A test persona.", "constraints": [], "problem_slice": "slice", "temperature": 1.0, "model": "haiku"},
            {"id": "p02", "persona": "Another persona.", "constraints": [], "problem_slice": "slice", "temperature": 1.0, "model": "opus"},
        ]))
        (run_dir / "ideas.json").write_text(json.dumps({
            "ideas": [
                {"text": "Idea one <script>alert(1)</script>", "persona_id": "p01", "constraint_id": "p01", "model": "haiku"},
                {"text": "Idea two", "persona_id": "p02", "constraint_id": "p02", "model": "opus"},
            ],
            "scheduled": 2, "returned": 2,
            "by_model": {"haiku": {"scheduled": 1, "returned": 1}, "opus": {"scheduled": 1, "returned": 1}},
        }))
        (run_dir / "baseline.json").write_text(json.dumps({
            "status": "ok",
            "clusters": [{"cluster_id": 0, "count": 1, "member_count": 1, "representative_text": "Idea one", "example_texts": ["Idea one"], "models": {"haiku": 1}}],
            "cluster_count": 1,
        }))
        (run_dir / "outliers.json").write_text(json.dumps({
            "status": "ok",
            "outliers": [{"text": "Idea two", "persona_id": "p02", "constraint_id": "p02", "isolation": 0.9, "surprisal": 2.1, "rank_score": 1.0, "model": "opus"}],
            "count": 1, "top_n": 30, "candidates_considered": 1, "gated_out": 0,
        }))
        (run_dir / "ledger.json").write_text(json.dumps({"count": 4, "spends": [{"stage": "swarm", "n": 2, "count_after": 2}]}))
        (run_dir / "calibration.json").write_text(json.dumps({"constraint_level": 0, "best_score": 0.9, "cleared": True, "floor": 0.4}))
        (run_dir / "filter_detail.json").write_text(json.dumps([
            {"index": 0, "text": "Idea one", "persona_id": "p01", "constraint_id": "p01", "model": "haiku", "survivor_index": 0, "duplicate_of": None, "cluster_id": 0, "disposition": "consensus", "isolation": 0.1, "surprisal": 1.0, "rank_score": 0.2},
            {"index": 1, "text": "Idea two", "persona_id": "p02", "constraint_id": "p02", "model": "opus", "survivor_index": 1, "duplicate_of": None, "cluster_id": None, "disposition": "outlier", "isolation": 0.9, "surprisal": 2.1, "rank_score": 1.0},
        ]))
        (run_dir / "council.json").write_text(json.dumps({
            "candidates": [{"id": "O1", "text": "Idea two"}],
            "round1": [{"councilor": "c1", "top3": ["O1"], "arguments": {"O1": "novel"}}],
            "round2": [],
            "tally": {"O1": 3},
            "top3": [{"id": "O1", "rank": 1, "borda": 3, "justifications": {"c1": "novel and feasible"}}],
            "method": "borda-3/2/1",
            "warnings": [],
        }))

        out1 = cmd_build(run_dir, None)
        text1 = out1.read_text(encoding="utf-8")
        check("<svg" in text1, "full-featured build should contain <svg>")
        check("alert(1)" not in text1 or "&lt;script&gt;" in text1, "hostile idea text must be escaped")
        check("http://" not in text1 and "https://" not in text1, "no external URLs")
        out2 = cmd_build(run_dir, None)
        check(out1.read_text(encoding="utf-8") == out2.read_text(encoding="utf-8"), "two builds must be byte-identical")

        legacy_dir = Path(tmp) / "legacy"
        legacy_dir.mkdir()
        (legacy_dir / "seeds.json").write_text(json.dumps([{"id": "p01", "persona": "Legacy persona.", "constraints": [], "problem_slice": "slice", "temperature": 1.0}]))
        (legacy_dir / "ideas.json").write_text(json.dumps({"ideas": [{"text": "Legacy idea", "persona_id": "p01", "constraint_id": "p01"}], "scheduled": 1, "returned": 1}))
        legacy_out = cmd_build(legacy_dir, None)
        legacy_text = legacy_out.read_text(encoding="utf-8")
        check("not produced this run" in legacy_text or "not available" in legacy_text, "legacy run should show fallback notes")

    if failures:
        for f in failures:
            print(f"SELFTEST FAIL: {f}", file=sys.stderr)
        return 1
    print("selftest OK")
    return 0


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Stage 6 self-contained HTML run-report generator.")
    parser.add_argument("--selftest", action="store_true", help="Run an in-process smoke test and exit.")
    sub = parser.add_subparsers(dest="command")

    build_p = sub.add_parser("build", help="Build report.html from a run directory.")
    build_p.add_argument("--run-dir", required=True, help="Path to the run directory (e.g. runs/<run-id>/).")
    build_p.add_argument("--out", help="Output path (default: <run-dir>/report.html).")

    return parser


def main(argv: Iterable[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.selftest:
        return run_selftest()

    if args.command == "build":
        run_dir = Path(args.run_dir)
        out = Path(args.out) if args.out else None
        output_path = cmd_build(run_dir, out)
        print(str(output_path))
        return 0

    parser.print_help()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
