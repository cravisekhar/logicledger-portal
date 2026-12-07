import streamlit as st
import pandas as pd
import plotly.express as px
from datetime import date, timedelta, datetime, timezone
from shared.db import get_supabase, ensure_global_allocation
from modules.governance_ops import is_date_in_locked_period


DAY_KEYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
DB_DAY_COLS = ["mon_hrs", "tue_hrs", "wed_hrs", "thu_hrs", "fri_hrs", "sat_hrs", "sun_hrs"]


def get_monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def _parse_bound(val, fallback: date) -> date:
    if not val:
        return fallback
    try:
        return date.fromisoformat(str(val)[:10])
    except Exception:
        return fallback


def _effective_window(proj: dict, alloc: dict | None) -> tuple[date, date]:
    if proj.get("is_global"):
        return date(2000, 1, 1), date(2099, 12, 31)
    p_start = _parse_bound(proj.get("start_date"), date(2000, 1, 1))
    p_end = _parse_bound(proj.get("end_date"), date(2099, 12, 31))
    a_start = _parse_bound((alloc or {}).get("start_date"), p_start)
    a_end = _parse_bound((alloc or {}).get("end_date"), p_end)
    return max(p_start, a_start), min(p_end, a_end)


def render_employee_timesheet(employee_login_id: str, employee_name: str):
    sb = get_supabase()
    ensure_global_allocation(employee_login_id)
    st.subheader(f"Weekly Timesheet — {employee_name}")

    if "ts_selected_date" not in st.session_state:
        st.session_state.ts_selected_date = date.today()

    nav1, nav2, nav3, nav4 = st.columns([1, 1, 1, 2.2])
    if nav1.button("⬅️ Previous Week", use_container_width=True):
        st.session_state.ts_selected_date -= timedelta(days=7)
        st.rerun()
    if nav2.button("Current Week", use_container_width=True):
        st.session_state.ts_selected_date = date.today()
        st.rerun()
    if nav3.button("Next Week ➡️", use_container_width=True):
        st.session_state.ts_selected_date += timedelta(days=7)
        st.rerun()
    picked_date = nav4.date_input("Jump to Date", value=st.session_state.ts_selected_date, label_visibility="collapsed")
    st.session_state.ts_selected_date = picked_date

    week_start = get_monday(picked_date)
    week_end = week_start + timedelta(days=6)
    st.info(f"Active Week: **{week_start.strftime('%d %b %Y')} (Mon)** to **{week_end.strftime('%d %b %Y')} (Sun)**")
    tenant_id = st.session_state.get("active_tenant_id") or "TENANT-DEFAULT"
    is_locked, lock_label = is_date_in_locked_period(sb, tenant_id, week_start)
    if is_locked:
        st.error(f"🔒 **Accounting Period Locked ({lock_label}):** Timesheet additions, edits, and submissions are disabled for this closed month. Contact your Admin for an audit unlock.")
        return


    wk_res = sb.table("ll_timesheets").select("*").eq("employee_login_id", employee_login_id).eq("week_start_date", str(week_start)).execute().data
    wk = wk_res[0] if wk_res else sb.table("ll_timesheets").insert({
        "tenant_id": tenant_id, "employee_login_id": employee_login_id, "week_start_date": str(week_start), "status": "Draft"
    }).execute().data[0]

    allocs = sb.table("ll_allocations").select("*, ll_projects(*)").eq("employee_login_id", employee_login_id).execute().data or []
    alloc_by_pid = {a["project_id"]: a for a in allocs}
    valid_projects = []
    for a in allocs:
        p = a.get("ll_projects")
        if not p or p.get("status") != "Active":
            continue
        w_start, w_end = _effective_window(p, a)
        if w_end >= week_start and w_start <= week_end:
            valid_projects.append(p)

    if not valid_projects:
        st.warning("No active projects fall within this week's date range.")
        return

    proj_map = {f"{p['project_code']} — {p['project_name']}": p for p in valid_projects}
    all_tasks = sb.table("ll_tasks").select("*").eq("is_active", True).execute().data or []

    with st.expander("➕ Add Project / Task Row to This Week", expanded=True):
        r1, r2, r3 = st.columns([2, 2, 1])
        sel_p_label = r1.selectbox("Project *", list(proj_map.keys()), key=f"ts_p_{week_start}")
        sel_p = proj_map[sel_p_label]
        if sel_p.get("is_global"):
            matching_tasks = [t for t in all_tasks if t["project_id"] == sel_p["project_id"]]
        else:
            matching_tasks = [t for t in all_tasks if t["project_id"] is None or t["project_id"] == sel_p["project_id"]]
        task_map = {f"{t['task_name']} ({'Billable' if t['is_billable'] else 'Non-Billable'})": t for t in matching_tasks}
        sel_t_label = r2.selectbox("Task *", list(task_map.keys()) if task_map else ["No Tasks Configured"], key=f"ts_t_{week_start}_{sel_p['project_id']}")
        r3.markdown("<div style='height: 28px;'></div>", unsafe_allow_html=True)
        if r3.button("Add Row", type="secondary", use_container_width=True) and task_map:
            sel_t = task_map[sel_t_label]
            sb.table("ll_timesheet_entries").insert({
                "week_id": wk["week_id"], "project_id": sel_p["project_id"], "task_id": sel_t["task_id"],
                "mon_hrs": 0, "tue_hrs": 0, "wed_hrs": 0, "thu_hrs": 0, "fri_hrs": 0, "sat_hrs": 0, "sun_hrs": 0,
                "work_notes": "", "line_status": "Draft"
            }).execute()
            st.rerun()
    entries = sb.table("ll_timesheet_entries").select(
        "*, ll_projects(project_code, project_name, start_date, end_date, is_global), ll_tasks(task_name, is_billable)"
    ).eq("week_id", wk["week_id"]).order("entry_id").execute().data or []

    if not entries:
        st.info("No rows added for this week yet. Use 'Add Project / Task Row' above to start logging hours.")
        return

    day_dates = [week_start + timedelta(days=i) for i in range(7)]
    day_labels = [f"{DAY_KEYS[i]} {day_dates[i].strftime('%d %b')}" for i in range(7)]

    grid_rows, row_meta = [], []
    for e in entries:
        p_info = e.get("ll_projects") or {}
        t_info = e.get("ll_tasks") or {}
        l_status = e.get("line_status") or ("Approved" if wk["status"] == "Approved" else "Draft")
        w_start, w_end = _effective_window(p_info, alloc_by_pid.get(e["project_id"]))
        valid_txt = "Year-Round" if p_info.get("is_global") else f"{w_start.strftime('%d %b')}–{w_end.strftime('%d %b')}"

        row_dict = {
            "Project": f"{p_info.get('project_code')} — {p_info.get('project_name')}",
            "Task": t_info.get("task_name"),
            "Status": l_status,
            "Valid Dates": valid_txt,
        }
        allowed_flags = []
        for i in range(7):
            in_bounds = (w_start <= day_dates[i] <= w_end)
            allowed_flags.append(in_bounds)
            # Item 5: Force out-of-range days to None so they display blank/locked and cannot be billed
            row_dict[day_labels[i]] = float(e.get(DB_DAY_COLS[i]) or 0.0) if in_bounds else None

        row_dict["Notes"] = e.get("work_notes") or ""
        grid_rows.append(row_dict)
        row_meta.append({
            "entry_id": e["entry_id"],
            "line_status": l_status,
            "allowed_flags": allowed_flags,
            "is_billable": bool(t_info.get("is_billable")),
            "remarks": e.get("line_pm_remarks") or ""
        })

    for m in row_meta:
        if m["line_status"] == "Rejected" and m["remarks"]:
            st.error(f"**Returned by PM:** {m['remarks']}")

    sub_cnt = sum(1 for m in row_meta if m["line_status"] == "Submitted")
    app_cnt = sum(1 for m in row_meta if m["line_status"] == "Approved")
    if sub_cnt > 0:
        st.success(f"📤 **{sub_cnt} row(s) Submitted for PM Approval.** Submitted rows are read-only until reviewed.")
    if app_cnt > 0:
        st.info(f"✅ **{app_cnt} row(s) Approved & Locked** by Project Manager.")

    df_grid = pd.DataFrame(grid_rows)
    df_grid["Total"] = df_grid[day_labels].fillna(0.0).sum(axis=1)
    billable_hrs = sum(df_grid.loc[i, "Total"] for i, m in enumerate(row_meta) if m["is_billable"])
    non_bill_hrs = df_grid["Total"].sum() - billable_hrs

    k1, k2, k3 = st.columns(3)
    k1.metric("Total Week Hours", f"{df_grid['Total'].sum():.1f} hrs")
    k2.metric("Billable Hours", f"{billable_hrs:.1f} hrs")
    k3.metric("Non-Billable / Leave", f"{non_bill_hrs:.1f} hrs")

    st.caption("ℹ️ Cells outside a project's Start/End Date are automatically locked and zeroed on save.")
    col_cfg = {d: st.column_config.NumberColumn(d, min_value=0.0, max_value=24.0, step=0.5, format="%.1f") for d in day_labels}
    edited_df = st.data_editor(
        df_grid,
        column_config=col_cfg,
        disabled=["Project", "Task", "Status", "Valid Dates", "Total"],
        use_container_width=True,
        hide_index=True,
        key=f"editor_{wk['week_id']}"
    )

    has_editable = any(m["line_status"] in ("Draft", "Rejected") for m in row_meta)
    if has_editable:
        b1, b2, _ = st.columns([1, 1.3, 2])
        save_btn = b1.button("💾 Save Draft", use_container_width=True)
        submit_btn = b2.button("🚀 Submit Active Rows for Approval", type="primary", use_container_width=True)

        if save_btn or submit_btn:
            # Item 8: Sanitize None / NaN cells to 0.0 safely
            clean_df = edited_df.copy()
            for d in day_labels:
                clean_df[d] = pd.to_numeric(clean_df[d], errors="coerce").fillna(0.0).clip(lower=0.0, upper=24.0)

            submitted_count = 0
            for idx, row in clean_df.iterrows():
                meta = row_meta[idx]
                if meta["line_status"] not in ("Draft", "Rejected"):
                    continue  # Never overwrite already Submitted or Approved rows

                # Item 5: Zero out any day outside project/allocation start..end dates
                day_vals = [float(row[day_labels[i]]) if meta["allowed_flags"][i] else 0.0 for i in range(7)]
                row_total = sum(day_vals)
                upd = {DB_DAY_COLS[i]: day_vals[i] for i in range(7)}
                upd["work_notes"] = "" if pd.isna(row["Notes"]) else str(row["Notes"]).strip()

                # Item 7: Only rows with > 0 hours are sent to PM; 0-hour rows stay Draft
                if submit_btn and row_total > 0:
                    upd["line_status"] = "Submitted"
                    submitted_count += 1
                else:
                    upd["line_status"] = "Draft"

                sb.table("ll_timesheet_entries").update(upd).eq("entry_id", int(meta["entry_id"])).execute()

            if submit_btn:
                if submitted_count == 0:
                    st.error("No valid hours (> 0 hrs within project dates) found to submit.")
                else:
                    sb.table("ll_timesheets").update({
                        "status": "Submitted", "submitted_at": datetime.now(timezone.utc).isoformat()
                    }).eq("week_id", wk["week_id"]).execute()
                    st.success(f"Submitted {submitted_count} active row(s) to Project Manager! (0-hour rows excluded)")
                    st.rerun()
            else:
                st.success("Draft saved!")
                st.rerun()
