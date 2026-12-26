# Zippto Night Owl — CFO vs Growth Analytics

End-to-end SQL, Python, Notebook, Report, and Interactive Streamlit Dashboard settling Zippto's midnight-to-4 AM delivery debate (`16 weeks · 4 cities · 340,249 raw rows`).

## Headline Verdict
- **CFO is right today:** Night delivery loses **−₹21.52/order** (**−₹6.32 L** over 8 weeks on the official cost sheet), driven by Hyderabad (−₹52.14/order) and Gurugram (−₹50.65/order).
- **Growth has real organic signal:** Every city earns **+₹48–50/order variable CM** (+₹62 at the ₹25 control fee), with an **85.7% repeat rate** (**83.3%** in control) and zero day-order cannibalization.
- **Free delivery was a novelty spike:** Lift decayed from **+36.6% (W9) to 0.0% (W16, p=0.994)** while destroying **−₹12.48/user** in night variable margin.
- **Recommended fix:** End blanket free delivery (flips Bengaluru & Mumbai profitable immediately), consolidate Hyderabad & Gurugram from 4 → 2 night dark stores, and pilot trimming `03:00–04:00 IST`.

## Repository Structure
```
zippto-night-owl/
├── app.py                                   # Interactive 5-tab Streamlit dashboard
├── REPORT.md                                # Executive report & full Q1–Q12 answer table
├── sql/
│   └── queries.sql                          # Canonical DuckDB SQL cleaning & Q1–Q12 queries
├── notebooks/
│   └── zippto_night_owl_analysis.ipynb      # Story-driven Jupyter analysis notebook
├── scripts/
│   ├── download_data.py                     # Reproducibly downloads Zippto Night Owl v1.1
│   ├── run_analysis.py                      # Runs DuckDB SQL + stats tests + exports Parquet
│   ├── generate_charts.py                   # Generates 6 high-res charts for REPORT.md
│   └── build_notebook.py                    # Builds the clean .ipynb file
├── dashboard_data/                          # Compact Parquet tables (3.35 MB) for instant dashboard boot
├── outputs/
│   ├── answers.json                         # Verified Q1–Q12 JSON results
│   ├── deep_analysis.json                   # Experiment tests, SRM, sensitivity, breakeven
│   └── charts/                              # 6 publication-ready PNG charts
└── requirements.txt
```

## Quickstart

```bash
# 1. Install dependencies
python -m venv .venv
.venv\Scripts\activate      # Windows (or: source .venv/bin/activate on macOS/Linux)
pip install -r requirements.txt

# 2. Run the Streamlit dashboard (uses committed dashboard_data/*.parquet — instant!)
streamlit run app.py

# 3. (Optional) Reproduce everything from raw CSVs
python scripts/download_data.py
python scripts/run_analysis.py
python scripts/generate_charts.py
```

## Deploying Live Dashboard (Streamlit Community Cloud)
1. Push this repo to a **public GitHub repository**.
2. Go to [share.streamlit.io](https://share.streamlit.io) → **New app**.
3. Select this repository, branch `main`, and main file path **`app.py`**.
4. Click **Deploy** — the dashboard boots in seconds from the included `dashboard_data/*.parquet` files with zero secrets required.
