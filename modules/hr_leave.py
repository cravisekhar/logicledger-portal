from datetime import date, datetime, timedelta, timezone
import pandas as pd
import streamlit as st
from shared.db import get_supabase, ensure_global_allocation
from shared.custom_fields import render_custom_field_inputs, flatten_custom_columns, log_audit_event
from modules.governance_ops import is_date_in_locked_period
from shared.form_grid import form_row_2col, field_label


def _get_holiday_dates(sb, tenant_id: str, location: str = "All Locations") -> set[date]:
    rows = sb.table("ll_holidays").select("holiday_date, work_location").eq("tenant_id", tenant_id).execute().data or []
    out = set()
    for r in rows:
        if r.get("work_location") in ("All Locations", location, None, ""):
            out.add(date.fromisoformat(str(r["holiday_date"])[:10]))
    return out


def _calculate_working_days(start_d: date, end_d: date, portion: str, holidays: set[date]) -> float:
    if end_d < start_d:
        return 0.0
    if start_d == end_d and portion in ("First Half", "Second Half"):
        return 0.0 if (start_d.weekday() >= 5 or start_d in holidays) else 0.5
    cur = start_d
    days = 0.0
    while cur <= end_d:
        if cur.weekday() < 5 and cur not in holidays:
            days += 1.0
        cur += timedelta(days=1)
    return days


def _sync_approved_leave_to_timesheet(sb, tenant_id: str, leave_row: dict, holidays: set[date]) -> bool:
    """Automatically creates/updates Global Leave timesheet rows (8h full day / 4h half day) upon leave approval."""
    emp_id = leave_row["employee_login_id"]
    start_d = date.fromisoformat(str(leave_row["start_date"])[:10])
    end_d = date.fromisoformat(str(leave_row["end_date"])[:10])
    portion = leave_row.get("day_portion") or "Full Day"

    # Find Global Leave project & task
    g_projs = sb.table("ll_projects").select("project_id, project_name").eq("is_global", True).execute().data or []
    leave_proj = next((p for p in g_projs if "leave" in str(p.get("project_name", "")).lower() or "pto" in str(p.get("project_name", "")).lower()), g_projs[0] if g_projs else None)
    if not leave_proj:
        return False
    pid = leave_proj["project_id"]
    tasks = sb.table("ll_tasks").select("task_id, task_name").eq("project_id", pid).execute().data or []
    if not tasks:
        return False
    tid = tasks[0]["task_id"]
    ensure_global_allocation(emp_id)

    day_cols = ["mon_hrs", "tue_hrs", "wed_hrs", "thu_hrs", "fri_hrs", "sat_hrs", "sun_hrs"]
    hrs_per_day = 4.0 if (start_d == end_d and portion in ("First Half", "Second Half")) else 8.0

    # Group leave dates by week Monday
    week_hours: dict[date, dict[int, float]] = {}
    cur = start_d
    while cur <= end_d:
        if cur.weekday() < 5 and cur not in holidays:
            wk_mon = cur - timedelta(days=cur.weekday())
            week_hours.setdefault(wk_mon, {})[cur.weekday()] = hrs_per_day
        cur += timedelta(days=1)

    for wk_mon, wd_map in week_hours.items():
        wk_res = sb.table("ll_timesheets").select("*").eq("employee_login_id", emp_id).eq("week_start_date", str(wk_mon)).execute().data
        wk = wk_res[0] if wk_res else sb.table("ll_timesheets").insert({
            "tenant_id": tenant_id, "employee_login_id": emp_id, "week_start_date": str(wk_mon), "status": "Approved"
        }).execute().data[0]
        wk_id = wk["week_id"]

        ent_res = sb.table("ll_timesheet_entries").select("*").eq("week_id", wk_id).eq("project_id", pid).eq("task_id", tid).execute().data
        if ent_res:
            ent = ent_res[0]
            upd = {day_cols[wd]: max(float(ent.get(day_cols[wd]) or 0.0), h) for wd, h in wd_map.items()}
            upd["line_status"] = "Approved"
            sb.table("ll_timesheet_entries").update(upd).eq("entry_id", ent["entry_id"]).execute()
        else:
            ins = {
                "week_id": wk_id, "project_id": pid, "task_id": tid,
                "line_status": "Approved", "notes": f"Auto-synced: {leave_row['leave_type']} (#{leave_row['leave_id']})",
            }
            for i, dc in enumerate(day_cols):
                ins[dc] = wd_map.get(i, 0.0)
            sb.table("ll_timesheet_entries").insert(ins).execute()
    return True
