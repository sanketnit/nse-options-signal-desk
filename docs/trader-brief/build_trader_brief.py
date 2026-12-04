#!/usr/bin/env python3
"""Build the institutional Trader Brief PDF for the NSE Stock Options Signal System."""

from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.patches import FancyBboxPatch, FancyArrowPatch, Rectangle
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    Flowable,
    HRFlowable,
    Image,
    KeepTogether,
    ListFlowable,
    ListItem,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

ROOT = Path(__file__).resolve().parent
ASSETS = ROOT / "assets"
OUTPUT = ROOT / "NSE_Stock_Options_Signal_System_Trader_Brief.pdf"

# Institutional palette
NAVY = colors.HexColor("#0B1F33")
NAVY_MID = colors.HexColor("#1B3A55")
SLATE = colors.HexColor("#4A5568")
STEEL = colors.HexColor("#2C5282")
PALE = colors.HexColor("#F4F7FB")
LINE = colors.HexColor("#D0D7E2")
GREEN = colors.HexColor("#276749")
RED = colors.HexColor("#9B2C2C")
AMBER = colors.HexColor("#975A16")
WHITE = colors.white


# ---------------------------------------------------------------------------
# Chart generators
# ---------------------------------------------------------------------------

def _style_axes(ax, title: str | None = None) -> None:
    ax.set_facecolor("#F4F7FB")
    for spine in ax.spines.values():
        spine.set_color("#D0D7E2")
    ax.tick_params(colors="#4A5568", labelsize=8)
    if title:
        ax.set_title(title, color="#0B1F33", fontsize=11, fontweight="bold", pad=10)


