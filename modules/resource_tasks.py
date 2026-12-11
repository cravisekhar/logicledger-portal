import streamlit as st
import pandas as pd
from datetime import date
from shared.db import get_supabase
from shared.excel_io import render_excel_io_bar


def render_tasks_and_allocations(user_role: str, current_login_id: str):
    sb = get_supabase()
    tenant_id = st.session_state.get("active_tenant_id") or "TENANT-DEFAULT"
    st.subheader("Task Master (Global & Project-Level)")

    active_projects = sb.table("ll_projects").select("*").eq("tenant_id", tenant_id).eq("status", "Active").execute().data or []
    tenant_pids = {p["project_id"] for p in active_projects}
    code_to_id = {p["project_code"].upper(): p["project_id"] for p in active_projects}

    raw_tasks = sb.table("ll_tasks").select("*, ll_projects(project_code, project_name, tenant_id)").eq("is_active", True).execute().data or []
    tasks = [t for t in raw_tasks if t.get("project_id") is None or t.get("project_id") in tenant_pids]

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
                "project_id": pid, "task_name": t_name, "is_billable": bill_flag, "is_active": True
            }).execute()
            count += 1
        return count

    render_excel_io_bar(
        tab_key="tasks_master",
        template_columns=["project_code", "task_name", "is_billable"],
        sample_row={"project_code": "GLOBAL", "task_name": "Backend API Development", "is_billable": "Yes"},
        export_df=df_tasks_export, file_prefix="Tasks_Master", on_import_callback=import_tasks_excel
    )

    with st.form("create_task_form", clear_on_submit=True):
        t1, t2, t3 = st.columns([2, 2, 1])
        proj_options = {"Global Task (All Projects)": None}
        for p in active_projects:
            if not p.get("is_global"):
                proj_options[f"{p['project_code']} — {p['project_name']}"] = p["project_id"]
        selected_scope = t1.selectbox("Task Scope", list(proj_options.keys()))
        task_name = t2.text_input("Task Name *", placeholder="e.g., Backend API Development, UI Design, UAT")
        is_billable = t3.selectbox("Billable?", ["Yes (Billable)", "No (Non-Billable)"])

        if st.form_submit_button("Add Task", type="primary"):
            if not task_name.strip():
                st.error("Please enter a Task Name.")
            else:
                sb.table("ll_tasks").insert({
                    "project_id": proj_options[selected_scope], "task_name": task_name.strip(),
                    "is_billable": "Yes" in is_billable, "is_active": True
                }).execute()
                st.success(f"Task '{task_name}' added!")
                st.rerun()

    if tasks:
        st.markdown("### Task Master *(Click any row to edit)*")
        t_rows = [{
            "task_id": t["task_id"],
            "Scope": (t.get("ll_projects") or {}).get("project_code") or "GLOBAL",
            "Task Name": t["task_name"],
            "Billable": bool(t["is_billable"]),
            "Active": bool(t.get("is_active", True))
        } for t in tasks]
        df_t_ro = pd.DataFrame(t_rows)
        event_t = st.dataframe(df_t_ro.drop(columns=["task_id"]), use_container_width=True, hide_index=True,
                               on_select="rerun", selection_mode="single-row", key="ro_tasks_table")
        sel_rows_t = event_t.selection.rows if event_t and event_t.selection else []
        if sel_rows_t:
            t_rec = df_t_ro.iloc[sel_rows_t[0]]
            with st.container(border=True):
                st.markdown(f"#### ✏️ Edit Task: `{t_rec['Task Name']}` ({t_rec['Scope']})")
                with st.form(f"edit_task_form_{t_rec['task_id']}"):
                    tc1, tc2, tc3 = st.columns([2.5, 1, 1])
                    et_name = tc1.text_input("Task Name", value=str(t_rec["Task Name"]))
                    tc2.markdown("<div style='height: 28px;'></div>", unsafe_allow_html=True)
                    et_bill = tc2.checkbox("Billable?", value=bool(t_rec["Billable"]))
                    tc3.markdown("<div style='height: 28px;'></div>", unsafe_allow_html=True)
                    et_act = tc3.checkbox("Active?", value=bool(t_rec["Active"]))
                    if st.form_submit_button("💾 Save Task Update", type="primary"):
                        sb.table("ll_tasks").update({
                            "task_name": et_name.strip(), "is_billable": et_bill, "is_active": et_act
                        }).eq("task_id", int(t_rec["task_id"])).execute()
                        st.success("Task updated!")
                        st.rerun()