def _ensure_employee_balances(sb, tenant_id: str, emp_id: str, year: int) -> list[dict]:
    policies = sb.table("ll_leave_policies").select("*").eq("tenant_id", tenant_id).eq("is_active", True).execute().data or []
    bals = sb.table("ll_leave_balances").select("*").eq("tenant_id", tenant_id).eq("employee_login_id", emp_id).eq("leave_year", year).execute().data or []
    existing_types = {b["leave_type"] for b in bals}
    for p in policies:
        if p["leave_type"] not in existing_types:
            sb.table("ll_leave_balances").insert({
                "tenant_id": tenant_id, "employee_login_id": emp_id, "leave_year": year,
                "leave_type": p["leave_type"], "allocated_days": float(p["annual_quota"]), "used_days": 0.0,
            }).execute()
    return sb.table("ll_leave_balances").select("*").eq("tenant_id", tenant_id).eq("employee_login_id", emp_id).eq("leave_year", year).execute().data or []


def _render_leave_hub(sb, tenant_id: str, current_user: dict, can_approve_leave: bool):
    st.subheader("🏖️ Leave Balances, Requests & Timesheet Auto-Sync")
    emp_id = current_user["login_id"]
    cur_year = date.today().year
    prof_res = sb.table("ll_employee_profiles").select("*").eq("login_id", emp_id).execute().data
    work_loc = prof_res[0].get("work_location", "Hyderabad - India") if prof_res else "Hyderabad - India"
    holidays = _get_holiday_dates(sb, tenant_id, work_loc)

    bals = _ensure_employee_balances(sb, tenant_id, emp_id, cur_year)
    if bals:
        cols = st.columns(min(len(bals), 5))
        for idx, b in enumerate(bals[:5]):
            avail = float(b["allocated_days"]) - float(b["used_days"])
            cols[idx].metric(b["leave_type"], f"{avail:.1f} d", f"Used: {float(b['used_days']):.1f} / {float(b['allocated_days']):.1f}")

    with st.expander("➕ Apply for Leave / Out-of-Office", expanded=True):
        with st.form("apply_leave_form", clear_on_submit=True):
            l_types = [b["leave_type"] for b in bals] or ["Earned Leave (PTO)", "Sick Leave", "Casual Leave", "Loss of Pay (Unpaid)"]
            l1, i1, l2, i2 = form_row_2col()
            field_label(l1, "Leave Type *")
            sel_type = i1.selectbox("Leave Type", l_types, label_visibility="collapsed")
            field_label(l2, "Day Portion *")
            portion = i2.selectbox("Day Portion", ["Full Day", "First Half", "Second Half"], label_visibility="collapsed")

            l3, i3, l4, i4 = form_row_2col()
            field_label(l3, "Start Date *")
            s_dt = i3.date_input("Start Date", value=date.today() + timedelta(days=1), label_visibility="collapsed")
            field_label(l4, "End Date *")
            e_dt = i4.date_input("End Date", value=date.today() + timedelta(days=1), label_visibility="collapsed")

            l5, i5, _, _ = form_row_2col()
            field_label(l5, "Reason / Handover *")
            reason = i5.text_input("Reason", placeholder="e.g., Family travel — Priya K covering standup", label_visibility="collapsed")


            if st.form_submit_button("📤 Submit Leave Request", type="primary"):
                locked, lock_lbl = is_date_in_locked_period(sb, tenant_id, s_dt)
                calc_days = _calculate_working_days(s_dt, e_dt, portion, holidays)
                bal_rec = next((b for b in bals if b["leave_type"] == sel_type), None)
                avail_days = (float(bal_rec["allocated_days"]) - float(bal_rec["used_days"])) if bal_rec else 999.0

                if locked:
                    st.error(f"Cannot apply leave in locked accounting period **{lock_lbl}**.")
                elif e_dt < s_dt:
                    st.error("End Date cannot be earlier than Start Date.")
                elif calc_days <= 0:
                    st.error("Selected dates fall entirely on weekends or public holidays (0 working days).")
                elif "Loss of Pay" not in sel_type and calc_days > avail_days:
                    st.error(f"Insufficient **{sel_type}** balance ({avail_days:.1f} days available vs {calc_days:.1f} requested). Please select **Loss of Pay (Unpaid)**.")
                else:
                    sb.table("ll_leave_requests").insert({
                        "tenant_id": tenant_id, "employee_login_id": emp_id, "leave_type": sel_type,
                        "start_date": str(s_dt), "end_date": str(e_dt), "day_portion": portion,
                        "total_days": calc_days, "reason": reason.strip(), "status": "Pending",
                    }).execute()
                    log_audit_event(tenant_id, emp_id, "HR", "CREATE", sel_type, f"Applied {calc_days}d leave ({s_dt} to {e_dt})")
                    st.success(f"Leave request for **{calc_days:.1f} working day(s)** submitted!")
                    st.rerun()

    # Approval Queue for Managers / HR / Admins
    if can_approve_leave:
        pending = sb.table("ll_leave_requests").select("*").eq("tenant_id", tenant_id).eq("status", "Pending").order("start_date").execute().data or []
        if pending:
            st.markdown("#### ⏳ Pending Leave Approvals (Auto-Syncs to Timesheets on Approval)")
            users_map = {u["login_id"]: u.get("full_name") or u["login_id"] for u in (sb.table("ll_users").select("login_id, full_name").execute().data or [])}
            allocs = sb.table("ll_allocations").select("employee_login_id, allocation_pct, start_date, end_date, ll_projects(project_code, is_global)").execute().data or []
            for lr in pending:
                e_lid = lr["employee_login_id"]
                impacted = [
                    f"{(a.get('ll_projects') or {}).get('project_code')} ({float(a.get('allocation_pct') or 100):.0f}%)"
                    for a in allocs
                    if a["employee_login_id"] == e_lid and not (a.get("ll_projects") or {}).get("is_global")
                    and str(a.get("start_date") or "2000-01-01")[:10] <= str(lr["end_date"])[:10]
                    and str(a.get("end_date") or "2099-12-31")[:10] >= str(lr["start_date"])[:10]
                ]
                with st.container(border=True):
                    st.write(
                        f"**#{lr['leave_id']}** | **{users_map.get(e_lid, e_lid)}** (`{e_lid}`) | **{lr['leave_type']}** | "
                        f"**{lr['start_date']} → {lr['end_date']}** ({lr['day_portion']} — **{float(lr['total_days']):.1f} d**)"
                    )
                    if impacted:
                        st.warning(f"⚠️ **Client SOW Allocation Impact:** Employee is staffed on {', '.join(impacted)} during these dates.")
                    if lr.get("reason"):
                        st.caption(f"Reason: _{lr['reason']}_")
                    c_rem, c_app, c_rej = st.columns([3, 1, 1])
                    rem = c_rem.text_input("Remarks", key=f"lv_rem_{lr['leave_id']}", label_visibility="collapsed", placeholder="Optional manager remarks")
                    if c_app.button("✅ Approve", key=f"lv_app_{lr['leave_id']}", type="primary"):
                        synced = _sync_approved_leave_to_timesheet(sb, tenant_id, lr, holidays)
                        sb.table("ll_leave_requests").update({
                            "status": "Approved", "reviewed_by": emp_id, "reviewer_remarks": rem,
                            "reviewed_at": datetime.now(timezone.utc).isoformat(), "synced_to_timesheet": synced,
                        }).eq("leave_id", lr["leave_id"]).execute()
                        yr = date.fromisoformat(str(lr["start_date"])[:10]).year
                        _ensure_employee_balances(sb, tenant_id, e_lid, yr)
                        b_cur = sb.table("ll_leave_balances").select("*").eq("tenant_id", tenant_id).eq("employee_login_id", e_lid).eq("leave_year", yr).eq("leave_type", lr["leave_type"]).execute().data
                        if b_cur:
                            sb.table("ll_leave_balances").update({"used_days": float(b_cur[0]["used_days"]) + float(lr["total_days"])}).eq("balance_id", b_cur[0]["balance_id"]).execute()
                        log_audit_event(tenant_id, emp_id, "HR", "APPROVE", f"Leave #{lr['leave_id']}", f"Approved {lr['total_days']}d for {e_lid} (TS Synced={synced})")
                        st.success("Leave approved & synced to employee timesheet!")
                        st.rerun()
                    if c_rej.button("❌ Reject", key=f"lv_rej_{lr['leave_id']}"):
                        sb.table("ll_leave_requests").update({
                            "status": "Rejected", "reviewed_by": emp_id, "reviewer_remarks": rem,
                            "reviewed_at": datetime.now(timezone.utc).isoformat(),
                        }).eq("leave_id", lr["leave_id"]).execute()
                        st.rerun()

    my_hist = sb.table("ll_leave_requests").select("*").eq("tenant_id", tenant_id).eq("employee_login_id", emp_id).order("start_date", desc=True).execute().data or []
    if my_hist:
        st.markdown("#### 📋 My Leave History")
        st.dataframe(pd.DataFrame([{
            "ID": r["leave_id"], "Type": r["leave_type"], "From": r["start_date"], "To": r["end_date"],
            "Portion": r["day_portion"], "Days": float(r["total_days"]), "Status": r["status"],
            "TS Auto-Synced": "✅ Yes" if r.get("synced_to_timesheet") else "—", "Remarks": r.get("reviewer_remarks") or "",
        } for r in my_hist]), use_container_width=True, hide_index=True)