def render_pm_approvals(reviewer_login_id: str, user_role: str):
    sb = get_supabase()
    st.subheader("Weekly Timesheet Approval Queue")

    # Item 7: Fetch only submitted entries with > 0 hours scoped to this PM's projects (or all for Admin)
    entries = sb.table("ll_timesheet_entries").select(
        "*, ll_timesheets(*), ll_projects(project_id, project_code, project_name, pm_login_id, is_global), ll_tasks(task_name, is_billable)"
    ).eq("line_status", "Submitted").execute().data or []

    users_map = {u["login_id"]: u["full_name"] for u in (sb.table("ll_users").select("login_id, full_name").execute().data or [])}

    grouped = {}
    for e in entries:
        p = e.get("ll_projects") or {}
        wk = e.get("ll_timesheets") or {}
        tot = sum(float(e.get(d) or 0.0) for d in DB_DAY_COLS)
        if tot <= 0:
            continue
        proj_pm = str(p.get("pm_login_id") or "").strip().lower()
        if user_role != "admin" and not p.get("is_global") and proj_pm and proj_pm != reviewer_login_id.strip().lower():
          continue

        key = (wk.get("week_id"), p.get("project_id"))
        grouped.setdefault(key, {"wk": wk, "proj": p, "items": []})["items"].append((e, tot))

    if not grouped:
        st.success("All caught up! No submitted project timesheets (> 0 hrs) waiting for your approval.")
        return

    for (week_id, project_id), bundle in grouped.items():
        wk, proj, items = bundle["wk"], bundle["proj"], bundle["items"]
        emp_id = wk.get("employee_login_id", "")
        emp_name = users_map.get(emp_id, emp_id)
        wk_start = date.fromisoformat(str(wk["week_start_date"])[:10])
        day_labels = [f"{DAY_KEYS[i]} {(wk_start + timedelta(days=i)).strftime('%d %b')}" for i in range(7)]

        rows, entry_ids = [], []
        for e, tot in items:
            t = e.get("ll_tasks") or {}
            entry_ids.append(e["entry_id"])
            r_dict = {
                "Task": t.get("task_name"),
                "Billable": "Yes" if t.get("is_billable") else "No",
            }
            for i in range(7):
                r_dict[day_labels[i]] = float(e.get(DB_DAY_COLS[i]) or 0.0)
            r_dict["Total"] = tot
            r_dict["Notes"] = e.get("work_notes") or ""
            rows.append(r_dict)

        df_sub = pd.DataFrame(rows)
        tot_hrs = df_sub["Total"].sum()
        bill_hrs = df_sub[df_sub["Billable"] == "Yes"]["Total"].sum()
        p_label = f"{proj.get('project_code')} — {proj.get('project_name')}"

        with st.expander(f"{emp_name} | {p_label} — Week of {wk['week_start_date']} ({tot_hrs:.1f} hrs | {bill_hrs:.1f} billable)", expanded=True):
            st.dataframe(df_sub, use_container_width=True, hide_index=True)
            with st.form(f"review_grp_{week_id}_{project_id}"):
                remarks = st.text_input("PM Remarks (Required if rejecting)", placeholder="e.g., Approved / Please split Wednesday hours.")
                c1, c2 = st.columns(2)
                app_btn = c1.form_submit_button("✅ Approve & Lock Project Rows", type="primary", use_container_width=True)
                rej_btn = c2.form_submit_button("❌ Reject & Return to Employee", use_container_width=True)

                if app_btn or rej_btn:
                    if rej_btn and not remarks.strip():
                        st.error("Please enter remarks explaining why these rows are being returned.")
                    else:
                        new_line_status = "Approved" if app_btn else "Rejected"
                        for eid in entry_ids:
                            sb.table("ll_timesheet_entries").update({
                                "line_status": new_line_status,
                                "line_pm_remarks": remarks.strip() or ("Approved" if app_btn else "")
                            }).eq("entry_id", eid).execute()

                        # Sync parent week status based on remaining entries
                        rem = sb.table("ll_timesheet_entries").select("line_status").eq("week_id", week_id).execute().data or []
                        statuses = {r.get("line_status") for r in rem}
                        wk_status = "Rejected" if "Rejected" in statuses else ("Submitted" if "Submitted" in statuses else "Approved")
                        sb.table("ll_timesheets").update({
                            "status": wk_status, "pm_remarks": remarks.strip() or "Approved",
                            "reviewed_by": reviewer_login_id, "reviewed_at": datetime.now(timezone.utc).isoformat()
                        }).eq("week_id", week_id).execute()
                        st.success(f"{new_line_status} {p_label} for {emp_name}!")
                        st.rerun()


