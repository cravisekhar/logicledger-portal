import streamlit as st
import pandas as pd
from datetime import date
from shared.db import get_supabase, create_user, get_all_users, ensure_global_allocation
from shared.excel_io import render_excel_io_bar
from shared.mailer import send_welcome_credentials


def render_team_management():
    st.subheader("Team & User Directory")
    st.caption("New users automatically receive a welcome email with credentials and a first-login password reset prompt.")

    users = get_all_users()
    df_u = pd.DataFrame(users) if users else pd.DataFrame()

    def import_users_excel(df_in: pd.DataFrame) -> int:
        count = 0
        for _, r in df_in.iterrows():
            lid = str(r["login_id"]).strip().lower()
            if not lid or lid == "nan":
                continue
            r_role = str(r["role"]).strip().lower()
            ts_raw = str(r.get("timesheet_enabled", "Yes")).strip().lower()
            ts_flag = False if r_role == "client" else (ts_raw in ["yes", "true", "1"])
            u_email = str(r["email"]).strip().lower() if pd.notna(r.get("email")) else None
            c_name = str(r["client_name"]).strip() if pd.notna(r.get("client_name")) else None
            l_url = str(r["looker_embed_url"]).strip() if pd.notna(r.get("looker_embed_url")) else None
            temp_pwd = str(r["password"]).strip()
            f_name = str(r["full_name"]).strip()

            create_user(
                login_id=lid,
                password=temp_pwd,
                full_name=f_name,
                role=r_role,
                client_name=c_name,
                looker_url=l_url,
                timesheet_enabled=ts_flag,
                email=u_email,
                must_reset=True
            )
            if u_email and "@" in u_email:
                send_welcome_credentials(u_email, f_name, lid, temp_pwd, r_role)
            count += 1
        return count

    render_excel_io_bar(
        tab_key="team_users",
        template_columns=["login_id", "full_name", "email", "role", "timesheet_enabled", "password", "client_name", "looker_embed_url"],
        sample_row={
            "login_id": "priya.k",
            "full_name": "Priya Kumar",
            "email": "priya@agency.com",
            "role": "employee",
            "timesheet_enabled": "Yes",
            "password": "TempPass@2026",
            "client_name": "",
            "looker_embed_url": ""
        },
        export_df=df_u,
        file_prefix="Team_Users",
        on_import_callback=import_users_excel
    )

    with st.form("add_user_form", clear_on_submit=True):
        c1, c2, c3 = st.columns([1.2, 1.4, 1.5])
        with c1:
            login_id = st.text_input("Login ID *", placeholder="e.g., priya.k")
        with c2:
            full_name = st.text_input("Full Name *", placeholder="e.g., Priya Kumar")
        with c3:
            user_email = st.text_input("Official Email * (For Credentials & Reset)", placeholder="e.g., priya@company.com")

        c4, c5, c6 = st.columns([1.2, 1.2, 1.5])
        with c4:
            role = st.selectbox("Role *", ["employee", "pm", "admin", "client"])
        with c5:
            ts_enabled_choice = st.selectbox("Timesheet Enabled? *", ["Yes", "No"])
        with c6:
            password = st.text_input("Temporary Password *", type="password", placeholder="••••••••")

        c7, c8 = st.columns(2)
        with c7:
            client_name = st.text_input("Client Company Name (Only if Role = client)", placeholder="e.g., Apex Digital")
        with c8:
            looker_url = st.text_input("Looker Studio Embed URL (Only if Role = client)", placeholder="https://google.com...")

        if st.form_submit_button("Create User & Send Credentials Email", type="primary"):
            if not login_id.strip() or not full_name.strip() or not password.strip():
                st.error("Login ID, Full Name, and Temporary Password are required.")
            else:
                ts_bool = False if role == "client" else (ts_enabled_choice == "Yes")
                create_user(login_id, password, full_name, role, client_name, looker_url, ts_bool, user_email, must_reset=True)
                ok, msg = send_welcome_credentials(user_email.strip(), full_name.strip(), login_id.strip().lower(), password.strip(), role)
                if ok:
                    st.success(f"User '{full_name}' created & welcome email sent to {user_email}!")
                else:
                    st.warning(f"User '{full_name}' created, but email was not sent ({msg}). Share credentials manually or check SMTP settings.")
                st.rerun()

    if not df_u.empty:
        cols = [c for c in ["login_id", "full_name", "email", "role", "timesheet_enabled", "must_reset_password", "is_active"] if c in df_u.columns]
        st.dataframe(df_u[cols], use_container_width=True, hide_index=True)



        
