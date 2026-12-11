from datetime import date, datetime, timezone
import pandas as pd
import streamlit as st
from shared.db import get_supabase, create_user, ensure_global_allocation
from shared.form_grid import form_row_2col, field_label
from shared.custom_fields import log_audit_event, render_custom_field_inputs, flatten_custom_columns
from shared.excel_io import render_excel_io_bar
from shared.mailer import send_welcome_credentials


def render_clock_in_widget(tenant_id: str, emp_login_id: str):
    """Web Clock-In / Clock-Out bar for WFH & Client-Site consultants."""
    sb = get_supabase()
    today_str = str(date.today())
    rec_res = sb.table("ll_attendance").select("*").eq("tenant_id", tenant_id).eq("employee_login_id", emp_login_id).eq("work_date", today_str).execute().data
    rec = rec_res[0] if rec_res else None

    with st.container(border=True):
        c1, c2, c3, c4 = st.columns([2.2, 1.5, 1.5, 1.3])
        if not rec:
            c1.markdown(f"**🕒 Today's Attendance ({today_str}):** `Not Clocked In`")
            mode = c2.selectbox("Work Mode", ["Office (Hyderabad)", "Remote / WFH", "Client Site"], label_visibility="collapsed", key="clk_mode_sel")
            c3.write("Shift: `10:00 AM – 7:00 PM`")
            if c4.button("▶️ Clock In", type="primary", use_container_width=True, key="btn_web_clock_in"):
                sb.table("ll_attendance").insert({
                    "tenant_id": tenant_id, "employee_login_id": emp_login_id,
                    "work_date": today_str, "clock_in_at": datetime.now(timezone.utc).isoformat(), "work_mode": mode,
                }).execute()
                st.toast("Clocked in!")
                st.rerun()
        elif not rec.get("clock_out_at"):
            cin_str = str(rec["clock_in_at"])[11:16] + " UTC"
            c1.markdown(f"**🟢 Clocked In:** `{cin_str}` ({rec.get('work_mode', 'Office')})")
            note = c2.text_input("EOD Note", placeholder="Optional daily note...", label_visibility="collapsed", key="clk_out_note")
            c3.write("Status: `Active Shift`")
            if c4.button("⏹️ Clock Out", type="primary", use_container_width=True, key="btn_web_clock_out"):
                cin_dt = datetime.fromisoformat(str(rec["clock_in_at"]).replace("Z", "+00:00"))
                now_dt = datetime.now(timezone.utc)
                hrs = round(max(0.1, (now_dt - cin_dt).total_seconds() / 3600.0), 2)
                sb.table("ll_attendance").update({
                    "clock_out_at": now_dt.isoformat(), "total_hours": hrs, "notes": note.strip()
                }).eq("att_id", rec["att_id"]).execute()
                st.toast(f"Clocked out ({hrs:.2f} hrs logged)!")
                st.rerun()
        else:
            c1.markdown(f"**✅ Shift Completed ({today_str}):** `{float(rec.get('total_hours') or 0):.2f} hrs`")
            c2.write(f"Mode: `{rec.get('work_mode')}`")
            c3.write(f"In: `{str(rec['clock_in_at'])[11:16]}` | Out: `{str(rec['clock_out_at'])[11:16]}`")
            c4.success("Completed")