def render_timesheet_reports():
    sb = get_supabase()
    st.subheader("Timesheet & Utilization Intelligence Reports")

    timesheets = sb.table("ll_timesheets").select("*").execute().data or []
    entries = sb.table("ll_timesheet_entries").select("*, ll_projects(project_code, client_name, project_name, currency), ll_tasks(task_name, is_billable)").execute().data or []
    allocs = sb.table("ll_allocations").select("*").execute().data or []
    users_map = {u["login_id"]: u["full_name"] for u in (sb.table("ll_users").select("login_id, full_name").execute().data or [])}

    if not entries:
        st.info("No timesheet entries logged yet.")
        return

    wk_map = {w["week_id"]: w for w in timesheets}
    rate_map = {(a["project_id"], a["employee_login_id"]): float(a["bill_rate"]) for a in allocs}

    flat_rows = []
    for e in entries:
        w = wk_map.get(e["week_id"], {})
        p = e.get("ll_projects") or {}
        t = e.get("ll_tasks") or {}
        tot_hrs = sum(float(e.get(d) or 0.0) for d in DB_DAY_COLS)
        if tot_hrs <= 0:
            continue
        emp_id = w.get("employee_login_id", "")
        rate = rate_map.get((e["project_id"], emp_id), 0.0) if t.get("is_billable") else 0.0
        row_status = e.get("line_status") or w.get("status")

        flat_rows.append({
            "Week_Start": w.get("week_start_date"), "Status": row_status,
            "Employee": users_map.get(emp_id, emp_id), "Client": p.get("client_name"),
            "Project": f"{p.get('project_code')} — {p.get('project_name')}",
            "Task": t.get("task_name"), "Billable": "Billable" if t.get("is_billable") else "Non-Billable",
            "Hours": tot_hrs, "Bill_Rate": rate, "Billable_Amount": tot_hrs * rate,
            "Notes": e.get("work_notes") or ""
        })

    if not flat_rows:
        st.info("No non-zero timesheet entries logged yet.")
        return

    df_rep = pd.DataFrame(flat_rows)
    f1, f2, f3 = st.columns(3)
    status_filter = f1.multiselect("Timesheet Status", ["Approved", "Submitted", "Draft", "Rejected"], default=["Approved", "Submitted"])
    client_filter = f2.multiselect("Client", sorted(df_rep["Client"].dropna().unique()))
    emp_filter = f3.multiselect("Employee", sorted(df_rep["Employee"].dropna().unique()))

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
        fig_proj = px.bar(view.groupby(["Project", "Billable"], as_index=False)["Hours"].sum(),
                          x="Project", y="Hours", color="Billable", title="Hours Breakdown by Project",
                          color_discrete_map={"Billable": "#10B981", "Non-Billable": "#94A3B8"})
        fig_proj.update_layout(height=340, margin=dict(l=10, r=10, t=40, b=10))
        st.plotly_chart(fig_proj, use_container_width=True)
    with c2:
        fig_emp = px.bar(view.groupby(["Employee", "Billable"], as_index=False)["Hours"].sum(),
                         x="Employee", y="Hours", color="Billable", title="Team Utilization (Billable vs. Non-Billable)",
                         color_discrete_map={"Billable": "#0F172A", "Non-Billable": "#F59E0B"})
        fig_emp.update_layout(height=340, margin=dict(l=10, r=10, t=40, b=10))
        st.plotly_chart(fig_emp, use_container_width=True)

    st.dataframe(view, use_container_width=True, hide_index=True)
    st.download_button("Download Filtered Timesheet Report (.csv)", data=view.to_csv(index=False).encode("utf-8"),
                       file_name=f"LogicLedger_Timesheet_Report_{date.today()}.csv", mime="text/csv", type="primary")

