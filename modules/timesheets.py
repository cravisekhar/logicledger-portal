import streamlit as st
import pandas as pd
import plotly.express as px
from datetime import date, timedelta, datetime, timezone
from shared.db import get_supabase, ensure_global_allocation


def get_monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def render_employee_timesheet(employee_login_id: str, employee_name: str):
    sb = get_supabase()
    ensure_global_allocation(employee_login_id)
    st.subheader(f"Weekly Timesheet — {employee_name}")

    c1, c2 = st.columns([1, 3])
    with c1:
        picked_date = st.date_input("Select Any Day in Week", value=date.today())
        week_start = get_monday(picked_date)
        week_end = week_start + timedelta(days=6)
    with c2:
        st.markdown("<div style='height: 28px;'></div>", unsafe_allow_html=True)
        st.info(f"Active Week: {week_start.strftime('%d %b %Y')} (Mon) to {week_end.strftime('%d %b %Y')} (Sun)")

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

    if status == "Approved":
        st.success(f"APPROVED & LOCKED — Verified by {wk.get('reviewed_by')}. Finalized for billing.")
    elif status == "Submitted":
        st.warning("SUBMITTED FOR APPROVAL — Locked while awaiting Project Manager review.")
    elif status == "Rejected":
        st.error(f"REJECTED BY PM — ACTION REQUIRED: {wk.get('pm_remarks', 'Please review and resubmit.')}")
    else:
        st.caption("Status: Draft — Add project/task rows below, save anytime, and click Submit at week-end.")

    allocs = sb.table("ll_allocations").select("*, ll_projects(*)").eq("employee_login_id", employee_login_id).execute().data or []
    valid_projects = [a["ll_projects"] for a in allocs if a.get("ll_projects") and a["ll_projects"].get("status") == "Active"]

    if not valid_projects:
        st.warning("You have no active project allocations yet.")
        return

    proj_map = {f"{p['project_code']} — {p['project_name']}": p for p in valid_projects}
    all_tasks = sb.table("ll_tasks").select("*").eq("is_active", True).execute().data or []

    if not is_locked:
        with st.expander("Add Project / Task Row to This Week", expanded=True):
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

    entries = sb.table("ll_timesheet_entries").select("*, ll_projects(project_code, project_name), ll_tasks(task_name, is_billable)").eq("week_id", wk["week_id"]).order("entry_id").execute().data or []
    if not entries:
        st.info("No rows added for this week yet. Use 'Add Project / Task Row' above to start logging hours.")
        return

    day_keys = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    db_day_cols = ["mon_hrs", "tue_hrs", "wed_hrs", "thu_hrs", "fri_hrs", "sat_hrs", "sun_hrs"]
    day_labels = [f"{day_keys[i]} {(week_start + timedelta(days=i)).strftime('%d %b')}" for i in range(7)]

    grid_rows = []
    for e in entries:
        p_info = e.get("ll_projects") or {}
        t_info = e.get("ll_tasks") or {}
        row_dict = {
            "entry_id": e["entry_id"],
            "Project": f"{p_info.get('project_code')} — {p_info.get('project_name')}",
            "Task": t_info.get("task_name"),
            "Type": "Billable" if t_info.get("is_billable") else "Non-Billable",
        }
        for i in range(7):
            row_dict[day_labels[i]] = float(e[db_day_cols[i]])
        row_dict["Notes"] = e.get("work_notes") or ""
        grid_rows.append(row_dict)

    df_grid = pd.DataFrame(grid_rows)
    df_grid["Total"] = df_grid[day_labels].sum(axis=1)

    billable_hrs = df_grid[df_grid["Type"] == "Billable"]["Total"].sum()
    non_bill_hrs = df_grid[df_grid["Type"] != "Billable"]["Total"].sum()
    k1, k2, k3 = st.columns(3)
    k1.metric("Total Week Hours", f"{df_grid['Total'].sum():.1f} hrs")
    k2.metric("Billable Hours", f"{billable_hrs:.1f} hrs")
    k3.metric("Non-Billable / Leave", f"{non_bill_hrs:.1f} hrs")

    edited_df = st.data_editor(
        df_grid.drop(columns=["entry_id"]),
        disabled=["Project", "Task", "Type", "Total"] if not is_locked else True,
        use_container_width=True,
        hide_index=True,
        key=f"editor_{wk['week_id']}"
    )

    if not is_locked:
        b1, b2, _ = st.columns([1, 1.2, 2])
        with b1:
            save_btn = st.button("Save Draft", use_container_width=True)
        with b2:
            submit_btn = st.button("Submit Weekly Timesheet", type="primary", use_container_width=True)

        if save_btn or submit_btn:
            for idx, row in edited_df.iterrows():
                eid = int(df_grid.loc[idx, "entry_id"])
                update_payload = {db_day_cols[i]: float(row[day_labels[i]]) for i in range(7)}
                update_payload["work_notes"] = str(row["Notes"])
                sb.table("ll_timesheet_entries").update(update_payload).eq("entry_id", eid).execute()

            if submit_btn:
                total_logged = edited_df[day_labels].sum().sum()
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
    sb = get_supabase()
    st.subheader("Weekly Timesheet Approval Queue")

    submitted = sb.table("ll_timesheets").select("*").eq("status", "Submitted").order("week_start_date").execute().data or []
    if not submitted:
        st.success("All caught up! No submitted timesheets waiting for approval.")
        return

    users_map = {u["login_id"]: u["full_name"] for u in (sb.table("ll_users").select("login_id, full_name").execute().data or [])}

    for wk in submitted:
        emp_name = users_map.get(wk["employee_login_id"], wk["employee_login_id"])
        entries = sb.table("ll_timesheet_entries").select("*, ll_projects(project_code, project_name), ll_tasks(task_name, is_billable)").eq("week_id", wk["week_id"]).execute().data or []

        wk_start = date.fromisoformat(str(wk["week_start_date"])[:10])
        day_keys = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
        db_day_cols = ["mon_hrs", "tue_hrs", "wed_hrs", "thu_hrs", "fri_hrs", "sat_hrs", "sun_hrs"]
        day_labels = [f"{day_keys[i]} {(wk_start + timedelta(days=i)).strftime('%d %b')}" for i in range(7)]

        rows = []
        for e in entries:
            p = e.get("ll_projects") or {}
            t = e.get("ll_tasks") or {}
            tot = sum([float(e[d]) for d in db_day_cols])
            r_dict = {
                "Project": f"{p.get('project_code')} — {p.get('project_name')}",
                "Task": t.get("task_name"),
                "Billable": "Yes" if t.get("is_billable") else "No",
            }
            for i in range(7):
                r_dict[day_labels[i]] = float(e[db_day_cols[i]])
            r_dict["Total"] = tot
            r_dict["Notes"] = e.get("work_notes") or ""
            rows.append(r_dict)

        df_sub = pd.DataFrame(rows)
        tot_hrs = df_sub["Total"].sum() if not df_sub.empty else 0
        bill_hrs = df_sub[df_sub["Billable"] == "Yes"]["Total"].sum() if not df_sub.empty else 0

        with st.expander(f"{emp_name} — Week of {wk['week_start_date']} ({tot_hrs:.1f} hrs | {bill_hrs:.1f} billable)", expanded=True):
            if not df_sub.empty:
                st.dataframe(df_sub, use_container_width=True, hide_index=True)

            with st.form(f"review_wk_{wk['week_id']}"):
                remarks = st.text_input("PM Remarks (Required if rejecting)", placeholder="e.g., Approved / Please split Wednesday hours.")
                c1, c2 = st.columns(2)
                with c1:
                    app_btn = st.form_submit_button("Approve & Lock Timesheet", type="primary", use_container_width=True)
                with c2:
                    rej_btn = st.form_submit_button("Reject & Send Back to Employee", use_container_width=True)

                if app_btn:
                    sb.table("ll_timesheets").update({
                        "status": "Approved",
                        "pm_remarks": remarks.strip() or "Approved",
                        "reviewed_by": reviewer_login_id,
                        "reviewed_at": datetime.now(timezone.utc).isoformat()
                    }).eq("week_id", wk["week_id"]).execute()
                    st.success(f"Approved & locked {emp_name}'s timesheet!")
                    st.rerun()

                if rej_btn:
                    if not remarks.strip():
                        st.error("Please enter remarks explaining why the timesheet is being returned.")
                    else:
                        sb.table("ll_timesheets").update({
                            "status": "Rejected",
                            "pm_remarks": remarks.strip(),
                            "reviewed_by": reviewer_login_id,
                            "reviewed_at": datetime.now(timezone.utc).isoformat()
                        }).eq("week_id", wk["week_id"]).execute()
                        st.warning(f"Returned {emp_name}'s timesheet for correction.")
                        st.rerun()