def render_tasks_and_allocations(user_role: str, current_login_id: str):
    sb = get_supabase()
    tab_tasks, tab_alloc = st.tabs(["Global & Project Tasks", "Resource Allocation"])

    active_projects = sb.table("ll_projects").select("*").eq("status", "Active").execute().data or []
    code_to_id = {p["project_code"].upper(): p["project_id"] for p in active_projects}

    with tab_tasks:
        st.subheader("Task Master (Global & Project-Level)")
        tasks = sb.table("ll_tasks").select("*, ll_projects(project_code, project_name)").eq("is_active", True).execute().data or []
        task_rows = []
        for t in tasks:
            p_info = t.get("ll_projects")
            task_rows.append({
                "project_code": p_info["project_code"] if p_info else "GLOBAL",
                "Project_Name": p_info["project_name"] if p_info else "All Projects (Global)",
                "task_name": t["task_name"],
                "is_billable": "Yes" if t["is_billable"] else "No"
            })
        df_tasks_export = pd.DataFrame(task_rows)

        def import_tasks_excel(df_in: pd.DataFrame) -> int:
            count = 0
            for _, r in df_in.iterrows():
                t_name = str(r["task_name"]).strip()
                if not t_name or t_name.lower() == "nan":
                    continue
                p_code = str(r.get("project_code", "GLOBAL")).strip().upper()
                pid = None if p_code in ["GLOBAL", "", "NONE", "NAN"] else code_to_id.get(p_code)
                bill_flag = str(r.get("is_billable", "Yes")).strip().lower() in ["yes", "true", "1", "billable"]
                sb.table("ll_tasks").insert({
                    "project_id": pid,
                    "task_name": t_name,
                    "is_billable": bill_flag,
                    "is_active": True
                }).execute()
                count += 1
            return count

        render_excel_io_bar(
            tab_key="tasks_master",
            template_columns=["project_code", "task_name", "is_billable"],
            sample_row={"project_code": "GLOBAL", "task_name": "Backend API Development", "is_billable": "Yes"},
            export_df=df_tasks_export,
            file_prefix="Tasks_Master",
            on_import_callback=import_tasks_excel
        )

        with st.form("create_task_form", clear_on_submit=True):
            t1, t2, t3 = st.columns([2, 2, 1])
            with t1:
                proj_options = {"Global Task (All Projects)": None}
                for p in active_projects:
                    if not p.get("is_global"):
                        proj_options[f"{p['project_code']} — {p['project_name']}"] = p["project_id"]
                selected_scope = st.selectbox("Task Scope", list(proj_options.keys()))
            with t2:
                task_name = st.text_input("Task Name *", placeholder="e.g., Backend API Development, UI Design, UAT")
            with t3:
                is_billable = st.selectbox("Billable?", ["Yes (Billable)", "No (Non-Billable)"])

            if st.form_submit_button("Add Task", type="primary"):
                if not task_name.strip():
                    st.error("Please enter a Task Name.")
                else:
                    sb.table("ll_tasks").insert({
                        "project_id": proj_options[selected_scope],
                        "task_name": task_name.strip(),
                        "is_billable": True if "Yes" in is_billable else False,
                        "is_active": True
                    }).execute()
                    st.success(f"Task '{task_name}' added!")
                    st.rerun()

        if not df_tasks_export.empty:
            st.dataframe(df_tasks_export, use_container_width=True, hide_index=True)

    with tab_alloc:
        st.subheader("Allocate Resources to Active Projects")
        allocs = sb.table("ll_allocations").select("*, ll_projects(project_code, client_name, project_name, currency, is_global)").execute().data or []
        a_rows = []
        for a in allocs:
            p = a.get("ll_projects") or {}
            a_rows.append({
                "project_code": p.get("project_code"),
                "Client": p.get("client_name"),
                "Project": p.get("project_name"),
                "employee_login_id": a["employee_login_id"],
                "bill_rate": a["bill_rate"],
                "cost_rate": a["cost_rate"],
                "weekly_cap_hrs": a["weekly_cap_hrs"],
                "start_date": a.get("start_date"),
                "end_date": a.get("end_date")
            })
        df_alloc_export = pd.DataFrame(a_rows)

        def import_allocs_excel(df_in: pd.DataFrame) -> int:
            count = 0
            for _, r in df_in.iterrows():
                p_code = str(r["project_code"]).strip().upper()
                emp_id = str(r["employee_login_id"]).strip().lower()
                pid = code_to_id.get(p_code)
                if not pid or not emp_id or emp_id == "nan":
                    continue
                sb.table("ll_allocations").upsert({
                    "project_id": pid,
                    "employee_login_id": emp_id,
                    "bill_rate": float(r.get("bill_rate", 0)),
                    "cost_rate": float(r.get("cost_rate", 0)),
                    "weekly_cap_hrs": float(r.get("weekly_cap_hrs", 40.0)),
                    "start_date": str(r["start_date"])[:10] if pd.notna(r.get("start_date")) else None,
                    "end_date": str(r["end_date"])[:10] if pd.notna(r.get("end_date")) else None
                }, on_conflict="project_id,employee_login_id").execute()
                ensure_global_allocation(emp_id)
                count += 1
            return count

        render_excel_io_bar(
            tab_key="resource_allocs",
            template_columns=["project_code", "employee_login_id", "bill_rate", "cost_rate", "weekly_cap_hrs", "start_date", "end_date"],
            sample_row={
                "project_code": "SOW-2026-01",
                "employee_login_id": "priya.k",
                "bill_rate": 2500,
                "cost_rate": 1200,
                "weekly_cap_hrs": 40,
                "start_date": "2026-04-01",
                "end_date": "2026-06-30"
            },
            export_df=df_alloc_export,
            file_prefix="Resource_Allocations",
            on_import_callback=import_allocs_excel
        )

        client_projects = [p for p in active_projects if not p.get("is_global")]
        if user_role == "pm":
            client_projects = [p for p in client_projects if p.get("pm_login_id") == current_login_id]

        users = get_all_users()
        staff_list = [u for u in users if u["role"] in ["employee", "pm"] and u.get("is_active", True)]

        if not client_projects:
            st.info("No active client projects available yet.")
        elif not staff_list:
            st.warning("No employees found. Add team members first.")
        else:
            with st.form("alloc_form", clear_on_submit=True):
                a1, a2, a3 = st.columns(3)
                with a1:
                    proj_map = {f"{p['project_code']} — {p['client_name']} ({p['project_name']})": p for p in client_projects}
                    sel_proj = proj_map[st.selectbox("Select Active Project *", list(proj_map.keys()))]
                with a2:
                    emp_map = {f"{u['full_name']} ({u['login_id']})": u["login_id"] for u in staff_list}
                    sel_emp_label = st.selectbox("Select Team Member *", list(emp_map.keys()))
                    sel_emp_id = emp_map[sel_emp_label]
                with a3:
                    weekly_cap = st.number_input("Weekly Cap Hours *", min_value=1.0, max_value=80.0, value=40.0, step=5.0)

                r1, r2, r3, r4 = st.columns(4)
                with r1:
                    bill_rate = st.number_input(f"Client Bill Rate / Hr ({sel_proj['currency']}) *", min_value=0.0, step=100.0)
                with r2:
                    cost_rate = st.number_input(f"Internal Cost Rate / Hr ({sel_proj['currency']})", min_value=0.0, step=50.0)
                with r3:
                    alloc_start = st.date_input("Allocation Start", value=date.fromisoformat(str(sel_proj["start_date"])))
                with r4:
                    alloc_end = st.date_input("Allocation End", value=date.fromisoformat(str(sel_proj["end_date"])))

                if st.form_submit_button("Assign Resource to Project", type="primary"):
                    sb.table("ll_allocations").upsert({
                        "project_id": sel_proj["project_id"],
                        "employee_login_id": sel_emp_id,
                        "bill_rate": bill_rate,
                        "cost_rate": cost_rate,
                        "weekly_cap_hrs": weekly_cap,
                        "start_date": str(alloc_start),
                        "end_date": str(alloc_end)
                    }, on_conflict="project_id,employee_login_id").execute()
                    ensure_global_allocation(sel_emp_id)
                    st.success(f"Assigned {sel_emp_label} to {sel_proj['project_code']}!")
                    st.rerun()

        st.markdown("---")
        st.markdown("### Active Resource Allocations")
        if not df_alloc_export.empty:
            st.dataframe(df_alloc_export, use_container_width=True, hide_index=True)