def _render_biometric_swipe_importer(sb, tenant_id: str, actor_id: str):
    """Ingests eSSL/Hikvision/Matrix biometric swipe CSV logs using First-In / Last-Out pairing."""
    with st.expander("📥 Import Biometric / RFID Swipe Logs (First-In / Last-Out)", expanded=False):
        st.caption("Upload raw biometric machine CSV/Excel with columns: `emp_code` (or `login_id`), `punch_timestamp` (YYYY-MM-DD HH:MM:SS), and optional `device_location`.")
        sample_df = pd.DataFrame([
            {"emp_code": "EMP-1001", "punch_timestamp": f"{date.today()} 09:52:10", "device_location": "Hyderabad Main Turnstile"},
            {"emp_code": "EMP-1001", "punch_timestamp": f"{date.today()} 19:08:44", "device_location": "Hyderabad Exit Gate"},
        ])
        st.download_button("⬇️ Download Biometric Swipe Template (.csv)", sample_df.to_csv(index=False).encode("utf-8"), "Biometric_Swipe_Template.csv", "text/csv")

        up_file = st.file_uploader("Upload Swipe Log (.csv or .xlsx)", type=["csv", "xlsx"], key="bio_swipe_up")
        if up_file is not None and st.button("⚙️ Process & Sync Swipes", type="primary", key="btn_sync_swipes"):
            df_raw = pd.read_csv(up_file) if up_file.name.endswith(".csv") else pd.read_excel(up_file)
            df_raw.columns = [c.strip().lower() for c in df_raw.columns]
            if "punch_timestamp" not in df_raw.columns or not ({"emp_code", "login_id"} & set(df_raw.columns)):
                st.error("File must include `punch_timestamp` and either `emp_code` or `login_id`.")
                return

            profs = sb.table("ll_employee_profiles").select("login_id, emp_code").eq("tenant_id", tenant_id).execute().data or []
            code_to_lid = {str(p["emp_code"]).strip().upper(): p["login_id"] for p in profs if p.get("emp_code")}

            df_raw["ts"] = pd.to_datetime(df_raw["punch_timestamp"], errors="coerce")
            df_raw = df_raw.dropna(subset=["ts"])
            df_raw["w_date"] = df_raw["ts"].dt.date

            def _resolve_lid(row):
                if "login_id" in row and pd.notna(row["login_id"]) and str(row["login_id"]).strip():
                    return str(row["login_id"]).strip().lower()
                ec = str(row.get("emp_code") or "").strip().upper()
                return code_to_lid.get(ec, "")

            df_raw["lid"] = df_raw.apply(_resolve_lid, axis=1)
            df_valid = df_raw[df_raw["lid"] != ""]
            if df_valid.empty:
                st.error("No matching Employee Codes found. Map `Emp Code` in HR Directory first.")
                return

            synced = 0
            for (lid, w_dt), grp in df_valid.groupby(["lid", "w_date"]):
                first_in = grp["ts"].min().to_pydatetime().replace(tzinfo=timezone.utc)
                last_out = grp["ts"].max().to_pydatetime().replace(tzinfo=timezone.utc)
                hrs = round(max(0.0, (last_out - first_in).total_seconds() / 3600.0), 2) if last_out > first_in else 0.0
                loc_str = str(grp["device_location"].iloc[0]) if "device_location" in grp.columns else "Biometric Device"
                sb.table("ll_attendance").upsert({
                    "tenant_id": tenant_id, "employee_login_id": lid, "work_date": str(w_dt),
                    "clock_in_at": first_in.isoformat(),
                    "clock_out_at": last_out.isoformat() if last_out > first_in else None,
                    "work_mode": f"Biometric ({loc_str})", "total_hours": hrs,
                    "notes": f"Auto-paired {len(grp)} raw punches",
                }, on_conflict="tenant_id,employee_login_id,work_date").execute()
                synced += 1

            log_audit_event(tenant_id, actor_id, "HR", "CREATE", "Biometric Sync", f"Synced {synced} daily attendance records from swipe file")
            st.success(f"Synced **{synced}** daily First-In/Last-Out attendance records!")
            st.rerun()
