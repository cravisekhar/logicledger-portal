from datetime import date, datetime, timezone
import pandas as pd
import streamlit as st
from shared.db import get_supabase
from shared.form_grid import form_row_2col, field_label

def get_tenant_lookups(sb, tenant_id: str, category: str, active_only: bool = True) -> list[dict]:
    """Fetches tenant-configurable dropdown values from ll_master_lookups."""
    q = sb.table("ll_master_lookups").select("*").eq("tenant_id", tenant_id).eq("category", category)
    if active_only:
        q = q.eq("is_active", True)
    return q.order("label").execute().data or []


def render_master_lookup_manager(sb, tenant_id: str, actor_login_id: str, can_manage: bool):
    """Frontend CRUD manager for custom Project Roles, Billing Types, Booking Statuses & Expense Categories."""
    if not can_manage:
        return
    with st.expander("⚙️ Configure Custom Roles, Billing Types & Attributes (Master Data)", expanded=False):
        st.caption("Add, edit, or deactivate dropdown values for your organization (`can_manage_master_data`).")
        cat_labels = {
            "project_role": "Project Roles / Designations",
            "billing_type": "Resource Billing Types",
            "booking_status": "Allocation Booking Statuses",
            "expense_category": "Expense Categories",
        }
        sel_cat = st.selectbox(
            "Select Attribute Category to Manage",
            list(cat_labels.keys()),
            format_func=lambda k: cat_labels[k],
            key="ml_cat_sel",
        )

        c1, c2, c3 = st.columns([2.5, 1.2, 1])
        new_lbl = c1.text_input("New Option Name *", placeholder="e.g., Data Scientist / Shadow", key="ml_new_lbl")
        is_bill = c2.checkbox("Counts as Billable?", value=True, key="ml_new_bill", disabled=(sel_cat != "billing_type"))
        c3.markdown("<div style='height: 28px;'></div>", unsafe_allow_html=True)
        if c3.button("➕ Add Option", type="primary", use_container_width=True, key="ml_add_btn"):
            if not new_lbl.strip():
                st.error("Enter an option label.")
            else:
                sb.table("ll_master_lookups").upsert(
                    {
                        "tenant_id": tenant_id,
                        "category": sel_cat,
                        "label": new_lbl.strip(),
                        "is_billable_flag": bool(is_bill) if sel_cat == "billing_type" else True,
                        "is_active": True,
                        "created_by": actor_login_id,
                    },
                    on_conflict="tenant_id,category,label",
                ).execute()
                st.success(f"Added **{new_lbl.strip()}**!")
                st.rerun()

        items = get_tenant_lookups(sb, tenant_id, sel_cat, active_only=False)
        for it in items:
            r1, r2, r3, r4 = st.columns([2.5, 1.2, 1, 1])
            edited_txt = r1.text_input("Label", value=it["label"], key=f"ml_txt_{it['lookup_id']}", label_visibility="collapsed")
            edited_bill = r2.checkbox("Billable", value=bool(it.get("is_billable_flag", True)), key=f"ml_bl_{it['lookup_id']}", disabled=(sel_cat != "billing_type"))
            if r3.button("Save", key=f"ml_sv_{it['lookup_id']}"):
                sb.table("ll_master_lookups").update({"label": edited_txt.strip(), "is_billable_flag": edited_bill}).eq("lookup_id", it["lookup_id"]).execute()
                st.toast("Updated!")
                st.rerun()
            tog_lbl = "Disable" if it.get("is_active", True) else "Enable"
            if r4.button(tog_lbl, key=f"ml_tg_{it['lookup_id']}"):
                sb.table("ll_master_lookups").update({"is_active": not it.get("is_active", True)}).eq("lookup_id", it["lookup_id"]).execute()
                st.rerun()
def _overlapping_alloc_pct(allocs: list[dict], emp_id: str, start_s: str, end_s: str, exclude_alloc_id=None) -> float:
    """Sum of allocation_pct for an employee across allocations overlapping [start_s, end_s]."""
    return sum(
        float(x.get("allocation_pct") or 100.0)
        for x in allocs
        if x["employee_login_id"] == emp_id
        and x.get("alloc_id") != exclude_alloc_id
        and str(x.get("start_date") or "2000-01-01")[:10] <= end_s
        and str(x.get("end_date") or "2099-12-31")[:10] >= start_s
    )


