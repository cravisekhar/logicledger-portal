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
        st.markdown("### Team & User Directory")
        disp_cols = [c for c in ["login_id", "full_name", "email", "role", "timesheet_enabled", "client_name", "is_active"] if c in df_u.columns]
        st.dataframe(df_u[disp_cols], use_container_width=True, hide_index=True)

        user_choices = ["— Select a user to edit —"] + [f"{r['full_name']} ({r['login_id']})" for _, r in df_u.iterrows()]
        picked_u = st.selectbox("✏️ Edit User Details", user_choices, key="pick_user_to_edit")
        if picked_u != "— Select a user to edit —":
            sel_lid = picked_u.split("(")[-1].rstrip(")")
            u_rec = df_u[df_u["login_id"] == sel_lid].iloc[0]
            with st.container(border=True):
                st.markdown(f"#### Editing: `{u_rec['login_id']}`")
                with st.form(f"edit_user_form_{sel_lid}"):
                    ec1, ec2, ec3, ec4 = st.columns([1.4, 1.5, 1, 1])
                    with ec1:
                        e_name = st.text_input("Full Name", value=str(u_rec.get("full_name") or ""))
                    with ec2:
                        raw_em = str(u_rec.get("email") or "")
                        e_email = st.text_input("Official Email", value="" if raw_em == "None" else raw_em)
                    with ec3:
                        roles_list = ["employee", "pm", "admin", "client"]
                        cur_role = str(u_rec.get("role", "employee")).lower()
                        e_role = st.selectbox("Role", roles_list, index=roles_list.index(cur_role) if cur_role in roles_list else 0)
                    with ec4:
                        e_ts = st.checkbox("Timesheet Enabled", value=bool(u_rec.get("timesheet_enabled", True)))

                    ec5, ec6, ec7 = st.columns([1.5, 2, 0.8])
                    with ec5:
                        raw_cl = str(u_rec.get("client_name") or "")
                        e_client = st.text_input("Client Company (If client)", value="" if raw_cl == "None" else raw_cl)
                    with ec6:
                        raw_lk = str(u_rec.get("looker_embed_url") or "")
                        e_looker = st.text_input("Looker Embed URL (If client)", value="" if raw_lk == "None" else raw_lk)
                    with ec7:
                        st.markdown("<div style='height: 28px;'></div>", unsafe_allow_html=True)
                        e_active = st.checkbox("Active", value=bool(u_rec.get("is_active", True)))

                    if st.form_submit_button("💾 Save User Update", type="primary"):
                        sb = get_supabase()
                        ts_flag = False if e_role == "client" else e_ts
                        sb.table("ll_users").update({
                            "full_name": e_name.strip(),
                            "email": e_email.strip().lower() if "@" in e_email else None,
                            "role": e_role,
                            "timesheet_enabled": ts_flag,
                            "client_name": e_client.strip() if e_client.strip() else None,
                            "looker_embed_url": e_looker.strip() if e_looker.strip() else None,
                            "is_active": e_active
                        }).eq("login_id", sel_lid).execute()
                        if ts_flag and e_role != "client":
                            ensure_global_allocation(sel_lid)
                        st.success(f"Updated '{e_name}'!")
                        st.rerun()




        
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

        if tasks:
            st.markdown("### Task Master *(Click any row to edit)*")
            t_rows = []
            for t in tasks:
                p_info = t.get("ll_projects")
                t_rows.append({
                    "task_id": t["task_id"],
                    "Scope": p_info["project_code"] if p_info else "GLOBAL",
                    "Task Name": t["task_name"],
                    "Billable": bool(t["is_billable"]),
                    "Active": bool(t.get("is_active", True))
                })
            df_t_ro = pd.DataFrame(t_rows)
            event_t = st.dataframe(
                df_t_ro.drop(columns=["task_id"]),
                use_container_width=True,
                hide_index=True,
                on_select="rerun",
                selection_mode="single-row",
                key="ro_tasks_table"
            )
            sel_rows_t = event_t.selection.rows if event_t and event_t.selection else []
            if sel_rows_t:
                t_rec = df_t_ro.iloc[sel_rows_t[0]]
                with st.container(border=True):
                    st.markdown(f"#### ✏️ Edit Task: `{t_rec['Task Name']}` ({t_rec['Scope']})")
                    with st.form(f"edit_task_form_{t_rec['task_id']}"):
                        tc1, tc2, tc3 = st.columns([2.5, 1, 1])
                        with tc1:
                            et_name = st.text_input("Task Name", value=str(t_rec["Task Name"]))
                        with tc2:
                            st.markdown("<div style='height: 28px;'></div>", unsafe_allow_html=True)
                            et_bill = st.checkbox("Billable?", value=bool(t_rec["Billable"]))
                        with tc3:
                            st.markdown("<div style='height: 28px;'></div>", unsafe_allow_html=True)
                            et_act = st.checkbox("Active?", value=bool(t_rec["Active"]))

                        if st.form_submit_button("💾 Save Task Update", type="primary"):
                            sb.table("ll_tasks").update({
                                "task_name": et_name.strip(),
                                "is_billable": et_bill,
                                "is_active": et_act
                            }).eq("task_id", int(t_rec["task_id"])).execute()
                            st.success("Task updated!")
                            st.rerun()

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
        if allocs:
            st.markdown("### Active Resource Allocations *(Click any row to edit rates/caps)*")
            al_rows = []
            for a in allocs:
                p = a.get("ll_projects") or {}
                al_rows.append({
                    "alloc_id": a["alloc_id"],
                    "Project": f"{p.get('project_code')} — {p.get('project_name')}",
                    "Employee": a["employee_login_id"],
                    "Bill Rate/Hr": float(a["bill_rate"]),
                    "Cost Rate/Hr": float(a["cost_rate"]),
                    "Weekly Cap": float(a["weekly_cap_hrs"]),
                    "Start Date": str(a.get("start_date") or ""),
                    "End Date": str(a.get("end_date") or "")
                })
            df_al_ro = pd.DataFrame(al_rows)
            event_al = st.dataframe(
                df_al_ro.drop(columns=["alloc_id"]),
                use_container_width=True,
                hide_index=True,
                on_select="rerun",
                selection_mode="single-row",
                key="ro_allocs_table"
            )
            sel_rows_al = event_al.selection.rows if event_al and event_al.selection else []
            if sel_rows_al:
                al_rec = df_al_ro.iloc[sel_rows_al[0]]
                with st.container(border=True):
                    st.markdown(f"#### ✏️ Edit Allocation: `{al_rec['Employee']}` on `{al_rec['Project']}`")
                    with st.form(f"edit_alloc_form_{al_rec['alloc_id']}"):
                        ac1, ac2, ac3, ac4, ac5 = st.columns(5)
                        with ac1:
                            ea_bill = st.number_input("Bill Rate/Hr", value=float(al_rec["Bill Rate/Hr"]), step=100.0)
                        with ac2:
                            ea_cost = st.number_input("Cost Rate/Hr", value=float(al_rec["Cost Rate/Hr"]), step=50.0)
                        with ac3:
                            ea_cap = st.number_input("Weekly Cap Hrs", value=float(al_rec["Weekly Cap"]), step=5.0)
                        with ac4:
                            ea_start = st.text_input("Start (YYYY-MM-DD)", value=str(al_rec["Start Date"]))
                        with ac5:
                            ea_end = st.text_input("End (YYYY-MM-DD)", value=str(al_rec["End Date"]))

                        if st.form_submit_button("💾 Save Allocation Update", type="primary"):
                            sb.table("ll_allocations").update({
                                "bill_rate": ea_bill,
                                "cost_rate": ea_cost,
                                "weekly_cap_hrs": ea_cap,
                                "start_date": ea_start[:10] if ea_start.strip() else None,
                                "end_date": ea_end[:10] if ea_end.strip() else None
                            }).eq("alloc_id", int(al_rec["alloc_id"])).execute()
                            st.success("Allocation updated!")
                            st.rerun()