def render_attendance_and_shifts(current_user: dict, tenant_id: str, can_manage_hr: bool):
    sb = get_supabase()
    emp_id = current_user["login_id"]
    users = [u for u in (sb.table("ll_users").select("login_id, full_name, role").eq("tenant_id", tenant_id).eq("is_active", True).execute().data or []) if u.get("role") != "client"]
    u_map = {u["login_id"]: u.get("full_name") or u["login_id"] for u in users}

    st.subheader("🕒 Hybrid Attendance (Web + Biometric) & Shift Roster")
    render_clock_in_widget(tenant_id, emp_id)
    if can_manage_hr:
        _render_biometric_swipe_importer(sb, tenant_id, emp_id)

    q = sb.table("ll_attendance").select("*").eq("tenant_id", tenant_id).order("work_date", desc=True).limit(200)
    if not can_manage_hr:
        q = q.eq("employee_login_id", emp_id)
    att_rows = q.execute().data or []
    if att_rows:
        st.markdown("#### 📋 Attendance Register")
        st.dataframe(pd.DataFrame([{
            "Date": str(r["work_date"])[:10],
            "Employee": u_map.get(r["employee_login_id"], r["employee_login_id"]),
            "Source / Mode": r.get("work_mode", ""),
            "First In (UTC)": str(r.get("clock_in_at") or "")[11:19],
            "Last Out (UTC)": str(r.get("clock_out_at") or "Active")[11:19] if r.get("clock_out_at") else "Active",
            "Total Hrs": float(r.get("total_hours") or 0),
            "Notes": r.get("notes") or "",
        } for r in att_rows]), use_container_width=True, hide_index=True)

    st.markdown("---")
    st.markdown("#### 📅 Employee Shift Roster")
    if can_manage_hr and users:
        with st.expander("➕ Assign Employee Shift Schedule", expanded=False):
            with st.form("assign_shift_form", clear_on_submit=True):
                u_opts = {f"{u.get('full_name') or u['login_id']} ({u['login_id']})": u["login_id"] for u in users}
                shifts = [
                    "India General (10:00 AM - 7:00 PM IST)",
                    "UK / Europe Overlap (1:30 PM - 10:30 PM IST)",
                    "US East Overlap (6:30 PM - 3:30 AM IST)",
                    "Flexible / Remote Core Hours",
                ]
                l1, i1, l2, i2 = form_row_2col()
                field_label(l1, "Employee *")
                sel_emp = u_opts[i1.selectbox("Employee", list(u_opts.keys()), label_visibility="collapsed")]
                field_label(l2, "Shift Timing *")
                sel_shift = i2.selectbox("Shift Timing", shifts, label_visibility="collapsed")

                l3, i3, l4, i4 = form_row_2col()
                field_label(l3, "Effective From *")
                s_from = i3.date_input("Effective From", value=date.today(), label_visibility="collapsed")
                field_label(l4, "Effective To *")
                s_to = i4.date_input("Effective To", value=date.today(), label_visibility="collapsed")

                l5, i5, _, _ = form_row_2col()
                field_label(l5, "Weekly Off Days")
                wk_off = i5.text_input("Weekly Off", value="Saturday, Sunday", label_visibility="collapsed")

                if st.form_submit_button("💾 Save Shift Roster", type="primary"):
                    sb.table("ll_shift_roster").insert({
                        "tenant_id": tenant_id, "employee_login_id": sel_emp,
                        "shift_name": sel_shift, "effective_from": str(s_from),
                        "effective_to": str(s_to), "weekly_off": wk_off.strip(), "assigned_by": emp_id,
                    }).execute()
                    log_audit_event(tenant_id, emp_id, "HR", "CREATE", sel_emp, f"Assigned shift: {sel_shift}")
                    st.success("Shift schedule assigned!")
                    st.rerun()

    rosters = sb.table("ll_shift_roster").select("*").eq("tenant_id", tenant_id).order("effective_from", desc=True).execute().data or []
    if rosters:
        st.dataframe(pd.DataFrame([{
            "Employee": u_map.get(r["employee_login_id"], r["employee_login_id"]),
            "Shift Schedule": r["shift_name"],
            "From": str(r["effective_from"])[:10],
            "To": str(r["effective_to"])[:10],
            "Weekly Off": r.get("weekly_off", "Saturday, Sunday"),
        } for r in rosters]), use_container_width=True, hide_index=True)


