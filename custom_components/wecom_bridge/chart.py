#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""体脂秤推送趋势图：用 Pillow 画一张干净的 PNG（体重 + 体脂率双面板）。

HA 容器自带 Pillow，不依赖 matplotlib；2 倍超采样后缩小，线条与文字更平滑。
"""
from __future__ import annotations

import glob
import io
import logging
from datetime import datetime, timedelta

from PIL import Image, ImageDraw, ImageFont

_LOGGER = logging.getLogger(__name__)

S = 2  # 超采样倍数
W, H = 720, 500
BG = "#fbfaf7"
INK = "#3b3630"
SUB = "#a49c90"
GRID = "#e9e2d6"
LINE_W = "#4f7fb8"
TINT_W = "#eaf0f8"
LINE_F = "#d47a95"
TINT_F = "#fae9ee"

_FONT_CACHE: dict[tuple[int, bool], ImageFont.FreeTypeFont] = {}


def _font(size: int, bold: bool = False):
    """优先用容器里现成的 DejaVu 字体，找不到就退回 Pillow 内置字体。"""
    key = (size, bold)
    if key in _FONT_CACHE:
        return _FONT_CACHE[key]
    name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    patterns = [
        f"/usr/local/lib/python*/site-packages/aioslimproto/font/{name}",
        f"/usr/share/fonts/truetype/dejavu/{name}",
        f"/usr/share/fonts/**/{name}",
    ]
    for pat in patterns:
        hits = glob.glob(pat, recursive=True)
        if hits:
            try:
                f = ImageFont.truetype(hits[0], size * S)
                _FONT_CACHE[key] = f
                return f
            except Exception:  # noqa: BLE001
                continue
    try:
        f = ImageFont.load_default(size=size * S)
    except Exception:  # noqa: BLE001
        f = ImageFont.load_default()
    _FONT_CACHE[key] = f
    return f


def _points(history: dict, key: str):
    """[(ts_str, value)] -> [(datetime, float)]，按时间升序。"""
    out = []
    for item in (history or {}).get(key) or []:
        try:
            ts, val = item[0], float(item[1])
            dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
            out.append((dt, val))
        except Exception:  # noqa: BLE001
            continue
    out.sort(key=lambda x: x[0])
    return out


def _draw_panel(d: ImageDraw.ImageDraw, pts, title: str, unit: str,
                color: str, tint: str, top: float, bottom: float) -> None:
    left, right = 64 * S, (W - 34) * S
    # 面板标题与最新值
    d.text((left, (top - 30) * S), title, font=_font(14), fill=SUB, anchor="la")
    if not pts:
        d.text(((left + right) / 2, (top + bottom) / 2 * S), "No data",
               font=_font(13), fill=SUB, anchor="mm")
        return
    vals = [v for _, v in pts]
    d.text((right, (top - 32) * S), f"{vals[-1]:.1f}{unit}",
           font=_font(20, bold=True), fill=color, anchor="ra")

    lo, hi = min(vals), max(vals)
    if len(vals) == 1:
        lo, hi = lo - 1.0, hi + 1.0
    else:
        pad = max((hi - lo) * 0.22, 0.3)
        lo, hi = lo - pad, hi + pad

    pt, pb = top * S, bottom * S
    # 网格与 Y 轴刻度
    for i in range(4):
        y = pb - (pb - pt) * i / 3
        d.line([(left, y), (right, y)], fill=GRID, width=S)
        d.text((left - 9 * S, y), f"{lo + (hi - lo) * i / 3:.1f}",
               font=_font(11), fill=SUB, anchor="rm")

    t0, t1 = pts[0][0], pts[-1][0]
    span = (t1 - t0).total_seconds()
    if span <= 0:
        t0, t1 = t0 - timedelta(hours=12), t1 + timedelta(hours=12)
        span = (t1 - t0).total_seconds()

    def x_of(dt):
        return left + (dt - t0).total_seconds() / span * (right - left)

    def y_of(v):
        return pb - (v - lo) / (hi - lo) * (pb - pt)

    xy = [(x_of(dt), y_of(v)) for dt, v in pts]
    if len(xy) >= 2:
        # 曲线下方浅色填充
        d.polygon(xy + [(right, pb), (left, pb)], fill=tint)
        # 重画网格底线，避免填充盖住
        d.line([(left, pb), (right, pb)], fill=GRID, width=S)
        d.line(xy, fill=color, width=3 * S, joint="curve")
    r = (6 if len(xy) == 1 else 3.6) * S
    for x, y in xy:
        d.ellipse([x - r, y - r, x + r, y + r], fill=color,
                  outline=BG, width=int(1.6 * S))

    # X 轴日期（首 / 中 / 尾）
    ticks = [pts[0][0], pts[-1][0]] if len(pts) == 1 else [
        pts[0][0], pts[0][0] + timedelta(seconds=span / 2), pts[-1][0]]
    seen = set()
    for i, dt in enumerate(ticks):
        lab = f"{dt.month}/{dt.day}"
        if lab in seen:
            continue
        seen.add(lab)
        anchor = "la" if i == 0 else ("ra" if i == len(ticks) - 1 else "ma")
        x = left if i == 0 else (right if i == len(ticks) - 1 else (left + right) / 2)
        d.text((x, (bottom + 8) * S), lab, font=_font(11), fill=SUB, anchor=anchor)


def render_trend_png(person: str, history: dict) -> bytes | None:
    """渲染体重 + 体脂率近 30 天趋势图，返回 PNG 字节；无数据返回 None。"""
    w = _points(history, "weight")
    f = _points(history, "body_fat")
    if not w and not f:
        return None
    img = Image.new("RGB", (W * S, H * S), BG)
    d = ImageDraw.Draw(img)
    # 外框
    d.rectangle([0, 0, W * S - 1, H * S - 1], outline="#ece5d9", width=S)

    name = str(person or "")
    d.text((30 * S, 22 * S), f"{name}  ·  Last 30 days",
           font=_font(21, bold=True), fill=INK, anchor="la")
    d.text(((W - 30) * S, 30 * S), "AFU Scale", font=_font(11), fill=SUB, anchor="ra")

    _draw_panel(d, w, "Weight (kg)", " kg", LINE_W, TINT_W, 86, 246)
    _draw_panel(d, f, "Body Fat (%)", "%", LINE_F, TINT_F, 322, 458)

    out = io.BytesIO()
    img.resize((W, H), Image.LANCZOS).save(out, format="PNG", optimize=True)
    return out.getvalue()
