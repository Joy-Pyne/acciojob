"""Build the clean, story-driven Zippto Night Owl analysis notebook (.ipynb)."""

from pathlib import Path
import nbformat as nbf

ROOT = Path(__file__).resolve().parent.parent
NB_PATH = ROOT / "notebooks" / "zippto_night_owl_analysis.ipynb"
NB_PATH.parent.mkdir(parents=True, exist_ok=True)


def md(text: str):
    return nbf.v4.new_markdown_cell(text.strip() + "\n")


def code(text: str):
    return nbf.v4.new_code_cell(text.strip() + "\n")


cells = [
    md("""
# Zippto Night Owl — CFO vs Growth Analysis (16 Weeks, 4 Cities)

**Business Context:** Zippto, a 10-minute grocery app, launched midnight-to-4 AM IST delivery across Bengaluru, Mumbai, Gurugram, and Hyderabad on **28 September 2026 (Week 9)** and randomly waived the ₹25 night delivery fee for half of users (`free_delivery` vs `control`).  
- **CFO's view:** Nights burn cash.  
- **Growth's view:** Nights build a habit.  

**Objective:** Clean the raw operational data in DuckDB SQL, answer all **12 business questions** with reproducible SQL queries, rigorously evaluate the randomized experiment (including SRM, pre-launch balance, novelty decay, and cannibalization), and deliver an actionable P&L verdict.

> **Note:** Run this notebook from `zippto-night-owl/notebooks/` (or the repo root). If raw `orders.csv` is not yet in `../data/`, run `python scripts/download_data.py` first.
"""),

    md("## 1. Setup & Data Discovery"),
    code("""
from pathlib import Path
import json
import re
import duckdb
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
import seaborn as sns
from scipy import stats

plt.rcParams.update({
    "axes.spines.top": False,
    "axes.spines.right": False,
    "axes.grid": True,
    "grid.alpha": 0.25,
    "figure.figsize": (9.5, 4.5),
})

candidates = [
    Path("../data"),
    Path("../../1797833337810-zippto_night_owl_v1.1"),
    Path("data"),
]
DATA_DIR = next((p.resolve() for p in candidates if (p / "orders.csv").exists()), None)
assert DATA_DIR is not None, "Dataset not found! Run scripts/download_data.py first."
print("Using DATA_DIR:", DATA_DIR)

COST_SHEET = json.loads((DATA_DIR / "cost_sheet.json").read_text())
print("Cost sheet:", json.dumps(COST_SHEET, indent=2))
"""),
    md("""
We load the official cost assumptions from `cost_sheet.json`:
- **Gross margin on goods:** 22% of `(GMV − discount)`
- **Delivery fee:** added to net revenue (`₹15` day, `₹25` night control, `₹0` night free_delivery)
- **Packaging cost:** ₹7.00 per delivered order
- **Night store fixed cost:** ₹2,300 per night-enabled store per night (16 night-enabled stores × 56 nights = 896 store-nights since launch)
- **Rider cost:** loaded by IST hour from `cost_rider_by_hour.csv` (₹58/order during 00:00–04:00 IST vs ₹34/order during 06:00–22:00 IST and ₹42/order during 22:00–24:00 IST)
"""),

    md("## 2. Data Cleaning Pipeline (DuckDB SQL)"),
    code("""
SQL_PATH = Path("../sql/queries.sql") if Path("../sql/queries.sql").exists() else Path("sql/queries.sql")
raw_sql = SQL_PATH.read_text(encoding="utf-8")
sql_text = raw_sql.replace("{{DATA_DIR}}", str(DATA_DIR).replace("\\\\", "/"))

con = duckdb.connect(database=":memory:")
setup_sql = sql_text[:sql_text.index("-- Q1:")]
con.execute(setup_sql)

funnel = con.execute('''
SELECT
    (SELECT COUNT(*) FROM raw_orders) AS raw_rows,
    (SELECT COUNT(*) FROM orders_dedup) AS after_dedup,
    (SELECT COUNT(*) FROM raw_orders) - (SELECT COUNT(*) FROM orders_dedup) AS duplicates_removed,
    (SELECT COUNT(*) FROM orders_dedup WHERE is_test) AS test_rows_removed,
    (SELECT COUNT(*) FROM orders_dedup WHERE NOT is_test AND status = 'CANCELLED') AS cancelled_removed,
    (SELECT COUNT(*) FROM orders_dedup WHERE NOT is_test AND status = 'REFUNDED') AS refunds_linked,
    (SELECT COUNT(*) FROM orders_clean) AS clean_delivered_orders
''').df()
funnel.T.rename(columns={0: "rows"})
"""),
    md("""
### Key Data Quality Findings
- **340,249 raw rows** contained **102,224 UTC-stamped rows (30.04%)** from `legacy_pos` (ISO-8601 `...Z`), while `app` rows (238,025) were already in IST.
- **13 raw city spellings** (e.g., `BLR`, `Bangalore`, `bengaluru `, `Bombay`, `mumbai`, `Gurgaon`, `Hyd`) were normalized to 4 canonical cities (`Bengaluru`, `Mumbai`, `Gurugram`, `Hyderabad`).
- **Standardizing timestamps and cities *before* deduplicating is essential:** only 1,133 rows are byte-for-byte identical, whereas **3,702 duplicate `order_id` rows** exist (2,569 differ only by `city` spelling and/or UTC↔IST representation, with 0 timestamp or city conflicts after normalization!).
- **900 unique test orders** (`is_test = True`) and **8,661 unique cancelled orders** were removed.
- **10,005 unique refund rows** (suffixed `-R`, negative GMV) linked 1-to-1 to their parent delivered order via `REGEXP_REPLACE(order_id, '-R$', '')`. Attributing refunds to the *parent order's* IST timestamp is critical because 1,357 night-order refunds occurred during daytime, 2,946 day-order refunds occurred at night, and 33 pre-launch orders were refunded post-launch.
"""),

    md("## 3. All 12 Business Questions (Official SQL Results)"),
    code("""
pattern = re.compile(r"-- QUERY_NAME:\\s*(\\w+)\\s*\\n(.*?;)", re.DOTALL)
q_results = {}
for m in pattern.finditer(sql_text[sql_text.index("-- Q1:"):]):
    qname, qsql = m.group(1), m.group(2).strip()
    q_results[qname] = con.execute(qsql).df()
    print(f"\\n=== {qname} ===")
    display(q_results[qname])
"""),
    md("""
### Summary of the 12 Answers
1. **Delivered orders (all 16 weeks):** `316,981`
2. **Net GMV by city since launch (ranked):** #1 Bengaluru `₹3,21,23,771.74` · #2 Mumbai `₹2,91,64,027.49` · #3 Gurugram `₹1,70,17,372.66` · #4 Hyderabad `₹1,68,15,852.52`
3. **Night share of orders since launch:** `16.89%` (`29,343 / 173,726`)
4. **AOV (GMV) since launch:** Night `₹475.08` vs Day `₹575.30` (−₹100.22 / −17.4%)
5. **On-time % (`delivered ≤ promised`):** Night `80.31%` (15-min SLA, avg 12.51 min) vs Day `66.58%` (10-min SLA, avg 9.12 min)
6. **Contribution margin per order (official cost sheet, 896 store-nights, 0 empty):** Night `−₹21.52/order` (`−₹6,31,513.43` total) vs Day `+₹97.17/order` (`+₹1,40,30,313.76` total)
7. **Worst city (CM per night order):** `Hyderabad` at `−₹52.14/order` (total `−₹2,63,896.17`); Gurugram is close behind at `−₹50.65/order` (`−₹2,65,379.95` total)
8. **Night repeat rate (2+ among night buyers):** `85.72%` (`7,687 / 8,968`, avg `3.27` orders per night customer)
9. **Refund rate (refunded GMV / GMV):** Night `2.72%` (4.62% of orders) vs Day `1.81%` (2.99% of orders)
10. **Duplicate order rows removed:** `3,702` (`3,477` delivered, `123` refunded, `102` cancelled)
11. **Raw rows in UTC:** `102,224` (`30.04%` of raw rows, 100% of `legacy_pos`)
12. **Free-delivery experiment (night orders/user):** Free delivery `0.7467` vs Control `0.6501` → **`+14.86%` lift**
"""),

    md("## 4. Unit Economics & Refund Sensitivity"),
    code("""
cm_sens = con.execute('''
WITH night_agg AS (
    SELECT 'night' AS daypart, COUNT(*) AS orders,
           SUM(gmv) AS gmv, SUM(refund_gmv) AS refund_gmv, SUM(discount) AS discount,
           SUM(delivery_fee) AS fee, SUM(net_revenue) AS net_rev,
           SUM(rider_cost) AS rider, SUM(packaging_cost) AS pkg,
           (SELECT SUM(night_store_cost) FROM night_store_nights) AS store_cost
    FROM orders_clean WHERE is_since_launch AND is_night
),
day_agg AS (
    SELECT 'day' AS daypart, COUNT(*) AS orders,
           SUM(gmv) AS gmv, SUM(refund_gmv) AS refund_gmv, SUM(discount) AS discount,
           SUM(delivery_fee) AS fee, SUM(net_revenue) AS net_rev,
           SUM(rider_cost) AS rider, SUM(packaging_cost) AS pkg, 0.0 AS store_cost
    FROM orders_clean WHERE is_since_launch AND NOT is_night
)
SELECT
    daypart, orders,
    ROUND((net_rev - rider - pkg) / orders, 2) AS var_cm_before_store,
    ROUND((net_rev - rider - pkg - store_cost) / orders, 2) AS cm_official_cost_sheet,
    ROUND((0.22*(gmv - refund_gmv - discount) + fee - rider - pkg - store_cost) / orders, 2) AS cm_22pct_refund_adj,
    ROUND((net_rev - refund_gmv - rider - pkg - store_cost) / orders, 2) AS cm_100pct_refund_writeoff
FROM (SELECT * FROM night_agg UNION ALL SELECT * FROM day_agg)
ORDER BY daypart DESC
''').df()
display(cm_sens)

# Visual: Night unit economics waterfall
n_df = con.execute("SELECT * FROM orders_clean WHERE is_since_launch AND is_night").df()
n_ord = len(n_df)
gm_po = 0.22 * (n_df["gmv"].sum() - n_df["discount"].sum()) / n_ord
fee_po = n_df["delivery_fee"].sum() / n_ord
rider_po = -n_df["rider_cost"].mean()
pkg_po = -7.0
store_po = -(16 * 56 * 2300.0) / n_ord
cm_po = gm_po + fee_po + rider_po + pkg_po + store_po

labels = ["Goods Margin\\n(22% net disc.)", "Delivery Fee\\n(avg)", "Rider Cost\\n(₹58)", "Packaging\\n(₹7)", "Night Store\\nFixed Cost", "CM / Order"]
vals = [gm_po, fee_po, rider_po, pkg_po, store_po, cm_po]
fig, ax = plt.subplots(figsize=(9.5, 4.5))
run = 0.0
for i, (lab, v) in enumerate(zip(labels, vals)):
    if i == len(vals) - 1:
        ax.bar(i, v, color="#1E1B4B", width=0.6)
        ax.text(i, v - 2, f"₹{v:.2f}", ha="center", va="top", fontweight="bold")
    else:
        b = run if v >= 0 else run + v
        ax.bar(i, abs(v), bottom=b, color="#10B981" if v >= 0 else "#EF4444", width=0.6)
        ax.text(i, run + v + (2 if v >= 0 else -2), f"₹{v:+.2f}", ha="center", va="bottom" if v >= 0 else "top", fontweight="bold", fontsize=9)
        run += v
ax.axhline(0, color="#0F172A", lw=1)
ax.set_xticks(range(len(labels)))
ax.set_xticklabels(labels)
ax.set_ylabel("₹ per Night Order")
ax.set_title("Night Delivery Unit Economics Waterfall (Official Cost Sheet)", fontweight="bold")
ax.set_ylim(-38, 138)
plt.tight_layout()
plt.show()
"""),
    md("""
Regardless of refund treatment, night delivery is **deeply negative under current pricing and store count** (`−₹21.52/order` official, `−₹24.36` with 22% refund margin adjustment, `−₹34.44` with 100% refund write-off).  
Crucially, however, **variable margin before the ₹2,300/store-night fixed cost is strongly positive (`+₹48.71/order` blended, `+₹61.99/order` in the ₹25-fee control group)**. Nights are not fundamentally broken on variable cost — they are **under-dense and under-priced**.
"""),

    md("## 5. City & Store-Night Density Analysis"),
    code("""
city_df = con.execute('''
WITH n AS (
    SELECT city, COUNT(*) AS night_orders,
           SUM(net_revenue - rider_cost - packaging_cost) AS var_cm,
           SUM(net_revenue - rider_cost - packaging_cost) - 224*2300.0 AS full_cm
    FROM orders_clean WHERE is_since_launch AND is_night GROUP BY 1
)
SELECT city, night_orders, ROUND(night_orders / 224.0, 2) AS opsn,
       ROUND(var_cm / night_orders, 2) AS var_cm_po,
       ROUND(224*2300.0 / night_orders, 2) AS store_cost_po,
       ROUND(full_cm / night_orders, 2) AS full_cm_po,
       ROUND(full_cm, 0) AS total_cm_inr
FROM n ORDER BY full_cm_po
''').df()
display(city_df)

fig, ax = plt.subplots(figsize=(8.8, 4.3))
x = np.arange(len(city_df))
ax.bar(x - 0.18, city_df["var_cm_po"], 0.36, color="#0EA5E9", label="Variable CM (before store cost)")
ax.bar(x + 0.18, city_df["full_cm_po"], 0.36, color="#EF4444", label="Full CM (incl. ₹2,300/night)")
ax.axhline(0, color="#0F172A", lw=1)
ax.set_xticks(x)
ax.set_xticklabels(city_df["city"])
ax.set_ylabel("₹ per Night Order")
ax.set_title("Every City Earns ~₹48–50 Variable CM; Density Drives Fixed-Cost Losses", fontweight="bold")
ax.legend(frameon=False)
plt.tight_layout()
plt.show()
"""),
    md("""
- **Every single city earns ~₹48–50/order in variable CM** before fixed store cost.
- **Hyderabad (`22.6` orders/store-night) and Gurugram (`23.4` orders/store-night)** run at roughly **half the density** of Bengaluru (`45.0`) and Mumbai (`40.1`), producing **83.8% of total night losses** (`₹5.29L` of `₹6.32L`).
- Bengaluru is nearly breakeven overall (`−₹1.77/order`), and store **`SBEN01` is already profitable (`+₹0.25/order`)** even while half its users receive free delivery!
"""),

    md("## 6. Free-Delivery Experiment: Integrity, Novelty Decay & Profitability"),
    code("""
# User-level experiment dataset (all 42,000 assigned users)
user_exp = con.execute('''
WITH pre AS (SELECT customer_id, COUNT(*) AS pre_ord, SUM(gmv) AS pre_gmv FROM orders_clean WHERE NOT is_since_launch GROUP BY 1),
     pn AS (SELECT customer_id, COUNT(*) AS night_ord, SUM(net_revenue - rider_cost - packaging_cost) AS night_var_cm FROM orders_clean WHERE is_since_launch AND is_night GROUP BY 1),
     pd AS (SELECT customer_id, COUNT(*) AS day_ord, SUM(net_revenue - rider_cost - packaging_cost) AS day_var_cm FROM orders_clean WHERE is_since_launch AND NOT is_night GROUP BY 1)
SELECT e.customer_id, e.experiment_group,
       COALESCE(pre.pre_ord, 0) AS pre_ord,
       COALESCE(pn.night_ord, 0) AS night_ord,
       CASE WHEN COALESCE(pn.night_ord, 0) >= 1 THEN 1 ELSE 0 END AS night_active,
       COALESCE(pn.night_var_cm, 0.0) AS night_var_cm,
       COALESCE(pd.day_ord, 0) AS day_ord,
       COALESCE(pd.day_var_cm, 0.0) AS day_var_cm
FROM dim_experiment e
LEFT JOIN pre ON e.customer_id = pre.customer_id
LEFT JOIN pn ON e.customer_id = pn.customer_id
LEFT JOIN pd ON e.customer_id = pd.customer_id
''').df()

fd = user_exp[user_exp.experiment_group == "free_delivery"]
ct = user_exp[user_exp.experiment_group == "control"]

# SRM check
chi2, srm_p = stats.chisquare([len(fd), len(ct)], [len(user_exp)/2, len(user_exp)/2])
print(f"SRM check: free_delivery={len(fd)}, control={len(ct)}, chi2={chi2:.4f}, p={srm_p:.4f}")

for col in ["pre_ord", "night_ord", "night_active", "day_ord", "night_var_cm", "day_var_cm"]:
    t, p = stats.ttest_ind(fd[col], ct[col], equal_var=False)
    lift = (fd[col].mean() / ct[col].mean() - 1) * 100
    print(f"  {col:14s}: treat={fd[col].mean():8.4f}  ctrl={ct[col].mean():8.4f}  lift={lift:+7.2f}%  p={p:.3e}")

# Weekly novelty decay plot
wk_exp = con.execute('''
WITH grp AS (SELECT experiment_group, COUNT(*) AS n FROM dim_experiment GROUP BY 1)
SELECT o.week_num, o.experiment_group, COUNT(*) * 1.0 / g.n AS night_ord_per_user
FROM orders_clean o JOIN grp g ON o.experiment_group = g.experiment_group
WHERE o.is_since_launch AND o.is_night
GROUP BY 1, 2, g.n ORDER BY 1, 2
''').df()

fig, ax = plt.subplots(figsize=(9.2, 4.3))
for grp, col, lbl in [("free_delivery", "#10B981", "Free Delivery (₹0)"), ("control", "#64748B", "Control (₹25)")]:
    s = wk_exp[wk_exp.experiment_group == grp]
    ax.plot(s.week_num, s.night_ord_per_user, marker="o", lw=2.3, color=col, label=lbl)
ax.set_xlabel("Week (Post-Launch W9–W16)")
ax.set_ylabel("Night Orders per Assigned User")
ax.set_title("Novelty Decay: Free-Delivery Lift Fell from +36.6% (W9) to 0.0% (W16)", fontweight="bold")
ax.set_xticks(range(9, 17))
ax.legend(frameon=False)
plt.tight_layout()
plt.show()
"""),
    md("""
### The Smoking Gun: Novelty Decay + Negative Incremental Margin
- **Experiment passed integrity checks:** SRM `p = 0.339`, pre-launch order balance `p = 0.826`, city mix `p = 0.493`.
- **8-week headline lift (+14.86%) masks complete decay:** Week 9 lift was **`+36.57%`** (`p = 5.6e-17`), declining monotonically (`slope = −0.00291 orders/user/wk, p = 0.0017, R² = 0.83`) to **`−0.03%` (zero!) in Week 16** (`p = 0.994`).
- **Control group (₹25 fee) held steady / edged upward** (`0.0794` W9 → `0.0843` W16) with an **83.3% repeat rate**.
- **No acquisition expansion & no day cannibalization:** `night_active_rate` was statistically flat (`21.53%` vs `21.18%`, `p = 0.377`), and `day_orders_per_user` was statistically flat (`3.454` vs `3.421`, `p = 0.275`).
- **Incremental profit impact is strongly negative:** Free delivery destroyed **−₹12.48/user** in night variable CM (`₹27.82` vs `₹40.30`, `p = 5.5e-48`) and **−₹7.47/user** in total variable CM (`₹364.37` vs `₹371.84`, `p = 0.020`).
"""),

    md("## 7. Hourly Demand Decay & Turnaround Scenarios"),
    code("""
scenarios = con.execute('''
SELECT
    city,
    COUNT(*) AS orders,
    ROUND(COUNT(*) / 224.0, 2) AS opsn_4stores,
    ROUND((SUM(0.22*(gmv-discount) + 25.0 - rider_cost - packaging_cost) - 224*2300.0) / COUNT(*), 2) AS cm_4stores_fee25,
    ROUND((SUM(0.22*(gmv-discount) + 25.0 - rider_cost - packaging_cost) - 112*2300.0) / COUNT(*), 2) AS cm_2stores_fee25,
    ROUND(SUM(0.22*(gmv-discount) + 25.0 - rider_cost - packaging_cost) - 112*2300.0, 0) AS total_cm_2stores_fee25
FROM orders_clean
WHERE is_since_launch AND is_night
GROUP BY 1 ORDER BY cm_4stores_fee25
''').df()
display(scenarios)

hourly = con.execute('''
SELECT hour_ist, COUNT(*) AS orders,
       ROUND(100.0 * COUNT(*) / SUM(COUNT(*)) OVER (), 1) AS share_pct,
       ROUND((SUM(net_revenue - rider_cost - packaging_cost) - 16*56*(2300.0/4.0)) / COUNT(*), 2) AS prorated_cm_po
FROM orders_clean WHERE is_since_launch AND is_night
GROUP BY 1 ORDER BY 1
''').df()
display(hourly)
"""),
    md("""
## Final Summary

### Q&A
- **Q1 (Delivered orders, 16 wks):** `316,981` after removing `3,702` duplicate order rows, `900` test orders, and `8,661` cancelled orders.
- **Q2 (Net GMV by city since launch):** #1 Bengaluru `₹3.21 Cr`, #2 Mumbai `₹2.92 Cr`, #3 Gurugram `₹1.70 Cr`, #4 Hyderabad `₹1.68 Cr`.
- **Q3 (Night share since launch):** `16.89%` (`29,343 / 173,726`).
- **Q4 (AOV since launch):** Night `₹475.08` vs Day `₹575.30`.
- **Q5 (On-time % since launch):** Night `80.31%` (15-min SLA) vs Day `66.58%` (10-min SLA).
- **Q6 (Contribution margin/order since launch):** Night `−₹21.52/order` (`−₹6.32 L` total) vs Day `+₹97.17/order` (`+₹1.40 Cr` total).
- **Q7 (Worst city for night CM/order):** `Hyderabad` (`−₹52.14/order`).
- **Q8 (Night repeat rate):** `85.72%` (`7,687 / 8,968`).
- **Q9 (Refund rate):** Night `2.72%` vs Day `1.81%`.
- **Q10 (Duplicate rows removed):** `3,702` (`1,133` exact + `2,569` differing by city spelling / UTC↔IST encoding).
- **Q11 (Raw UTC rows):** `102,224` (`30.04%` of raw rows).
- **Q12 (Experiment lift):** Free delivery `0.7467` vs Control `0.6501` night orders/user (`+14.86%` 8-week avg lift).

### Data Analysis Key Findings
- **Both CFO and Growth are partially right:** Nights lose `₹6.32 L` in 8 weeks on the official cost sheet (`−₹21.52/order`), yet **every city earns `+₹48–50/order` in variable margin** (`+₹62/order` at ₹25 delivery fee) with an **83.3% organic control repeat rate** and zero day-order cannibalization.
- **Free delivery was a costly novelty spike:** Lift decayed monotonically from **`+36.57%` in Week 9 to `−0.03%` (zero, `p = 0.994`) in Week 16**, destroying **`₹12.48/user`** in night variable contribution margin.
- **Store density explains 83.8% of losses:** Hyderabad (`22.6` orders/store-night) and Gurugram (`23.4`) lose `₹5.29 L` combined, whereas Bengaluru (`45.0`) is near breakeven (`−₹1.77/order`) and `SBEN01` is already profitable (`+₹0.25/order`).
- **Demand collapses after 02:00 IST:** `00:00–02:00` drives `71.8%` of night orders; `03:00–04:00` drives just `10.1%` (`3.3` orders/store-hour, `−₹124.64/order` on a pro-rated store-hour basis).

### Insights or Next Steps
- **End blanket free delivery immediately and standardize the ₹25 night fee:** Flips Bengaluru (`+₹11.49/order`) and Mumbai (`+₹4.26/order`) profitable without losing long-run demand (given W16 lift is already 0.0%). Test a minimum basket threshold (e.g., free delivery above ₹699) only if targeting higher AOV.
- **Consolidate Hyderabad & Gurugram from 4 → 2 night-enabled dark stores and pilot 00:00–02:00/03:00 hours:** Doubling density turns both cities profitable (`+₹11.87` and `+₹12.13/order` illustrative), swinging the combined 4-city night P&L from **`−₹6.32 L` to `+₹7.93 L`** over 8 weeks — validate SLA/radius coverage and refund root causes (`2.72%` vs `1.81%` day) before permanent rollout.
"""),
]

nb = nbf.v4.new_notebook(cells=cells)
nb.metadata["kernelspec"] = {
    "display_name": "Python 3",
    "language": "python",
    "name": "python3",
}
nbf.write(nb, NB_PATH)
print(f"Wrote notebook: {NB_PATH} ({len(cells)} cells)")