def render_appreciation_wall(current_user: dict, tenant_id: str):
    sb = get_supabase()
    actor_id = current_user["login_id"]
    users = [u for u in (sb.table("ll_users").select("login_id, full_name, role").eq("tenant_id", tenant_id).eq("is_active", True).execute().data or []) if u.get("role") != "client"]
    u_map = {u["login_id"]: u.get("full_name") or u["login_id"] for u in users}

    st.subheader("🏆 Employee Appreciation & Recognition Wall")
    if users:
        with st.expander("🌟 Give Appreciation / Award Badge", expanded=True):
            with st.form("give_kudos_form", clear_on_submit=True):
                u_opts = {f"{u.get('full_name') or u['login_id']} ({u['login_id']})": u["login_id"] for u in users}
                badges = [
                    "🚀 Client Go-Live Hero",
                    "⭐ Client Champion",
                    "💡 Innovation & AI Star",
                    "🤝 Team Pillar & Mentor",
                    "🛡️ Quality & Zero-Defect Award",
                ]
                l1, i1, l2, i2 = form_row_2col()
                field_label(l1, "Recipient *")
                rec_id = u_opts[i1.selectbox("Recipient", list(u_opts.keys()), label_visibility="collapsed")]
                field_label(l2, "Award Badge *")
                badge = i2.selectbox("Award Badge", badges, label_visibility="collapsed")

                l3, i3, l4, i4 = form_row_2col()
                field_label(l3, "Award Date *")
                aw_dt = i3.date_input("Award Date", value=date.today(), label_visibility="collapsed")
                field_label(l4, "Appreciation Note *")
                msg = i4.text_input("Appreciation Note", placeholder="e.g., Delivered zero-downtime cutover ahead of schedule!", label_visibility="collapsed")

                if st.form_submit_button("🎉 Publish Appreciation", type="primary"):
                    if not msg.strip():
                        st.error("Please enter an appreciation message.")
                    else:
                        sb.table("ll_appreciations").insert({
                            "tenant_id": tenant_id, "recipient_login_id": rec_id,
                            "given_by_login_id": actor_id, "badge_title": badge,
                            "award_date": str(aw_dt), "message": msg.strip(),
                        }).execute()
                        log_audit_event(tenant_id, actor_id, "HR", "CREATE", rec_id, f"Awarded {badge}")
                        st.success(f"Appreciation published for **{u_map.get(rec_id, rec_id)}**!")
                        st.rerun()

    kudos = sb.table("ll_appreciations").select("*").eq("tenant_id", tenant_id).order("created_at", desc=True).limit(50).execute().data or []
    for k in kudos:
        with st.container(border=True):
            c1, c2 = st.columns([3, 1])
            c1.markdown(f"#### {k['badge_title']} — **{u_map.get(k['recipient_login_id'], k['recipient_login_id'])}**")
            c2.caption(f"Awarded `{str(k['award_date'])[:10]}` by **{u_map.get(k['given_by_login_id'], k['given_by_login_id'])}**")
            st.write(k["message"])


EMPLOYMENT_TYPES = ["Full-Time FTE", "C2C Contractor", "Fixed-Term Intern", "Part-Time"]


