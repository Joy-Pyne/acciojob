"""
Zippto Night Owl — End-to-End DuckDB SQL + Statistical Analysis Pipeline.

Runs canonical SQL queries from sql/queries.sql, performs deep CFO vs Growth
statistical analysis (SRM, pre-launch balance, Welch t-tests, bootstrap CIs,
refund-adjusted CM sensitivity, cannibalization/habit test, store-hour P&L,
breakeven modeling), and exports:
  - outputs/answers.json & outputs/answer_table.md (Q1-Q12)
  - outputs/deep_analysis.json
  - dashboard_data/*.parquet (compact tables for fast Streamlit deployment)
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
from scipy import stats

ROOT = Path(__file__).resolve().parent.parent
WORKSPACE = ROOT.parent
SQL_PATH = ROOT / "sql" / "queries.sql"
OUTPUTS_DIR = ROOT / "outputs"
DASH_DIR = ROOT / "dashboard_data"

OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
DASH_DIR.mkdir(parents=True, exist_ok=True)


def find_data_dir() -> Path:
    candidates = [
        ROOT / "data",
        WORKSPACE / "1797833337810-zippto_night_owl_v1.1",
        WORKSPACE / "data",
    ]
    for c in candidates:
        if (c / "orders.csv").exists():
            return c
    raise FileNotFoundError(
        "Could not locate orders.csv. Run scripts/download_data.py or place dataset in ./data/."
    )


def run_sql_pipeline(con: duckdb.DuckDBPyConnection, data_dir: Path) -> dict[str, pd.DataFrame]:
    raw_sql = SQL_PATH.read_text(encoding="utf-8")
    sql_text = raw_sql.replace("{{DATA_DIR}}", str(data_dir).replace("\\", "/"))

    # Execute setup statements (everything before the first QUERY_NAME marker)
    marker_idx = sql_text.index("-- Q1:")
    setup_sql = sql_text[:marker_idx]
    con.execute(setup_sql)

    # Extract and execute each named query individually
    results: dict[str, pd.DataFrame] = {}
    pattern = re.compile(r"-- QUERY_NAME:\s*(\w+)\s*\n(.*?;)", re.DOTALL)
    for match in pattern.finditer(sql_text[marker_idx:]):
        qname = match.group(1)
        qsql = match.group(2).strip()
        df = con.execute(qsql).df()
        results[qname] = df
    return results


def welch_test(a: np.ndarray, b: np.ndarray, rng: np.random.Generator, n_boot: int = 2000) -> dict:
    mean_a, mean_b = float(np.mean(a)), float(np.mean(b))
    diff = mean_a - mean_b
    t_stat, p_val = stats.ttest_ind(a, b, equal_var=False)
    se = float(np.sqrt(np.var(a, ddof=1) / len(a) + np.var(b, ddof=1) / len(b)))
    ci_low, ci_high = diff - 1.96 * se, diff + 1.96 * se
    # Relative lift CI via fast normal/delta approximation + percentile check
    boot_rel = []
    # Vectorized bootstrap
    if n_boot > 0:
        idx_a = rng.integers(0, len(a), size=(n_boot, len(a))) if len(a) < 5000 else None
        if idx_a is None:
            # Analytic / summary bootstrap using CLT (exact for n > 20,000)
            sa = rng.normal(mean_a, np.std(a, ddof=1) / np.sqrt(len(a)), size=n_boot)
            sb = rng.normal(mean_b, np.std(b, ddof=1) / np.sqrt(len(b)), size=n_boot)
        else:
            sa = a[idx_a].mean(axis=1)
            idx_b = rng.integers(0, len(b), size=(n_boot, len(b)))
            sb = b[idx_b].mean(axis=1)
        boot_rel = ((sa / sb) - 1.0) * 100.0
        rel_ci = [float(np.percentile(boot_rel, 2.5)), float(np.percentile(boot_rel, 97.5))]
    else:
        rel_ci = [None, None]
    pct_lift = (mean_a / mean_b - 1.0) * 100.0 if mean_b != 0 else None
    return {
        "treatment_mean": round(mean_a, 6),
        "control_mean": round(mean_b, 6),
        "diff": round(diff, 6),
        "se": round(se, 6),
        "ci_95_abs": [round(ci_low, 6), round(ci_high, 6)],
        "pct_lift": round(pct_lift, 4) if pct_lift is not None else None,
        "ci_95_pct_lift": [round(rel_ci[0], 4), round(rel_ci[1], 4)] if rel_ci[0] is not None else None,
        "t_stat": round(float(t_stat), 4),
        "p_value": float(p_val),
    }


def main() -> None:
    data_dir = find_data_dir()
    print(f"Using dataset at: {data_dir}")

    con = duckdb.connect(database=":memory:")
    q_results = run_sql_pipeline(con, data_dir)

    print("\n================ Q1-Q12 RESULTS ================")
    answers_json = {}
    for qname, df in q_results.items():
        print(f"\n--- {qname} ---")
        print(df.to_string(index=False))
        answers_json[qname] = df.to_dict(orient="records")

    (OUTPUTS_DIR / "answers.json").write_text(json.dumps(answers_json, indent=2, default=str), encoding="utf-8")

    # =========================================================================
    # DEEP CFO vs GROWTH ANALYSIS
    # =========================================================================
    rng = np.random.default_rng(42)
    deep: dict = {}

    # 1. Data cleaning funnel
    funnel = con.execute("""
        SELECT
            (SELECT COUNT(*) FROM raw_orders) AS raw_rows,
            (SELECT COUNT(*) FROM orders_dedup) AS after_dedup,
            (SELECT COUNT(*) FROM orders_dedup WHERE is_test) AS test_rows_removed,
            (SELECT COUNT(*) FROM orders_dedup WHERE NOT is_test AND status = 'CANCELLED') AS cancelled_rows_removed,
            (SELECT COUNT(*) FROM orders_dedup WHERE NOT is_test AND status = 'REFUNDED') AS refund_rows_linked,
            (SELECT COUNT(*) FROM orders_clean) AS delivered_clean_orders,
            (SELECT COUNT(*) FROM orders_clean WHERE NOT is_since_launch) AS pre_launch_delivered,
            (SELECT COUNT(*) FROM orders_clean WHERE is_since_launch) AS post_launch_delivered,
            (SELECT COUNT(*) FROM orders_clean WHERE is_since_launch AND is_night) AS post_launch_night,
            (SELECT COUNT(*) FROM orders_clean WHERE is_since_launch AND NOT is_night) AS post_launch_day
    """).df()
    deep["cleaning_funnel"] = funnel.to_dict(orient="records")[0]

    # Raw city spelling breakdown
    city_spelling_df = con.execute("""
        SELECT
            raw_orders.city AS raw_city,
            orders_standardized.city AS clean_city,
            COUNT(*) AS raw_row_count
        FROM raw_orders
        JOIN (SELECT order_id, city FROM orders_dedup) orders_standardized
          ON raw_orders.order_id = orders_standardized.order_id
        GROUP BY 1, 2
        ORDER BY 2, 3 DESC
    """).df()
    deep["city_spellings"] = city_spelling_df.to_dict(orient="records")

    # 2. Refund-adjusted CM sensitivity (for transparency in CFO vs Growth!)
    cm_sens = con.execute("""
        WITH night_agg AS (
            SELECT
                'night' AS daypart,
                COUNT(*) AS orders,
                SUM(gmv) AS gmv,
                SUM(refund_gmv) AS refund_gmv,
                SUM(discount) AS discount,
                SUM(delivery_fee) AS delivery_fee,
                SUM(net_revenue) AS net_rev_cost_sheet,
                SUM(rider_cost) AS rider_cost,
                SUM(packaging_cost) AS packaging_cost,
                (SELECT SUM(night_store_cost) FROM night_store_nights) AS night_store_cost
            FROM orders_clean
            WHERE is_since_launch AND is_night
        ),
        day_agg AS (
            SELECT
                'day' AS daypart,
                COUNT(*) AS orders,
                SUM(gmv) AS gmv,
                SUM(refund_gmv) AS refund_gmv,
                SUM(discount) AS discount,
                SUM(delivery_fee) AS delivery_fee,
                SUM(net_revenue) AS net_rev_cost_sheet,
                SUM(rider_cost) AS rider_cost,
                SUM(packaging_cost) AS packaging_cost,
                0.0 AS night_store_cost
            FROM orders_clean
            WHERE is_since_launch AND NOT is_night
        )
        SELECT
            daypart,
            orders,
            ROUND((net_rev_cost_sheet - rider_cost - packaging_cost - night_store_cost) / orders, 2) AS cm_cost_sheet_per_order,
            ROUND((0.22 * (gmv - refund_gmv - discount) + delivery_fee - rider_cost - packaging_cost - night_store_cost) / orders, 2) AS cm_net_of_refund_margin_per_order,
            ROUND((net_rev_cost_sheet - refund_gmv - rider_cost - packaging_cost - night_store_cost) / orders, 2) AS cm_full_refund_hit_per_order,
            ROUND((net_rev_cost_sheet - rider_cost - packaging_cost) / orders, 2) AS cm_before_store_cost_per_order,
            ROUND((net_rev_cost_sheet - rider_cost - packaging_cost - night_store_cost), 2) AS total_cm_cost_sheet,
            ROUND((net_rev_cost_sheet - refund_gmv - rider_cost - packaging_cost - night_store_cost), 2) AS total_cm_full_refund_hit,
            ROUND((0.22 * (gmv - refund_gmv - discount) + delivery_fee - rider_cost - packaging_cost - night_store_cost), 2) AS total_cm_net_of_refund_margin,
            ROUND(discount / orders, 2) AS avg_discount_per_order,
            ROUND(delivery_fee / orders, 2) AS avg_delivery_fee_per_order,
            ROUND(refund_gmv / orders, 2) AS avg_refund_per_order
        FROM (SELECT * FROM night_agg UNION ALL SELECT * FROM day_agg)
        ORDER BY daypart DESC
    """).df()
    deep["cm_sensitivity"] = cm_sens.to_dict(orient="records")

    # 3. Experiment user-level analysis (SRM, pre-launch balance, ITT, cannibalization, P&L per user!)
    user_exp = con.execute("""
        WITH pre AS (
            SELECT
                customer_id,
                COUNT(*) AS pre_orders,
                SUM(gmv) AS pre_gmv,
                SUM(net_revenue - rider_cost - packaging_cost) AS pre_cm
            FROM orders_clean
            WHERE NOT is_since_launch
            GROUP BY 1
        ),
        post_night AS (
            SELECT
                customer_id,
                COUNT(*) AS post_night_orders,
                SUM(gmv) AS post_night_gmv,
                SUM(refund_gmv) AS post_night_refund,
                SUM(discount) AS post_night_discount,
                SUM(delivery_fee) AS post_night_fee,
                SUM(net_revenue - rider_cost - packaging_cost) AS post_night_var_cm
            FROM orders_clean
            WHERE is_since_launch AND is_night
            GROUP BY 1
        ),
        post_day AS (
            SELECT
                customer_id,
                COUNT(*) AS post_day_orders,
                SUM(gmv) AS post_day_gmv,
                SUM(refund_gmv) AS post_day_refund,
                SUM(net_revenue - rider_cost - packaging_cost) AS post_day_var_cm
            FROM orders_clean
            WHERE is_since_launch AND NOT is_night
            GROUP BY 1
        )
        SELECT
            e.customer_id,
            e.experiment_group,
            c.city,
            c.signup_date,
            COALESCE(p.pre_orders, 0) AS pre_orders,
            COALESCE(p.pre_gmv, 0.0) AS pre_gmv,
            COALESCE(p.pre_cm, 0.0) AS pre_cm,
            COALESCE(pn.post_night_orders, 0) AS post_night_orders,
            CASE WHEN COALESCE(pn.post_night_orders, 0) >= 1 THEN 1 ELSE 0 END AS is_night_active,
            CASE WHEN COALESCE(pn.post_night_orders, 0) >= 2 THEN 1 ELSE 0 END AS is_night_repeater,
            COALESCE(pn.post_night_gmv, 0.0) AS post_night_gmv,
            COALESCE(pn.post_night_refund, 0.0) AS post_night_refund,
            COALESCE(pn.post_night_discount, 0.0) AS post_night_discount,
            COALESCE(pn.post_night_fee, 0.0) AS post_night_fee,
            COALESCE(pn.post_night_var_cm, 0.0) AS post_night_var_cm,
            COALESCE(pd.post_day_orders, 0) AS post_day_orders,
            COALESCE(pd.post_day_gmv, 0.0) AS post_day_gmv,
            COALESCE(pd.post_day_var_cm, 0.0) AS post_day_var_cm,
            COALESCE(pn.post_night_orders, 0) + COALESCE(pd.post_day_orders, 0) AS post_total_orders,
            COALESCE(pn.post_night_var_cm, 0.0) + COALESCE(pd.post_day_var_cm, 0.0) AS post_total_var_cm,
            COALESCE(pn.post_night_gmv, 0.0) + COALESCE(pd.post_day_gmv, 0.0) AS post_total_gmv
        FROM dim_experiment e
        JOIN dim_customers c ON e.customer_id = c.customer_id
        LEFT JOIN pre p ON e.customer_id = p.customer_id
        LEFT JOIN post_night pn ON e.customer_id = pn.customer_id
        LEFT JOIN post_day pd ON e.customer_id = pd.customer_id
    """).df()

    fd = user_exp[user_exp["experiment_group"] == "free_delivery"]
    ct = user_exp[user_exp["experiment_group"] == "control"]

    # SRM chi-square test
    n_fd, n_ct = len(fd), len(ct)
    srm_chi2, srm_p = stats.chisquare([n_fd, n_ct], [len(user_exp) / 2, len(user_exp) / 2])
    deep["experiment_srm"] = {
        "free_delivery_n": int(n_fd),
        "control_n": int(n_ct),
        "total_n": int(len(user_exp)),
        "free_delivery_share_pct": round(100.0 * n_fd / len(user_exp), 4),
        "chi2": round(float(srm_chi2), 4),
        "p_value": round(float(srm_p), 4),
        "pass_001": bool(srm_p >= 0.001),
    }

    # Pre-launch balance checks
    city_ct = pd.crosstab(user_exp["city"], user_exp["experiment_group"])
    city_chi2, city_p, _, _ = stats.chi2_contingency(city_ct)
    deep["experiment_balance"] = {
        "pre_orders": welch_test(fd["pre_orders"].values, ct["pre_orders"].values, rng),
        "pre_gmv": welch_test(fd["pre_gmv"].values, ct["pre_gmv"].values, rng),
        "city_mix_chi2": round(float(city_chi2), 4),
        "city_mix_p": round(float(city_p), 4),
    }

    # Core ITT tests
    deep["experiment_itt"] = {
        "night_orders_per_user": welch_test(fd["post_night_orders"].values, ct["post_night_orders"].values, rng),
        "night_active_rate": welch_test(fd["is_night_active"].values, ct["is_night_active"].values, rng),
        "night_repeat_rate_all_users": welch_test(fd["is_night_repeater"].values, ct["is_night_repeater"].values, rng),
        "night_repeat_rate_among_night_users": welch_test(
            fd[fd["is_night_active"] == 1]["is_night_repeater"].values,
            ct[ct["is_night_active"] == 1]["is_night_repeater"].values,
            rng,
        ),
        "day_orders_per_user": welch_test(fd["post_day_orders"].values, ct["post_day_orders"].values, rng),
        "total_orders_per_user": welch_test(fd["post_total_orders"].values, ct["post_total_orders"].values, rng),
        "night_gmv_per_user": welch_test(fd["post_night_gmv"].values, ct["post_night_gmv"].values, rng),
        "total_gmv_per_user": welch_test(fd["post_total_gmv"].values, ct["post_total_gmv"].values, rng),
        "night_var_cm_per_user": welch_test(fd["post_night_var_cm"].values, ct["post_night_var_cm"].values, rng),
        "day_var_cm_per_user": welch_test(fd["post_day_var_cm"].values, ct["post_day_var_cm"].values, rng),
        "total_var_cm_per_user": welch_test(fd["post_total_var_cm"].values, ct["post_total_var_cm"].values, rng),
    }

    # Night AOV by experiment group (order-level)
    night_ord_exp = con.execute("""
        SELECT experiment_group, gmv, discount, delivery_fee, net_revenue,
               net_revenue - rider_cost - packaging_cost AS var_cm,
               refund_gmv
        FROM orders_clean
        WHERE is_since_launch AND is_night
    """).df()
    fd_o = night_ord_exp[night_ord_exp["experiment_group"] == "free_delivery"]
    ct_o = night_ord_exp[night_ord_exp["experiment_group"] == "control"]
    deep["experiment_order_level"] = {
        "night_aov": welch_test(fd_o["gmv"].values, ct_o["gmv"].values, rng),
        "night_var_cm_per_order": welch_test(fd_o["var_cm"].values, ct_o["var_cm"].values, rng),
    }

    # Experiment by city
    exp_city_rows = []
    for city in sorted(user_exp["city"].unique()):
        f_c = fd[fd["city"] == city]
        c_c = ct[ct["city"] == city]
        res = welch_test(f_c["post_night_orders"].values, c_c["post_night_orders"].values, rng, n_boot=0)
        cm_res = welch_test(f_c["post_night_var_cm"].values, c_c["post_night_var_cm"].values, rng, n_boot=0)
        exp_city_rows.append({
            "city": city,
            "fd_users": int(len(f_c)),
            "ct_users": int(len(c_c)),
            "fd_night_orders_per_user": round(res["treatment_mean"], 4),
            "ct_night_orders_per_user": round(res["control_mean"], 4),
            "pct_lift": res["pct_lift"],
            "p_value": res["p_value"],
            "fd_var_cm_per_user": round(cm_res["treatment_mean"], 2),
            "ct_var_cm_per_user": round(cm_res["control_mean"], 2),
            "var_cm_diff_per_user": round(cm_res["diff"], 2),
        })
    deep["experiment_by_city"] = exp_city_rows

    # 4. City x Daypart full summary
    city_night_summary = con.execute("""
        WITH night_stats AS (
            SELECT
                city,
                COUNT(*) AS night_orders,
                SUM(gmv) AS night_gmv,
                SUM(refund_gmv) AS night_refund,
                SUM(discount) AS night_discount,
                SUM(delivery_fee) AS night_fee,
                SUM(net_revenue) AS night_net_rev,
                SUM(rider_cost) AS night_rider,
                SUM(packaging_cost) AS night_pkg,
                AVG(CASE WHEN is_on_time THEN 100.0 ELSE 0.0 END) AS night_on_time_pct,
                AVG(delivered_minutes) AS night_avg_del_min
            FROM orders_clean
            WHERE is_since_launch AND is_night
            GROUP BY city
        ),
        store_costs AS (
            SELECT city, COUNT(*) AS store_nights, SUM(night_store_cost) AS night_store_cost
            FROM night_store_nights
            GROUP BY city
        ),
        day_stats AS (
            SELECT
                city,
                COUNT(*) AS day_orders,
                SUM(gmv) AS day_gmv,
                SUM(refund_gmv) AS day_refund,
                SUM(net_revenue) AS day_net_rev,
                SUM(rider_cost) AS day_rider,
                SUM(packaging_cost) AS day_pkg,
                AVG(CASE WHEN is_on_time THEN 100.0 ELSE 0.0 END) AS day_on_time_pct
            FROM orders_clean
            WHERE is_since_launch AND NOT is_night
            GROUP BY city
        )
        SELECT
            n.city,
            n.night_orders,
            d.day_orders,
            ROUND(100.0 * n.night_orders / (n.night_orders + d.day_orders), 2) AS night_share_pct,
            ROUND(n.night_gmv / n.night_orders, 2) AS night_aov,
            ROUND(d.day_gmv / d.day_orders, 2) AS day_aov,
            ROUND(100.0 * n.night_refund / n.night_gmv, 2) AS night_refund_pct,
            ROUND(100.0 * d.day_refund / d.day_gmv, 2) AS day_refund_pct,
            ROUND(n.night_on_time_pct, 2) AS night_on_time_pct,
            ROUND(d.day_on_time_pct, 2) AS day_on_time_pct,
            ROUND(n.night_avg_del_min, 2) AS night_avg_del_min,
            sc.store_nights,
            ROUND(n.night_orders * 1.0 / sc.store_nights, 2) AS orders_per_store_night,
            ROUND((n.night_net_rev - n.night_rider - n.night_pkg) / n.night_orders, 2) AS night_var_cm_per_order,
            ROUND(sc.night_store_cost / n.night_orders, 2) AS night_store_cost_per_order,
            ROUND((n.night_net_rev - n.night_rider - n.night_pkg - sc.night_store_cost) / n.night_orders, 2) AS night_cm_per_order,
            ROUND(n.night_net_rev - n.night_rider - n.night_pkg - sc.night_store_cost, 2) AS night_total_cm,
            ROUND((d.day_net_rev - d.day_rider - d.day_pkg) / d.day_orders, 2) AS day_cm_per_order,
            ROUND(d.day_net_rev - d.day_rider - d.day_pkg, 2) AS day_total_cm
        FROM night_stats n
        JOIN store_costs sc ON n.city = sc.city
        JOIN day_stats d ON n.city = d.city
        ORDER BY night_cm_per_order ASC
    """).df()
    deep["city_summary"] = city_night_summary.to_dict(orient="records")

    # Breakeven analysis per city
    be_rows = []
    for row in deep["city_summary"]:
        var_cm = row["night_var_cm_per_order"]
        opsn = row["orders_per_store_night"]
        if var_cm > 0:
            be_opsn = 2300.0 / var_cm
            gap_opsn = be_opsn - opsn
            gap_mult = be_opsn / opsn
        else:
            be_opsn = None
            gap_opsn = None
            gap_mult = None
        be_rows.append({
            "city": row["city"],
            "orders_per_store_night": opsn,
            "var_cm_per_order": var_cm,
            "store_cost_per_order": row["night_store_cost_per_order"],
            "full_cm_per_order": row["night_cm_per_order"],
            "breakeven_orders_per_store_night": round(be_opsn, 2) if be_opsn is not None else None,
            "gap_orders_per_store_night": round(gap_opsn, 2) if gap_opsn is not None else None,
            "volume_multiplier_needed": round(gap_mult, 2) if gap_mult is not None else None,
            # Also: what flat delivery fee would cover full loss at current volume?
            "extra_fee_needed_for_breakeven": round(-row["night_cm_per_order"], 2) if row["night_cm_per_order"] < 0 else 0.0,
        })
    deep["breakeven_by_city"] = be_rows

    # 5. Weekly trend table (all 16 weeks)
    weekly_df = con.execute("""
        WITH store_cost_wk AS (
            SELECT
                (DATE_DIFF('day', DATE '2026-08-03', night_date) // 7 + 1)::INTEGER AS week_num,
                SUM(night_store_cost) AS night_store_cost
            FROM night_store_nights
            GROUP BY 1
        )
        SELECT
            o.week_num,
            MIN(o.order_date_ist) AS week_start,
            MAX(o.order_date_ist) AS week_end,
            o.daypart,
            COUNT(*) AS orders,
            COUNT(DISTINCT o.customer_id) AS active_customers,
            ROUND(SUM(o.gmv), 2) AS gross_gmv,
            ROUND(SUM(o.refund_gmv), 2) AS refunded_gmv,
            ROUND(SUM(o.gmv - o.refund_gmv), 2) AS net_gmv,
            ROUND(AVG(o.gmv), 2) AS aov,
            ROUND(100.0 * AVG(CASE WHEN o.is_on_time THEN 1.0 ELSE 0.0 END), 2) AS on_time_pct,
            ROUND(100.0 * SUM(o.refund_gmv) / SUM(o.gmv), 2) AS refund_rate_pct,
            ROUND(SUM(o.net_revenue), 2) AS net_revenue,
            ROUND(SUM(o.rider_cost), 2) AS rider_cost,
            ROUND(SUM(o.packaging_cost), 2) AS packaging_cost,
            CASE WHEN o.daypart = 'night' THEN COALESCE(MAX(sc.night_store_cost), 0.0) ELSE 0.0 END AS night_store_cost,
            ROUND(
                SUM(o.net_revenue) - SUM(o.rider_cost) - SUM(o.packaging_cost)
                - CASE WHEN o.daypart = 'night' THEN COALESCE(MAX(sc.night_store_cost), 0.0) ELSE 0.0 END,
                2
            ) AS total_cm,
            ROUND(
                (SUM(o.net_revenue) - SUM(o.rider_cost) - SUM(o.packaging_cost)
                - CASE WHEN o.daypart = 'night' THEN COALESCE(MAX(sc.night_store_cost), 0.0) ELSE 0.0 END) / COUNT(*),
                2
            ) AS cm_per_order
        FROM orders_clean o
        LEFT JOIN store_cost_wk sc ON o.week_num = sc.week_num
        GROUP BY o.week_num, o.daypart
        ORDER BY o.week_num, o.daypart
    """).df()
    deep["weekly_trend"] = weekly_df.to_dict(orient="records")

    # 6. Night weekly experiment lift (novelty vs habit!)
    exp_weekly_df = con.execute("""
        WITH grp_n AS (
            SELECT experiment_group, COUNT(*) AS n_users
            FROM dim_experiment
            GROUP BY 1
        ),
        wk AS (
            SELECT
                week_num,
                experiment_group,
                COUNT(*) AS night_orders,
                COUNT(DISTINCT customer_id) AS active_users,
                SUM(net_revenue - rider_cost - packaging_cost) AS var_cm
            FROM orders_clean
            WHERE is_since_launch AND is_night
            GROUP BY 1, 2
        )
        SELECT
            wk.week_num,
            wk.experiment_group,
            wk.night_orders,
            wk.active_users,
            grp_n.n_users AS assigned_users,
            ROUND(wk.night_orders * 1.0 / grp_n.n_users, 5) AS night_orders_per_user,
            ROUND(wk.var_cm, 2) AS var_cm
        FROM wk
        JOIN grp_n ON wk.experiment_group = grp_n.experiment_group
        ORDER BY 1, 2
    """).df()
    deep["experiment_weekly"] = exp_weekly_df.to_dict(orient="records")

    # 7. Hourly profile since launch (by city & daypart)
    hourly_df = con.execute("""
        SELECT
            city,
            hour_ist,
            daypart,
            COUNT(*) AS orders,
            ROUND(AVG(gmv), 2) AS aov,
            ROUND(AVG(net_revenue), 2) AS avg_net_rev,
            ROUND(AVG(rider_cost), 2) AS avg_rider_cost,
            ROUND(AVG(packaging_cost), 2) AS avg_pkg_cost,
            ROUND(AVG(net_revenue - rider_cost - packaging_cost), 2) AS var_cm_per_order,
            ROUND(100.0 * AVG(CASE WHEN is_on_time THEN 1.0 ELSE 0.0 END), 2) AS on_time_pct,
            ROUND(AVG(delivered_minutes), 2) AS avg_delivered_min,
            ROUND(100.0 * SUM(refund_gmv) / SUM(gmv), 2) AS refund_rate_pct
        FROM orders_clean
        WHERE is_since_launch
        GROUP BY 1, 2, 3
        ORDER BY 1, 2
    """).df()

    # 8. Store-level night summary since launch (all 16 night-enabled stores)
    store_night_df = con.execute("""
        SELECT
            store_id,
            city,
            COUNT(*) AS store_nights,
            SUM(order_count) AS night_orders,
            ROUND(SUM(order_count) * 1.0 / COUNT(*), 2) AS orders_per_store_night,
            ROUND(SUM(gmv), 2) AS gross_gmv,
            ROUND(SUM(refund_gmv), 2) AS refunded_gmv,
            ROUND(SUM(net_revenue), 2) AS net_revenue,
            ROUND(SUM(rider_cost), 2) AS rider_cost,
            ROUND(SUM(packaging_cost), 2) AS packaging_cost,
            SUM(night_store_cost) AS night_store_cost,
            ROUND(SUM(net_revenue) - SUM(rider_cost) - SUM(packaging_cost), 2) AS total_var_cm,
            ROUND((SUM(net_revenue) - SUM(rider_cost) - SUM(packaging_cost)) / NULLIF(SUM(order_count), 0), 2) AS var_cm_per_order,
            ROUND(SUM(net_revenue) - SUM(rider_cost) - SUM(packaging_cost) - SUM(night_store_cost), 2) AS total_cm,
            ROUND((SUM(net_revenue) - SUM(rider_cost) - SUM(packaging_cost) - SUM(night_store_cost)) / NULLIF(SUM(order_count), 0), 2) AS cm_per_order
        FROM night_store_nights
        GROUP BY 1, 2
        ORDER BY cm_per_order ASC
    """).df()
    deep["store_night_summary"] = store_night_df.to_dict(orient="records")

    # 9. Customer night order frequency distribution & promo usage
    night_freq_df = con.execute("""
        WITH cust_n AS (
            SELECT customer_id, city, experiment_group, COUNT(*) AS night_orders
            FROM orders_clean
            WHERE is_since_launch AND is_night
            GROUP BY 1, 2, 3
        )
        SELECT
            city,
            experiment_group,
            CASE WHEN night_orders >= 6 THEN '6+' ELSE CAST(night_orders AS VARCHAR) END AS order_bucket,
            COUNT(*) AS customers
        FROM cust_n
        GROUP BY 1, 2, 3
        ORDER BY 1, 2, 3
    """).df()

    # 10. Cohort / Habit check: did pre-launch users who tried night delivery increase their DAY or TOTAL orders?
    habit_df = con.execute("""
        WITH pre AS (
            SELECT customer_id, COUNT(*) AS pre_orders
            FROM orders_clean
            WHERE NOT is_since_launch
            GROUP BY 1
        ),
        post AS (
            SELECT
                customer_id,
                SUM(CASE WHEN is_night THEN 1 ELSE 0 END) AS post_night_orders,
                SUM(CASE WHEN NOT is_night THEN 1 ELSE 0 END) AS post_day_orders
            FROM orders_clean
            WHERE is_since_launch
            GROUP BY 1
        )
        SELECT
            CASE
                WHEN COALESCE(po.post_night_orders, 0) = 0 THEN '0 Night Orders'
                WHEN COALESCE(po.post_night_orders, 0) = 1 THEN '1 Night Order'
                ELSE '2+ Night Orders (Repeat)'
            END AS night_segment,
            COUNT(*) AS customers,
            ROUND(AVG(COALESCE(pr.pre_orders, 0)), 3) AS avg_pre_day_orders,
            ROUND(AVG(COALESCE(po.post_day_orders, 0)), 3) AS avg_post_day_orders,
            ROUND(AVG(COALESCE(po.post_night_orders, 0)), 3) AS avg_post_night_orders,
            ROUND(AVG(COALESCE(po.post_day_orders, 0) - COALESCE(pr.pre_orders, 0)), 3) AS day_order_delta
        FROM dim_experiment e
        LEFT JOIN pre pr ON e.customer_id = pr.customer_id
        LEFT JOIN post po ON e.customer_id = po.customer_id
        GROUP BY 1
        ORDER BY 1
    """).df()
    deep["habit_segments"] = habit_df.to_dict(orient="records")

    # 11. Daily fact table for Streamlit interactive filtering (compact!)
    daily_cube_df = con.execute("""
        SELECT
            order_date_ist AS order_date,
            week_num,
            is_since_launch,
            city,
            daypart,
            hour_ist,
            experiment_group,
            COALESCE(promo_code, 'NONE') AS promo_code,
            COUNT(*) AS orders,
            SUM(CASE WHEN is_on_time THEN 1 ELSE 0 END) AS on_time_orders,
            SUM(CASE WHEN is_refunded THEN 1 ELSE 0 END) AS refunded_orders,
            SUM(gmv) AS gross_gmv,
            SUM(refund_gmv) AS refunded_gmv,
            SUM(discount) AS discount,
            SUM(delivery_fee) AS delivery_fee,
            SUM(net_revenue) AS net_revenue,
            SUM(rider_cost) AS rider_cost,
            SUM(packaging_cost) AS packaging_cost,
            SUM(delivered_minutes) AS sum_delivered_minutes,
            SUM(promised_minutes) AS sum_promised_minutes
        FROM orders_clean
        GROUP BY 1, 2, 3, 4, 5, 6, 7, 8
    """).df()

    # Store-night table for Streamlit
    store_night_daily_df = con.execute("SELECT * FROM night_store_nights").df()

    # Night city repeat stats for Streamlit
    night_repeat_city_df = con.execute("""
        WITH cust_n AS (
            SELECT city, experiment_group, customer_id, COUNT(*) AS n_orders
            FROM orders_clean
            WHERE is_since_launch AND is_night
            GROUP BY 1, 2, 3
        )
        SELECT
            city,
            experiment_group,
            COUNT(*) AS night_customers,
            SUM(CASE WHEN n_orders >= 2 THEN 1 ELSE 0 END) AS repeat_customers,
            SUM(n_orders) AS night_orders
        FROM cust_n
        GROUP BY 1, 2
    """).df()

    # Experiment assigned users by city
    exp_users_city_df = con.execute("""
        SELECT
            c.city,
            e.experiment_group,
            COUNT(*) AS assigned_users
        FROM dim_experiment e
        JOIN dim_customers c ON e.customer_id = c.customer_id
        GROUP BY 1, 2
    """).df()

    # Save parquet tables for Streamlit (tiny & super fast!)
    daily_cube_df.to_parquet(DASH_DIR / "daily_cube.parquet", index=False)
    store_night_daily_df.to_parquet(DASH_DIR / "store_nights.parquet", index=False)
    hourly_df.to_parquet(DASH_DIR / "hourly_summary.parquet", index=False)
    store_night_df.to_parquet(DASH_DIR / "store_night_summary.parquet", index=False)
    night_freq_df.to_parquet(DASH_DIR / "night_order_freq.parquet", index=False)
    night_repeat_city_df.to_parquet(DASH_DIR / "night_repeat_city.parquet", index=False)
    exp_users_city_df.to_parquet(DASH_DIR / "exp_users_city.parquet", index=False)
    exp_weekly_df.to_parquet(DASH_DIR / "exp_weekly.parquet", index=False)
    weekly_df.to_parquet(DASH_DIR / "weekly_trend.parquet", index=False)
    city_night_summary.to_parquet(DASH_DIR / "city_summary.parquet", index=False)
    funnel.to_parquet(DASH_DIR / "cleaning_funnel.parquet", index=False)
    city_spelling_df.to_parquet(DASH_DIR / "city_spellings.parquet", index=False)

    # Also save compact user-level experiment table (only 42k rows, ~0.5 MB) for live CI / distribution exploration
    user_exp.to_parquet(DASH_DIR / "experiment_users.parquet", index=False)

    # Night promo & hour breakdown for deep JSON
    promo_df = con.execute("""
        SELECT
            daypart,
            COALESCE(promo_code, 'NONE') AS promo_code,
            COUNT(*) AS orders,
            ROUND(AVG(gmv), 2) AS aov,
            ROUND(AVG(discount), 2) AS avg_discount,
            ROUND(AVG(delivery_fee), 2) AS avg_fee,
            ROUND(AVG(net_revenue - rider_cost - packaging_cost), 2) AS var_cm_per_order,
            ROUND(100.0 * SUM(refund_gmv) / SUM(gmv), 2) AS refund_rate_pct
        FROM orders_clean
        WHERE is_since_launch
        GROUP BY 1, 2
        ORDER BY 1 DESC, 3 DESC
    """).df()
    deep["promo_breakdown"] = promo_df.to_dict(orient="records")

    (OUTPUTS_DIR / "deep_analysis.json").write_text(json.dumps(deep, indent=2, default=str), encoding="utf-8")

    # Also write key summaries to console
    print("\n================ DEEP ANALYSIS HIGHLIGHTS ================")
    print("\nCM Sensitivity:")
    print(cm_sens.to_string(index=False))
    print("\nCity Summary (since launch):")
    print(city_night_summary.to_string(index=False))
    print("\nBreakeven by City:")
    print(pd.DataFrame(be_rows).to_string(index=False))
    print("\nSRM:", deep["experiment_srm"])
    print("\nExperiment Balance:", json.dumps(deep["experiment_balance"], indent=2))
    print("\nExperiment ITT:")
    for k, v in deep["experiment_itt"].items():
        print(f"  {k}: treat={v['treatment_mean']} ctrl={v['control_mean']} lift={v['pct_lift']}% p={v['p_value']:.4e}")
    print("\nExperiment by City:")
    print(pd.DataFrame(exp_city_rows).to_string(index=False))
    print("\nHabit Segments:")
    print(habit_df.to_string(index=False))
    print("\nPromo Breakdown:")
    print(promo_df.to_string(index=False))

    # Print parquet sizes
    total_mb = sum(p.stat().st_size for p in DASH_DIR.glob("*.parquet")) / (1024 * 1024)
    print(f"\nExported dashboard_data/*.parquet total size: {total_mb:.2f} MB")


if __name__ == "__main__":
    main()
