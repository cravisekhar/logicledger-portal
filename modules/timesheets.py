import streamlit as st
import pandas as pd
import plotly.express as px
from datetime import date, timedelta, datetime, timezone
from shared.db import get_supabase, ensure_global_allocation


def get_monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def render_employee_timesheet(employee_login_id: str, employee_name: str):
    """Employee Screen: Weekly Timesheet Grid (Draft -> Submit -> Locked on Approval)."""
    sb = get_supabase()
    ensure_global_allocation(employee_login_id)

    st.subheader(f"🗓️ Weekly Timesheet — {employee_name}")

    # Week Selector (Defaults to current week's Monday)
    c1, c2 = st.columns([1, 3])
    with c1:
        picked_date = st.date_input("Select Any Day in Week", value=date.today())
        week_start = get_monday(picked_date)
        week_end = week_start + timedelta(days=6)
    with c2:
        st.markdown("<div style='height: 28px;'></div>", unsafe_allow_html=True)
        st.info(f"**Active Timesheet Week:** `{week_start.strftime('%d %b %Y')}` (Mon) → `{week_end.strftime('%d %b %Y')}` (Sun)")

    # Fetch or create weekly header
    wk_res = sb.table("ll_timesheets").select("*").eq("employee_login_id", employee_login_id).eq("week_start_date", str(week_start)).execute().data
    if wk_res:
        wk = wk_res[0]
    else:
        wk = sb.table("ll_timesheets").insert({
            "employee_login_id": employee_login_id,
            "week_start_date": str(week_start),
            "status": "Draft"
        }).execute().data[0]

    status = wk["status"]
    is_locked = status in ["Submitted", "Approved"]

    # Status Banner
    if status == "Approved":
        st.success(f"🔒 **APPROVED & LOCKED** — Verified by `{wk.get('reviewed_by')}`. This timesheet is finalized for billing.")
    elif status == "Submitted":
        st.warning("⏳ **SUBMITTED FOR APPROVAL** — Locked while awaiting Project Manager review.")
    elif status == "Rejected":
        st.error(f"↩️ **REJECTED BY PM — ACTION REQUIRED:** {wk.get('pm_remarks', 'Please review and resubmit.')}")
    else:
        st.caption("Status: **Draft** — Add project/task rows below, save your progress anytime, and click Submit at week-end.")

    # Load Employee's Allocated Projects
    allocs = sb.table("ll_allocations").select("*, ll_projects(*)").eq("employee_login_id", employee_login_id).execute().data or []
    valid_projects = [a["ll_projects"] for a in allocs if a.get("ll_projects") and a["ll_projects"].get("status") == "Active"]

    if not valid_projects:
        st.warning("You have no active project allocations yet.")
        return

    proj_map = {f"{p['project_code']} — {p['project_name']}": p for p in valid_projects}

    # Load All Active Tasks (Global + Project-specific)
    all_tasks = sb.table("ll_tasks").select("*").eq("is_active", True).execute().data or []

    # Add New Line Item (Only when Draft or Rejected)
    if not is_locked:
        with st.expander("➕ Add Project / Task Row to This Week", expanded=True):
            r1, r2, r3 = st.columns([2, 2, 1])
            with r1:
                sel_p_label = st.selectbox("Project *", list(proj_map.keys()), key=f"ts_p_{week_start}")
                sel_p = proj_map[sel_p_label]
            with r2:
                if sel_p.get("is_global"):
                    matching_tasks = [t for t in all_tasks if t["project_id"] == sel_p["project_id"]]
                else:
                    matching_tasks = [t for t in all_tasks if t["project_id"] is None or t["project_id"] == sel_p["project_id"]]
                task_map = {f"{t['task_name']} ({'Billable' if t['is_billable'] else 'Non-Billable'})": t for t in matching_tasks}
                sel_t_label = st.selectbox("Task *", list(task_map.keys()) if task_map else ["No Tasks Configured"], key=f"ts_t_{week_start}_{sel_p['project_id']}")
            with r3:
                st.markdown("<div style='height: 28px;'></div>", unsafe_allow_html=True)
                if st.button("Add Row", type="secondary", use_container_width=True) and task_map:
                    sel_t = task_map[sel_t_label]
                    sb.table("ll_timesheet_entries").insert({
                        "week_id": wk["week_id"],
                        "project_id": sel_p["project_id"],
                        "task_id": sel_t["task_id"],
                        "mon_hrs": 0, "tue_hrs": 0, "wed_hrs": 0, "thu_hrs": 0, "fri_hrs": 0, "sat_hrs": 0, "sun_hrs": 0,
                        "work_notes": ""
                    }).execute()
                    st.rerun()

    # Fetch Current Week's Entries
    entries = sb.table("ll_timesheet_entries").select("*, ll_projects(project_code, project_name), ll_tasks(task_name, is_billable)").eq("week_id", wk["week_id"]).order("entry_id").execute().data or []

    if not entries:
        st.info("No rows added for this week yet. Use 'Add Project / Task Row' above to start logging hours.")
        return

    # Build Editable DataFrame
    grid_rows = []
    for e in entries:
        p_info = e.get("ll_projects") or {}
        t_info = e.get("ll_tasks") or {}
        grid_rows.append({
            "entry_id": e["entry_id"],
            "Project": f"{p_info.get('project_code')} — {p_info.get('project_name')}",
            "Task": t_info.get("task_name"),
            "Type": "Billable" if t_info.get("is_billable") else "Non-Billable",
            "Mon": float(e["mon_hrs"]),
            "Tue": float(e["tue_hrs"]),
            "Wed": float(e["wed_hrs"]),
            "Thu": float(e["thu_hrs"]),
            "Fri": float(e["fri_hrs"]),
            "Sat": float(e["sat_hrs"]),
            "Sun": float(e["sun_hrs"]),
            "Notes": e.get("work_notes") or ""
        })

    df_grid = pd.DataFrame(grid_rows)
    df_grid["Total"] = df_grid[["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]].sum(axis=1)

    # KPI Summary Strip
    billable_hrs = df_grid[df_grid["Type"] == "Billable"]["Total"].sum()
    non_bill_hrs = df_grid[df_grid["Type"] != "Billable"]["Total"].sum()
    k1, k2, k3 = st.columns(3)
    k1.metric("Total Week Hours", f"{df_grid['Total'].sum():.1f} hrs")
    k2.metric("Billable Hours", f"{billable_hrs:.1f} hrs")
    k3.metric("Non-Billable / Leave", f"{non_bill_hrs:.1f} hrs")

    edited_df = st.data_editor(
        df_grid.drop(columns=["entry_id"]),
        disabled=["Project", "Task", "Type", "Total"] if not is_locked else True,
        column_config={
            "Mon": st.column_config.NumberColumn(min_value=0.0, max_value=24.0, step=0.5, format="%.1f"),
            "Tue": st.column_config.NumberColumn(min_value=0.0, max_value=24.0, step=0.5, format="%.1f"),
            "Wed": st.column_config.NumberColumn(min_value=0.0, max_value=24.0, step=0.5, format="%.1f"),
            "Thu": st.column_config.NumberColumn(min_value=0.0, max_value=24.0, step=0.5, format="%.1f"),
            "Fri": st.column_config.NumberColumn(min_value=0.0, max_value=24.0, step=0.5, format="%.1f"),
            "Sat": st.column_config.NumberColumn(min_value=0.0, max_value=24.0, step=0.5, format="%.1f"),
            "Sun": st.column_config.NumberColumn(min_value=0.0, max_value=24.0, step=0.5, format="%.1f"),
            "Total": st.column_config.NumberColumn(format="%.1f hrs"),
        },
        use_container_width=True,
        hide_index=True,
        key=f"editor_{wk['week_id']}"
    )

    if not is_locked:
        b1, b2, _ = st.columns([1, 1.2, 2])
        with b1:
            save_btn = st.button("💾 Save Draft", use_container_width=True)
        with b2:
            submit_btn = st.button("🚀 Submit Weekly Timesheet", type="primary", use_container_width=True)

        if save_btn or submit_btn:
            for idx, row in edited_df.iterrows():
                eid = int(df_grid.loc[idx, "entry_id"])
                sb.table("ll_timesheet_entries").update({
                    "mon_hrs": float(row["Mon"]),
                    "tue_hrs": float(row["Tue"]),
                    "wed_hrs": float(row["Wed"]),
                    "thu_hrs": float(row["Thu"]),
                    "fri_hrs": float(row["Fri"]),
                    "sat_hrs": float(row["Sat"]),
                    "sun_hrs": float(row["Sun"]),
                    "work_notes": str(row["Notes"])
                }).eq("entry_id", eid).execute()

            if submit_btn:
                total_logged = edited_df[["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]].sum().sum()
                if total_logged <= 0:
                    st.error("Cannot submit an empty 0-hour timesheet.")
                else:
                    sb.table("ll_timesheets").update({
                        "status": "Submitted",
                        "submitted_at": datetime.now(timezone.utc).isoformat()
                    }).eq("week_id", wk["week_id"]).execute()
                    st.success("Weekly timesheet submitted to Project Manager!")
                    st.rerun()
            else:
                st.success("Draft saved!")
                st.rerun()


def render_pm_approvals(reviewer_login_id: str, user_role: str):
    """PM & Admin Screen: Approve (Lock) or Reject Submitted Weekly Timesheets."""
    sb = get_supabase()
    st.subheader("✅ Weekly Timesheet Approval Queue")

    submitted = sb.table("ll_timesheets").select("*").eq("status", "Submitted").order("week_start_date").execute().data or []
    if not submitted:
        st.success("All caught up! No submitted timesheets waiting for approval.")
        return

    users_map = {u["login_id"]: u["full_name"] for u in (sb.table("ll_users").select("login_id, full_name").execute().data or [])}

    for wk in submitted:
        emp_name = users_map.get(wk["employee_login_id"], wk["employee_login_id"])
        entries = sb.table("ll_timesheet_entries").select("*, ll_projects(project_code, project_name), ll_tasks(task_name, is_billable)").eq("week_id", wk["week_id"]).execute().data or []

        rows = []
        for e in entries:
            p = e.get("ll_projects") or {}