def _render_hr_profiles_and_holidays(sb, tenant_id: str, actor_id: str, can_manage_hr: bool):
    t_prof, t_hol = st.tabs(["🪪 Employee HR Profiles", "🗓️ Regional Holiday Calendar"])
    with t_prof:
        st.subheader("🪪 Employee HR & Employment Profiles")
        users = [u for u in (sb.table("ll_users").select("*").eq("is_active", True).execute().data or [])
                 if (u.get("tenant_id") or "TENANT-DEFAULT") == tenant_id and u.get("role") != "client"]
        profs = {p["login_id"]: p for p in (sb.table("ll_employee_profiles").select("*").eq("tenant_id", tenant_id).execute().data or [])}

        if can_manage_hr and users:
            with st.expander("✏️ Edit Employee HR Profile & Custom Fields", expanded=True):
                u_opts = {f"{u.get('full_name') or u['login_id']} ({u['login_id']})": u for u in users}
                sel_u = u_opts[st.selectbox("Select Employee", list(u_opts.keys()), key="hr_prof_sel")]
                cur_p = profs.get(sel_u["login_id"], {})
                with st.form("save_hr_profile_form"):
                    l1, i1, l2, i2 = form_row_2col()
                    field_label(l1, "Employee Code")
                    emp_code = i1.text_input("Employee Code", value=str(cur_p.get("emp_code") or ""), label_visibility="collapsed")
                    field_label(l2, "Designation")
                    desig = i2.text_input("Designation", value=str(cur_p.get("designation") or "Consultant"), label_visibility="collapsed")

                    l3, i3, l4, i4 = form_row_2col()
                    field_label(l3, "Department")
                    dept = i3.text_input("Department", value=str(cur_p.get("department") or "Delivery"), label_visibility="collapsed")
                    field_label(l4, "Employment Type")
                    emp_types = ["Full-Time FTE", "C2C Contractor", "Fixed-Term Intern", "Part-Time"]
                    e_type = i4.selectbox("Employment Type", emp_types, index=emp_types.index(cur_p["employment_type"]) if cur_p.get("employment_type") in emp_types else 0, label_visibility="collapsed")

                    l5, i5, l6, i6 = form_row_2col()
                    field_label(l5, "Work Location")
                    loc = i5.text_input("Work Location", value=str(cur_p.get("work_location") or "Hyderabad - India"), label_visibility="collapsed")
                    field_label(l6, "Probation Status")
                    prob_opts = ["Confirmed", "Probation"]
                    prob = i6.selectbox("Probation Status", prob_opts, index=prob_opts.index(cur_p["probation_status"]) if cur_p.get("probation_status") in prob_opts else 0, label_visibility="collapsed")

                    l7, i7, l8, i8 = form_row_2col()
                    field_label(l7, "Date of Joining")
                    doj = i7.date_input("Date of Joining", value=date.fromisoformat(str(cur_p["date_of_joining"])[:10]) if cur_p.get("date_of_joining") else date.today(), label_visibility="collapsed")
                    field_label(l8, "Emergency Contact")
                    emg = i8.text_input("Emergency Contact", value=str(cur_p.get("emergency_contact") or ""), label_visibility="collapsed")

                    perms_now = st.session_state.get("active_permissions") or {}
                    role_now = (st.session_state.get("auth_user") or {}).get("role", "")
                    can_view_comp = bool(perms_now.get("can_view_compensation")) or role_now == "super_admin"
                    ctc_val = float(cur_p.get("annual_ctc") or 0.0)
                    mult_val = float(cur_p.get("overhead_multiplier") or 1.25)
                    std_hrs = float(cur_p.get("standard_annual_hrs") or 1920.0)
                    c_curr = str(cur_p.get("cost_currency") or "INR")
                    if can_view_comp:
                        st.markdown("##### 🔒 Confidential Compensation & Loaded Cost Rate")
                        sc1, si1, sc2, si2 = form_row_2col()
                        field_label(sc1, "Cost Currency")
                        c_curr = si1.selectbox("Cost Currency", ["INR", "USD", "GBP", "EUR", "AED"], index=["INR", "USD", "GBP", "EUR", "AED"].index(c_curr) if c_curr in ["INR", "USD", "GBP", "EUR", "AED"] else 0, label_visibility="collapsed")
                        field_label(sc2, "Annual CTC")
                        ctc_val = si2.number_input("Annual CTC", min_value=0.0, value=ctc_val, step=50000.0, label_visibility="collapsed")

                        sc3, si3, sc4, si4 = form_row_2col()
                        field_label(sc3, "Overhead Multiplier")
                        mult_val = si3.number_input("Overhead Multiplier", min_value=1.0, max_value=2.5, value=mult_val, step=0.05, label_visibility="collapsed")
                        field_label(sc4, "Annual Capacity Hrs")
                        std_hrs = si4.number_input("Annual Capacity Hrs", min_value=500.0, value=std_hrs, step=40.0, label_visibility="collapsed")

                    loaded_hr = round((ctc_val * mult_val) / std_hrs, 2) if std_hrs > 0 else 0.0
                    if can_view_comp:
                        st.caption(f"💡 Auto-Calculated Loaded Cost Rate: **{c_curr} {loaded_hr:,.2f} / hr** (Automatically synced to Project Allocations & P&L)")


                    
                    cf_vals, missing_cf = render_custom_field_inputs(sb, tenant_id, "employee_profiles", cur_p.get("custom_data"), key_prefix="hr_cf")

                    if st.form_submit_button("Save HR Profile", type="primary"):
                        if missing_cf:
                            st.error(f"Missing required custom fields: {', '.join(missing_cf)}")
                        else:
                            sb.table("ll_employee_profiles").upsert({
                                "login_id": sel_u["login_id"], "tenant_id": tenant_id,
                                "emp_code": emp_code.strip(), "designation": desig.strip(), "department": dept.strip(),
                                "employment_type": e_type, "work_location": loc.strip(),
                                "date_of_joining": str(doj), "probation_status": prob,
                                "emergency_contact": emg.strip(),
                                "cost_currency": c_curr, "annual_ctc": ctc_val,
                                "overhead_multiplier": mult_val, "standard_annual_hrs": std_hrs,
                                "loaded_hourly_cost": loaded_hr,
                                "custom_data": cf_vals,
                                "updated_at": datetime.now(timezone.utc).isoformat(),
                            }).execute()

                            log_audit_event(tenant_id, actor_id, "HR", "UPDATE", sel_u["login_id"], "Updated Employee HR Profile")
                            st.success("Employee HR profile saved!")
                            st.rerun()

        raw_rows, disp_rows = [], []
        for u in users:
            p = profs.get(u["login_id"], {})
            raw_rows.append(p)
            disp_rows.append({
                "Emp Code": p.get("emp_code") or "—", "Name": u.get("full_name") or u["login_id"],
                "Login ID": u["login_id"], "Designation": p.get("designation") or "Consultant",
                "Department": p.get("department") or "Delivery", "Type": p.get("employment_type") or "Full-Time FTE",
                "Location": p.get("work_location") or "Hyderabad - India", "Status": p.get("probation_status") or "Confirmed",
                "DOJ": str(p.get("date_of_joining") or "—")[:10],
            })
        if disp_rows:
            disp_rows = flatten_custom_columns(sb, tenant_id, "employee_profiles", raw_rows, disp_rows)
            st.dataframe(pd.DataFrame(disp_rows), use_container_width=True, hide_index=True)

    with t_hol:
        st.subheader("🗓️ Organization & Regional Holiday Calendar")
        if can_manage_hr:
            with st.form("add_holiday_form", clear_on_submit=True):
                l1, i1, l2, i2 = form_row_2col()
                field_label(l1, "Holiday Date *")
                h_dt = i1.date_input("Holiday Date", label_visibility="collapsed")
                field_label(l2, "Holiday Name *")
                h_nm = i2.text_input("Holiday Name", placeholder="e.g., Sankranti / Republic Day / Diwali", label_visibility="collapsed")

                l3, i3, _, _ = form_row_2col()
                field_label(l3, "Work Location")
                h_loc = i3.text_input("Work Location", value="All Locations", label_visibility="collapsed")

                if st.form_submit_button("➕ Add Holiday", type="primary") and h_nm.strip():
                    sb.table("ll_holidays").upsert({
                        "tenant_id": tenant_id, "holiday_date": str(h_dt),
                        "holiday_name": h_nm.strip(), "work_location": h_loc.strip() or "All Locations",
                    }, on_conflict="tenant_id,holiday_date,work_location").execute()
                    st.success("Holiday added!")
                    st.rerun()
        hols = sb.table("ll_holidays").select("*").eq("tenant_id", tenant_id).order("holiday_date").execute().data or []
        if hols:
            st.dataframe(pd.DataFrame([{
                "Date": h["holiday_date"], "Holiday": h["holiday_name"], "Location": h["work_location"]
            } for h in hols]), use_container_width=True, hide_index=True)


