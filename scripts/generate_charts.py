"""Generate high-resolution publication charts for the Zippto Night Owl report."""

from __future__ import annotations

import json
from pathlib import Path

import matplotlib.pyplot as plt
import matplotlib.ticker as mtick
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
DASH_DIR = ROOT / "dashboard_data"
OUT_DIR = ROOT / "outputs" / "charts"
OUT_DIR.mkdir(parents=True, exist_ok=True)

plt.rcParams.update({
    "font.family": "DejaVu Sans",
    "axes.spines.top": False,
    "axes.spines.right": False,
    "axes.grid": True,
    "grid.alpha": 0.25,
    "grid.linestyle": "--",
    "figure.facecolor": "white",
    "axes.facecolor": "white",
})

NAVY = "#1E1B4B"
INDIGO = "#4F46E5"
SKY = "#0EA5E9"
EMERALD = "#10B981"
RED = "#EF4444"
AMBER = "#F59E0B"
SLATE = "#64748B"

CITY_COLORS = {
    "Bengaluru": INDIGO,
    "Mumbai": SKY,
    "Gurugram": AMBER,
    "Hyderabad": EMERALD,
}


def main() -> None:
    answers = json.loads((ROOT / "outputs" / "answers.json").read_text(encoding="utf-8"))
    deep = json.loads((ROOT / "outputs" / "deep_analysis.json").read_text(encoding="utf-8"))

    weekly = pd.read_parquet(DASH_DIR / "weekly_trend.parquet")
    city_sum = pd.read_parquet(DASH_DIR / "city_summary.parquet")
    store_sum = pd.read_parquet(DASH_DIR / "store_night_summary.parquet")
    hourly = pd.read_parquet(DASH_DIR / "hourly_summary.parquet")
    exp_weekly = pd.read_parquet(DASH_DIR / "exp_weekly.parquet")

    # 1. Night Unit Economics Waterfall
    q6 = {r["daypart"]: r for r in answers["q06_contribution_margin"]}
    n = q6["night"]
    daily = pd.read_parquet(DASH_DIR / "daily_cube.parquet")
    nf = daily[(daily["is_since_launch"]) & (daily["daypart"] == "night")]
    n_ord = nf["orders"].sum()
    gm_po = 0.22 * (nf["gross_gmv"].sum() - nf["discount"].sum()) / n_ord
    fee_po = nf["delivery_fee"].sum() / n_ord
    rider_po = -n["rider_cost_per_order"]
    pkg_po = -n["packaging_per_order"]
    store_po = -n["night_store_cost_per_order"]
    cm_po = n["cm_per_order_inr"]

    fig, ax = plt.subplots(figsize=(9.5, 4.8))
    labels = ["Goods Margin\n(22% net disc.)", "Delivery Fee\n(avg)", "Rider Cost\n(₹58/order)", "Packaging\n(₹7/order)", "Night Store\nFixed Cost", "Contribution\nMargin / Order"]
    vals = [gm_po, fee_po, rider_po, pkg_po, store_po, cm_po]
    bottoms = [0, gm_po, gm_po + fee_po + rider_po, gm_po + fee_po + rider_po + pkg_po, gm_po + fee_po + rider_po + pkg_po + store_po, 0]
    heights = [abs(v) for v in vals]
    colors = [EMERALD, EMERALD, RED, RED, RED, NAVY]
    bars = ax.bar(labels, heights, bottom=[b if v >= 0 else b for b, v in zip(bottoms, vals)], color=colors, width=0.62, zorder=3)
    # Fix exact bar bottoms for positive/negative waterfall
    ax.clear()
    running = 0.0
    xs = np.arange(len(labels))
    for i, (lab, v) in enumerate(zip(labels, vals)):
        if i == len(labels) - 1:
            ax.bar(i, v, bottom=0, color=NAVY, width=0.62, zorder=3)
            ax.text(i, v - 2.2 if v < 0 else v + 2.2, f"₹{v:.2f}", ha="center", va="top" if v < 0 else "bottom", fontweight="bold", fontsize=10, color=NAVY)
        else:
            b = running if v >= 0 else running + v
            ax.bar(i, abs(v), bottom=b, color=EMERALD if v >= 0 else RED, width=0.62, zorder=3)
            if i < len(labels) - 2:
                ax.plot([i + 0.31, i + 0.69], [running + v, running + v], color=SLATE, lw=0.9, ls=":")
            txt_y = running + v + 2.0 if v >= 0 else running + v - 2.0
            ax.text(i, txt_y, f"₹{v:+.2f}", ha="center", va="bottom" if v >= 0 else "top", fontweight="bold", fontsize=9.5, color="#065F46" if v >= 0 else "#991B1B")
            running += v

    ax.axhline(0, color="#0F172A", lw=1.0, zorder=2)
    ax.set_xticks(xs)
    ax.set_xticklabels(labels, fontsize=9)
    ax.set_ylabel("₹ per Night Order")
    ax.set_title("Night Delivery Unit Economics Waterfall (Post-Launch Official Cost Sheet)", fontsize=12, fontweight="bold", pad=12)
    ax.set_ylim(-38, max(gm_po + fee_po, 130) + 18)
    fig.tight_layout()
    fig.savefig(OUT_DIR / "01_night_waterfall.png", dpi=180)
    plt.close(fig)

    # 2. Weekly Orders Trend (Day vs Night across 16 weeks)
    piv_w = weekly.pivot(index="week_num", columns="daypart", values="orders").fillna(0)
    fig, ax = plt.subplots(figsize=(10, 4.6))
    ax.bar(piv_w.index, piv_w.get("day", 0), color=SKY, label="Day (06:00–24:00 IST)", zorder=3)
    ax.bar(piv_w.index, piv_w.get("night", 0), bottom=piv_w.get("day", 0), color=NAVY, label="Night (00:00–04:00 IST)", zorder=3)
    ax.axvline(8.5, color=AMBER, ls="--", lw=2, zorder=4)
    ax.set_ylim(0, max(piv_w.sum(axis=1)) * 1.15)
    ax.text(8.62, ax.get_ylim()[1] * 0.96, "Night Launch (W9 · 28 Sep 2026)", color="#B45309", fontweight="bold", fontsize=9, va="top")
    ax.set_xlabel("Week (W1 = 3 Aug 2026, W16 ends 22 Nov 2026)")
    ax.set_ylabel("Delivered Orders")
    ax.set_xticks(range(1, 17))
    ax.set_title("Weekly Delivered Orders: Pre-Launch vs Post-Launch", fontsize=12, fontweight="bold", pad=12)
    ax.yaxis.set_major_formatter(mtick.StrMethodFormatter("{x:,.0f}"))
    ax.legend(loc="upper left", frameon=False)
    fig.tight_layout()
    fig.savefig(OUT_DIR / "02_weekly_orders.png", dpi=180)
    plt.close(fig)

    # 3. City Night CM per Order & Total Loss
    cs_s = city_sum.sort_values("night_cm_per_order")
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10.8, 4.5))
    x = np.arange(len(cs_s))
    w = 0.36
    ax1.bar(x - w / 2, cs_s["night_var_cm_per_order"], width=w, color=SKY, label="Var CM (before store cost)", zorder=3)
    ax1.bar(x + w / 2, cs_s["night_cm_per_order"], width=w, color=RED, label="Full CM (incl. ₹2,300/night)", zorder=3)
    ax1.axhline(0, color="#0F172A", lw=1)
    for i, r in enumerate(cs_s.itertuples()):
        ax1.text(i - w / 2, r.night_var_cm_per_order + 1.5, f"₹{r.night_var_cm_per_order:.1f}", ha="center", va="bottom", fontsize=8.5, fontweight="bold", color="#0369A1")
        ax1.text(i + w / 2, r.night_cm_per_order - 1.5, f"₹{r.night_cm_per_order:.1f}", ha="center", va="top", fontsize=8.5, fontweight="bold", color="#991B1B")
    ax1.set_xticks(x)
    ax1.set_xticklabels(cs_s["city"])
    ax1.set_ylabel("₹ per Night Order")
    ax1.set_title("Night CM / Order by City", fontweight="bold")
    ax1.set_ylim(cs_s["night_cm_per_order"].min() - 12, cs_s["night_var_cm_per_order"].max() + 14)
    ax1.legend(frameon=False, fontsize=8.5)

    bars2 = ax2.bar(cs_s["city"], cs_s["night_total_cm"] / 1e5, color=[CITY_COLORS[c] for c in cs_s["city"]], zorder=3)
    ax2.axhline(0, color="#0F172A", lw=1)
    for bar, val in zip(bars2, cs_s["night_total_cm"] / 1e5):
        ax2.text(bar.get_x() + bar.get_width() / 2, val - 0.12 if val < 0 else val + 0.12, f"₹{val:.2f}L", ha="center", va="top" if val < 0 else "bottom", fontsize=9, fontweight="bold")
    ax2.set_ylabel("Total 8-Week Night CM (₹ Lakhs)")
    ax2.set_title("Total Night Loss by City (8 Weeks)", fontweight="bold")
    ax2.set_ylim((cs_s["night_total_cm"].min() / 1e5) - 0.9, 0.5)
    fig.suptitle("Night Economics by City — Density Drives Fixed-Cost Dilution", fontsize=12.5, fontweight="bold", y=1.01)
    fig.tight_layout()
    fig.savefig(OUT_DIR / "03_city_night_cm.png", dpi=180, bbox_inches="tight")
    plt.close(fig)

    # 4. Store-level density vs Variable CM with breakeven curve
    fig, ax = plt.subplots(figsize=(9.5, 5.0))
    for city, grp in store_sum.groupby("city"):
        ax.scatter(
            grp["orders_per_store_night"], grp["var_cm_per_order"],
            s=grp["night_orders"] * 0.14, color=CITY_COLORS[city],
            alpha=0.88, edgecolors="white", lw=1.1, label=city, zorder=4
        )
        cx, cy = grp["orders_per_store_night"].mean(), grp["var_cm_per_order"].mean()
        ax.annotate(
            f"{city}\n({cx:.1f}/night)",
            (cx, cy), xytext=(0, -34 if city in ("Hyderabad", "Mumbai") else 24),
            textcoords="offset points", ha="center", fontsize=8.5, fontweight="bold",
            color="#1E293B",
            arrowprops=dict(arrowstyle="-", color=SLATE, lw=0.7),
        )
    # Highlight the sole already-profitable store (SBEN01)
    top_s = store_sum.sort_values("cm_per_order", ascending=False).iloc[0]
    ax.annotate(
        f"{top_s['store_id']}: +₹{top_s['cm_per_order']:.2f}/ord",
        (top_s["orders_per_store_night"], top_s["var_cm_per_order"]),
        xytext=(14, 14), textcoords="offset points", fontsize=8, fontweight="bold", color="#047857",
        arrowprops=dict(arrowstyle="->", color="#047857", lw=1.0),
    )
    xs = np.linspace(18, 66, 200)
    ax.plot(xs, 2300.0 / xs, color=RED, ls="--", lw=2.2, label="Breakeven curve (₹2,300 / orders)", zorder=3)
    ax.fill_between(xs, 2300.0 / xs, 130, color=EMERALD, alpha=0.07)
    ax.text(58, 74, "Profitable\nRegion", color="#047857", fontweight="bold", fontsize=10, ha="center")
    ax.text(28, 36, "Loss-Making\nRegion", color="#991B1B", fontweight="bold", fontsize=9.5, ha="center")
    # Mark where Control-only variable CM (₹61.99) crosses the curve (37.1 orders/night)
    ax.axhline(61.99, color=AMBER, ls=":", lw=1.6, label="Control-only Var CM (₹62.0 at ₹25 fee)")
    ax.scatter([2300.0 / 61.99], [61.99], color=AMBER, s=90, zorder=5, edgecolors="#78350F")
    ax.annotate("₹25-fee breakeven\n(37.1 orders/night)", (2300.0 / 61.99, 61.99), xytext=(6, 12), textcoords="offset points", fontsize=8, color="#92400E", fontweight="bold")
    ax.set_xlabel("Avg Night Orders per Store-Night")
    ax.set_ylabel("Variable CM per Night Order (₹)")
    ax.set_xlim(18, 64)
    ax.set_ylim(28, 120)
    ax.set_title("Store-Level Night Density vs Variable Margin (All 16 Night-Enabled Stores)", fontsize=12, fontweight="bold", pad=12)
    ax.legend(frameon=False, loc="upper right", fontsize=8.5, markerscale=0.55)
    fig.tight_layout()
    fig.savefig(OUT_DIR / "04_store_breakeven.png", dpi=180)
    plt.close(fig)

    # 5. Experiment Weekly Trend (Novelty vs Habit) + City Lift
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10.8, 4.5))
    for grp_name, col, lab in [("free_delivery", EMERALD, "Free Delivery (₹0)"), ("control", SLATE, "Control (₹25)")]:
        sub = exp_weekly[exp_weekly["experiment_group"] == grp_name]
        ax1.plot(sub["week_num"], sub["night_orders_per_user"], marker="o", lw=2.2, color=col, label=lab)
    ax1.annotate("+36.6%\n(p=5.6e-17)", (9, 0.1084), xytext=(6, -6), textcoords="offset points", fontsize=7.5, color="#065F46", fontweight="bold")
    ax1.annotate("0.0%\n(p=0.99)", (16, 0.0842), xytext=(-34, 14), textcoords="offset points", fontsize=7.5, color="#991B1B", fontweight="bold", arrowprops=dict(arrowstyle="->", color="#991B1B", lw=0.9))
    ax1.set_xlabel("Week (Post-Launch W9–W16)")
    ax1.set_ylabel("Night Orders per Assigned User")
    ax1.set_title("Weekly Night Orders / User (Novelty Decay)", fontweight="bold")
    ax1.set_xticks(range(9, 17))
    ax1.legend(frameon=False)

    ec = pd.DataFrame(deep["experiment_by_city"])
    bars = ax2.bar(ec["city"], ec["pct_lift"], color=[CITY_COLORS[c] for c in ec["city"]], zorder=3)
    for bar, r in zip(bars, ec.itertuples()):
        ax2.text(bar.get_x() + bar.get_width() / 2, r.pct_lift + 0.5, f"+{r.pct_lift:.1f}%\n(₹{r.var_cm_diff_per_user:+.1f}/u)", ha="center", va="bottom", fontsize=8.5, fontweight="bold")
    ax2.set_ylabel("8-Week Avg Night Order Lift (%)")
    ax2.set_title("Lift & Incremental Var CM / User by City", fontweight="bold")
    ax2.set_ylim(0, ec["pct_lift"].max() + 7)
    fig.suptitle("Free-Delivery Experiment: Novelty Decay to 0% by W16 & Negative Margin", fontsize=12.5, fontweight="bold", y=1.01)
    fig.tight_layout()
    fig.savefig(OUT_DIR / "05_experiment_results.png", dpi=180, bbox_inches="tight")
    plt.close(fig)

    # 6. Night Hourly Order & Variable Margin Profile
    nh = hourly[hourly["daypart"] == "night"].groupby("hour_ist", as_index=False).agg(
        orders=("orders", "sum"),
        avg_var_cm=("var_cm_per_order", "mean"),
    )
    # Weighted var cm from daily_cube
    nf_h = daily[(daily["is_since_launch"]) & (daily["daypart"] == "night")].groupby("hour_ist", as_index=False).agg(
        orders=("orders", "sum"),
        net_rev=("net_revenue", "sum"),
        rider=("rider_cost", "sum"),
        pkg=("packaging_cost", "sum"),
    )
    nf_h["var_cm_po"] = (nf_h["net_rev"] - nf_h["rider"] - nf_h["pkg"]) / nf_h["orders"]
    nf_h["share_pct"] = 100.0 * nf_h["orders"] / nf_h["orders"].sum()
    # Allocated store cost assuming uniform ₹2,300 / 4 = ₹575 per store-hour
    nf_h["store_cost_hr"] = 16 * 56 * (2300.0 / 4.0)
    nf_h["full_cm_po"] = (nf_h["net_rev"] - nf_h["rider"] - nf_h["pkg"] - nf_h["store_cost_hr"]) / nf_h["orders"]

    fig, ax1 = plt.subplots(figsize=(9.0, 4.4))
    hrs_lab = [f"{h:02d}:00–{h+1:02d}:00" for h in nf_h["hour_ist"]]
    bars = ax1.bar(hrs_lab, nf_h["orders"], color=INDIGO, width=0.55, zorder=2, label="Night Orders")
    for bar, sh in zip(bars, nf_h["share_pct"]):
        ax1.text(bar.get_x() + bar.get_width() / 2, bar.get_height() * 0.52, f"{bar.get_height():,.0f}\n({sh:.1f}%)", ha="center", va="center", fontsize=8.5, fontweight="bold", color="white", zorder=3)
    ax1.set_ylabel("Orders (8 Weeks, All 4 Cities)", color=NAVY)
    ax1.set_ylim(0, nf_h["orders"].max() * 1.25)
    ax2 = ax1.twinx()
    ax2.spines["top"].set_visible(False)
    ax2.plot(hrs_lab, nf_h["full_cm_po"], color=RED, marker="s", lw=2.3, zorder=5, label="CM / Order (pro-rated ₹575/hr)")
    ax2.axhline(0, color=RED, ls=":", lw=1, zorder=4)
    for i, v in enumerate(nf_h["full_cm_po"]):
        ax2.text(i, v + 7 if v >= 0 else v - 9, f"₹{v:.1f}", ha="center", va="bottom" if v >= 0 else "top", color="#991B1B", fontsize=8.5, fontweight="bold", bbox=dict(boxstyle="round,pad=0.15", facecolor="white", edgecolor="none", alpha=0.85))
    ax2.set_ylabel("CM / Order (pro-rated store-hour, ₹)", color=RED)
    ax2.set_ylim(nf_h["full_cm_po"].min() - 40, 38)
    ax1.set_title("Night Demand Drops Sharply After 02:00 IST — Driving Severe Per-Order Losses", fontsize=11.5, fontweight="bold", pad=12)
    fig.tight_layout()
    fig.savefig(OUT_DIR / "06_night_hourly_decay.png", dpi=180)
    plt.close(fig)

    print(f"Generated 6 charts in {OUT_DIR}")


if __name__ == "__main__":
    main()
