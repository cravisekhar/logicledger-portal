from datetime import date, datetime, timezone
import pandas as pd
import streamlit as st
from shared.db import get_supabase
from shared.form_grid import form_row_2col, field_label
from shared.custom_fields import log_audit_event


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
    users = [u for u in (sb.table("ll_users").select("login_id, full_name, role").eq("is_active", True).execute().data or []) if u.get("role") != "client"]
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
    users = [u for u in (sb.table("ll_users").select("login_id, full_name, role").eq("is_active", True).execute().data or []) if u.get("role") != "client"]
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