def _render_team_member_fields(sb, tenant_id: str, form_key: str, role_names: list[str], mgr_opts: dict,
                               u_rec: dict, p_rec: dict, is_new: bool, can_view_comp: bool, tenant_curr: str) -> dict:
    """Single field set shared by Create and Edit so both screens capture identical data."""
    l1, i1, l2, i2 = form_row_2col()
    field_label(l1, "Login ID *")
    if is_new:
        login_id = i1.text_input("Login ID", placeholder="e.g., priya.k", label_visibility="collapsed")
    else:
        login_id = u_rec["login_id"]
        i1.text_input("Login ID", value=login_id, disabled=True, label_visibility="collapsed")
    field_label(l2, "Full Name *")
    full_name = i2.text_input("Full Name", value=str(u_rec.get("full_name") or ""), label_visibility="collapsed")

    l3, i3, l4, i4 = form_row_2col()
    field_label(l3, "Official Email *")
    email = i3.text_input("Email", value=str(u_rec.get("email") or ""), placeholder="name@company.com", label_visibility="collapsed")
    field_label(l4, "Role / Group *")
    cur_role = str(u_rec.get("role") or "employee").lower()
    r_opts = role_names if cur_role in role_names else [cur_role] + role_names
    role = i4.selectbox("Role / Group", r_opts, index=r_opts.index(cur_role), label_visibility="collapsed")

    l5, i5, l6, i6 = form_row_2col()
    field_label(l5, "Department")
    dept = i5.text_input("Department", value=str(p_rec.get("department") or "Delivery"), label_visibility="collapsed")
    field_label(l6, "Designation")
    desig = i6.text_input("Designation", value=str(p_rec.get("designation") or "Consultant"), label_visibility="collapsed")

    l7, i7, l8, i8 = form_row_2col()
    field_label(l7, "Reporting Manager")
    m_keys = list(mgr_opts.keys())
    m_idx = next((i for i, k in enumerate(m_keys) if mgr_opts[k] == p_rec.get("manager_login_id")), 0)
    manager = mgr_opts[i7.selectbox("Manager", m_keys, index=m_idx, label_visibility="collapsed")]
    field_label(l8, "Date of Joining")
    doj = i8.date_input("DOJ", value=date.fromisoformat(str(p_rec["date_of_joining"])[:10]) if p_rec.get("date_of_joining") else date.today(), label_visibility="collapsed")

    l9, i9, l10, i10 = form_row_2col()
    field_label(l9, "Work Location")
    loc = i9.text_input("Location", value=str(p_rec.get("work_location") or "Hyderabad - India"), label_visibility="collapsed")
    field_label(l10, "Employment Type")
    cur_et = p_rec.get("employment_type")
    et_opts = EMPLOYMENT_TYPES if (not cur_et or cur_et in EMPLOYMENT_TYPES) else [cur_et] + EMPLOYMENT_TYPES
    e_type = i10.selectbox("Employment Type", et_opts, index=et_opts.index(cur_et) if cur_et in et_opts else 0, label_visibility="collapsed")

    l11, i11, l12, i12 = form_row_2col()
    field_label(l11, "Employee Code")
    emp_code = i11.text_input("Employee Code", value=str(p_rec.get("emp_code") or ""), label_visibility="collapsed")
    field_label(l12, "Probation Status")
    prob_opts = ["Confirmed", "Probation"]
    prob = i12.selectbox("Probation", prob_opts, index=prob_opts.index(p_rec["probation_status"]) if p_rec.get("probation_status") in prob_opts else 0, label_visibility="collapsed")

    l13, i13, l14, i14 = form_row_2col()
    field_label(l13, "Emergency Contact")
    emg = i13.text_input("Emergency Contact", value=str(p_rec.get("emergency_contact") or ""), label_visibility="collapsed")
    field_label(l14, "Timesheet Enabled")
    ts_on = i14.checkbox("Timesheet Enabled", value=bool(u_rec.get("timesheet_enabled", True)))

    l15, i15, l16, i16 = form_row_2col()
    if is_new:
        field_label(l15, "Temporary Password *")
        password = i15.text_input("Temporary Password", type="password", label_visibility="collapsed")
        is_active = True
    else:
        password = ""
        field_label(l15, "Active")
        is_active = i15.checkbox("Active", value=bool(u_rec.get("is_active", True)))
    field_label(l16, "Client Company (If client)")
    client_name = i16.text_input("Client Company", value=str(u_rec.get("client_name") or ""), label_visibility="collapsed")

    ctc_val = float(p_rec.get("annual_ctc") or 0.0)
    mult_val = float(p_rec.get("overhead_multiplier") or 1.25)
    std_hrs = float(p_rec.get("standard_annual_hrs") or 1920.0)
    if can_view_comp:
        st.markdown(f"##### 🔒 Confidential Compensation ({tenant_curr})")
        c1, ci1, c2, ci2 = form_row_2col()
        field_label(c1, f"Annual CTC ({tenant_curr})")
        ctc_val = ci1.number_input("Annual CTC", min_value=0.0, value=ctc_val, step=50000.0, label_visibility="collapsed")
        field_label(c2, "Overhead Multiplier")
        mult_val = ci2.number_input("Overhead Multiplier", min_value=1.0, max_value=2.5, value=mult_val, step=0.05, label_visibility="collapsed")
        c3, ci3, c4, ci4 = form_row_2col()
        field_label(c3, "Annual Capacity Hrs")
        std_hrs = ci3.number_input("Annual Capacity Hrs", min_value=500.0, value=std_hrs, step=40.0, label_visibility="collapsed")
        loaded_preview = round((ctc_val * mult_val) / std_hrs, 2) if std_hrs > 0 else 0.0
        field_label(c4, "Loaded Hourly Cost")
        ci4.text_input("Loaded Hourly Cost", value=f"{tenant_curr} {loaded_preview:,.2f} / hr", disabled=True, label_visibility="collapsed")

    cf_vals, missing_cf = render_custom_field_inputs(sb, tenant_id, "employee_profiles", p_rec.get("custom_data"), key_prefix=f"{form_key}_cf")
    return {
        "login_id": str(login_id).strip().lower(), "full_name": full_name.strip(), "email": email.strip().lower(),
        "role": role, "department": dept.strip(), "designation": desig.strip(), "manager_login_id": manager,
        "date_of_joining": str(doj), "work_location": loc.strip(), "employment_type": e_type,
        "emp_code": emp_code.strip(), "probation_status": prob, "emergency_contact": emg.strip(),
        "timesheet_enabled": ts_on, "password": password.strip(), "is_active": is_active,
        "client_name": client_name.strip(), "annual_ctc": ctc_val, "overhead_multiplier": mult_val,
        "standard_annual_hrs": std_hrs, "custom_data": cf_vals, "missing_cf": missing_cf,
    }


