import streamlit as st
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
from shared.db import get_supabase


def _load_operational_dataset():
    """Fetches and joins tenant-scoped projects, allocations, timesheets, and entries from Supabase."""
    sb = get_supabase()
    tenant_id = st.session_state.get("active_tenant_id") or "TENANT-DEFAULT"
    projects = [p for p in (sb.table("ll_projects").select("*").eq("tenant_id", tenant_id).execute().data or [])]
    proj_ids = {p["project_id"] for p in projects}
    allocs = [a for a in (sb.table("ll_allocations").select("*").execute().data or []) if a.get("project_id") in proj_ids]
    users = sb.table("ll_users").select("login_id, full_name, role, client_name").eq("tenant_id", tenant_id).execute().data or []
    user_ids = {u["login_id"] for u in users}
    timesheets = [w for w in (sb.table("ll_timesheets").select("*").execute().data or []) if w.get("employee_login_id") in user_ids]
    wk_ids = {w["week_id"] for w in timesheets}
    entries = [e for e in (sb.table("ll_timesheet_entries").select("*, ll_tasks(task_name, is_billable)").execute().data or [])
               if e.get("week_id") in wk_ids or e.get("project_id") in proj_ids]


    df_p = pd.DataFrame(projects)
    df_a = pd.DataFrame(allocs)
    df_w = pd.DataFrame(timesheets)
    df_u = pd.DataFrame(users)

    rate_map = {}
    if not df_a.empty:
        for _, a in df_a.iterrows():
            rate_map[(a["project_id"], a["employee_login_id"])] = (
                float(a.get("bill_rate", 0)),
                float(a.get("cost_rate", 0))
            )

    proj_map = {p["project_id"]: p for p in projects}
    wk_map = {w["week_id"]: w for w in timesheets}
    user_map = {u["login_id"]: u["full_name"] for u in users}

    rows = []
    for e in entries:
        w = wk_map.get(e["week_id"], {})
        p = proj_map.get(e["project_id"], {})
        t = e.get("ll_tasks") or {}
        emp_id = w.get("employee_login_id", "")
        tot_hrs = sum([float(e.get(d, 0)) for d in ["mon_hrs", "tue_hrs", "wed_hrs", "thu_hrs", "fri_hrs", "sat_hrs", "sun_hrs"]])
        bill_r, cost_r = rate_map.get((e["project_id"], emp_id), (0.0, 0.0))
        is_bill = bool(t.get("is_billable", False))

        rows.append({
            "project_id": e["project_id"],
            "project_code": p.get("project_code", ""),
            "project_name": p.get("project_name", ""),
            "client_name": p.get("client_name", "Internal"),
            "pm_login_id": p.get("pm_login_id", ""),
            "is_global": bool(p.get("is_global", False)),
            "employee_id": emp_id,
            "employee_name": user_map.get(emp_id, emp_id),
            "task_name": t.get("task_name", ""),
            "is_billable": is_bill,
            "status": w.get("status", "Draft"),
            "week_start": w.get("week_start_date", ""),
            "hours": tot_hrs,
            "earned_revenue": (tot_hrs * bill_r) if is_bill else 0.0,
            "delivery_cost": tot_hrs * cost_r
        })

    df_ledger = pd.DataFrame(rows)
    return df_p, df_a, df_w, df_u, df_ledger


