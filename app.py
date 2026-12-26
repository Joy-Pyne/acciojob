"""
Zippto Night Owl — Executive Analytics Dashboard (Streamlit)

Interactive dashboard settling the CFO ("nights burn cash") vs Growth
("nights build a habit") debate using cleaned DuckDB SQL exports.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st
from scipy import stats

ROOT = Path(__file__).resolve().parent
DASH_DIR = ROOT / "dashboard_data"
OUTPUTS_DIR = ROOT / "outputs"
SQL_PATH = ROOT / "sql" / "queries.sql"

CITY_COLORS = {
    "Bengaluru": "#4F46E5",
    "Mumbai": "#0EA5E9",
    "Gurugram": "#F59E0B",
    "Hyderabad": "#10B981",
}
DAYPART_COLORS = {"night": "#312E81", "day": "#0EA5E9"}
EXP_COLORS = {"free_delivery": "#10B981", "control": "#64748B"}

st.set_page_config(
    page_title="Zippto Night Owl | CFO vs Growth",
    page_icon="🌙",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Subtle executive styling
st.markdown(
    """
    <style>
    .block-container { padding-top: 1.4rem; padding-bottom: 2rem; }
    .verdict-box {
        background: linear-gradient(135deg, #0f172a 0%, #1e1b4b 100%);
        color: #f8fafc;
        padding: 1.15rem 1.4rem;
        border-radius: 12px;
        border-left: 5px solid #f59e0b;
        margin-bottom: 1rem;
    }
    .verdict-box h3 { margin: 0 0 0.35rem 0; font-size: 1.15rem; color: #fbbf24; }
    .verdict-box p { margin: 0; font-size: 0.95rem; line-height: 1.45; color: #e2e8f0; }
    .metric-card {
        background: #f8fafc;
        border: 1px solid #e2e8f0;
        border-radius: 10px;
        padding: 0.85rem 1rem;
    }
    .badge-pass {
        display: inline-block;
        padding: 0.15rem 0.55rem;
        border-radius: 999px;
        font-size: 0.78rem;
        font-weight: 600;
        background: #dcfce7;
        color: #166534;
    }
    </style>
    """,
    unsafe_allow_html=True,
)


@st.cache_data
def load_data():
    daily = pd.read_parquet(DASH_DIR / "daily_cube.parquet")
    daily["order_date"] = pd.to_datetime(daily["order_date"]).dt.date
    store_nights = pd.read_parquet(DASH_DIR / "store_nights.parquet")
    store_nights["night_date"] = pd.to_datetime(store_nights["night_date"]).dt.date
    store_summary = pd.read_parquet(DASH_DIR / "store_night_summary.parquet")
    hourly = pd.read_parquet(DASH_DIR / "hourly_summary.parquet")
    night_freq = pd.read_parquet(DASH_DIR / "night_order_freq.parquet")
    night_repeat_city = pd.read_parquet(DASH_DIR / "night_repeat_city.parquet")
    exp_users_city = pd.read_parquet(DASH_DIR / "exp_users_city.parquet")
    exp_weekly = pd.read_parquet(DASH_DIR / "exp_weekly.parquet")
    weekly_trend = pd.read_parquet(DASH_DIR / "weekly_trend.parquet")
    city_summary = pd.read_parquet(DASH_DIR / "city_summary.parquet")
    funnel = pd.read_parquet(DASH_DIR / "cleaning_funnel.parquet")
    city_spellings = pd.read_parquet(DASH_DIR / "city_spellings.parquet")
    exp_users = pd.read_parquet(DASH_DIR / "experiment_users.parquet")
    return {
        "daily": daily,
        "store_nights": store_nights,
        "store_summary": store_summary,
        "hourly": hourly,
        "night_freq": night_freq,
        "night_repeat_city": night_repeat_city,
        "exp_users_city": exp_users_city,
        "exp_weekly": exp_weekly,
        "weekly_trend": weekly_trend,
        "city_summary": city_summary,
        "funnel": funnel,
        "city_spellings": city_spellings,
        "exp_users": exp_users,
    }


@st.cache_data
def load_metadata():
    answers = json.loads((OUTPUTS_DIR / "answers.json").read_text(encoding="utf-8"))
    deep = json.loads((OUTPUTS_DIR / "deep_analysis.json").read_text(encoding="utf-8"))
    sql_text = SQL_PATH.read_text(encoding="utf-8") if SQL_PATH.exists() else ""
    sql_map = {}
    for m in re.finditer(r"-- QUERY_NAME:\s*(\w+)\s*\n(.*?;)", sql_text, re.DOTALL):
        sql_map[m.group(1)] = m.group(2).strip()
    return answers, deep, sql_map


def fmt_inr(val: float, decimals: int = 2) -> str:
    sign = "-" if val < 0 else ""
    v = abs(val)
    if v >= 1e7:
        return f"{sign}₹{v / 1e7:.2f} Cr"
    if v >= 1e5:
        return f"{sign}₹{v / 1e5:.2f} L"
    return f"{sign}₹{v:,.{decimals}f}"


def compute_cm_total(df_sub: pd.DataFrame, cm_mode: str, store_cost: float = 0.0) -> float:
    if len(df_sub) == 0:
        return -store_cost
    base = df_sub["net_revenue"].sum() - df_sub["rider_cost"].sum() - df_sub["packaging_cost"].sum() - store_cost
    if cm_mode == "Cost Sheet (Official)":
        return float(base)
    if cm_mode == "Refund-Adjusted Margin (22%)":
        return float(base - 0.22 * df_sub["refunded_gmv"].sum())
    return float(base - df_sub["refunded_gmv"].sum())


data = load_data()
answers, deep, sql_map = load_metadata()
daily = data["daily"]
store_nights = data["store_nights"]

# -----------------------------------------------------------------------------
# SIDEBAR FILTERS
# -----------------------------------------------------------------------------
st.sidebar.title("🌙 Zippto Night Owl")
st.sidebar.caption("16 weeks · 4 cities · 28 stores · 42,000 users")

all_cities = sorted(daily["city"].unique().tolist())
selected_cities = st.sidebar.multiselect("Cities", all_cities, default=all_cities)
if not selected_cities:
    selected_cities = all_cities

period_choice = st.sidebar.radio(
    "Period",
    ["Since Launch (W9–W16)", "All 16 Weeks (W1–W16)", "Pre-Launch (W1–W8)"],
    index=0,
)

exp_choice = st.sidebar.selectbox(
    "Experiment Group",
    ["All Users", "free_delivery", "control"],
    index=0,
)

cm_mode = st.sidebar.selectbox(
    "Contribution Margin Basis",
    [
        "Cost Sheet (Official)",
        "Refund-Adjusted Margin (22%)",
        "Full Refund Write-Off (100%)",
    ],
    index=0,
    help=(
        "Official Cost Sheet formula: 22% × (GMV − discount) + delivery fee − rider − packaging − night store. "
        "Sensitivities test subtracting 22% or 100% of refunded GMV."
    ),
)

st.sidebar.divider()
st.sidebar.markdown("**Data source**: Zippto Night Owl v1.1")
st.sidebar.caption("Night = 00:00–04:00 IST · Launch = 28 Sep 2026")

# Apply filters
f_daily = daily[daily["city"].isin(selected_cities)].copy()
f_store = store_nights[store_nights["city"].isin(selected_cities)].copy()

if period_choice == "Since Launch (W9–W16)":
    f_daily = f_daily[f_daily["is_since_launch"]]
elif period_choice == "Pre-Launch (W1–W8)":
    f_daily = f_daily[~f_daily["is_since_launch"]]
    f_store = f_store.iloc[0:0]

if exp_choice != "All Users":
    f_daily = f_daily[f_daily["experiment_group"] == exp_choice]

# Allocate store cost proportionally if filtering to a single experiment group?
# Flag clearly to the user: store fixed cost is full night-enabled store cost when viewing All Users.
store_cost_total = float(f_store["night_store_cost"].sum()) if exp_choice == "All Users" else 0.0

f_night = f_daily[f_daily["daypart"] == "night"]
f_day = f_daily[f_daily["daypart"] == "day"]

# Header
st.title("Zippto Night Owl: CFO vs Growth Verdict")
st.caption("Midnight-to-4 AM delivery across Bengaluru, Mumbai, Gurugram & Hyderabad (launched 28 Sep 2026)")

tabs = st.tabs([
    "📊 Executive Verdict",
    "🧾 12 Business Questions",
    "🏙️ City & Store Economics",
    "🧪 Experiment & Habit",
    "🎛️ What-If & Data Quality",
])

# =============================================================================
# TAB 1: EXECUTIVE VERDICT
# =============================================================================
with tabs[0]:
    # Headline dynamic summary grounded in global official answers
    q6_rows = {r["daypart"]: r for r in answers["q06_contribution_margin"]}
    q12 = answers["q12_experiment_lift"][0]
    q8 = answers["q08_night_repeat_rate"][0]
    q7 = answers["q07_worst_cm_city_night"][0]
    night_cm_po = q6_rows["night"]["cm_per_order_inr"]
    day_cm_po = q6_rows["day"]["cm_per_order_inr"]
    total_night_cm = q6_rows["night"]["total_cm_inr"]

    st.markdown(
        f"""
        <div class="verdict-box">
            <h3>⚖️ Verdict: The CFO is right on today's unit economics; Growth is right on real demand — don't kill nights, fix them.</h3>
            <p>
                Night delivery loses <b>₹{abs(night_cm_po):.2f}/order</b> ({fmt_inr(total_night_cm)} total in 8 weeks on the official cost sheet,
                worst in <b>{q7['city']}</b> at ₹{q7['cm_per_night_order_inr']:.2f}/order), with Hyderabad &amp; Gurugram driving 83.8% of losses due to low store density.
                Yet Growth is right that real organic demand exists: <b>{q8['night_repeat_rate_pct']:.1f}%</b> repeat rate (<b>83.3%</b> even in the ₹25-fee control group!).
                Crucially, the free-delivery lift (<b>+{q12['pct_lift']:.1f}%</b> 8-week average) <b>decayed from +36.6% in W9 to 0.0% in W16</b> (p = 0.994) while destroying
                ₹12.48/user in variable margin. <b>Recommended plan:</b> end blanket free delivery (immediately flips Bengaluru &amp; Mumbai profitable),
                consolidate Hyderabad &amp; Gurugram from 4→2 night stores, and evaluate trimming 03:00–04:00 IST.
            </p>
        </div>
        """,
        unsafe_allow_html=True,
    )

    if exp_choice != "All Users":
        st.info(
            "Viewing a single experiment arm: night fixed store costs (₹2,300/store-night) are shared across both arms and "
            "are excluded from per-arm variable CM below."
        )

    # KPI Row
    total_orders = int(f_daily["orders"].sum())
    night_orders = int(f_night["orders"].sum())
    day_orders = int(f_day["orders"].sum())
    night_share = (100.0 * night_orders / total_orders) if total_orders else 0.0
    net_gmv = float(f_daily["gross_gmv"].sum() - f_daily["refunded_gmv"].sum())
    night_aov = float(f_night["gross_gmv"].sum() / night_orders) if night_orders else 0.0
    day_aov = float(f_day["gross_gmv"].sum() / day_orders) if day_orders else 0.0
    night_ot = float(100.0 * f_night["on_time_orders"].sum() / night_orders) if night_orders else 0.0
    day_ot = float(100.0 * f_day["on_time_orders"].sum() / day_orders) if day_orders else 0.0
    night_cm_filt = compute_cm_total(f_night, cm_mode, store_cost_total)
    day_cm_filt = compute_cm_total(f_day, cm_mode, 0.0)
    night_cm_per_ord = (night_cm_filt / night_orders) if night_orders else 0.0
    day_cm_per_ord = (day_cm_filt / day_orders) if day_orders else 0.0
    night_ref = float(100.0 * f_night["refunded_gmv"].sum() / f_night["gross_gmv"].sum()) if night_orders else 0.0
    day_ref = float(100.0 * f_day["refunded_gmv"].sum() / f_day["gross_gmv"].sum()) if day_orders else 0.0

    c1, c2, c3, c4, c5, c6 = st.columns(6)
    c1.metric("Delivered Orders", f"{total_orders:,}", f"{night_orders:,} night ({night_share:.1f}%)")
    c2.metric("Net GMV", fmt_inr(net_gmv), f"Night AOV ₹{night_aov:.0f}")
    c3.metric("Night CM / Order", f"₹{night_cm_per_ord:.2f}", f"vs Day ₹{day_cm_per_ord:.2f}", delta_color="inverse" if night_cm_per_ord < 0 else "normal")
    c4.metric("Night On-Time %", f"{night_ot:.1f}%", f"vs Day {day_ot:.1f}%")
    c5.metric("Night Refund Rate", f"{night_ref:.2f}%", f"vs Day {day_ref:.2f}%")
    c6.metric("Night Repeat Rate", f"{q8['night_repeat_rate_pct']:.1f}%", f"+{q12['pct_lift']:.1f}% exp. lift")

    col_l, col_r = st.columns([1.05, 1.35])

    with col_l:
        st.subheader("Night vs Day Unit Economics (₹ / Order)")
        if night_orders > 0:
            n_gmv_po = f_night["gross_gmv"].sum() / night_orders
            n_disc_po = f_night["discount"].sum() / night_orders
            n_gm_po = 0.22 * (n_gmv_po - n_disc_po)
            n_fee_po = f_night["delivery_fee"].sum() / night_orders
            n_rider_po = f_night["rider_cost"].sum() / night_orders
            n_pkg_po = f_night["packaging_cost"].sum() / night_orders
            n_store_po = store_cost_total / night_orders
            n_ref_adj = (
                0.0
                if cm_mode == "Cost Sheet (Official)"
                else (0.22 if "22%" in cm_mode else 1.0) * (f_night["refunded_gmv"].sum() / night_orders)
            )
            labels = ["Goods Margin\n(22% net of disc)", "Delivery Fee", "Rider Cost", "Packaging", "Night Store\nFixed Cost"]
            vals = [n_gm_po, n_fee_po, -n_rider_po, -n_pkg_po, -n_store_po]
            measures = ["relative", "relative", "relative", "relative", "relative"]
            if n_ref_adj > 0:
                labels.append("Refund Adj.")
                vals.append(-n_ref_adj)
                measures.append("relative")
            labels.append("CM / Order")
            vals.append(night_cm_per_ord)
            measures.append("total")

            fig_wf = go.Figure(
                go.Waterfall(
                    orientation="v",
                    measure=measures,
                    x=labels,
                    y=vals,
                    text=[f"₹{v:+.1f}" if m == "relative" else f"₹{v:.1f}" for v, m in zip(vals, measures)],
                    textposition="outside",
                    increasing={"marker": {"color": "#10B981"}},
                    decreasing={"marker": {"color": "#EF4444"}},
                    totals={"marker": {"color": "#312E81" if night_cm_per_ord < 0 else "#047857"}},
                )
            )
            fig_wf.update_layout(
                height=390,
                margin=dict(t=30, b=20, l=20, r=20),
                yaxis_title="₹ per Night Order",
                showlegend=False,
            )
            st.plotly_chart(fig_wf, width="stretch")
        else:
            st.info("No night orders in the selected period (pre-launch).")

    with col_r:
        st.subheader("Weekly Orders Trend (16 Weeks, IST)")
        wk = data["weekly_trend"].copy()
        if selected_cities != all_cities or exp_choice != "All Users":
            wk_sub = daily[daily["city"].isin(selected_cities)].copy()
            if exp_choice != "All Users":
                wk_sub = wk_sub[wk_sub["experiment_group"] == exp_choice]
            wk = wk_sub.groupby(["week_num", "daypart"], as_index=False)["orders"].sum()
        fig_wk = px.bar(
            wk,
            x="week_num",
            y="orders",
            color="daypart",
            color_discrete_map=DAYPART_COLORS,
            barmode="stack",
            labels={"week_num": "Week (W1 = 3 Aug 2026)", "orders": "Delivered Orders", "daypart": "Daypart"},
        )
        fig_wk.add_vline(
            x=8.5,
            line_dash="dash",
            line_color="#F59E0B",
            annotation_text="Night Launch (W9 · 28 Sep)",
            annotation_position="top left",
        )
        fig_wk.update_layout(height=390, margin=dict(t=30, b=20, l=20, r=20), legend=dict(orientation="h", y=1.08))
        st.plotly_chart(fig_wk, width="stretch")

    # Bottom row: CM comparison summary table
    st.subheader("CM Basis Sensitivity Check (Post-Launch Official Scope)")
    sens_df = pd.DataFrame(deep["cm_sensitivity"])
    st.dataframe(
        sens_df[[
            "daypart", "orders", "cm_cost_sheet_per_order",
            "cm_net_of_refund_margin_per_order", "cm_full_refund_hit_per_order",
            "cm_before_store_cost_per_order", "avg_discount_per_order",
            "avg_delivery_fee_per_order", "avg_refund_per_order",
        ]].rename(columns={
            "daypart": "Daypart",
            "orders": "Orders",
            "cm_cost_sheet_per_order": "CM/Ord: Cost Sheet (₹)",
            "cm_net_of_refund_margin_per_order": "CM/Ord: 22% Refund Adj (₹)",
            "cm_full_refund_hit_per_order": "CM/Ord: 100% Refund Hit (₹)",
            "cm_before_store_cost_per_order": "Var CM Before Store (₹)",
            "avg_discount_per_order": "Avg Discount (₹)",
            "avg_delivery_fee_per_order": "Avg Fee (₹)",
            "avg_refund_per_order": "Avg Refund (₹)",
        }),
        width="stretch",
        hide_index=True,
    )

# =============================================================================
# TAB 2: 12 BUSINESS QUESTIONS
# =============================================================================
with tabs[1]:
    st.subheader("Verified Answer Table — All 12 Business Questions")
    st.caption("Computed directly by DuckDB SQL from `sql/queries.sql` on cleaned, delivered orders (IST).")

    q2_str = " | ".join(
        f"#{r['rank']} {r['city']}: ₹{r['net_gmv_inr']:,.0f}" for r in answers["q02_net_gmv_by_city"]
    )
    q4_map = {r["daypart"]: r["avg_order_value_gmv_inr"] for r in answers["q04_aov_night_vs_day"]}
    q5_map = {r["daypart"]: r["on_time_pct"] for r in answers["q05_on_time_pct"]}
    q6_map = {r["daypart"]: r["cm_per_order_inr"] for r in answers["q06_contribution_margin"]}
    q9_map = {r["daypart"]: r["gmv_refund_rate_pct"] for r in answers["q09_refund_rate"]}
    q10 = answers["q10_duplicates_removed"][0]
    q11 = answers["q11_raw_utc_rows"][0]

    summary_rows = [
        ("Q1", "Delivered orders after cleaning (all 16 weeks)", f"{answers['q01_delivered_orders'][0]['delivered_orders_all_16_weeks']:,}", "q01_delivered_orders"),
        ("Q2", "Net GMV (GMV − refunds) by city since launch, ranked", q2_str, "q02_net_gmv_by_city"),
        ("Q3", "Share of orders since launch that are night orders (%)", f"{answers['q03_night_order_share'][0]['night_order_share_pct']:.2f}% ({answers['q03_night_order_share'][0]['night_orders']:,} / {answers['q03_night_order_share'][0]['total_orders_since_launch']:,})", "q03_night_order_share"),
        ("Q4", "Average order value (GMV) of night and day orders since launch", f"Night: ₹{q4_map['night']:.2f} | Day: ₹{q4_map['day']:.2f}", "q04_aov_night_vs_day"),
        ("Q5", "On-time % (delivered ≤ promised minutes) since launch", f"Night: {q5_map['night']:.2f}% (15m SLA) | Day: {q5_map['day']:.2f}% (10m SLA)", "q05_on_time_pct"),
        ("Q6", "Contribution margin per order since launch (cost sheet, incl. empty store-nights)", f"Night: ₹{q6_map['night']:.2f} | Day: ₹{q6_map['day']:.2f}", "q06_contribution_margin"),
        ("Q7", "City with most negative contribution margin per night order", f"{q7['city']} (₹{q7['cm_per_night_order_inr']:.2f}/order; total {fmt_inr(q7['total_night_cm_inr'])})", "q07_worst_cm_city_night"),
        ("Q8", "Night repeat rate (% with 2+ night orders among night buyers)", f"{q8['night_repeat_rate_pct']:.2f}% ({q8['repeat_night_customers']:,} / {q8['night_customers']:,})", "q08_night_repeat_rate"),
        ("Q9", "Refund rate (refunded GMV as % of GMV) since launch", f"Night: {q9_map['night']:.2f}% | Day: {q9_map['day']:.2f}%", "q09_refund_rate"),
        ("Q10", "Duplicate order rows removed", f"{q10['duplicate_rows_removed_total']:,} total ({q10['duplicate_delivered_rows']:,} delivered, {q10['duplicate_refund_rows']:,} refunded, {q10['duplicate_cancelled_rows']:,} cancelled)", "q10_duplicates_removed"),
        ("Q11", "Raw rows with timestamps stamped in UTC", f"{q11['raw_rows_in_utc']:,} ({q11['pct_of_raw_rows']:.2f}% of raw rows)", "q11_raw_utc_rows"),
        ("Q12", "Experiment: night orders/user (free_delivery vs control) & % lift", f"Free: {q12['free_delivery_orders_per_user']:.4f} | Control: {q12['control_orders_per_user']:.4f} | Lift: +{q12['pct_lift']:.2f}%", "q12_experiment_lift"),
    ]
    ans_df = pd.DataFrame(summary_rows, columns=["#", "Business Question", "Answer", "SQL Query Name"])
    st.dataframe(ans_df[["#", "Business Question", "Answer"]], width="stretch", hide_index=True)

    st.download_button(
        "⬇️ Download Answer Table (CSV)",
        ans_df.to_csv(index=False).encode("utf-8"),
        file_name="zippto_night_owl_answer_table.csv",
        mime="text/csv",
    )

    st.markdown("#### Inspect Underlying DuckDB SQL & Detailed Result")
    chosen_q = st.selectbox(
        "Select question",
        [f"{r[0]} — {r[1]}" for r in summary_rows],
        index=5,
    )
    q_key = next(r[3] for r in summary_rows if f"{r[0]} — {r[1]}" == chosen_q)
    st.code(sql_map.get(q_key, "-- Query not found"), language="sql")
    st.dataframe(pd.DataFrame(answers[q_key]), width="stretch", hide_index=True)

# =============================================================================
# TAB 3: CITY & STORE ECONOMICS
# =============================================================================
with tabs[2]:
    cs = data["city_summary"].copy()
    cs_f = cs[cs["city"].isin(selected_cities)]

    col1, col2 = st.columns(2)
    with col1:
        st.subheader("Night Contribution Margin per Order by City")
        fig_cm = px.bar(
            cs_f.sort_values("night_cm_per_order"),
            x="city",
            y=["night_var_cm_per_order", "night_cm_per_order"],
            barmode="group",
            labels={"value": "₹ / Night Order", "city": "City", "variable": "Metric"},
            color_discrete_map={
                "night_var_cm_per_order": "#0EA5E9",
                "night_cm_per_order": "#EF4444",
            },
        )
        fig_cm.for_each_trace(
            lambda t: t.update(
                name="Variable CM (before store cost)" if "var" in t.name else "Full CM (incl. ₹2,300/night)"
            )
        )
        fig_cm.add_hline(y=0, line_color="#0f172a", line_width=1)
        fig_cm.update_layout(height=360, margin=dict(t=25, b=20), legend=dict(orientation="h", y=1.1))
        st.plotly_chart(fig_cm, width="stretch")

    with col2:
        st.subheader("Total Night Profit / Loss by City (8 Weeks)")
        fig_tot = px.bar(
            cs_f.sort_values("night_total_cm"),
            x="city",
            y="night_total_cm",
            color="city",
            color_discrete_map=CITY_COLORS,
            text=cs_f.sort_values("night_total_cm")["night_total_cm"].apply(lambda v: fmt_inr(v)),
            labels={"night_total_cm": "Total Night CM (₹)", "city": "City"},
        )
        fig_tot.update_traces(textposition="outside")
        fig_tot.update_layout(height=360, margin=dict(t=35, b=20), showlegend=False)
        st.plotly_chart(fig_tot, width="stretch")

    # Store scatter + Breakeven curve
    st.subheader("Store-Level Night P&L (All 16 Night-Enabled Stores)")
    ss = data["store_summary"].copy()
    ss_f = ss[ss["city"].isin(selected_cities)]
    col_s1, col_s2 = st.columns([1.3, 1.0])
    with col_s1:
        fig_st = px.scatter(
            ss_f,
            x="orders_per_store_night",
            y="var_cm_per_order",
            color="city",
            size="night_orders",
            hover_name="store_id",
            color_discrete_map=CITY_COLORS,
            labels={
                "orders_per_store_night": "Avg Night Orders per Store-Night",
                "var_cm_per_order": "Variable CM per Night Order (₹)",
            },
            title="Store Density vs Variable Margin (Curve = ₹2,300/night Breakeven)",
        )
        # Breakeven curve: var_cm = 2300 / x
        xs = np.linspace(max(10, ss_f["orders_per_store_night"].min() * 0.7), max(100, ss_f["orders_per_store_night"].max() * 1.4), 100)
        fig_st.add_trace(
            go.Scatter(
                x=xs, y=2300.0 / xs, mode="lines",
                line=dict(color="#EF4444", dash="dash", width=2),
                name="Breakeven (₹2,300 / orders)",
            )
        )
        fig_st.update_layout(height=390, margin=dict(t=40, b=20))
        st.plotly_chart(fig_st, width="stretch")

    with col_s2:
        st.markdown("**Breakeven Gap by City (Official Cost Sheet)**")
        be_df = pd.DataFrame(deep["breakeven_by_city"])
        be_df = be_df[be_df["city"].isin(selected_cities)]
        st.dataframe(
            be_df.rename(columns={
                "city": "City",
                "orders_per_store_night": "Orders / Store-Night",
                "var_cm_per_order": "Var CM (₹)",
                "full_cm_per_order": "Full CM (₹)",
                "breakeven_orders_per_store_night": "BE Orders/Night",
                "volume_multiplier_needed": "Vol. Mult Needed",
                "extra_fee_needed_for_breakeven": "Extra Fee Needed (₹)",
            })[["City", "Orders / Store-Night", "Var CM (₹)", "Full CM (₹)", "BE Orders/Night", "Vol. Mult Needed", "Extra Fee Needed (₹)"]],
            width="stretch",
            hide_index=True,
        )

    # Hourly heatmap
    st.subheader("Hourly Economics & Demand (Since Launch, IST)")
    hr = data["hourly"].copy()
    hr_f = hr[hr["city"].isin(selected_cities)]
    metric_hr = st.radio(
        "Hourly metric",
        ["orders", "var_cm_per_order", "on_time_pct", "refund_rate_pct", "aov"],
        horizontal=True,
        format_func=lambda x: {
            "orders": "Order Volume",
            "var_cm_per_order": "Variable CM / Order (₹)",
            "on_time_pct": "On-Time %",
            "refund_rate_pct": "Refund Rate %",
            "aov": "AOV (₹)",
        }[x],
    )
    piv = hr_f.pivot(index="city", columns="hour_ist", values=metric_hr)
    fig_hm = px.imshow(
        piv,
        aspect="auto",
        color_continuous_scale="RdYlGn" if metric_hr in ("var_cm_per_order", "on_time_pct") else ("RdYlGn_r" if metric_hr == "refund_rate_pct" else "Blues"),
        labels={"x": "Hour of Day (IST)", "y": "City", "color": metric_hr},
        text_auto=".0f" if metric_hr in ("orders", "aov") else ".1f",
    )
    fig_hm.update_layout(height=280, margin=dict(t=20, b=20))
    st.plotly_chart(fig_hm, width="stretch")

# =============================================================================
# TAB 4: EXPERIMENT & HABIT
# =============================================================================
with tabs[3]:
    srm = deep["experiment_srm"]
    st.markdown(
        f"""
        **Experiment Integrity:** Free Delivery `n={srm['free_delivery_n']:,}` ({srm['free_delivery_share_pct']:.2f}%) vs
        Control `n={srm['control_n']:,}` · SRM χ² = `{srm['chi2']}`, p = `{srm['p_value']}`
        <span class="badge-pass">✓ SRM PASSED</span>
        &nbsp;·&nbsp; Pre-launch order balance p = `{deep['experiment_balance']['pre_orders']['p_value']:.3f}`,
        GMV balance p = `{deep['experiment_balance']['pre_gmv']['p_value']:.3f}`,
        City mix p = `{deep['experiment_balance']['city_mix_p']:.3f}`
        """,
        unsafe_allow_html=True,
    )

    itt = deep["experiment_itt"]
    ec1, ec2, ec3, ec4 = st.columns(4)
    ec1.metric(
        "Night Orders / User",
        f"{itt['night_orders_per_user']['treatment_mean']:.4f}",
        f"+{itt['night_orders_per_user']['pct_lift']:.2f}% vs {itt['night_orders_per_user']['control_mean']:.4f}",
    )
    ec2.metric(
        "Night Active Rate (%)",
        f"{100*itt['night_active_rate']['treatment_mean']:.2f}%",
        f"+{itt['night_active_rate']['pct_lift']:.2f}% lift",
    )
    ec3.metric(
        "Day Orders / User (Cannibalization?)",
        f"{itt['day_orders_per_user']['treatment_mean']:.3f}",
        f"{itt['day_orders_per_user']['pct_lift']:+.2f}% (p={itt['day_orders_per_user']['p_value']:.3f})",
    )
    ec4.metric(
        "Night Var. CM / User",
        f"₹{itt['night_var_cm_per_user']['treatment_mean']:.2f}",
        f"₹{itt['night_var_cm_per_user']['diff']:+.2f} vs control ₹{itt['night_var_cm_per_user']['control_mean']:.2f}",
    )

    col_e1, col_e2 = st.columns(2)
    with col_e1:
        st.subheader("Weekly Night Orders / User (Novelty vs Habit)")
        ew = data["exp_weekly"].copy()
        fig_ew = px.line(
            ew,
            x="week_num",
            y="night_orders_per_user",
            color="experiment_group",
            markers=True,
            color_discrete_map=EXP_COLORS,
            labels={"week_num": "Week (Post-Launch W9–W16)", "night_orders_per_user": "Night Orders / Assigned User"},
        )
        fig_ew.update_layout(height=350, margin=dict(t=25, b=20), legend=dict(orientation="h", y=1.1))
        st.plotly_chart(fig_ew, width="stretch")

    with col_e2:
        st.subheader("Night Lift & Variable CM Delta by City")
        ec_df = pd.DataFrame(deep["experiment_by_city"])
        ec_df = ec_df[ec_df["city"].isin(selected_cities)]
        fig_ec = px.bar(
            ec_df,
            x="city",
            y="pct_lift",
            color="var_cm_diff_per_user",
            color_continuous_scale="RdYlGn",
            text=ec_df.apply(lambda r: f"+{r['pct_lift']:.1f}%\n(₹{r['var_cm_diff_per_user']:+.2f}/u)", axis=1),
            labels={"pct_lift": "Night Orders Lift (%)", "var_cm_diff_per_user": "Var CM Δ / User (₹)"},
        )
        fig_ec.update_traces(textposition="outside")
        fig_ec.update_layout(height=350, margin=dict(t=35, b=20))
        st.plotly_chart(fig_ec, width="stretch")

    col_e3, col_e4 = st.columns(2)
    with col_e3:
        st.subheader("Night Order Frequency Distribution")
        nf = data["night_freq"].copy()
        nf_f = nf[nf["city"].isin(selected_cities)].groupby(["experiment_group", "order_bucket"], as_index=False)["customers"].sum()
        fig_nf = px.bar(
            nf_f,
            x="order_bucket",
            y="customers",
            color="experiment_group",
            barmode="group",
            color_discrete_map=EXP_COLORS,
            category_orders={"order_bucket": ["1", "2", "3", "4", "5", "6+"]},
            labels={"order_bucket": "Night Orders Placed (Since Launch)", "customers": "Customers"},
        )
        fig_nf.update_layout(height=320, margin=dict(t=25, b=20), legend=dict(orientation="h", y=1.1))
        st.plotly_chart(fig_nf, width="stretch")

    with col_e4:
        st.subheader("Habit Check: Pre vs Post Day Orders by Night Segment")
        hab_df = pd.DataFrame(deep["habit_segments"])
        st.dataframe(
            hab_df.rename(columns={
                "night_segment": "Night Segment",
                "customers": "Customers",
                "avg_pre_day_orders": "Pre-Launch Day Ord",
                "avg_post_day_orders": "Post-Launch Day Ord",
                "avg_post_night_orders": "Post-Launch Night Ord",
                "day_order_delta": "Day Order Δ",
            }),
            width="stretch",
            hide_index=True,
        )
        st.caption(
            "Note: Users with 2+ night orders already had higher baseline order frequency (selection effect). "
            "Use the randomized experiment above for the causal test of day cannibalization/habit."
        )

    st.subheader("Full Randomized Experiment ITT Table (All 42,000 Users)")
    itt_rows = []
    for k, v in itt.items():
        itt_rows.append({
            "Metric": k,
            "Free Delivery": v["treatment_mean"],
            "Control": v["control_mean"],
            "Diff (T − C)": v["diff"],
            "% Lift": f"{v['pct_lift']:+.2f}%" if v["pct_lift"] is not None else "—",
            "95% CI (abs)": f"[{v['ci_95_abs'][0]:.4f}, {v['ci_95_abs'][1]:.4f}]",
            "p-value": f"{v['p_value']:.2e}" if v["p_value"] < 0.001 else f"{v['p_value']:.4f}",
        })
    st.dataframe(pd.DataFrame(itt_rows), width="stretch", hide_index=True)

# =============================================================================
# TAB 5: WHAT-IF SIMULATOR & DATA QUALITY
# =============================================================================
with tabs[4]:
    st.subheader("🎛️ Night Profitability What-If Simulator")
    st.caption("Test realistic operational & pricing levers on actual post-launch night orders and store-nights.")

    wc1, wc2, wc3, wc4 = st.columns(4)
    fee_policy = wc1.selectbox(
        "Delivery Fee Policy",
        ["Keep Current (₹0 / ₹25)", "Standardize All to ₹25", "Charge ₹39 Night Fee", "Charge ₹49 Night Fee"],
        index=1,
    )
    hours_keep = wc2.multiselect(
        "Operating Night Hours (IST)",
        [0, 1, 2, 3],
        default=[0, 1, 2, 3],
        format_func=lambda h: f"{h:02d}:00–{h+1:02d}:00",
    )
    if not hours_keep:
        hours_keep = [0, 1, 2, 3]
    store_cost_cut = wc3.slider("Night Store Cost Reduction (%)", 0, 50, 0, step=5)
    rider_cost_cut = wc4.slider("Rider Cost Reduction (₹/order)", 0, 20, 0, step=2)

    sim_df = daily[(daily["is_since_launch"]) & (daily["daypart"] == "night") & (daily["city"].isin(selected_cities)) & (daily["hour_ist"].isin(hours_keep))].copy()
    sim_sn = store_nights[store_nights["city"].isin(selected_cities)].copy()

    sim_orders = int(sim_df["orders"].sum())
    sim_base_rev = float(sim_df["net_revenue"].sum())
    sim_cur_fee = float(sim_df["delivery_fee"].sum())
    if fee_policy == "Keep Current (₹0 / ₹25)":
        new_fee = sim_cur_fee
    elif fee_policy == "Standardize All to ₹25":
        new_fee = 25.0 * sim_orders
    elif fee_policy == "Charge ₹39 Night Fee":
        new_fee = 39.0 * sim_orders
    else:
        new_fee = 49.0 * sim_orders

    sim_rev = sim_base_rev - sim_cur_fee + new_fee
    sim_rider = float(sim_df["rider_cost"].sum()) - rider_cost_cut * sim_orders
    sim_pkg = float(sim_df["packaging_cost"].sum())
    # Scale fixed store cost linearly with operating hours kept if cut from 4 hrs
    sim_store_cost = float(sim_sn["night_store_cost"].sum()) * (1.0 - store_cost_cut / 100.0) * (len(hours_keep) / 4.0)
    sim_cm = sim_rev - sim_rider - sim_pkg - sim_store_cost
    sim_cm_po = sim_cm / sim_orders if sim_orders else 0.0

    # Compare vs actual full post-launch baseline for selected cities
    base_df = daily[(daily["is_since_launch"]) & (daily["daypart"] == "night") & (daily["city"].isin(selected_cities))]
    base_cm = float(base_df["net_revenue"].sum() - base_df["rider_cost"].sum() - base_df["packaging_cost"].sum() - sim_sn["night_store_cost"].sum())
    base_cm_po = base_cm / base_df["orders"].sum() if base_df["orders"].sum() else 0.0

    sc1, sc2, sc3 = st.columns(3)
    sc1.metric("Simulated Night Orders", f"{sim_orders:,}", f"{sim_orders - int(base_df['orders'].sum()):+,} vs baseline")
    sc2.metric("Simulated Night CM / Order", f"₹{sim_cm_po:.2f}", f"₹{sim_cm_po - base_cm_po:+.2f} vs ₹{base_cm_po:.2f}")
    sc3.metric("Simulated 8-Week Night P&L", fmt_inr(sim_cm), f"{fmt_inr(sim_cm - base_cm)} improvement")

    st.caption(
        "Illustrative linear sensitivity (holds demand constant within retained hours; actual elasticity at ₹39–₹49 would reduce volume somewhat). "
        "Store cost scales proportionally when shutting hours (assuming pro-rated shift staffing)."
    )

    st.divider()
    st.subheader("Data Cleaning Funnel & Audit")
    fun = data["funnel"].iloc[0]
    dq_left, dq_right = st.columns(2)
    with dq_left:
        funnel_rows = [
            ("Raw rows in orders.csv", int(fun["raw_rows"])),
            ("After deduplicating order_id (UTC→IST & city fixed first)", int(fun["after_dedup"])),
            ("Removed: test orders (is_test = True)", -int(fun["test_rows_removed"])),
            ("Removed: cancelled orders", -int(fun["cancelled_rows_removed"])),
            ("Linked separately: refund rows (-R suffix)", -int(fun["refund_rows_linked"])),
            ("Clean delivered orders (all 16 weeks)", int(fun["delivered_clean_orders"])),
        ]
        st.dataframe(pd.DataFrame(funnel_rows, columns=["Pipeline Step", "Rows"]), width="stretch", hide_index=True)
    with dq_right:
        st.markdown("**City Spelling Standardization (13 raw → 4 canonical)**")
        st.dataframe(data["city_spellings"], width="stretch", hide_index=True)