def chart_timeline() -> Path:
    path = ASSETS / "timeline.png"
    fig, ax = plt.subplots(figsize=(10.2, 2.4), dpi=160)
    ax.set_xlim(0, 10)
    ax.set_ylim(0, 3)
    ax.axis("off")
    fig.patch.set_facecolor("white")

    ax.plot([0.4, 9.6], [1.4, 1.4], color="#1B3A55", lw=3, solid_capstyle="round")
    stops = [
        (0.8, "09:15", "Freeze\n4×3 shortlist\n+ OI baseline"),
        (3.2, "09:20:15", "First closed\n5m bar\nevaluation"),
        (5.6, "Every 5m", "Spot arm →\noption confirm\nwindow"),
        (8.0, "15:00", "Entry cutoff\n(no new eval)"),
        (9.4, "15:30", "Session\nend"),
    ]
    for x, t, label in stops:
        ax.scatter([x], [1.4], s=90, color="#2C5282", zorder=3, edgecolors="white", linewidths=1.5)
        ax.text(x, 2.35, t, ha="center", va="center", fontsize=8, fontweight="bold", color="#0B1F33")
        ax.text(x, 0.55, label, ha="center", va="center", fontsize=7, color="#4A5568")
    ax.text(5, 2.9, "Market Day Timeline (IST, weekdays) — Illustrative", ha="center", fontsize=10, fontweight="bold", color="#0B1F33")
    fig.tight_layout()
    fig.savefig(path, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return path


def chart_funnel() -> Path:
    path = ASSETS / "funnel.png"
    fig, ax = plt.subplots(figsize=(10.2, 3.6), dpi=160)
    ax.set_xlim(0, 10)
    ax.set_ylim(0, 6)
    ax.axis("off")
    fig.patch.set_facecolor("white")

    boxes = [
        (0.4, 4.6, 9.2, 1.0, "#1B3A55", "NSE Sectoral Indices + F&O Universe (~218 OPTSTK)"),
        (1.0, 3.3, 8.0, 0.95, "#2C5282", "Top 4 Gaining Sectors  +  Top 4 Losing Sectors"),
        (1.6, 2.0, 6.8, 0.95, "#3D6B99", "Top 3 liquid F&O stocks / sector  (spread ≤ 2%, depth, turnover)"),
        (2.4, 0.6, 5.2, 0.95, "#276749", "Frozen watchlist ≤ 24 names  ·  Gainer→BUY/CE  ·  Loser→SELL/PE"),
    ]
    for x, y, w, h, c, text in boxes:
        ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.04,rounding_size=0.15", facecolor=c, edgecolor="none"))
        ax.text(x + w / 2, y + h / 2, text, ha="center", va="center", color="white", fontsize=8.5, fontweight="medium")
    for y in (4.55, 3.25, 1.95):
        ax.annotate("", xy=(5, y - 0.05), xytext=(5, y + 0.35), arrowprops=dict(arrowstyle="->", color="#4A5568", lw=1.4))
    ax.text(5, 5.85, "4×3 Sector Funnel (Illustrative)", ha="center", fontsize=11, fontweight="bold", color="#0B1F33")
    fig.tight_layout()
    fig.savefig(path, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return path


def chart_breadth() -> Path:
    path = ASSETS / "breadth.png"
    fig, ax = plt.subplots(figsize=(10.2, 3.2), dpi=160)
    ax.set_xlim(0, 10)
    ax.set_ylim(0, 5)
    ax.axis("off")
    fig.patch.set_facecolor("white")

    nodes = [
        (5.0, 4.2, 3.6, 0.7, "#1B3A55", "Live F&O Advancers vs Decliners"),
        (1.7, 2.5, 2.8, 0.7, "#276749", "Adv > Dec → BUY / CE only"),
        (5.0, 2.5, 2.8, 0.7, "#975A16", "Adv = Dec → NEUTRAL block"),
        (8.3, 2.5, 2.8, 0.7, "#9B2C2C", "Dec > Adv → SELL / PE only"),
        (5.0, 0.7, 4.2, 0.7, "#2C5282", "Gate OFF → ANY side allowed"),
    ]
    for x, y, w, h, c, t in nodes:
        ax.add_patch(FancyBboxPatch((x - w / 2, y - h / 2), w, h, boxstyle="round,pad=0.03,rounding_size=0.12", facecolor=c, edgecolor="none"))
        ax.text(x, y, t, ha="center", va="center", color="white", fontsize=8, fontweight="medium")
    for x in (1.7, 5.0, 8.3):
        ax.annotate("", xy=(x, 2.9), xytext=(5, 3.8), arrowprops=dict(arrowstyle="->", color="#4A5568", lw=1.2))
    ax.annotate("", xy=(5, 1.1), xytext=(5, 2.1), arrowprops=dict(arrowstyle="->", color="#4A5568", lw=1.2, linestyle="--"))
    ax.text(5, 4.85, "Live Breadth Directional Gate (default ON)", ha="center", fontsize=11, fontweight="bold", color="#0B1F33")
    fig.tight_layout()
    fig.savefig(path, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return path


def chart_pine_retest() -> Path:
    path = ASSETS / "pine_retest.png"
    rng = np.random.default_rng(7)
    n = 36
    # Synthetic uptrend then pullback into EMA5-10 zone
    base = np.linspace(100, 118, n)
    noise = rng.normal(0, 0.35, n)
    close = base + noise
    close[28:33] = close[27] - np.array([0.4, 1.2, 2.0, 1.5, 0.6])  # pullback
    close[33:] = close[32] + np.array([0.9, 1.4, 1.8])  # reclaim
    open_ = close - rng.uniform(0.1, 0.6, n)
    open_[34] = close[34] - 0.8  # bullish signal bar
    high = np.maximum(open_, close) + rng.uniform(0.1, 0.5, n)
    low = np.minimum(open_, close) - rng.uniform(0.1, 0.5, n)
    vol = rng.integers(800, 1600, n).astype(float)
    vol[34] = 3200

    def ema(series, length):
        out = np.full(len(series), np.nan)
        if len(series) < length:
            return out
        out[length - 1] = series[:length].mean()
        alpha = 2 / (length + 1)
        for i in range(length, len(series)):
            out[i] = alpha * series[i] + (1 - alpha) * out[i - 1]
        return out

    e5, e10, e31 = ema(close, 5), ema(close, 10), ema(close, 31)

    fig, (ax, axv) = plt.subplots(
        2, 1, figsize=(10.2, 4.8), dpi=160, gridspec_kw={"height_ratios": [3.2, 1.0], "hspace": 0.08}, sharex=True
    )
    fig.patch.set_facecolor("white")
    x = np.arange(n)
    for i in x:
        c = "#276749" if close[i] >= open_[i] else "#9B2C2C"
        ax.plot([i, i], [low[i], high[i]], color=c, lw=1)
        ax.add_patch(Rectangle((i - 0.3, min(open_[i], close[i])), 0.6, abs(close[i] - open_[i]) or 0.05, color=c, lw=0))
    ax.plot(x, e5, color="#2B6CB0", lw=1.6, label="EMA 5")
    ax.plot(x, e10, color="#805AD5", lw=1.6, label="EMA 10")
    ax.plot(x, e31, color="#DD6B20", lw=1.6, label="EMA 31")
    # Shade zone near signal
    ax.fill_between(x[30:], np.minimum(e5[30:], e10[30:]), np.maximum(e5[30:], e10[30:]), color="#2C5282", alpha=0.12, label="EMA 5–10 zone")
    ax.scatter([34], [close[34]], s=80, color="#276749", zorder=5, edgecolors="white", linewidths=1.2)
    ax.annotate(
        "First clean retest\nBUY (vol > SMA)",
        xy=(34, close[34]),
        xytext=(24, close[34] + 4.5),
        fontsize=8,
        color="#276749",
        fontweight="bold",
        arrowprops=dict(arrowstyle="->", color="#276749", lw=1.2),
    )
    _style_axes(ax, "Pine v5 Spot Logic — First Clean Retest (Illustrative)")
    ax.legend(loc="upper left", fontsize=7, frameon=False)
    ax.set_ylabel("Price", fontsize=8, color="#4A5568")

    colors_v = ["#276749" if close[i] >= open_[i] else "#9B2C2C" for i in x]
    axv.bar(x, vol, color=colors_v, width=0.7, alpha=0.85)
    axv.axhline(np.convolve(vol, np.ones(5) / 5, mode="same")[34], color="#2C5282", ls="--", lw=1, label="Vol SMA(5)")
    _style_axes(axv)
    axv.set_ylabel("Volume", fontsize=8, color="#4A5568")
    axv.set_xlabel("5-minute bars (completed only)", fontsize=8, color="#4A5568")
    fig.tight_layout()
    fig.savefig(path, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return path


def chart_itm_strike() -> Path:
    path = ASSETS / "itm_strike.png"
    fig, axes = plt.subplots(1, 2, figsize=(10.2, 3.4), dpi=160)
    fig.patch.set_facecolor("white")

    # BUY / CE
    ax = axes[0]
    strikes = np.arange(980, 1040, 10)
    ax.barh(strikes, [1] * len(strikes), height=7, color="#E2E8F0", edgecolor="white")
    ax.axvline(0.5, color="#CBD5E0", lw=0)
    ax.axhline(1000, color="#276749", lw=2)
    ax.axhline(1005, color="#2C5282", ls="--", lw=1.5)
    ax.barh([1000], [1], height=7, color="#276749")
    ax.set_xlim(0, 1)
    ax.set_yticks(strikes)
    ax.set_xticks([])
    ax.set_title("Spot BUY → nearest ITM CE\nstrike < signal HIGH (e.g. 1005 → 1000 CE)", fontsize=9, color="#0B1F33", fontweight="bold")
    ax.set_xlabel("")
    ax.text(0.55, 1005, "Signal HIGH", color="#2C5282", fontsize=8, va="center")
    ax.text(0.55, 1000, "Selected CE", color="white", fontsize=8, va="center", fontweight="bold")
    _style_axes(ax)

    # SELL / PE
    ax = axes[1]
    ax.barh(strikes, [1] * len(strikes), height=7, color="#E2E8F0", edgecolor="white")
    ax.axhline(1000, color="#9B2C2C", lw=2)
    ax.axhline(995, color="#2C5282", ls="--", lw=1.5)
    ax.barh([1000], [1], height=7, color="#9B2C2C")
    ax.set_xlim(0, 1)
    ax.set_yticks(strikes)
    ax.set_xticks([])
    ax.set_title("Spot SELL → nearest ITM PE\nstrike > signal LOW (e.g. 995 → 1000 PE)", fontsize=9, color="#0B1F33", fontweight="bold")
    ax.text(0.55, 995, "Signal LOW", color="#2C5282", fontsize=8, va="center")
    ax.text(0.55, 1000, "Selected PE", color="white", fontsize=8, va="center", fontweight="bold")
    _style_axes(ax)

    fig.suptitle("ITM Strike Lock at Arm Time (Illustrative)", fontsize=11, fontweight="bold", color="#0B1F33", y=1.02)
    fig.tight_layout()
    fig.savefig(path, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return path


def chart_two_stage() -> Path:
    path = ASSETS / "two_stage.png"
    fig, ax = plt.subplots(figsize=(10.2, 3.0), dpi=160)
    ax.set_xlim(0, 12)
    ax.set_ylim(0, 4)
    ax.axis("off")
    fig.patch.set_facecolor("white")

    steps = [
        (1.2, "#1B3A55", "1. Spot\nPine signal"),
        (3.6, "#2C5282", "2. Lock ITM\noption"),
        (6.0, "#975A16", "3. SETUP\narmed ≤60m"),
        (8.4, "#2C5282", "4. Option\nPine BUY"),
        (10.8, "#276749", "5. FINAL\nALERT"),
    ]
    for x, c, t in steps:
        ax.add_patch(FancyBboxPatch((x - 1.0, 1.3), 2.0, 1.5, boxstyle="round,pad=0.04,rounding_size=0.15", facecolor=c, edgecolor="none"))
        ax.text(x, 2.05, t, ha="center", va="center", color="white", fontsize=8.5, fontweight="bold")
    for x in (2.3, 4.7, 7.1, 9.5):
        ax.annotate("", xy=(x + 0.25, 2.05), xytext=(x - 0.25, 2.05), arrowprops=dict(arrowstyle="->", color="#4A5568", lw=1.6))

    ax.text(6, 3.5, "Two-Stage Confirmation (spot arms · option confirms)", ha="center", fontsize=11, fontweight="bold", color="#0B1F33")
    ax.text(
        6,
        0.55,
        "Also required at alert time: liquidity (spread ≤ 2%, two-sided depth) + fail-closed positive OI filter",
        ha="center",
        fontsize=8,
        color="#4A5568",
    )
    # Invalidation note
    ax.text(6.0, 0.15, "Invalidates early if spot trend breaks or spot SL is breached", ha="center", fontsize=7.5, color="#9B2C2C")
    fig.tight_layout()
    fig.savefig(path, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return path


def chart_oi_bias() -> Path:
    path = ASSETS / "oi_bias.png"
    fig, axes = plt.subplots(1, 2, figsize=(10.2, 3.2), dpi=160)
    fig.patch.set_facecolor("white")

    labels = ["ATM-3", "ATM-2", "ATM-1", "ATM", "ATM+1", "ATM+2", "ATM+3"]
    # BUY case: PE ΔOI > CE ΔOI
    ce1 = np.array([200, 350, 500, 800, 400, 250, 150])
    pe1 = np.array([500, 900, 1400, 1800, 1200, 700, 400])
    x = np.arange(len(labels))
    w = 0.38
    ax = axes[0]
    ax.bar(x - w / 2, ce1, w, label="CE ΔOI", color="#2C5282")
    ax.bar(x + w / 2, pe1, w, label="PE ΔOI", color="#276749")
    ax.set_xticks(x)
    ax.set_xticklabels(labels, fontsize=7)
    _style_axes(ax, "BUY / CE path needs PE ΔOI > CE ΔOI")
    ax.legend(fontsize=7, frameon=False)
    ax.set_ylabel("Intraday ΔOI", fontsize=8, color="#4A5568")
    ax.text(3, max(pe1) * 0.55, "Σ PE > Σ CE\n→ pass", ha="center", fontsize=8, color="#276749", fontweight="bold")

    # SELL case
    ce2 = pe1.copy()
    pe2 = ce1.copy()
    ax = axes[1]
    ax.bar(x - w / 2, ce2, w, label="CE ΔOI", color="#9B2C2C")
    ax.bar(x + w / 2, pe2, w, label="PE ΔOI", color="#2C5282")
    ax.set_xticks(x)
    ax.set_xticklabels(labels, fontsize=7)
    _style_axes(ax, "SELL / PE path needs CE ΔOI > PE ΔOI")
    ax.legend(fontsize=7, frameon=False)
    ax.text(3, max(ce2) * 0.55, "Σ CE > Σ PE\n→ pass", ha="center", fontsize=8, color="#9B2C2C", fontweight="bold")

    fig.suptitle("Near-ATM (±3) Option Chain OI Bias — Illustrative", fontsize=11, fontweight="bold", color="#0B1F33", y=1.02)
    fig.tight_layout()
    fig.savefig(path, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return path


def chart_feed_vs_math() -> Path:
    path = ASSETS / "feed_vs_math.png"
    fig, ax = plt.subplots(figsize=(10.2, 3.4), dpi=160)
    ax.set_xlim(0, 12)
    ax.set_ylim(0, 5)
    ax.axis("off")
    fig.patch.set_facecolor("white")

    boxes = [
        (1.5, 3.6, 2.6, 1.0, "#2C5282", "TradingView\n5m OHLCV"),
        (1.5, 1.0, 2.6, 1.0, "#1B3A55", "Angel One\n5m OHLCV"),
        (5.5, 2.3, 2.8, 1.1, "#276749", "Same Pine engine\n(EMA / retest / vol)"),
        (9.2, 3.6, 2.4, 1.0, "#975A16", "TV chart\nsignal?"),
        (9.2, 1.0, 2.4, 1.0, "#9B2C2C", "Live app\nsignal?"),
    ]
    for x, y, w, h, c, t in boxes:
        ax.add_patch(
            FancyBboxPatch((x - w / 2, y - h / 2), w, h, boxstyle="round,pad=0.04,rounding_size=0.12", facecolor=c, edgecolor="none")
        )
        ax.text(x, y, t, ha="center", va="center", color="white", fontsize=8.5, fontweight="bold")

    ax.annotate("", xy=(4.0, 2.55), xytext=(2.9, 3.3), arrowprops=dict(arrowstyle="->", color="#4A5568", lw=1.4))
    ax.annotate("", xy=(4.0, 2.05), xytext=(2.9, 1.4), arrowprops=dict(arrowstyle="->", color="#4A5568", lw=1.4))
    ax.annotate("", xy=(7.9, 2.7), xytext=(7.0, 2.55), arrowprops=dict(arrowstyle="->", color="#4A5568", lw=1.4))
    ax.annotate("", xy=(7.9, 1.5), xytext=(7.0, 2.05), arrowprops=dict(arrowstyle="->", color="#4A5568", lw=1.4))

    ax.text(6, 4.7, "Rules can match TradingView · candles may not", ha="center", fontsize=11, fontweight="bold", color="#0B1F33")
    ax.text(
        6,
        0.25,
        "Live alerts always use Angel One completed bars. Parity Debugger measures where feeds diverge.",
        ha="center",
        fontsize=8,
        color="#4A5568",
    )
    fig.tight_layout()
    fig.savefig(path, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return path


def chart_alert_card() -> Path:
    path = ASSETS / "alert_card.png"
    fig, ax = plt.subplots(figsize=(10.2, 3.0), dpi=160)
    ax.set_xlim(0, 10)
    ax.set_ylim(0, 4)
    ax.axis("off")
    fig.patch.set_facecolor("white")

    ax.add_patch(FancyBboxPatch((0.4, 0.35), 9.2, 3.3, boxstyle="round,pad=0.05,rounding_size=0.2", facecolor="#0B1F33", edgecolor="none"))
    ax.add_patch(FancyBboxPatch((0.55, 2.7), 2.0, 0.55, boxstyle="round,pad=0.02,rounding_size=0.1", facecolor="#276749", edgecolor="none"))
    ax.text(1.55, 2.97, "FINAL ALERT", ha="center", va="center", color="white", fontsize=9, fontweight="bold")
    ax.text(5.2, 2.95, "RELIANCE  ·  BUY CE  ·  Illustrative example", ha="left", va="center", color="white", fontsize=11, fontweight="bold")

    rows = [
        (0.8, "Contract", "RELIANCE26NOV261440CE"),
        (3.5, "Strike / Expiry", "1440 CE · nearest monthly"),
        (6.8, "Lot size", "250"),
        (0.8, "Entry", "₹11.40  (option close)"),
        (3.5, "Stop-loss", "₹10.20  (option low)"),
        (6.8, "Target (2R)", "₹13.80"),
        (0.8, "Spot ref", "Signal HIGH 1458"),
        (3.5, "Spread", "0.9%  (bid/ask OK)"),
        (6.8, "OI", "Contract ΔOI > 0 + PE bias"),
    ]
    y = 2.15
    for i, (x, k, v) in enumerate(rows):
        if i and i % 3 == 0:
            y -= 0.75
        ax.text(x, y, k, color="#A0AEC0", fontsize=7.5)
        ax.text(x, y - 0.28, v, color="white", fontsize=9, fontweight="bold")

    fig.tight_layout()
    fig.savefig(path, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return path


def generate_all_charts() -> dict[str, Path]:
    ASSETS.mkdir(parents=True, exist_ok=True)
    return {
        "timeline": chart_timeline(),
        "funnel": chart_funnel(),
        "breadth": chart_breadth(),
        "pine": chart_pine_retest(),
        "itm": chart_itm_strike(),
        "two_stage": chart_two_stage(),
        "oi": chart_oi_bias(),
        "alert": chart_alert_card(),
        "feed_vs_math": chart_feed_vs_math(),
    }


# ---------------------------------------------------------------------------
# PDF helpers
# ---------------------------------------------------------------------------

class ColoredBox(Flowable):
    def __init__(self, text: str, width: float, fill: colors.Color, text_color: colors.Color = WHITE, pad: float = 8):
        super().__init__()
        self.text = text
        self.box_width = width
        self.fill = fill
        self.text_color = text_color
        self.pad = pad
        self._p = Paragraph(
            text,
            ParagraphStyle(
                "box",
                fontName="Helvetica",
                fontSize=9,
                leading=12,
                textColor=text_color,
                alignment=TA_LEFT,
            ),
        )
        w, h = self._p.wrap(width - 2 * pad, 1000)
        self.height = h + 2 * pad

    def wrap(self, availWidth, availHeight):
        return self.box_width, self.height

    def draw(self):
        self.canv.setFillColor(self.fill)
        self.canv.roundRect(0, 0, self.box_width, self.height, 6, fill=1, stroke=0)
        self._p.drawOn(self.canv, self.pad, self.pad)


def make_styles():
    styles = getSampleStyleSheet()
    styles.add(
        ParagraphStyle(
            name="CoverTitle",
            fontName="Helvetica-Bold",
            fontSize=26,
            leading=32,
            textColor=NAVY,
            alignment=TA_LEFT,
            spaceAfter=8,
        )
    )
    styles.add(
        ParagraphStyle(
            name="CoverSub",
            fontName="Helvetica",
            fontSize=12,
            leading=16,
            textColor=SLATE,
            alignment=TA_LEFT,
            spaceAfter=6,
        )
    )
    styles.add(
        ParagraphStyle(
            name="Meta",
            fontName="Helvetica",
            fontSize=9,
            leading=12,
            textColor=SLATE,
            alignment=TA_LEFT,
        )
    )
    styles.add(
        ParagraphStyle(
            name="H1",
            fontName="Helvetica-Bold",
            fontSize=16,
            leading=20,
            textColor=NAVY,
            spaceBefore=4,
            spaceAfter=8,
        )
    )
    styles.add(
        ParagraphStyle(
            name="H2",
            fontName="Helvetica-Bold",
            fontSize=12,
            leading=15,
            textColor=NAVY_MID,
            spaceBefore=10,
            spaceAfter=5,
        )
    )
    styles.add(
        ParagraphStyle(
            name="Body",
            fontName="Helvetica",
            fontSize=9.5,
            leading=13.5,
            textColor=SLATE,
            alignment=TA_JUSTIFY,
            spaceAfter=6,
        )
    )
    styles.add(
        ParagraphStyle(
            name="BriefBullet",
            fontName="Helvetica",
            fontSize=9.5,
            leading=13,
            textColor=SLATE,
            leftIndent=8,
            spaceAfter=2,
        )
    )
    styles.add(
        ParagraphStyle(
            name="Caption",
            fontName="Helvetica-Oblique",
            fontSize=8,
            leading=10,
            textColor=SLATE,
            alignment=TA_CENTER,
            spaceBefore=2,
            spaceAfter=10,
        )
    )
    styles.add(
        ParagraphStyle(
            name="Footer",
            fontName="Helvetica",
            fontSize=8,
            textColor=SLATE,
            alignment=TA_CENTER,
        )
    )
    styles.add(
        ParagraphStyle(
            name="Small",
            fontName="Helvetica",
            fontSize=8.5,
            leading=11.5,
            textColor=SLATE,
            alignment=TA_LEFT,
            spaceAfter=3,
        )
    )
    styles.add(
        ParagraphStyle(
            name="TableCell",
            fontName="Helvetica",
            fontSize=8,
            leading=10.5,
            textColor=SLATE,
        )
    )
    styles.add(
        ParagraphStyle(
            name="TableHeader",
            fontName="Helvetica-Bold",
            fontSize=8,
            leading=10.5,
            textColor=WHITE,
        )
    )
    return styles


def add_page_decorations(canvas, doc):
    canvas.saveState()
    page_w, page_h = A4
    if doc.page > 1:
        canvas.setStrokeColor(LINE)
        canvas.setLineWidth(0.6)
        canvas.line(18 * mm, page_h - 14 * mm, page_w - 18 * mm, page_h - 14 * mm)
        canvas.setFont("Helvetica", 8)
        canvas.setFillColor(SLATE)
        canvas.drawString(18 * mm, page_h - 11 * mm, "NSE Stock Options Signal System  ·  Trader Brief")
        canvas.drawRightString(page_w - 18 * mm, page_h - 11 * mm, "Read-only · Advisory only")
        canvas.line(18 * mm, 12 * mm, page_w - 18 * mm, 12 * mm)
        canvas.drawCentredString(page_w / 2, 7 * mm, f"{doc.page}")
    canvas.restoreState()


def img(path: Path, width: float = 170 * mm) -> Image:
    # Preserve aspect
    from PIL import Image as PILImage

    with PILImage.open(path) as im:
        w, h = im.size
    height = width * (h / w)
    return Image(str(path), width=width, height=height)


def bullet_list(items: list[str], styles) -> ListFlowable:
    return ListFlowable(
        [ListItem(Paragraph(i, styles["BriefBullet"]), leftIndent=10, bulletColor=STEEL) for i in items],
        bulletType="bullet",
        start="•",
        leftIndent=12,
        bulletFontName="Helvetica",
        bulletFontSize=9,
    )


def kv_table(rows: list[tuple[str, str]], styles, col1=42 * mm, col2=128 * mm) -> Table:
    data = [
        [Paragraph(a, styles["TableCell"]), Paragraph(b, styles["TableCell"])]
        for a, b in rows
    ]
    t = Table(data, colWidths=[col1, col2])
    t.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (0, -1), PALE),
                ("BOX", (0, 0), (-1, -1), 0.5, LINE),
                ("INNERGRID", (0, 0), (-1, -1), 0.4, LINE),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    return t


def header_table(headers: list[str], rows: list[list[str]], styles, widths: list[float]) -> Table:
    head = [Paragraph(h, styles["TableHeader"]) for h in headers]
    body = [[Paragraph(c, styles["TableCell"]) for c in r] for r in rows]
    t = Table([head] + body, colWidths=widths, repeatRows=1)
    style_cmds = [
        ("BACKGROUND", (0, 0), (-1, 0), NAVY),
        ("BACKGROUND", (0, 1), (-1, -1), WHITE),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [WHITE, PALE]),
        ("BOX", (0, 0), (-1, -1), 0.5, LINE),
        ("INNERGRID", (0, 0), (-1, -1), 0.4, LINE),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]
    t.setStyle(TableStyle(style_cmds))
    return t


def build_pdf(charts: dict[str, Path]) -> Path:
    styles = make_styles()
    doc = SimpleDocTemplate(
        str(OUTPUT),
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=20 * mm,
        bottomMargin=18 * mm,
        title="NSE Stock Options Signal System — Trader Brief",
        author="Local Signal System",
        subject="Read-only advisory trader brief",
    )
    story: list = []
    content_w = A4[0] - 36 * mm

    # ----- Cover -----
    story.append(Spacer(1, 28 * mm))
    story.append(HRFlowable(width="100%", thickness=3, color=NAVY, spaceAfter=10))
    story.append(Paragraph("NSE Stock Options Signal System", styles["CoverTitle"]))
    story.append(Paragraph("Trader Brief — Read-only advisory tool for manual NSE single-stock options execution", styles["CoverSub"]))
    story.append(Spacer(1, 4 * mm))
    story.append(ColoredBox(
        "<b>Safety:</b> This system never places, modifies, or cancels orders. Every alert is advisory for manual trading or research.",
        content_w,
        NAVY,
    ))
    story.append(Spacer(1, 8 * mm))
    story.append(Paragraph("Prepared for the trading desk · Manual execution", styles["Meta"]))
    story.append(Paragraph("Trader Brief · December 2026 · Version matching current local app", styles["Meta"]))
    story.append(Spacer(1, 10 * mm))
    story.append(Paragraph(
        "This document explains the full daily algorithm: opening 4×3 sector scan, side alignment, live breadth gate, "
        "TradingView Pine v5 parity on 5-minute candles, ITM strike lock, 60-minute armed setups, option confirmation, "
        "liquidity and positive OI filters, final alert fields, and why Angel One candles can differ from TradingView.",
        styles["Body"],
    ))
    story.append(Spacer(1, 6 * mm))
    story.append(Paragraph("<b>Contents</b>", styles["H2"]))
    toc = [
        "1. What this system is / is not",
        "2. Market day timeline",
        "3. Stage 1 — 4×3 sector scan, freeze, side alignment",
        "4. Stage 2 — Live breadth directional gate",
        "5. Stage 3 — Pine 5m rules (EMA / retest / volume)",
        "6. Stage 4 — ITM strike lock + 60-minute armed setup",
        "7. Stage 5 — Option confirmation + liquidity + OI",
        "8. Stage 6 — Final alert fields",
        "9. Worked illustrative example",
        "10. Dashboard overview & light ops",
        "11. Angel One vs TradingView — why values differ",
        "12. Key parameters",
        "13. Common misunderstandings",
        "Appendix A — Day-of checklist",
        "Appendix B — Engine status glossary",
    ]
    for line in toc:
        story.append(Paragraph(line, styles["Small"]))
    story.append(PageBreak())

    # ----- 1. What is / is not -----
    story.append(Paragraph("1. What this system is / is not", styles["H1"]))
    story.append(Paragraph(
        "A local web app that watches NSE single-stock options using a hybrid of NSE India market data and Angel One SmartAPI. "
        "It freezes a focused watchlist at the open, evaluates a precise 5-minute candle strategy, and only raises a "
        "<b>FINAL ALERT</b> when spot and option conditions both confirm — with liquidity and open-interest filters.",
        styles["Body"],
    ))
    story.append(Paragraph("<b>This system does</b>", styles["H2"]))
    story.append(bullet_list([
        "Scan sectors and liquid F&amp;O names; freeze a side-aligned shortlist at 09:15 IST.",
        "Evaluate completed 5-minute candles with TradingView Pine Script v5–parity EMA/volume/retest logic.",
        "Arm a locked ITM option contract for up to 60 minutes after a valid spot signal.",
        "Require the option premium chart to print its own Pine <b>BUY</b>, plus liquidity and positive OI checks.",
        "Persist alerts and setups locally (SQLite) and notify via the dashboard (sound / desktop, if enabled).",
    ], styles))
    story.append(Paragraph("<b>This system does not</b>", styles["H2"]))
    story.append(bullet_list([
        "Place, modify, or cancel any broker order — ever.",
        "Provide investment advice or a guaranteed edge. You own execution and risk.",
        "Publish a performance track record in this brief. Charts here are illustrative process examples only.",
        "Guarantee data continuity: NSE rate-limits or Angel One feed gaps can delay or skip signals.",
        "Guarantee TradingView-identical wicks/volume. Use the Parity Debugger tab if charts disagree.",
    ], styles))
    story.append(Spacer(1, 3 * mm))
    story.append(ColoredBox(
        "Illustrative charts and the RELIANCE-style alert card in this brief are examples of process and field layout — not live P&amp;L and not a recommendation to trade that name.",
        content_w,
        AMBER,
    ))
    story.append(PageBreak())

    # ----- 2. Timeline -----
    story.append(Paragraph("2. Market day timeline (IST)", styles["H1"]))
    story.append(Paragraph(
        "The engine runs on weekdays in Asia/Kolkata. Display sectors and F&amp;O breadth refresh about every 60 seconds; "
        "the strategy universe is the <b>frozen 09:15 shortlist</b> unless you manually re-freeze.",
        styles["Body"],
    ))
    story.append(img(charts["timeline"]))
    story.append(Paragraph("Figure 1. Session timeline — illustrative.", styles["Caption"]))
    story.append(header_table(
        ["Time (IST)", "What happens"],
        [
            ["09:15", "Opening 4×3 scan freezes ≤24 stocks; OI day-open baselines captured for near-ATM strikes."],
            ["09:15→15:31", "Live sector panels + Advancers/Decliners refresh (~60s). Shortlist stays frozen."],
            ["09:20:15 …", "First completed 5m bar evaluated (:15s after each 5m close). Warmup uses ~45 sessions of history."],
            ["While armed", "Locked option watched for Pine BUY + liquidity + OI within 60 minutes."],
            ["15:00", "Entry cutoff — no new bar evaluations for new entries."],
        ],
        styles,
        [32 * mm, 138 * mm],
    ))
    story.append(PageBreak())

    # ----- 3. Stage 1 -----
    story.append(Paragraph("3. Stage 1 — 4×3 sector scan, freeze, side alignment", styles["H1"]))
    story.append(Paragraph(
        "At the open the scanner ranks sectoral indices (NSE primary; Angel One fallback if NSE rate-limits). "
        "It takes the <b>top 4 gaining</b> and <b>top 4 losing</b> sectors, then up to <b>3 liquid F&amp;O stocks</b> per sector "
        "from the Angel One NFO OPTSTK universe (~218 names). Stocks are pre-filtered for option liquidity "
        "(two-sided depth, spread ≤ 2.0% by default) and an optional turnover guard.",
        styles["Body"],
    ))
    story.append(img(charts["funnel"]))
    story.append(Paragraph("Figure 2. Selection funnel — illustrative.", styles["Caption"]))
    story.append(Paragraph("<b>Side alignment (hard rule)</b>", styles["H2"]))
    story.append(bullet_list([
        "Gaining-sector names: evaluate <b>BUY → CE</b> only.",
        "Losing-sector names: evaluate <b>SELL → PE</b> only.",
        "If the same stock appears in two sectors, the first (stronger) claim wins — deduplicated list, max 24.",
    ], styles))
    story.append(Paragraph(
        "You can re-freeze during the day from the dashboard (<b>Re-freeze 09:15</b>) if the open snapshot is wrong or incomplete.",
        styles["Body"],
    ))
    story.append(PageBreak())

    # ----- 4. Breadth -----
    story.append(Paragraph("4. Stage 2 — Live breadth directional gate", styles["H1"]))
    story.append(Paragraph(
        "Separately from the frozen shortlist, live F&amp;O <b>Advancers vs Decliners</b> act as a market-wide directional gate "
        "(toggleable on the dashboard; default <b>ON</b>).",
        styles["Body"],
    ))
    story.append(img(charts["breadth"]))
    story.append(Paragraph("Figure 3. Breadth gate decision tree — illustrative.", styles["Caption"]))
    story.append(bullet_list([
        "Advancers &gt; Decliners → only BUY / CE paths may arm or confirm.",
        "Decliners &gt; Advancers → only SELL / PE paths may arm or confirm.",
        "Equal count → NEUTRAL → new arms blocked while the gate is on.",
        "If bias flips against an already-armed setup, confirmation can pause until breadth realigns or the window ends.",
    ], styles))
    story.append(PageBreak())

    # ----- 5. Pine -----
    story.append(Paragraph("5. Stage 3 — Pine 5m rules (exact TradingView parity intent)", styles["H1"]))
    story.append(Paragraph(
        "Signals are computed only on <b>completed</b> 5-minute candles between 09:20 and 15:00 IST, with a "
        "<b>15-second</b> post-close delay so the forming bar is never evaluated. Indicators match Pine <b>ta.ema()</b> seeding "
        "(SMA seed on bar N, then standard EMA) for lengths <b>5 / 10 / 31</b>, plus a 5-period volume SMA. "
        "Risk:reward on the signal bar is <b>2.0</b>. VWAP may appear for visuals but is <b>not</b> in the entry rules.",
        styles["Body"],
    ))
    story.append(Paragraph("<b>Trend</b>", styles["H2"]))
    story.append(bullet_list([
        "Bullish: EMA 5 &gt; EMA 10 &gt; EMA 31",
        "Bearish: EMA 5 &lt; EMA 10 &lt; EMA 31",
    ], styles))
    story.append(Paragraph("<b>First clean retest entry</b>", styles["H2"]))
    story.append(bullet_list([
        "Price must first <b>move away</b> from the EMA 5–10 zone in the trend direction.",
        "Then print the <b>first</b> clean retest back into that zone (one retest per trend leg).",
        "Signal candle must close with the trend (bullish candle for BUY / bearish for SELL) and <b>volume &gt; volume SMA</b>.",
        "Internal position must be flat (TradingView-style); stop/target use open-proximity tie-break if both hit the same bar.",
    ], styles))
    story.append(Paragraph("<b>Levels on the spot signal bar</b>", styles["H2"]))
    story.append(kv_table([
        ("BUY", "Entry = close · Stop = low · Target = close + (close − low) × 2.0"),
        ("SELL", "Entry = close · Stop = high · Target = close − (high − close) × 2.0"),
    ], styles))
    story.append(Spacer(1, 3 * mm))
    story.append(img(charts["pine"]))
    story.append(Paragraph("Figure 4. First clean retest sketch — illustrative, not a live trade.", styles["Caption"]))
    story.append(PageBreak())

    # ----- 6. ITM + armed -----
    story.append(Paragraph("6. Stage 4 — ITM strike lock + 60-minute armed setup", styles["H1"]))
    story.append(Paragraph(
        "A valid side-aligned spot signal does <b>not</b> fire a final alert by itself. It <b>arms a SETUP</b>: "
        "one locked ITM option contract per underlying, watched for up to <b>60 minutes</b> (configurable).",
        styles["Body"],
    ))
    story.append(Paragraph("<b>Strike selection</b>", styles["H2"]))
    story.append(bullet_list([
        "Spot BUY → nearest ITM <b>CE</b> with strike <b>strictly below</b> the signal candle <b>HIGH</b> (not close).",
        "Spot SELL → nearest ITM <b>PE</b> with strike <b>strictly above</b> the signal candle <b>LOW</b>.",
        "Expiry = nearest monthly; rolls to next month when ≤ <b>3</b> weekday sessions remain (holiday calendar not applied).",
    ], styles))
    story.append(img(charts["itm"]))
    story.append(Paragraph("Figure 5. ITM selection relative to signal HIGH/LOW — illustrative.", styles["Caption"]))
    story.append(Paragraph("<b>Early invalidation of an armed setup</b>", styles["H2"]))
    story.append(bullet_list([
        "Window expires (default 60 minutes).",
        "Spot loses the EMA 5/10/31 trend stack.",
        "Spot breaches the spot signal stop (BUY: low ≤ stop · SELL: high ≥ stop).",
    ], styles))
    story.append(Paragraph(
        "While a setup is armed, a new spot signal on the same stock does not replace it — the locked contract continues until confirm, invalidate, or expire.",
        styles["Body"],
    ))
    story.append(img(charts["two_stage"]))
    story.append(Paragraph("Figure 6. Two-stage flow — illustrative.", styles["Caption"]))
    story.append(PageBreak())

    # ----- 7. Option confirm -----
    story.append(Paragraph("7. Stage 5 — Option confirmation, liquidity, positive OI", styles["H1"]))
    story.append(Paragraph("<b>Option confirmation</b>", styles["H2"]))
    story.append(Paragraph(
        "The locked option’s own 5-minute candles must independently print a Pine <b>BUY</b> on the same bar or any later "
        "completed bar inside the watch window. This is intentional: both CE and PE trades are treated as "
        "<b>long option premium</b> entries. A spot SELL/PE path still needs a BUY on the PE chart.",
        styles["Body"],
    ))
    story.append(Paragraph("<b>Liquidity (fail-closed)</b>", styles["H2"]))
    story.append(bullet_list([
        "Two-sided bid and ask with depth &gt; 0.",
        "Spread ≤ <b>MAX_OPTION_SPREAD_PCT</b> (default 2.0%).",
        "Open interest ≥ <b>MIN_OPTION_OI</b> (default 1).",
        "Missing quote fields → reject liquidity (setup can stay armed and retry on later bars).",
    ], styles))
    story.append(Paragraph("<b>Positive OI filter (both required, fail-closed)</b>", styles["H2"]))
    story.append(bullet_list([
        "Selected ITM contract: intraday <b>changeInOI &gt; 0</b> and OI ≥ minimum.",
        "Near-ATM chain bias (±3 strikes): for BUY/CE, Σ PE ΔOI &gt; Σ CE ΔOI; for SELL/PE, Σ CE ΔOI &gt; Σ PE ΔOI.",
        "Primary OI source: NSE option chain; fallback: Angel live OI vs 09:15 baseline.",
        "Unavailable OI → REJECTED_OI_UNAVAILABLE (still armed until expiry/invalidation).",
    ], styles))
    story.append(img(charts["oi"]))
    story.append(Paragraph("Figure 7. Near-ATM OI bias examples — illustrative.", styles["Caption"]))
    story.append(PageBreak())

    # ----- 8. Final alert -----
    story.append(Paragraph("8. Stage 6 — Final alert fields", styles["H1"]))
    story.append(Paragraph(
        "When option BUY + liquidity + OI all pass, the system records a deduplicated <b>FINAL_ALERT</b>. "
        "Duplicates of the same underlying / signal time / option token are suppressed.",
        styles["Body"],
    ))
    story.append(kv_table([
        ("action", "Always BUY (buy the option premium)"),
        ("instrument", "Locked option symbol"),
        ("option_type / strike / expiry", "CE or PE, strike, monthly expiry used"),
        ("entry", "Option signal candle close"),
        ("stop_loss", "Option signal candle low"),
        ("target", "entry + risk × 2.0 on the option bar"),
        ("lot_size", "From Angel instrument master"),
        ("also logged", "Spread %, OI metrics, spot reference, timestamps"),
    ], styles))
    story.append(Spacer(1, 4 * mm))
    story.append(img(charts["alert"]))
    story.append(Paragraph("Figure 8. Sample FINAL ALERT card — illustrative numbers only.", styles["Caption"]))
    story.append(PageBreak())

    # ----- 9. Worked example -----
    story.append(Paragraph("9. Worked illustrative example", styles["H1"]))
    story.append(ColoredBox(
        "Example only — not a live recommendation. Numbers resemble demo/test patterns (e.g. RELIANCE-style) to show field math.",
        content_w,
        AMBER,
    ))
    story.append(Spacer(1, 3 * mm))
    story.append(Paragraph(
        "<b>Context.</b> RELIANCE is on the frozen gainer shortlist (BUY → CE only). Live breadth is bullish (Advancers &gt; Decliners). "
        "At 10:45 IST a completed 5m spot bar prints a Pine BUY: close above open, volume above SMA, first clean retest of EMA 5–10, "
        "bullish EMA stack intact.",
        styles["Body"],
    ))
    story.append(Paragraph("<b>Step A — Spot signal levels</b>", styles["H2"]))
    story.append(kv_table([
        ("Signal HIGH / LOW / CLOSE", "1458 / 1448 / 1455 (illustrative)"),
        ("Spot stop / 2R target", "Stop 1448 · Target 1455 + (1455−1448)×2 = 1469"),
    ], styles))
    story.append(Paragraph("<b>Step B — Strike lock</b>", styles["H2"]))
    story.append(Paragraph(
        "Nearest ITM CE strictly below HIGH 1458 → e.g. <b>1440 CE</b> nearest monthly (rolls if ≤3 weekday sessions remain). "
        "SETUP armed for 60 minutes with spot SL 1448.",
        styles["Body"],
    ))
    story.append(Paragraph("<b>Step C — Option confirmation</b>", styles["H2"]))
    story.append(Paragraph(
        "Within the window, 1440 CE 5m chart prints Pine BUY. Liquidity: bid/ask two-sided, spread 0.9% ≤ 2%. "
        "OI: contract ΔOI positive; near-ATM PE ΔOI sum exceeds CE ΔOI sum.",
        styles["Body"],
    ))
    story.append(Paragraph("<b>Step D — FINAL ALERT math (option bar)</b>", styles["H2"]))
    story.append(kv_table([
        ("Option close / low", "11.40 / 10.20"),
        ("Entry", "11.40"),
        ("Stop-loss", "10.20"),
        ("Risk", "1.20"),
        ("Target (2R)", "11.40 + 1.20 × 2 = 13.80"),
        ("Lot", "250 (master)"),
    ], styles))
    story.append(Spacer(1, 3 * mm))
    story.append(Paragraph(
        "If instead spot traded through 1448 before option confirmation, the setup would invalidate (INVALIDATED_SPOT_SL) and no alert would fire.",
        styles["Body"],
    ))
    story.append(PageBreak())

    # ----- 10. Dashboard -----
    story.append(Paragraph("10. Dashboard overview & light ops", styles["H1"]))
    story.append(Paragraph(
        "Open the local terminal at <b>http://127.0.0.1:8000</b> (default). The app is intentionally local and read-only.",
        styles["Body"],
    ))
    story.append(Paragraph("<b>Three tabs</b>", styles["H2"]))
    story.append(header_table(
        ["Tab", "Purpose"],
        [
            ["Live Scanner & Signals", "Breadth bar + gate toggle; gaining/losing sectors; armed setups; FINAL ALERT cards; frozen shortlist; recent engine events; TradingView option chart links; sound & desktop notifications."],
            ["TradingView Parity Debugger", "Upload/paste a TradingView 5m CSV and diff vs Angel One bars to diagnose wick/volume/signal mismatches."],
            ["Session Backtest", "Replay a historical session from cached data (optional synthetic liquidity for research)."],
        ],
        styles,
        [42 * mm, 128 * mm],
    ))
    story.append(Paragraph("<b>Useful header actions</b>", styles["H2"]))
    story.append(bullet_list([
        "<b>Scan Now</b> — refresh live sectors/breadth display.",
        "<b>Re-freeze 09:15</b> — rebuild today’s shortlist from a fresh scan.",
        "<b>Run 5m Cycle</b> — force one evaluation pass (when live mode is enabled).",
        "<b>Sound / Desktop notifications</b> — alert on SETUP_ARMED and FINAL_ALERT.",
    ], styles))
    story.append(Paragraph("<b>DEMO vs LIVE</b>", styles["H2"]))
    story.append(Paragraph(
        "With <b>DEMO_MODE=true</b> (default on a fresh install), the UI shows illustrative 4×3 sample data and the live strategy engine does not run. "
        "Live alerts require DEMO_MODE=false, valid Angel credentials, and a refreshed instrument master — your builder typically handles that.",
        styles["Body"],
    ))
    story.append(PageBreak())

    # ----- 11. Angel vs TradingView -----
    story.append(Paragraph("11. Angel One vs TradingView — why values differ", styles["H1"]))
    story.append(Paragraph(
        "You will often open the same symbol on TradingView and see a candle (or signal) that does not match what the app just used. "
        "That is usually a <b>data-feed</b> difference, not proof the strategy rules are wrong.",
        styles["Body"],
    ))
    story.append(ColoredBox(
        "<b>Critical split:</b> Live alerts always evaluate <b>Angel One completed 5-minute bars</b>. "
        "TradingView is the <b>rules reference</b> and debugging surface — not the live candle source.",
        content_w,
        NAVY,
    ))
    story.append(Spacer(1, 3 * mm))
    story.append(img(charts["feed_vs_math"]))
    story.append(Paragraph("Figure 9. Same rules, two possible candle feeds — illustrative.", styles["Caption"]))

    story.append(Paragraph("<b>Why the numbers can differ</b>", styles["H2"]))
    story.append(header_table(
        ["Difference", "What it does to signals"],
        [
            ["Wicks (high / low)", "Retest zone uses price overlapping EMA 5–10. A longer/shorter wick can flip “in zone”."],
            ["Open / close (candle color)", "BUY needs a bullish close; SELL needs a bearish close. Tiny OHLC drift flips color."],
            ["Volume", "Entry requires volume &gt; 5-bar volume SMA. Broker vs TV volume often disagrees."],
            ["Missing / extra bars", "A gap on one feed changes EMA history and stateful flags (move-away, first retest, flat-only)."],
            ["Warmup / history path", "Earlier bars shape EMA 31 and “already retested / already in trade” state on later bars."],
            ["Timestamp alignment", "Both sides are normalized to IST; still compare closed bars only (forming bar ignored)."],
        ],
        styles,
        [42 * mm, 128 * mm],
    ))
    story.append(Spacer(1, 3 * mm))
    story.append(Paragraph(
        "Corporate-action adjustments and TradingView’s chosen data vendor are <b>not</b> controlled inside this app; "
        "if the TV chart is not on the same NSE cash/F&amp;O series you trade via Angel, expect larger gaps.",
        styles["Body"],
    ))

    story.append(Paragraph("<b>Have we tried to fix it?</b>", styles["H2"]))
    story.append(Paragraph(
        "<b>Yes — for strategy math and closed-bar timing. No — we do not rewrite Angel candles to equal TradingView.</b> "
        "The product stance is: make the Pine engine match TradingView’s rules as closely as possible, run it on the "
        "broker feed you can actually trade against, and <b>measure</b> residual OHLCV gaps instead of silently patching them.",
        styles["Body"],
    ))
    story.append(Paragraph("Already implemented to reduce false “strategy bugs”:", styles["Body"]))
    story.append(bullet_list([
        "<b>Exact Pine ta.ema() seeding</b> (SMA on bar N, then EMA) — not a generic pandas EWM.",
        "<b>Stateful first-clean-retest engine</b> with TradingView-style open-proximity tie-break when stop and target both hit.",
        "<b>Closed-bar only</b>: drop the forming 5m candle; evaluate <b>15 seconds</b> after each 5m boundary so Angel can finalize the bar.",
        "<b>~45 trading days of warmup</b> so EMA 31 and prior trade state converge before today’s signals.",
        "<b>TradingView Parity Debugger</b> (dashboard tab + POST /api/parity/diff): bar-by-bar OHLCV / EMA / volume / signal diff with root-cause labels.",
        "<b>Math self-check</b>: if you export EMA columns from TradingView, the app verifies Python EMA ≈ TV EMA on the <b>same</b> TV candles. Near-zero there + Angel signal mismatch ⇒ feed issue, not formula bug.",
        "Optional <b>CSV import for session backtests</b> so research can standardize on one historical feed offline.",
    ], styles))
    story.append(Paragraph(
        "There is <b>no</b> live layer that overwrites Angel high/low/volume to match TradingView. Doing that would invent prices the broker never printed.",
        styles["Body"],
    ))

    story.append(Paragraph("<b>Ways to handle / improve it</b>", styles["H2"]))
    story.append(header_table(
        ["Approach", "What it means for you"],
        [
            ["Use Parity Debugger first", "Paste/upload a TradingView 5m CSV; fetch or upload Angel bars; read diagnoses (wick, volume, missing bar, state)."],
            ["Export EMAs on the TV CSV", "Confirms rule math. If math matches and signals still differ vs Angel, trust the feed diagnosis."],
            ["Align the TV symbol", "Use the same NSE series you trade (spot vs option; avoid wrong exchange/vendor chart)."],
            ["Treat Angel as execution truth", "Manual fills happen at the broker. Prefer confirming on Angel/option depth, not TV alone."],
            ["Backtest on one feed only", "Replay Angel downloads or imported TV CSV — do not mix mid-session without noting it."],
            ["Tune warmup if early bars look odd", "Increase CANDLE_WARMUP_DAYS if state still looks unsettled (config; not a wick fix)."],
            ["Not available (by design)", "Auto-force Angel OHLCV = TradingView in live mode — rejected because it fabricates broker history."],
        ],
        styles,
        [48 * mm, 122 * mm],
    ))
    story.append(Spacer(1, 3 * mm))
    story.append(Paragraph("<b>Parity Debugger diagnosis labels you may see</b>", styles["H2"]))
    story.append(bullet_list([
        "EMA 5/10/31 trend alignment differs",
        "inZone differs (high/low wick delta)",
        "volumeConfirmed differs (volume vs volume SMA)",
        "candle color (close vs open) differs",
        "prior moveAway / retestUsed / simulated position differs (earlier history)",
        "Missing bars counted separately on each feed",
    ], styles))
    story.append(PageBreak())

    # ----- 12. Parameters -----
    story.append(Paragraph("12. Key parameters (defaults)", styles["H1"]))
    story.append(Paragraph(
        "These are the knobs the current local app ships with. Changing them changes behaviour — treat them as part of the contract you trade against.",
        styles["Body"],
    ))
    story.append(header_table(
        ["Parameter", "Default", "Role"],
        [
            ["TOP_SECTORS × TOP_STOCKS", "4 × 3", "Gaining and losing sectors × stocks each"],
            ["MAX_OPTION_SPREAD_PCT", "2.0%", "Liquidity spread cap"],
            ["MIN_OPTION_OI", "1", "Minimum option OI"],
            ["OI_NEAR_ATM_STRIKES", "±3", "Chain OI bias window"],
            ["SETUP_WATCH_MINUTES", "60", "Armed setup lifetime"],
            ["EXPIRY_ROLL_SESSIONS", "3", "Weekdays left before monthly roll"],
            ["BAR_CLOSE_DELAY_SECONDS", "15", "Wait after 5m close before eval"],
            ["CANDLE_WARMUP_DAYS", "45", "History for EMA/state convergence"],
            ["ENTRY_CUTOFF_TIME", "15:00", "Last entry evaluation time"],
            ["BREADTH_GATE_DEFAULT", "ON", "Live Adv/Dec directional gate"],
            ["Pine EMAs / Vol SMA / R:R", "5·10·31 / 5 / 2.0", "Strategy constants"],
        ],
        styles,
        [48 * mm, 28 * mm, 94 * mm],
    ))
    story.append(PageBreak())

    # ----- 13. Gotchas -----
    story.append(Paragraph("13. Common misunderstandings", styles["H1"]))
    story.append(header_table(
        ["Trap", "Reality"],
        [
            ["Spot signal = trade alert", "Spot only arms a SETUP. FINAL_ALERT needs option BUY + liquidity + OI."],
            ["Bearish trade → option SELL signal", "PE path still needs Pine BUY on the option premium chart."],
            ["Strike from close", "ITM uses signal candle HIGH (BUY) or LOW (SELL)."],
            ["Watchlist updates with the 60s scan", "Display updates live; strategy universe stays frozen until re-freeze."],
            ["OI reject ends the idea forever", "Fail-closed rejects keep the setup armed until window/trend/SL ends — later bars can still pass."],
            ["TV chart must match broker ticks", "See §11 — wicks/volume can differ; Parity Debugger before blaming rules."],
            ["Fresh install = live alerts", "DEMO_MODE defaults true — illustrative data, engine skipped."],
            ["Expiry roll knows holidays", "Roll uses weekday count only, not the NSE holiday calendar."],
        ],
        styles,
        [52 * mm, 118 * mm],
    ))
    story.append(PageBreak())

    # ----- Appendix A -----
    story.append(Paragraph("Appendix A — Day-of checklist", styles["H1"]))
    story.append(Paragraph("<b>Before 09:15</b>", styles["H2"]))
    story.append(bullet_list([
        "Confirm the local app is running and opening at http://127.0.0.1:8000.",
        "Confirm LIVE mode if you expect real signals (not DEMO sample panels).",
        "Enable sound / desktop notifications if you want push cues.",
        "Decide whether the breadth gate stays ON (recommended default).",
    ], styles))
    story.append(Paragraph("<b>At / just after 09:15</b>", styles["H2"]))
    story.append(bullet_list([
        "Verify frozen shortlist (≤24) and side tags (gainer→CE / loser→PE).",
        "If the freeze looks wrong, use Re-freeze after data settles.",
        "Note live breadth bias on the scanner header.",
    ], styles))
    story.append(Paragraph("<b>During the session</b>", styles["H2"]))
    story.append(bullet_list([
        "Treat SETUP_ARMED as a watchlist item — not an entry yet.",
        "On FINAL_ALERT, read Entry / SL / Target / lot / contract; open the TradingView link; execute manually only if it fits your risk plan.",
        "If a setup invalidates or OI/liquidity rejects, wait — do not invent a fill the system did not confirm.",
        "After 15:00, expect no new entry evaluations.",
    ], styles))
    story.append(Paragraph("<b>After the close</b>", styles["H2"]))
    story.append(bullet_list([
        "Skim Recent engine events for rejects and invalidations — useful feedback for the next session.",
        "Use Parity Debugger on any name where your TV chart disagreed with an alert or miss.",
    ], styles))
    story.append(Spacer(1, 6 * mm))

    # ----- Appendix B -----
    story.append(Paragraph("Appendix B — Engine status glossary", styles["H1"]))
    story.append(header_table(
        ["Status", "Meaning"],
        [
            ["OPENING_SHORTLIST", "09:15 freeze recorded"],
            ["NO_SPOT_SIGNAL", "No Pine entry on latest completed spot bar"],
            ["SKIPPED_SIDE_MISMATCH", "Pine side disagreed with gainer/loser shortlist side"],
            ["BLOCKED_BY_BREADTH_GATE", "Live Adv/Dec gate blocked this direction"],
            ["SETUP_ARMED", "ITM option locked; 60m watch started"],
            ["ARMED_WAITING_OPTION", "Still waiting for option Pine BUY"],
            ["ARMED_PAUSED_BREADTH_GATE", "Armed but confirmation paused by breadth flip"],
            ["REJECTED_LIQUIDITY", "Spread/depth/OI quote checks failed"],
            ["REJECTED_OI / _UNAVAILABLE", "OI bias failed, or OI data missing (fail-closed)"],
            ["INVALIDATED_TREND_BREAK", "Spot EMA stack lost"],
            ["INVALIDATED_SPOT_SL", "Spot traded through signal stop"],
            ["EXPIRED_WINDOW", "60m watch ended without confirm"],
            ["FINAL_ALERT", "All checks passed — advisory entry card"],
            ["FINAL_ALERT_DUPLICATE", "Same alert suppressed"],
        ],
        styles,
        [48 * mm, 122 * mm],
    ))
    story.append(Spacer(1, 8 * mm))
    story.append(HRFlowable(width="100%", thickness=1.5, color=NAVY, spaceAfter=8))
    story.append(Paragraph(
        "End of Trader Brief · December 2026 · Read-only advisory system · No automatic order routing",
        styles["Caption"],
    ))

    doc.build(story, onFirstPage=add_page_decorations, onLaterPages=add_page_decorations)
    return OUTPUT


def main() -> None:
    charts = generate_all_charts()
    out = build_pdf(charts)
    print(f"Wrote {out}")


if __name__ == "__main__":
    main()