def render_admin_dashboard():
    st.subheader("Executive Command Center — Agency P&L & Operations")
    df_p, df_a, df_w, df_u, df_ledger = _load_operational_dataset()

    client_projs = df_p[df_p["is_global"] == False] if not df_p.empty else pd.DataFrame()
    active_projs = client_projs[client_projs["status"] == "Active"] if not client_projs.empty else pd.DataFrame()
    pending_projs = client_projs[client_projs["status"] == "Pending Approval"] if not client_projs.empty else pd.DataFrame()
    pending_ts = df_w[df_w["status"] == "Submitted"] if not df_w.empty else pd.DataFrame()

    # Action Alert Strip
    if len(pending_projs) > 0 or len(pending_ts) > 0:
        st.warning(f"Action Required: **{len(pending_projs)} Project Request(s)** awaiting Commercial Approval  |  **{len(pending_ts)} Weekly Timesheet(s)** awaiting Approval & Lock.")

    # Financial Calculations (Approved + Submitted Earned Metrics)
    approved_df = df_ledger[df_ledger["status"] == "Approved"] if not df_ledger.empty else pd.DataFrame()
    unique_clients = active_projs["client_name"].nunique() if not active_projs.empty else 0
    total_contract_val = active_projs["contract_value"].astype(float).sum() if not active_projs.empty else 0.0
    earned_rev = approved_df["earned_revenue"].sum() if not approved_df.empty else 0.0
    total_cost = approved_df["delivery_cost"].sum() if not approved_df.empty else 0.0
    gross_profit = earned_rev - total_cost
    margin_pct = (gross_profit / earned_rev * 100) if earned_rev > 0 else 0.0

    k1, k2, k3, k4, k5 = st.columns(5)
    k1.metric("Active Clients", f"{unique_clients}")
    k2.metric("Active Contract Book", f"₹{total_contract_val:,.0f}")
    k3.metric("Approved Earned Revenue", f"₹{earned_rev:,.0f}")
    k4.metric("Delivery Cost (Payroll)", f"₹{total_cost:,.0f}")
    k5.metric("Gross Margin", f"₹{gross_profit:,.0f}", delta=f"{margin_pct:.1f}% Margin")

    st.markdown("---")
    if approved_df.empty:
        st.info("Charts will populate automatically as soon as weekly timesheets are approved and locked.")
        return

    c1, c2 = st.columns([1.5, 1])
    with c1:
        client_fin = approved_df[approved_df["is_global"] == False].groupby("client_name", as_index=False)[["earned_revenue", "delivery_cost"]].sum()
        if not client_fin.empty:
            fig_fin = go.Figure(data=[
                go.Bar(name="Earned Revenue", x=client_fin["client_name"], y=client_fin["earned_revenue"], marker_color="#10B981"),
                go.Bar(name="Delivery Cost", x=client_fin["client_name"], y=client_fin["delivery_cost"], marker_color="#0F172A")
            ])
            fig_fin.update_layout(barmode="group", title="Revenue vs. Delivery Cost by Client", height=350, margin=dict(l=10, r=10, t=40, b=10))
            st.plotly_chart(fig_fin, use_container_width=True)

    with c2:
        approved_df["Category"] = approved_df["is_billable"].apply(lambda x: "Billable Client Work" if x else "Non-Billable / Leave / Ops")
        fig_donut = px.pie(
            approved_df.groupby("Category", as_index=False)["hours"].sum(),
            names="Category", values="hours", hole=0.55,
            title="Agency Hours Mix (Billable vs. Internal)",
            color_discrete_map={"Billable Client Work": "#10B981", "Non-Billable / Leave / Ops": "#94A3B8"}
        )
        fig_donut.update_layout(height=350, margin=dict(l=10, r=10, t=40, b=10))
        st.plotly_chart(fig_donut, use_container_width=True)