def render_timesheet_reports():
    sb = get_supabase()
    st.subheader("Timesheet & Utilization Intelligence Reports")

    timesheets = sb.table("ll_timesheets").select("*").execute().data or []
    entries = sb.table("ll_timesheet_entries").select("*, ll_projects(project_code, client_name, project_name, currency), ll_tasks(task_name, is_billable)").execute().data or []
    allocs = sb.table("ll_allocations").select("*").execute().data or []
    users_map = {u["login_id"]: u["full_name"] for u in (sb.table("ll_users").select("login_id, full_name").execute().data or [])}

    if not entries:
        st.info("No timesheet entries logged yet. Once employees submit hours, live utilization and billing reports will appear here.")
        return

    wk_map = {w["week_id"]: w for w in timesheets}
    rate_map = {(a["project_id"], a["employee_login_id"]): float(a["bill_rate"]) for a in allocs}

    flat_rows = []
    for e in entries:
        w = wk_map.get(e["week_id"], {})
        p = e.get("ll_projects") or {}
        t = e.get("ll_tasks") or {}
        tot_hrs = sum([float(e[d]) for d in ["mon_hrs", "tue_hrs", "wed_hrs", "thu_hrs", "fri_hrs", "sat_hrs", "sun_hrs"]])
        emp_id = w.get("employee_login_id", "")
        rate = rate_map.get((e["project_id"], emp_id), 0.0) if t.get("is_billable") else 0.0

        flat_rows.append({
            "Week_Start": w.get("week_start_date"),
            "Status": w.get("status"),
            "Employee": users_map.get(emp_id, emp_id),
            "Client": p.get("client_name"),
            "Project": f"{p.get('project_code')} — {p.get('project_name')}",
            "Task": t.get("task_name"),
            "Billable": "Billable" if t.get("is_billable") else "Non-Billable",
            "Hours": tot_hrs,
            "Bill_Rate": rate,
            "Billable_Amount": tot_hrs * rate,
            "Notes": e.get("work_notes") or ""
        })

    df_rep = pd.DataFrame(flat_rows)
    f1, f2, f3 = st.columns(3)
    with f1:
        status_filter = st.multiselect("Timesheet Status", ["Approved", "Submitted", "Draft", "Rejected"], default=["Approved", "Submitted"])
    with f2:
        client_filter = st.multiselect("Client", sorted(df_rep["Client"].dropna().unique()))
    with f3:
        emp_filter = st.multiselect("Employee", sorted(df_rep["Employee"].dropna().unique()))

    view = df_rep.copy()
    if status_filter:
        view = view[view["Status"].isin(status_filter)]
    if client_filter:
        view = view[view["Client"].isin(client_filter)]
    if emp_filter:
        view = view[view["Employee"].isin(emp_filter)]

    tot_h = view["Hours"].sum()
    bill_h = view[view["Billable"] == "Billable"]["Hours"].sum()
    util_pct = (bill_h / tot_h * 100) if tot_h > 0 else 0

    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Total Logged Hours", f"{tot_h:,.1f} hrs")
    k2.metric("Approved / Billable Hours", f"{bill_h:,.1f} hrs")
    k3.metric("Billable Utilization %", f"{util_pct:.1f}%")
    k4.metric("Earned Billable Value", f"₹{view['Billable_Amount'].sum():,.0f}")

    c1, c2 = st.columns(2)
    with c1:
        fig_proj = px.bar(
            view.groupby(["Project", "Billable"], as_index=False)["Hours"].sum(),
            x="Project", y="Hours", color="Billable",
            title="Hours Breakdown by Project",
            color_discrete_map={"Billable": "#10B981", "Non-Billable": "#94A3B8"}
        )
        fig_proj.update_layout(height=340, margin=dict(l=10, r=10, t=40, b=10))
        st.plotly_chart(fig_proj, use_container_width=True)

    with c2:
        fig_emp = px.bar(
            view.groupby(["Employee", "Billable"], as_index=False)["Hours"].sum(),
            x="Employee", y="Hours", color="Billable",
            title="Team Utilization (Billable vs. Non-Billable)",
            color_discrete_map={"Billable": "#0F172A", "Non-Billable": "#F59E0B"}
        )
        fig_emp.update_layout(height=340, margin=dict(l=10, r=10, t=40, b=10))
        st.plotly_chart(fig_emp, use_container_width=True)

    st.dataframe(view, use_container_width=True, hide_index=True)
    st.download_button(
        label="Download Filtered Timesheet Report (.csv)",
        data=view.to_csv(index=False).encode("utf-8"),
        file_name=f"LogicLedger_Timesheet_Report_{date.today()}.csv",
        mime="text/csv",
        type="primary"
    )
