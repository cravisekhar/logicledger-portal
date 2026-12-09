import calendar
from datetime import date, timedelta
import pandas as pd
import streamlit as st
from modules.governance_ops import get_org_settings


def _month_windows(num_months: int) -> list[tuple[str, date, date]]:
    today = date.today()
    y, m = today.year, today.month
    windows = []
    for i in range(num_months):
        mm = m + i
        yy = y + (mm - 1) // 12
        mm = ((mm - 1) % 12) + 1
        last_day = calendar.monthrange(yy, mm)[1]
        windows.append((f"{yy:04d}-{mm:02d}", date(yy, mm, 1), date(yy, mm, last_day)))
    return windows


def _weekdays_between(d1: date, d2: date) -> int:
    if d2 < d1:
        return 0
    days = 0
    cur = d1
    while cur <= d2:
        if cur.weekday() < 5:
            days += 1
        cur += timedelta(days=1)
    return days


def _overlap_weekdays(a_start: date, a_end: date, m_start: date, m_end: date) -> int:
    s = max(a_start, m_start)
    e = min(a_end, m_end)
    return _weekdays_between(s, e)


def render_revenue_forecast(sb, tenant_id: str):
    st.subheader("📈 Rolling Revenue Forecast (Committed + Weighted Pipeline)")
    cfg = get_org_settings(sb, tenant_id)
    cutoff_pct = int(cfg.get("forecast_min_probability", 75))
    run_real_pct = int(cfg.get("running_realization_pct", 95))
    pipe_real_pct = int(cfg.get("pipeline_realization_pct", 80))

    c_ctrl, c_badge = st.columns([1.5, 3.5])
    horizon = c_ctrl.selectbox("Forecast Horizon", [3, 6, 12], index=1, format_func=lambda x: f"Next {x} Months")
    c_badge.info(
        f"**Admin Policy Active:** Pipeline Cutoff **≥ {cutoff_pct}%** | "
        f"Running Realization **{run_real_pct}%** | Pipeline Realization **{pipe_real_pct}%**"
    )

    windows = _month_windows(horizon)
    m_labels = [w[0] for w in windows]

    # 1. Fetch Active Billable Projects & Resource Allocations
    all_projs = sb.table("ll_projects").select("*").eq("is_global", False).in_("status", ["Active", "Approved"]).execute().data or []
    projs = [
        p for p in all_projs
        if (p.get("tenant_id") or "TENANT-DEFAULT") == tenant_id
        and str(p.get("billing_model") or "").lower() not in ("non-billable", "internal")
    ]
    proj_map = {p["project_id"]: p for p in projs}

    allocs = sb.table("ll_allocations").select("*").execute().data or []
    allocs = [a for a in allocs if a.get("project_id") in proj_map]

    # 2. Fetch Open Opportunities & Proposed Resource Breakups
    opps = sb.table("ll_opportunities").select("*").eq("tenant_id", tenant_id).in_(
        "stage", ["Lead", "Qualified", "Proposal Sent", "Negotiation"]
    ).execute().data or []
    opp_res = sb.table("ll_opportunity_resources").select("*").eq("tenant_id", tenant_id).execute().data or []
    opp_res_map = {}
    for r in opp_res:
        opp_res_map.setdefault(r["opportunity_id"], []).append(r)

    included_opps = [o for o in opps if int(o.get("win_probability") or 0) >= cutoff_pct]
    excluded_opps = [o for o in opps if int(o.get("win_probability") or 0) < cutoff_pct]

    # Calculate Monthly Buckets
    monthly_run = {m: 0.0 for m in m_labels}
    monthly_pipe = {m: 0.0 for m in m_labels}
    detail_rows = []

    # A. Running Staffed T&M Allocations
    for a in allocs:
        p = proj_map[a["project_id"]]
        if p.get("billing_model") != "T&M":
            continue
        sd = date.fromisoformat(str(a.get("start_date") or p.get("start_date") or date.today())[:10])
        ed = date.fromisoformat(str(a.get("end_date") or p.get("end_date") or (date.today() + timedelta(days=365)))[:10])
        wk_hrs = float(a.get("weekly_cap_hrs") or 40.0)
        rate = float(a.get("bill_rate") or 0.0)
        row_vals = {}
        for m_lbl, ms, me in windows:
            wd = _overlap_weekdays(sd, ed, ms, me)
            rev = round((wd / 5.0) * wk_hrs * rate * (run_real_pct / 100.0), 2)
            monthly_run[m_lbl] += rev
            row_vals[m_lbl] = rev
        if sum(row_vals.values()) > 0:
            detail_rows.append({
                "Source": "Running (T&M Staffed)",
                "Client / Prospect": p["client_name"],
                "Project / Deal": f"{p['project_code']} — {p['project_name']}",
                "Resource / Model": f"{a['employee_login_id']} ({wk_hrs:.0f}h/wk)",
                **row_vals,
                "Horizon Total": round(sum(row_vals.values()), 2),
            })

    # B. Running Non-T&M Contracts (Monthly Retainer / Fixed Milestone)
    for p in projs:
        bm = p.get("billing_model")
        if bm not in ("Monthly Retainer", "Fixed Milestone"):
            continue
        sd = date.fromisoformat(str(p.get("start_date") or date.today())[:10])
        ed = date.fromisoformat(str(p.get("end_date") or (date.today() + timedelta(days=180)))[:10])
        c_val = float(p.get("contract_value") or 0.0)
        active_w = [w for w in windows if _overlap_weekdays(sd, ed, w[1], w[2]) > 0]
        if not active_w or c_val <= 0:
            continue
        row_vals = {m: 0.0 for m in m_labels}
        for m_lbl, _, _ in active_w:
            rev = round(c_val * (run_real_pct / 100.0), 2) if bm == "Monthly Retainer" else round((c_val / len(active_w)) * (run_real_pct / 100.0), 2)
            monthly_run[m_lbl] += rev
            row_vals[m_lbl] = rev
        detail_rows.append({
            "Source": f"Running ({bm})",
            "Client / Prospect": p["client_name"],
            "Project / Deal": f"{p['project_code']} — {p['project_name']}",
            "Resource / Model": bm,
            **row_vals,
            "Horizon Total": round(sum(row_vals.values()), 2),
        })

    # C. Included Pipeline Deals (win_probability >= cutoff_pct)
    for o in included_opps:
        roles = opp_res_map.get(o["id"], [])
        row_vals = {m: 0.0 for m in m_labels}
        if roles:
            for r in roles:
                sd = date.fromisoformat(str(r["start_date"])[:10])
                ed = date.fromisoformat(str(r["end_date"])[:10])
                hc = float(r.get("headcount") or 1.0)
                wh = float(r.get("weekly_hrs") or 40.0)
                rate = float(r.get("bill_rate") or 0.0)
                for m_lbl, ms, me in windows:
                    wd = _overlap_weekdays(sd, ed, ms, me)
                    rev = round((wd / 5.0) * wh * hc * rate * (pipe_real_pct / 100.0), 2)
                    monthly_pipe[m_lbl] += rev
                    row_vals[m_lbl] += rev
            model_lbl = f"{len(roles)} Proposed Role(s)"
        else:
            # Fallback if Sales hasn't entered resource breakup yet: spread across 3 months from expected start
            sd = date.fromisoformat(str(o.get("expected_start_date") or date.today())[:10])
            ed = sd + timedelta(days=89)
            est = float(o.get("estimated_value") or 0.0)
            active_w = [w for w in windows if _overlap_weekdays(sd, ed, w[1], w[2]) > 0]
            if active_w and est > 0:
                for m_lbl, _, _ in active_w:
                    rev = round((est / len(active_w)) * (pipe_real_pct / 100.0), 2)
                    monthly_pipe[m_lbl] += rev
                    row_vals[m_lbl] += rev
            model_lbl = "Est. Value Fallback (No Roles)"

        if sum(row_vals.values()) > 0:
            detail_rows.append({
                "Source": f"Pipeline ({o['win_probability']}%)",
                "Client / Prospect": o["prospect_name"],
                "Project / Deal": f"{o['deal_code']} — {o['deal_title']}",
                "Resource / Model": model_lbl,
                **row_vals,
                "Horizon Total": round(sum(row_vals.values()), 2),
            })

    tot_run = sum(monthly_run.values())
    tot_pipe = sum(monthly_pipe.values())
    tot_all = tot_run + tot_pipe

    k1, k2, k3, k4 = st.columns(4)
    k1.metric(f"Total {horizon}M Forecast", f"₹{tot_all:,.0f}")
    k2.metric("Running Billable Projects", f"₹{tot_run:,.0f}", f"At {run_real_pct}% realization")
    k3.metric("Included Pipeline Deals", f"₹{tot_pipe:,.0f}", f"{len(included_opps)} deals ≥ {cutoff_pct}%")
    k4.metric("Excluded Pipeline (< Cutoff)", f"{len(excluded_opps)} deals", f"Below {cutoff_pct}% threshold")

    # Monthly Summary Table & Stacked Bar Chart
    summary_rows = []
    for m_lbl in m_labels:
        summary_rows.append({
            "Month": m_lbl,
            "Running Billable (₹)": round(monthly_run[m_lbl], 2),
            "Included Pipeline (₹)": round(monthly_pipe[m_lbl], 2),
            "Total Forecast (₹)": round(monthly_run[m_lbl] + monthly_pipe[m_lbl], 2),
        })
    df_sum = pd.DataFrame(summary_rows)
    st.bar_chart(df_sum.set_index("Month")[["Running Billable (₹)", "Included Pipeline (₹)"]])
    st.dataframe(df_sum, use_container_width=True, hide_index=True)

    st.markdown("#### 📋 Project & Pipeline Line-Item Breakdown")
    if detail_rows:
        df_det = pd.DataFrame(detail_rows)
        st.dataframe(df_det, use_container_width=True, hide_index=True)
        st.download_button(
            "⬇️ Export Forecast Breakdown (.csv)",
            data=df_det.to_csv(index=False).encode("utf-8"),
            file_name=f"LogicLedger_Revenue_Forecast_{horizon}M.csv",
            mime="text/csv",
        )
    else:
        st.info("No active billable allocations or qualifying pipeline deals in this forecast window.")

    if excluded_opps:
        with st.expander(f"🚫 Excluded Pipeline Deals (Below {cutoff_pct}% Admin Cutoff — {len(excluded_opps)} deals)", expanded=False):
            df_ex = pd.DataFrame([
                {
                    "Deal Code": o["deal_code"],
                    "Prospect": o["prospect_name"],
                    "Deal Title": o["deal_title"],
                    "Stage": o["stage"],
                    "Win Prob %": f"{o['win_probability']}%",
                    "Est. Value": f"{o.get('currency', 'INR')} {float(o.get('estimated_value') or 0):,.0f}",
                }
                for o in excluded_opps
            ])