def _save_team_member(sb, tenant_id: str, actor_id: str, vals: dict, role_name_to_id: dict, tenant_curr: str,
                      can_view_comp: bool, p_rec: dict, is_new: bool):
    ts_flag = False if vals["role"] == "client" else vals["timesheet_enabled"]
    if is_new:
        create_user(vals["login_id"], vals["password"], vals["full_name"], vals["role"], vals["client_name"] or None,
                    None, ts_flag, vals["email"], must_reset=True)
    sb.table("ll_users").update({
        "full_name": vals["full_name"], "email": vals["email"] if "@" in vals["email"] else None,
        "role": vals["role"], "role_id": role_name_to_id.get(vals["role"]), "tenant_id": tenant_id,
        "timesheet_enabled": ts_flag, "client_name": vals["client_name"] or None, "is_active": vals["is_active"],
    }).eq("login_id", vals["login_id"]).execute()
    if vals["role"] != "client":
        if can_view_comp:
            ctc, mult, hrs = vals["annual_ctc"], vals["overhead_multiplier"], vals["standard_annual_hrs"]
        else:
            ctc = float(p_rec.get("annual_ctc") or 0.0)
            mult = float(p_rec.get("overhead_multiplier") or 1.25)
            hrs = float(p_rec.get("standard_annual_hrs") or 1920.0)
        sb.table("ll_employee_profiles").upsert({
            "login_id": vals["login_id"], "tenant_id": tenant_id,
            "emp_code": vals["emp_code"], "designation": vals["designation"], "department": vals["department"],
            "manager_login_id": vals["manager_login_id"], "employment_type": vals["employment_type"],
            "work_location": vals["work_location"], "date_of_joining": vals["date_of_joining"],
            "probation_status": vals["probation_status"], "emergency_contact": vals["emergency_contact"],
            "cost_currency": tenant_curr, "annual_ctc": ctc, "overhead_multiplier": mult, "standard_annual_hrs": hrs,
            "loaded_hourly_cost": round((ctc * mult) / hrs, 2) if hrs > 0 else 0.0,
            "custom_data": vals["custom_data"], "updated_at": datetime.now(timezone.utc).isoformat(),
        }, on_conflict="login_id").execute()
    if ts_flag and vals["is_active"]:
        ensure_global_allocation(vals["login_id"])
    log_audit_event(tenant_id, actor_id, "HR", "CREATE" if is_new else "UPDATE", vals["login_id"],
                    f"{'Created' if is_new else 'Updated'} team member via Team Directory")