def render_pm_dashboard(pm_login_id: str):
    st.subheader("Project Manager Workspace — Delivery & Cap Burn Overview")
    df_p, df_a, df_w, df_u, df_ledger = _load_operational_dataset()

    my_projs = df_p[(df_p["pm_login_id"] == pm_login_id) & (df_p["is_global"] == False)] if not df_p.empty else pd.DataFrame()
    if my_projs.empty:
        st.info("You don't have any projects assigned yet. Use 'Raise Project Request' to initiate your first project.")
        return

    my_pids = set(my_projs["project_id"].tolist())
    my_ledger = df_ledger[df_ledger["project_id"].isin(my_pids)] if not df_ledger.empty else pd.DataFrame()
    active_cnt = len(my_projs[my_projs["status"] == "Active"])
    total_cap = my_projs[my_projs["status"] == "Active"]["cap_hours"].astype(float).sum()
    logged_hrs = my_ledger[my_ledger["status"].isin(["Approved", "Submitted"])]["hours"].sum() if not my_ledger.empty else 0.0
    pending_reviews = len(df_w[df_w["status"] == "Submitted"]) if not df_w.empty else 0
    cap_pct = (logged_hrs / total_cap * 100) if total_cap > 0 else 0.0

    k1, k2, k3, k4 = st.columns(4)
    k1.metric("My Active Projects", f"{active_cnt}")
    k2.metric("Hours Burned vs. Cap", f"{logged_hrs:,.1f} / {total_cap:,.0f} hrs")
    k3.metric("Overall Cap Utilization", f"{cap_pct:.1f}%")
    k4.metric("Timesheets to Approve", f"{pending_reviews}")

    st.markdown("---")
    st.markdown("### Project SOW Cap Burn-Rate Health")
    for _, p in my_projs.iterrows():
        p_hrs = my_ledger[(my_ledger["project_id"] == p["project_id"]) & (my_ledger["status"].isin(["Approved", "Submitted"]))]["hours"].sum() if not my_ledger.empty else 0.0
        cap = float(p.get("cap_hours", 0))
        ratio = min(p_hrs / cap, 1.0) if cap > 0 else 0.0
        c1, c2 = st.columns([2, 3])
        with c1:
            st.markdown(f"**{p['project_code']} — {p['project_name']}** (`{p['status']}`)")
            st.caption(f"Client: {p['client_name']} | Burned: {p_hrs:.1f} / {cap:.0f} hrs")
        with c2:
            st.progress(ratio)

    if not my_ledger.empty:
        st.markdown("---")
        fig_team = px.bar(
            my_ledger.groupby(["employee_name", "status"], as_index=False)["hours"].sum(),
            x="employee_name", y="hours", color="status",
            title="Team Hours Logged Across My Projects",
            color_discrete_map={"Approved": "#10B981", "Submitted": "#F59E0B", "Draft": "#94A3B8", "Rejected": "#EF4444"}
        )
        fig_team.update_layout(height=340, margin=dict(l=10, r=10, t=40, b=10))
        st.plotly_chart(fig_team, use_container_width=True)


def render_client_overview(client_name: str):
    st.subheader(f"Executive Account Summary — {client_name}")
    df_p, _, _, _, df_ledger = _load_operational_dataset()

    c_projs = df_p[df_p["client_name"].astype(str).str.strip().str.lower() == client_name.strip().lower()] if not df_p.empty else pd.DataFrame()
    c_ledger = df_ledger[(df_ledger["client_name"].astype(str).str.strip().str.lower() == client_name.strip().lower()) & (df_ledger["status"] == "Approved")] if not df_ledger.empty else pd.DataFrame()

    if c_projs.empty and c_ledger.empty:
        st.info("Your live project delivery KPIs will appear here once your first work cycle is approved.")
        return

    active_c_projs = c_projs[c_projs["status"] == "Active"] if not c_projs.empty else pd.DataFrame()
    total_cap = active_c_projs["cap_hours"].astype(float).sum() if not active_c_projs.empty else 0.0
    delivered_hrs = c_ledger["hours"].sum() if not c_ledger.empty else 0.0
    remaining_hrs = max(0.0, total_cap - delivered_hrs)
    verified_spend = c_ledger["earned_revenue"].sum() if not c_ledger.empty else 0.0

    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Active Workstreams / SOWs", f"{len(active_c_projs)}")
    k2.metric("Verified Hours Delivered", f"{delivered_hrs:,.1f} hrs")
    k3.metric("Remaining SOW Cap Balance", f"{remaining_hrs:,.1f} hrs")
    k4.metric("Verified Cycle Spend", f"₹{verified_spend:,.0f}")

    if not c_ledger.empty:
        st.markdown("---")
        c1, c2 = st.columns(2)
        with c1:
            fig_p = px.bar(
                c_ledger.groupby("project_name", as_index=False)["hours"].sum(),
                x="project_name", y="hours", title="Verified Hours by Project",
                color_discrete_sequence=["#10B981"]
            )
            fig_p.update_layout(height=330, margin=dict(l=10, r=10, t=40, b=10))
            st.plotly_chart(fig_p, use_container_width=True)
        with c2:
            fig_t = px.pie(
                c_ledger.groupby("task_name", as_index=False)["hours"].sum(),
                names="task_name", values="hours", hole=0.5, title="Effort Distribution by Deliverable / Task"
            )
            fig_t.update_layout(height=330, margin=dict(l=10, r=10, t=40, b=10))
            st.plotly_chart(fig_t, use_container_width=True)
