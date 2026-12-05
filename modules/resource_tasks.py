import streamlit as st
import pandas as pd
from datetime import date
from shared.db import get_supabase, create_user, get_all_users, ensure_global_allocation


def render_team_management():
    """Admin Screen: Create PMs, Employees, and Client logins in Supabase."""
    st.subheader("👥 Team & User Directory")
    st.caption("Employees and PMs automatically receive access to the Global Internal Project (Leave, Holidays, Meetings).")

    with st.form("add_user_form", clear_on_submit=True):
        c1, c2, c3, c4 = st.columns(4)
        with c1:
            login_id = st.text_input("Login ID *", placeholder="e.g., priya.k")
        with c2:
            full_name = st.text_input("Full Name *", placeholder="e.g., Priya Kumar")
        with c3:
            role = st.selectbox("Role *", ["employee", "pm", "client", "admin"])
        with c4:
            password = st.text_input("Initial Password *", type="password", placeholder="••••••••")

        c5, c6 = st.columns(2)
        with c5:
            client_name = st.text_input("Client Company Name (Only if Role = client)", placeholder="e.g., Apex Digital")
        with c6:
            looker_url = st.text_input("Looker Studio Embed URL (Only if Role = client)", placeholder="https://google.com...")

        if st.form_submit_button("Create / Update User", type="primary"):
            if not login_id.strip() or not full_name.strip() or not password.strip():
                st.error("Login ID, Full Name, and Password are required.")
            else:
                create_user(login_id, password, full_name, role, client_name, looker_url)
                st.success(f"User '{full_name}' ({role.upper()}) saved! Global Internal project auto-assigned.")
                st.rerun()

    users = get_all_users()
    if users:
        df_u = pd.DataFrame(users)[["login_id", "full_name", "role", "client_name", "is_active"]]
        st.dataframe(df_u, use_container_width=True, hide_index=True)


def render_tasks_and_allocations(user_role: str, current_login_id: str):
    """Admin & PM Screen: Create Global/Project Tasks and Allocate Employees to Active Projects."""
    sb = get_supabase()
    tab_tasks, tab_alloc = st.tabs(["📌 Global & Project Tasks", "🧑‍💻 Resource Allocation"])

    # Fetch Active Projects
    proj_query = sb.table("ll_projects").select("*").eq("status", "Active")
    active_projects = proj_query.execute().data or []

    # =========================================================
    # TAB 1: GLOBAL & PROJECT-SPECIFIC TASK BUILDER
    # =========================================================
    with tab_tasks:
        st.subheader("Task Master (Global & Project-Level)")
        st.caption("Global tasks appear across all projects; Project tasks appear only on the selected project.")

        with st.form("create_task_form", clear_on_submit=True):
            t1, t2, t3 = st.columns([2, 2, 1])
            with t1:
                proj_options = {"🌐 Global Task (All Projects)": None}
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

        # Display Existing Tasks
        tasks = sb.table("ll_tasks").select("*, ll_projects(project_code, project_name)").eq("is_active", True).execute().data or []
        if tasks:
            rows = []
            for t in tasks:
                p_info = t.get("ll_projects")
                scope_label = "🌐 Global (All Projects)" if not p_info else f"{p_info['project_code']} — {p_info['project_name']}"
                rows.append({
                    "Scope": scope_label,
                    "Task Name": t["task_name"],
                    "Billing Type": "Billable" if t["is_billable"] else "Non-Billable"
                })
            st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)

    # =========================================================
    # TAB 2: RESOURCE ALLOCATION (ONLY ADMIN-APPROVED PROJECTS)
    # =========================================================
    with tab_alloc:
        st.subheader("Allocate Resources to Active Projects")
        st.caption("Only Admin-approved projects appear here. Employees see only their allocated projects on their timesheet.")

        client_projects = [p for p in active_projects if not p.get("is_global")]
        if user_role == "pm":
            client_projects = [p for p in client_projects if p.get("pm_login_id") == current_login_id]

        users = get_all_users()
        staff_list = [u for u in users if u["role"] in ["employee", "pm"] and u.get("is_active", True)]

        if not client_projects:
            st.info("No active client projects available yet. Raise a project request and wait for Admin approval first.")
        elif not staff_list:
            st.warning("No employees found. Ask Admin to add team members in the Team Directory tab first.")
        else:
            with st.form("alloc_form", clear_on_submit=True):
                a1, a2, a3 = st.columns(3)
                with a1:
                    proj_map = {f"{p['project_code']} — {p['client_name']} ({p['project_name']})": p for p in client_projects}
                    sel_proj_label = st.selectbox("Select Active Project *", list(proj_map.keys()))
                    sel_proj = proj_map[sel_proj_label]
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
                    st.success(f"Assigned {sel_emp_label} to {sel_proj['project_code']} at {sel_proj['currency']} {bill_rate}/hr!")
                    st.rerun()

        # Current Allocations Table
        st.markdown("---")
        st.markdown("### Active Resource Allocations")
        allocs = sb.table("ll_allocations").select("*, ll_projects(project_code, client_name, project_name, currency, is_global)").execute().data or []
        if allocs:
            a_rows = []
            for a in allocs:
                p = a.get("ll_projects") or {}
                a_rows.append({
                    "Project": f"{p.get('project_code')} — {p.get('project_name')}",
                    "Client": p.get("client_name"),
                    "Employee ID": a["employee_login_id"],
                    "Bill Rate/Hr": f"{p.get('currency', '')} {a['bill_rate']}",
                    "Cost Rate/Hr": f"{p.get('currency', '')} {a['cost_rate']}",
                    "Weekly Cap": f"{a['weekly_cap_hrs']} hrs",
                    "Period": f"{a.get('start_date') or 'Ongoing'} → {a.get('end_date') or 'Ongoing'}"
                })
            st.dataframe(pd.DataFrame(a_rows), use_container_width=True, hide_index=True)