def render_team_directory(current_user: dict, tenant_id: str, perms: dict):
    """Unified Team Directory: one create/edit screen for ll_users + ll_employee_profiles."""
    sb = get_supabase()
    tenant_id = tenant_id or "TENANT-DEFAULT"
    actor_id = current_user["login_id"]
    role_now = current_user.get("role", "")
    can_manage = bool(perms.get("can_manage_users_roles") or perms.get("can_manage_hr")) or role_now in ("super_admin", "admin", "hr_manager")
    can_view_comp = bool(perms.get("can_view_compensation")) or role_now == "super_admin"

    st.subheader("👥 Team Directory")
    st.caption("Single source for employee accounts, HR profiles and permission groups. New users receive a welcome email with a first-login password reset.")

    t_rec = sb.table("ll_tenants").select("currency").eq("tenant_id", tenant_id).execute().data or []
    tenant_curr = (t_rec[0].get("currency") if t_rec else None) or "INR"

    roles = sb.table("ll_roles").select("role_id, role_name").eq("tenant_id", tenant_id).order("created_at").execute().data or []
    role_name_to_id = {r["role_name"].lower(): r["role_id"] for r in roles}
    role_names = list(role_name_to_id.keys()) or ["employee", "pm", "delivery_manager", "admin", "client"]

    all_users = [
        u for u in (sb.table("ll_users").select("*").order("full_name").execute().data or [])
        if u.get("role") != "super_admin" and (u.get("tenant_id") or "TENANT-DEFAULT") == tenant_id
    ]
    profs = {p["login_id"]: p for p in (sb.table("ll_employee_profiles").select("*").eq("tenant_id", tenant_id).execute().data or [])}
    name_of = {u["login_id"]: u.get("full_name") or u["login_id"] for u in all_users}
    mgr_opts = {"— None —": None}
    mgr_opts.update({f"{name_of[u['login_id']]} ({u['login_id']})": u["login_id"] for u in all_users if u.get("is_active", True) and u.get("role") != "client"})

    f1, f2 = st.columns([1, 2])
    status_f = f1.radio("Status", ["Active", "Inactive", "All"], horizontal=True, key="td_status_f")
    search_f = f2.text_input("Search", placeholder="Search name, login, department, designation…", key="td_search_f").strip().lower()
    shown = [u for u in all_users if status_f == "All" or bool(u.get("is_active", True)) == (status_f == "Active")]

    raw_rows, disp_rows = [], []
    for u in shown:
        p = profs.get(u["login_id"], {})
        row = {
            "Login ID": u["login_id"], "Name": name_of[u["login_id"]], "Email": u.get("email") or "—",
            "Role / Group": u.get("role") or "—", "Department": p.get("department") or "—",
            "Designation": p.get("designation") or "—",
            "Manager": name_of.get(p.get("manager_login_id"), p.get("manager_login_id") or "—"),
            "Location": p.get("work_location") or "—", "Type": p.get("employment_type") or "—",
            "DOJ": str(p.get("date_of_joining") or "—")[:10],
            "Timesheet": "Yes" if u.get("timesheet_enabled", True) else "No",
            "Status": "Active" if u.get("is_active", True) else "Inactive",
            f"Annual CTC ({tenant_curr})": f"{float(p.get('annual_ctc') or 0):,.0f}" if can_view_comp else "••••••",
        }
        if search_f and search_f not in " ".join(str(v) for v in row.values()).lower():
            continue
        raw_rows.append(p)
        disp_rows.append(row)
    if disp_rows:
        disp_rows = flatten_custom_columns(sb, tenant_id, "employee_profiles", raw_rows, disp_rows)
        st.dataframe(pd.DataFrame(disp_rows), use_container_width=True, hide_index=True)
    else:
        st.info("No team members match the current filter.")

    if not can_manage:
        return

    def _bulk_import_users(df_in: pd.DataFrame) -> int:
        cnt = 0
        existing = {u["login_id"] for u in all_users}
        for _, r in df_in.iterrows():
            lid = str(r.get("login_id") or "").strip().lower()
            pwd = str(r.get("password") or "").strip()
            if not lid or lid == "nan" or lid in existing or not pwd or pwd == "nan":
                continue
            r_role = str(r.get("role") or "employee").strip().lower()
            vals = {
                "login_id": lid, "full_name": str(r.get("full_name") or lid).strip(),
                "email": str(r.get("email") or "").strip().lower() if pd.notna(r.get("email")) else "",
                "role": r_role, "department": str(r.get("department") or "Delivery").strip(),
                "designation": str(r.get("designation") or "Consultant").strip(),
                "manager_login_id": (str(r.get("manager_login_id")).strip().lower() or None) if pd.notna(r.get("manager_login_id")) else None,
                "date_of_joining": str(r.get("date_of_joining") or date.today())[:10],
                "work_location": str(r.get("work_location") or "").strip(),
                "employment_type": str(r.get("employment_type") or EMPLOYMENT_TYPES[0]).strip(),
                "emp_code": "", "probation_status": "Confirmed", "emergency_contact": "",
                "timesheet_enabled": str(r.get("timesheet_enabled", "Yes")).strip().lower() in ("yes", "true", "1"),
                "password": pwd, "is_active": True, "client_name": "",
                "annual_ctc": float(r.get("annual_ctc") or 0.0) if pd.notna(r.get("annual_ctc")) else 0.0,
                "overhead_multiplier": float(r.get("overhead_multiplier") or 1.25) if pd.notna(r.get("overhead_multiplier")) else 1.25,
                "standard_annual_hrs": 1920.0, "custom_data": {},
            }
            _save_team_member(sb, tenant_id, actor_id, vals, role_name_to_id, tenant_curr, can_view_comp, {}, True)
            if "@" in vals["email"]:
                send_welcome_credentials(vals["email"], vals["full_name"], lid, pwd, r_role)
            existing.add(lid)
            cnt += 1
        return cnt

    export_rows = [{k: v for k, v in d.items() if not k.startswith("Annual CTC")} for d in disp_rows]
    render_excel_io_bar(
        tab_key="team_directory",
        template_columns=["login_id", "full_name", "email", "role", "department", "designation", "manager_login_id",
                          "date_of_joining", "work_location", "employment_type", "timesheet_enabled", "password",
                          "annual_ctc", "overhead_multiplier"],
        sample_row={"login_id": "priya.k", "full_name": "Priya Kumar", "email": "priya@agency.com", "role": "employee",
                    "department": "Delivery", "designation": "Consultant", "manager_login_id": "", "date_of_joining": str(date.today()),
                    "work_location": "Hyderabad - India", "employment_type": "Full-Time FTE", "timesheet_enabled": "Yes",
                    "password": "TempPass@2026", "annual_ctc": 1200000, "overhead_multiplier": 1.25},
        export_df=pd.DataFrame(export_rows), file_prefix="Team_Directory", on_import_callback=_bulk_import_users,
    )

    t_add, t_edit = st.tabs(["➕ Add Team Member", "✏️ Edit Team Member"])
    with t_add:
        with st.form("td_create_form", clear_on_submit=True):
            vals = _render_team_member_fields(sb, tenant_id, "td_new", role_names, mgr_opts, {}, {}, True, can_view_comp, tenant_curr)
            if st.form_submit_button("Create User & Send Credentials Email", type="primary"):
                if not vals["login_id"] or not vals["full_name"] or not vals["password"] or "@" not in vals["email"]:
                    st.error("Login ID, Full Name, a valid Email and Temporary Password are required.")
                elif sb.table("ll_users").select("login_id").eq("login_id", vals["login_id"]).execute().data:
                    st.error(f"Login ID '{vals['login_id']}' already exists.")
                elif vals["missing_cf"]:
                    st.error(f"Missing required custom fields: {', '.join(vals['missing_cf'])}")
                else:
                    _save_team_member(sb, tenant_id, actor_id, vals, role_name_to_id, tenant_curr, can_view_comp, {}, True)
                    ok, msg = send_welcome_credentials(vals["email"], vals["full_name"], vals["login_id"], vals["password"], vals["role"])
                    if ok:
                        st.success(f"Created '{vals['full_name']}' and emailed credentials to {vals['email']}.")
                    else:
                        st.warning(f"Created '{vals['full_name']}', but the email was not sent ({msg}).")
                    st.rerun()

    with t_edit:
        if not all_users:
            st.info("No team members yet.")
            return
        e_opts = {f"{name_of[u['login_id']]} ({u['login_id']}){'' if u.get('is_active', True) else ' — Inactive'}": u for u in all_users}
        u_rec = e_opts[st.selectbox("Select Team Member", list(e_opts.keys()), key="td_edit_pick")]
        p_rec = profs.get(u_rec["login_id"], {})
        with st.form(f"td_edit_form_{u_rec['login_id']}"):
            vals = _render_team_member_fields(sb, tenant_id, f"td_ed_{u_rec['login_id']}", role_names, mgr_opts, u_rec, p_rec, False, can_view_comp, tenant_curr)
            if st.form_submit_button("💾 Save Team Member", type="primary"):
                if not vals["full_name"]:
                    st.error("Full Name is required.")
                elif vals["manager_login_id"] == vals["login_id"]:
                    st.error("An employee cannot report to themselves.")
                elif vals["missing_cf"]:
                    st.error(f"Missing required custom fields: {', '.join(vals['missing_cf'])}")
                else:
                    _save_team_member(sb, tenant_id, actor_id, vals, role_name_to_id, tenant_curr, can_view_comp, p_rec, False)
                    st.success(f"Updated '{vals['full_name']}'.")
                    st.rerun()