def render_hr_module(current_user: dict, tenant_id: str, perms: dict):
    """Main entry point for HR & Leave Management sidebar module."""
    sb = get_supabase()
    role = current_user.get("role", "")
    can_manage_hr = bool(perms.get("can_manage_hr")) or role in ("super_admin", "hr_manager")
    can_approve_lv = can_manage_hr or bool(perms.get("can_approve_timesheets")) or role in ("admin", "pm")

    t1, t2 = st.tabs(["🏖️ Leave Management & Approvals", "🪪 HR Directory & Holidays"])
    with t1:
        _render_leave_hub(sb, tenant_id, current_user, can_approve_lv)
    with t2:
        _render_hr_profiles_and_holidays(sb, tenant_id, current_user["login_id"], can_manage_hr)


def render_hr_reports_only(tenant_id: str):
    """Role-gated HR Reports tab (visible only to HR Manager & Super Admin via can_view_hr_reports)."""
    sb = get_supabase()
    st.subheader("📊 HR Leave Balances, Out-of-Office (OOO) & Payroll LOP Report")
    yr = st.number_input("Leave Year", min_value=2024, max_value=2035, value=date.today().year, step=1, key="hr_rep_yr")
    users = {u["login_id"]: u.get("full_name") or u["login_id"] for u in (sb.table("ll_users").select("login_id, full_name").execute().data or [])}
    bals = sb.table("ll_leave_balances").select("*").eq("tenant_id", tenant_id).eq("leave_year", int(yr)).execute().data or []
    reqs = sb.table("ll_leave_requests").select("*").eq("tenant_id", tenant_id).eq("status", "Approved").order("start_date", desc=True).execute().data or []

    if bals:
        st.markdown("#### 📒 Employee Leave Balance Ledger")
        df_b = pd.DataFrame([{
            "Employee": users.get(b["employee_login_id"], b["employee_login_id"]),
            "Login ID": b["employee_login_id"], "Leave Type": b["leave_type"],
            "Allocated": float(b["allocated_days"]), "Consumed": float(b["used_days"]),
            "Available Balance": float(b["allocated_days"]) - float(b["used_days"]),
        } for b in bals])
        st.dataframe(df_b, use_container_width=True, hide_index=True)
        st.download_button("Export Leave Balances (.csv)", df_b.to_csv(index=False).encode("utf-8"), f"HR_Leave_Balances_{yr}.csv", "text/csv")

    if reqs:
        st.markdown("#### 🗓️ Approved Out-of-Office (OOO) & LOP Log")
        df_r = pd.DataFrame([{
            "Leave ID": r["leave_id"], "Employee": users.get(r["employee_login_id"], r["employee_login_id"]),
            "Leave Type": r["leave_type"], "Start": r["start_date"], "End": r["end_date"],
            "Days": float(r["total_days"]), "Payroll Flag": "Unpaid (LOP)" if "Loss of Pay" in r["leave_type"] else "Paid Leave",
            "Approved By": r.get("reviewed_by") or "—",
        } for r in reqs])
        st.dataframe(df_r, use_container_width=True, hide_index=True)
        st.download_button("Export Approved Leave & LOP (.csv)", df_r.to_csv(index=False).encode("utf-8"), f"HR_Approved_Leaves_{yr}.csv", "text/csv")