def render_resource_allocations(actor_login_id: str, tenant_id: str, can_allocate: bool, can_manage_master: bool = False):
    """Enterprise Resource Allocation Manager with Project Views, Bulk Upload, 100% Cap Guard & Visual Scheduler."""
    from datetime import timedelta
    from shared.excel_io import render_excel_io_bar
    from modules.governance_ops import get_org_settings

    sb = get_supabase()
    cfg = get_org_settings(sb, tenant_id)
    perms_now = st.session_state.get("active_permissions") or {}
    role_now = str((st.session_state.get("auth_user") or {}).get("role", "")).lower()
    is_admin_view = role_now in ("super_admin", "admin") or bool(perms_now.get("can_approve_projects"))
    can_view_comp = bool(perms_now.get("can_view_compensation")) or role_now == "super_admin"

    st.subheader("👥 Enterprise Resource Allocations & Visual Scheduler")
    render_master_lookup_manager(sb, tenant_id, actor_login_id, can_manage_master)

    roles_list = [r["label"] for r in get_tenant_lookups(sb, tenant_id, "project_role")] or ["Consultant"]
    bill_types = get_tenant_lookups(sb, tenant_id, "billing_type") or [{"label": "Billable", "is_billable_flag": True}]
    bill_type_map = {b["label"]: bool(b.get("is_billable_flag", True)) for b in bill_types}
    status_list = [s["label"] for s in get_tenant_lookups(sb, tenant_id, "booking_status")] or ["Confirmed", "Soft-Booked"]

    all_active_projs = [
        p for p in (sb.table("ll_projects").select("*").eq("is_global", False).eq("status", "Active").execute().data or [])
        if (p.get("tenant_id") or "TENANT-DEFAULT") == tenant_id
    ]
    visible_projs = all_active_projs if is_admin_view else [
        p for p in all_active_projs
        if actor_login_id in (p.get("pm_login_id"), p.get("delivery_manager_id"))
    ]
    visible_pids = {p["project_id"] for p in visible_projs}

    users = [
        u for u in (sb.table("ll_users").select("*").eq("is_active", True).execute().data or [])
        if (u.get("tenant_id") or "TENANT-DEFAULT") == tenant_id and u.get("role") != "client"
    ]
    all_allocs = sb.table("ll_allocations").select("*, ll_projects(project_code, project_name, client_name, currency, start_date, end_date, is_global, tenant_id)").execute().data or []
    all_allocs = [
        a for a in all_allocs
        if not (a.get("ll_projects") or {}).get("is_global")
        and ((a.get("ll_projects") or {}).get("tenant_id") or "TENANT-DEFAULT") == tenant_id
    ]
    user_name_map = {u["login_id"]: u.get("full_name") or u["login_id"] for u in users}
    hr_cost_map = {p["login_id"]: float(p.get("loaded_hourly_cost") or 0.0) for p in (sb.table("ll_employee_profiles").select("login_id, loaded_hourly_cost").eq("tenant_id", tenant_id).execute().data or [])}

    if can_allocate and cfg.get("enable_bulk_alloc_upload", True):
        proj_code_map = {p["project_code"].upper(): p for p in visible_projs}
        def _bulk_import_allocs(df_in: pd.DataFrame) -> int:
            cnt = 0
            for _, r in df_in.iterrows():
                pcode = str(r.get("project_code", "")).strip().upper()
                eid = str(r.get("employee_login_id", "")).strip().lower()
                if pcode not in proj_code_map or eid not in user_name_map:
                    continue
                pct = float(r.get("allocation_pct") or 100.0)
                p_obj = proj_code_map[pcode]
                sd_s = str(r.get("start_date") or date.today())[:10]
                ed_s = str(r.get("end_date") or p_obj.get("end_date") or date.today())[:10]
                if ed_s < sd_s:
                    continue
                cur_tot = _overlapping_alloc_pct(all_allocs, eid, sd_s, ed_s)
                if cfg.get("enforce_100pct_alloc_cap", True) and (cur_tot + pct > 100.0):
                    continue
                ins_res = sb.table("ll_allocations").insert({
                    "tenant_id": tenant_id, "project_id": p_obj["project_id"], "employee_login_id": eid,
                    "project_role": str(r.get("project_role") or "Consultant").strip(),
                    "allocation_pct": pct, "weekly_cap_hrs": round(40.0 * pct / 100.0, 1),
                    "is_billable_resource": str(r.get("billability", "Billable")).lower() == "billable",
                    "booking_status": "Confirmed", "bill_rate": float(r.get("bill_rate") or 0.0),
                    "cost_rate": hr_cost_map.get(eid, 0.0),
                    "start_date": sd_s, "end_date": ed_s,
                    "allocated_by": actor_login_id,
                }).execute()
                all_allocs.extend(ins_res.data or [{"project_id": p_obj["project_id"], "employee_login_id": eid, "allocation_pct": pct, "start_date": sd_s, "end_date": ed_s}])
                cnt += 1
            return cnt

        render_excel_io_bar(
            tab_key="bulk_allocs",
            template_columns=["project_code", "employee_login_id", "project_role", "allocation_pct", "billability", "bill_rate", "start_date", "end_date"],
            sample_row={"project_code": "UAT-PRJ-01", "employee_login_id": "uat_rohan_05", "project_role": "Senior Java Developer", "allocation_pct": 50, "billability": "Billable", "bill_rate": 2800, "start_date": str(date.today()), "end_date": str(date.today() + timedelta(days=90))},
            export_df=pd.DataFrame(), file_prefix="Resource_Allocations", on_import_callback=_bulk_import_allocs,
        )
    if can_allocate and visible_projs and users:
        t_new, t_upd = st.tabs(["➕ New Resource Allocation (<100% Available)", "✏️ Update Existing Assignment"])
        with t_new:
            p_opts = {f"{p['project_code']} — {p['project_name']} ({p['client_name']})": p for p in visible_projs}
            sel_p = p_opts[st.selectbox("Target Project *", list(p_opts.keys()), key="new_alloc_proj")]
            a_start_chk = str(max(date.fromisoformat(str(sel_p.get("start_date") or date.today())[:10]), date.today()))
            a_end_chk = max(str(sel_p.get("end_date") or "2099-12-31")[:10], a_start_chk)

            avail_u_opts = {}
            for u in users:
                eid = u["login_id"]
                used = _overlapping_alloc_pct(all_allocs, eid, a_start_chk, a_end_chk)
                rem = max(0.0, 100.0 - used)
                if not cfg.get("enforce_100pct_alloc_cap", True) or rem > 0:
                    avail_u_opts[f"{u.get('full_name') or eid} ({eid}) — {rem:.0f}% Available"] = (u, rem)

            if not avail_u_opts:
                st.warning("All active employees are currently 100% allocated.")
            else:
                with st.form("create_only_alloc_form", clear_on_submit=True):
                    l1, i1, l2, i2 = form_row_2col()
                    field_label(l1, "Available Employee *")
                    sel_u, rem_cap = avail_u_opts[i1.selectbox("Employee", list(avail_u_opts.keys()), label_visibility="collapsed")]
                    field_label(l2, "Project Role *")
                    proj_role = i2.selectbox("Project Role", roles_list, label_visibility="collapsed")

                    l3, i3, l4, i4 = form_row_2col()
                    field_label(l3, "Allocation % *")
                    alloc_pct = i3.number_input("Allocation %", min_value=5.0, max_value=100.0, value=min(100.0, rem_cap or 100.0), step=5.0, label_visibility="collapsed")
                    field_label(l4, "Billability *")
                    bill_type_lbl = i4.selectbox("Billability", list(bill_type_map.keys()), label_visibility="collapsed")

                    curr = sel_p.get("currency", "INR")
                    l5, i5, l6, i6 = form_row_2col()
                    field_label(l5, f"Bill Rate ({curr})")
                    bill_rate = i5.number_input("Bill Rate", min_value=0.0, value=2500.0, step=100.0, label_visibility="collapsed")
                    field_label(l6, "Booking Status")
                    booking_st = i6.selectbox("Status", status_list, label_visibility="collapsed")

                    p_start = date.fromisoformat(str(sel_p.get("start_date") or date.today())[:10])
                    p_end = date.fromisoformat(str(sel_p.get("end_date") or date.today())[:10])
                    l7, i7, l8, i8 = form_row_2col()
                    field_label(l7, "Start Date *")
                    a_start = i7.date_input("Start", value=max(p_start, date.today()), label_visibility="collapsed")
                    field_label(l8, "End Date *")
                    a_end = i8.date_input("End", value=max(p_end, a_start), label_visibility="collapsed")

                    if st.form_submit_button("✅ Allocate Resource", type="primary"):
                        emp_id = sel_u["login_id"]
                        cur_used = _overlapping_alloc_pct(all_allocs, emp_id, str(a_start), str(a_end))
                        if a_end < a_start:
                            st.error("End Date cannot be earlier than Start Date.")
                        elif cfg.get("enforce_100pct_alloc_cap", True) and (cur_used + float(alloc_pct) > 100.0):
                            st.error(f"Blocked: {user_name_map.get(emp_id, emp_id)} only has {max(0.0, 100.0 - cur_used):.0f}% capacity available.")
                        else:
                            is_bill = bill_type_map[bill_type_lbl]
                            eff_bill = float(bill_rate) if is_bill else 0.0
                            c_rate = hr_cost_map.get(emp_id, 0.0)
                            sb.table("ll_allocations").insert({
                                "tenant_id": tenant_id, "project_id": sel_p["project_id"], "employee_login_id": emp_id,
                                "project_role": proj_role, "allocation_pct": float(alloc_pct),
                                "weekly_cap_hrs": round(40.0 * float(alloc_pct) / 100.0, 1),
                                "is_billable_resource": is_bill, "booking_status": f"{booking_st} ({bill_type_lbl})",
                                "bill_rate": eff_bill, "cost_rate": c_rate,
                                "start_date": str(a_start), "end_date": str(a_end), "allocated_by": actor_login_id,
                            }).execute()
                            st.success(f"Allocated **{user_name_map.get(emp_id, emp_id)}** ({alloc_pct:.0f}%) to **{sel_p['project_code']}**!")
                            st.rerun()
        with t_upd:
            up_opts = {f"{p['project_code']} — {p['project_name']}": p for p in visible_projs}
            sel_up_p = up_opts[st.selectbox("Select Project to Modify Staffing", list(up_opts.keys()), key="upd_alloc_proj")]
            proj_allocs = [a for a in all_allocs if a["project_id"] == sel_up_p["project_id"]]
            if not proj_allocs:
                st.info("No resources are currently allocated to this project.")
            else:
                ea_opts = {f"{user_name_map.get(a['employee_login_id'], a['employee_login_id'])} ({float(a.get('allocation_pct') or 100):.0f}% · {a.get('project_role') or 'Consultant'})": a for a in proj_allocs}
                sel_ea = ea_opts[st.selectbox("Allocated Employee *", list(ea_opts.keys()), key="upd_alloc_emp")]
                with st.form("update_existing_alloc_form"):
                    l1, i1, l2, i2 = form_row_2col()
                    field_label(l1, "Allocation %")
                    u_pct = i1.number_input("Allocation %", min_value=5.0, max_value=100.0, value=float(sel_ea.get("allocation_pct") or 100.0), step=5.0, label_visibility="collapsed")
                    field_label(l2, "Bill Rate")
                    u_rate = i2.number_input("Bill Rate", min_value=0.0, value=float(sel_ea.get("bill_rate") or 0.0), step=100.0, label_visibility="collapsed")

                    l3, i3, l4, i4 = form_row_2col()
                    field_label(l3, "Start Date")
                    u_sd = i3.date_input("Start", value=date.fromisoformat(str(sel_ea.get("start_date") or date.today())[:10]), label_visibility="collapsed")
                    field_label(l4, "End Date")
                    u_ed = i4.date_input("End", value=date.fromisoformat(str(sel_ea.get("end_date") or date.today())[:10]), label_visibility="collapsed")

                    b_save, b_rel = st.columns(2)
                    if b_save.form_submit_button("💾 Update Assignment", type="primary", use_container_width=True):
                        emp_id = sel_ea["employee_login_id"]
                        other_used = _overlapping_alloc_pct(all_allocs, emp_id, str(u_sd), str(u_ed), exclude_alloc_id=sel_ea["alloc_id"])
                        if u_ed < u_sd:
                            st.error("End Date cannot be earlier than Start Date.")
                        elif cfg.get("enforce_100pct_alloc_cap", True) and (other_used + float(u_pct) > 100.0):
                            st.error(f"Total allocation across projects cannot exceed 100% (other projects = {other_used:.0f}%).")
                        else:
                            sb.table("ll_allocations").update({
                                "allocation_pct": float(u_pct), "weekly_cap_hrs": round(40.0 * float(u_pct) / 100.0, 1),
                                "bill_rate": float(u_rate), "start_date": str(u_sd), "end_date": str(u_ed),
                            }).eq("alloc_id", sel_ea["alloc_id"]).execute()
                            st.success("Assignment updated!")
                            st.rerun()
                    if b_rel.form_submit_button("🗑️ Release from Project", use_container_width=True):
                        sb.table("ll_allocations").delete().eq("alloc_id", sel_ea["alloc_id"]).execute()
                        st.success("Resource released.")
                        st.rerun()

    st.divider()
    proj_filter_opts = {"All Accessible Projects": None}
    for p in visible_projs:
        proj_filter_opts[f"{p['project_code']} — {p['project_name']} ({p['client_name']})"] = p["project_id"]
    picked_proj_lbl = st.selectbox("🔍 Filter Allocations & Scheduler by Project", list(proj_filter_opts.keys()), key="alloc_proj_scope_flt")
    picked_pid = proj_filter_opts[picked_proj_lbl]

    scoped_allocs = [
        a for a in all_allocs
        if (picked_pid is None and a["project_id"] in visible_pids) or (a["project_id"] == picked_pid)
    ]

    view_tabs = ["📋 Allocation Ledger"]
    if cfg.get("enable_visual_scheduler", True):
        view_tabs.insert(0, "🗓️ Visual 8-Week Resource Scheduler")
    active_v = st.radio("Display", view_tabs, horizontal=True, label_visibility="collapsed")

    if active_v == "🗓️ Visual 8-Week Resource Scheduler":
        cur_mon = date.today() - timedelta(days=date.today().weekday())
        weeks = [cur_mon + timedelta(days=7 * i) for i in range(8)]
        sched_rows = []
        for u in users:
            eid = u["login_id"]
            u_allocs = [a for a in scoped_allocs if a["employee_login_id"] == eid]
            if picked_pid is not None and not u_allocs:
                continue
            row_d = {"Consultant": user_name_map.get(eid, eid)}
            for w_dt in weeks:
                w_str = str(w_dt)
                w_end = str(w_dt + timedelta(days=6))
                w_matches = [a for a in u_allocs if str(a.get("start_date") or "2000-01-01")[:10] <= w_end and str(a.get("end_date") or "2099-12-31")[:10] >= w_str]
                tot_p = sum(float(m.get("allocation_pct") or 100.0) for m in w_matches)
                codes = "+".join([(m.get("ll_projects") or {}).get("project_code", "") for m in w_matches])
                badge = "🔴" if tot_p > 100 else ("🟢" if tot_p >= 75 else ("🟡" if tot_p > 0 else "⚪"))
                row_d[w_dt.strftime("%d %b")] = f"{badge} {tot_p:.0f}% ({codes})" if codes else "⚪ 0% (Bench)"
            sched_rows.append(row_d)
        if sched_rows:
            st.dataframe(pd.DataFrame(sched_rows), use_container_width=True, hide_index=True)
        else:
            st.info("No staffing rows for the selected project.")
        return

    if not scoped_allocs:
        st.info("No active resource allocations found for this selection.")
        return

    rows = []
    for a in scoped_allocs:
        p = a.get("ll_projects") or {}
        emp_id = a["employee_login_id"]
        b_rate, c_rate = float(a.get("bill_rate") or 0.0), float(a.get("cost_rate") or 0.0)
        margin = ((b_rate - c_rate) / b_rate * 100) if b_rate > 0 else 0.0
        rows.append({
            "Project": f"{p.get('project_code')} — {p.get('project_name')}",
            "Client": p.get("client_name", ""), "Employee": user_name_map.get(emp_id, emp_id),
            "Role": a.get("project_role") or "Consultant",
            "Allocation %": f"{float(a.get('allocation_pct') or 100):.0f}%",
            "Billability": "Billable" if a.get("is_billable_resource", True) else "Non-Billable",
            "Start Date": str(a.get("start_date") or "")[:10], "End Date": str(a.get("end_date") or "")[:10],
            "Bill Rate": b_rate, "Cost Rate": c_rate if can_view_comp else "🔒 HR Restricted",
            "Margin %": f"{margin:.1f}%" if can_view_comp else "🔒 HR Restricted",
        })
    st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)