def render_external_timesheet_importer():
    from shared.excel_io import render_excel_io_bar

    sb = get_supabase()
    tenant_id = st.session_state.get("active_tenant_id") or "TENANT-DEFAULT"
    st.subheader("📥 External / Client Timesheet Importer (AI-Mapped)")
    st.caption("Upload daily timesheets from Excel, CSV, Jira, Harvest, or Toggl. Approved rows flow directly into Billing & PDF Invoicing.")

    projects = [p for p in (sb.table("ll_projects").select("*").eq("status", "Active").execute().data or [])
                if (p.get("tenant_id") or "TENANT-DEFAULT") == tenant_id]
    code_to_proj = {p["project_code"].upper(): p for p in projects}
    tasks = sb.table("ll_tasks").select("*").eq("is_active", True).execute().data or []

    def _import_external_ts(df_in: pd.DataFrame) -> int:
        count = 0
        for _, r in df_in.iterrows():
            p_code = str(r.get("project_code", "")).strip().upper()
            emp_id = str(r.get("employee_login_id", "")).strip().lower()
            proj = code_to_proj.get(p_code)
            if not proj or not emp_id or emp_id == "nan":
                continue

            hrs = float(pd.to_numeric(r.get("hours", 0), errors="coerce") or 0.0)
            if hrs <= 0:
                continue

            w_date = date.fromisoformat(str(r.get("work_date", date.today()))[:10])
            wk_start = get_monday(w_date)
            day_col = DB_DAY_COLS[w_date.weekday()]

            t_name = str(r.get("task_name", "")).strip()
            matched_t = next((t for t in tasks if t["task_name"].lower() == t_name.lower()
                              and (t["project_id"] is None or t["project_id"] == proj["project_id"])), None)
            if not matched_t:
                matched_t = next((t for t in tasks if t["project_id"] is None or t["project_id"] == proj["project_id"]), None)
            if not matched_t:
                continue

            raw_st = str(r.get("approval_status", "Approved")).strip().title()
            line_st = raw_st if raw_st in ("Draft", "Submitted", "Approved") else "Approved"
            notes = "" if pd.isna(r.get("work_notes")) else str(r.get("work_notes")).strip()

            wk_rows = sb.table("ll_timesheets").select("*").eq("employee_login_id", emp_id).eq("week_start_date", str(wk_start)).execute().data
            wk = wk_rows[0] if wk_rows else sb.table("ll_timesheets").insert({
                "tenant_id": tenant_id, "employee_login_id": emp_id, "week_start_date": str(wk_start), "status": line_st
            }).execute().data[0]

            existing_ent = sb.table("ll_timesheet_entries").select("*").eq("week_id", wk["week_id"]).eq("project_id", proj["project_id"]).eq("task_id", matched_t["task_id"]).is_("invoice_id", "null").execute().data
            if existing_ent:
                ent = existing_ent[0]
                new_hrs = round(float(ent.get(day_col) or 0.0) + hrs, 2)
                merged_notes = f"{ent.get('work_notes') or ''} | {notes}".strip(" |")
                sb.table("ll_timesheet_entries").update({
                    day_col: new_hrs, "work_notes": merged_notes, "line_status": line_st
                }).eq("entry_id", ent["entry_id"]).execute()
            else:
                payload = {
                    "week_id": wk["week_id"], "project_id": proj["project_id"], "task_id": matched_t["task_id"],
                    "mon_hrs": 0, "tue_hrs": 0, "wed_hrs": 0, "thu_hrs": 0, "fri_hrs": 0, "sat_hrs": 0, "sun_hrs": 0,
                    day_col: hrs, "work_notes": notes, "line_status": line_st
                }
                sb.table("ll_timesheet_entries").insert(payload).execute()
            count += 1
        return count

    render_excel_io_bar(
        tab_key="external_timesheets",
        template_columns=["project_code", "employee_login_id", "task_name", "work_date", "hours", "work_notes", "approval_status"],
        sample_row={
            "project_code": "SOW-2026-01", "employee_login_id": "priya.k", "task_name": "Development",
            "work_date": str(date.today()), "hours": 8.0, "work_notes": "Sprint API integration", "approval_status": "Approved"
        },
        export_df=pd.DataFrame(),
        file_prefix="External_Timesheets",
        on_import_callback=_import_external_ts
    )