def render_allocation_and_bench_reports(tenant_id: str):
    """Under Reports: Project-Wise Allocated Resources & Bench / Available Capacity Report."""
    sb = get_supabase()
    st.subheader("📊 Project Staffing & Bench Utilization Report")
    as_of = st.date_input("As-Of Reporting Date", value=date.today(), key="bench_as_of_dt")
    as_of_str = str(as_of)

    users = [
        u for u in (sb.table("ll_users").select("*").eq("is_active", True).execute().data or [])
        if (u.get("tenant_id") or "TENANT-DEFAULT") == tenant_id and u.get("role") != "client"
    ]
    allocs = sb.table("ll_allocations").select("*, ll_projects(project_code, project_name, client_name, status, is_global, tenant_id)").execute().data or []
    active_allocs = [
        a for a in allocs
        if not (a.get("ll_projects") or {}).get("is_global")
        and (a.get("ll_projects") or {}).get("status") == "Active"
        and ((a.get("ll_projects") or {}).get("tenant_id") or "TENANT-DEFAULT") == tenant_id
        and str(a.get("start_date") or "2000-01-01")[:10] <= as_of_str <= str(a.get("end_date") or "2099-12-31")[:10]
    ]

    user_map = {u["login_id"]: u for u in users}
    emp_alloc_pct = {u["login_id"]: 0.0 for u in users}
    emp_projects = {u["login_id"]: [] for u in users}

    proj_rows = []
    for a in active_allocs:
        p = a.get("ll_projects") or {}
        emp_id = a["employee_login_id"]
        u = user_map.get(emp_id, {})
        pct = float(a.get("allocation_pct") or 100.0)
        if emp_id in emp_alloc_pct:
            emp_alloc_pct[emp_id] += pct
            emp_projects[emp_id].append(f"{p.get('project_code')} ({pct:.0f}%)")
        proj_rows.append({
            "Project": f"{p.get('project_code')} — {p.get('project_name')}",
            "Client": p.get("client_name", ""),
            "Resource": u.get("full_name") or emp_id,
            "Login ID": emp_id,
            "Project Role": a.get("project_role") or "Consultant",
            "Allocation %": pct,
            "Billability": "Billable" if a.get("is_billable_resource", True) else "Non-Billable / Shadow",
            "Booking": a.get("booking_status") or "Confirmed",
            "Start Date": str(a.get("start_date") or "")[:10],
            "End Date": str(a.get("end_date") or "")[:10],
            "Bill Rate": float(a.get("bill_rate") or 0.0),
        })

    bench_rows = []
    for u in users:
        lid = u["login_id"]
        tot_pct = emp_alloc_pct.get(lid, 0.0)
        avail_pct = max(0.0, 100.0 - tot_pct)
        status = "🔴 Over-Allocated (>100%)" if tot_pct > 100 else ("🟢 Fully Allocated" if tot_pct == 100 else ("🟡 Partially on Bench" if tot_pct > 0 else "⚪ 100% Bench"))
        bench_rows.append({
            "Resource": u.get("full_name") or lid,
            "Login ID": lid,
            "System Role": u.get("role", ""),
            "Allocated %": tot_pct,
            "Available / Bench %": avail_pct,
            "Free Weekly Hrs (40h base)": round(40.0 * avail_pct / 100.0, 1),
            "Staffing Status": status,
            "Active Assignments": ", ".join(emp_projects.get(lid, [])) or "None (On Bench)",
        })

    df_bench = pd.DataFrame(bench_rows)
    full_bench_cnt = len(df_bench[df_bench["Allocated %"] == 0]) if not df_bench.empty else 0
    partial_bench_cnt = len(df_bench[(df_bench["Allocated %"] > 0) & (df_bench["Allocated %"] < 100)]) if not df_bench.empty else 0
    avg_util = df_bench["Allocated %"].mean() if not df_bench.empty else 0.0

    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Total Active Staff", len(users))
    k2.metric("Avg Allocation %", f"{avg_util:.1f}%")
    k3.metric("100% Bench Resources", full_bench_cnt)
    k4.metric("Partially Available (<100%)", partial_bench_cnt)

    t_proj, t_bench = st.tabs(["📁 Project-Wise Allocated Resources", "🪑 Bench & Available Capacity"])
    with t_proj:
        if proj_rows:
            df_p = pd.DataFrame(proj_rows)
            sel_proj = st.multiselect("Filter by Project", sorted(df_p["Project"].unique()), key="rep_alloc_proj_flt")
            if sel_proj:
                df_p = df_p[df_p["Project"].isin(sel_proj)]
            st.dataframe(df_p, use_container_width=True, hide_index=True)
            st.download_button("Export Project Allocations (.csv)", df_p.to_csv(index=False).encode("utf-8"), f"Project_Allocations_{as_of_str}.csv", "text/csv")
        else:
            st.info("No active project allocations on this date.")

    with t_bench:
        only_bench = st.checkbox("Show Only Bench / Partially Available Resources (< 100% Allocated)", value=True, key="only_bench_chk")
        view_b = df_bench[df_bench["Allocated %"] < 100] if only_bench else df_bench
        st.dataframe(view_b, use_container_width=True, hide_index=True)
        st.download_button("Export Bench Report (.csv)", view_b.to_csv(index=False).encode("utf-8"), f"Bench_Report_{as_of_str}.csv", "text/csv")
