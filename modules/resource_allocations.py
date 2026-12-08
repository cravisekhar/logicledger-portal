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
def render_resource_allocations(actor_login_id: str, tenant_id: str, can_allocate: bool, can_manage_master: bool = False):
    """Enterprise Resource Allocation Manager (Projects -> Resource Allocations)."""
    
    sb = get_supabase()
    st.subheader("👥 Enterprise Resource Allocations & Staffing")
    st.caption("Assign consultants to active projects with Allocation %, Billing Type, Effective Dates, and Bill/Cost Rates.")

    render_master_lookup_manager(sb, tenant_id, actor_login_id, can_manage_master)

    roles_list = [r["label"] for r in get_tenant_lookups(sb, tenant_id, "project_role")] or ["Consultant"]
    bill_types = get_tenant_lookups(sb, tenant_id, "billing_type") or [{"label": "Billable", "is_billable_flag": True}]
    bill_type_map = {b["label"]: bool(b.get("is_billable_flag", True)) for b in bill_types}
    status_list = [s["label"] for s in get_tenant_lookups(sb, tenant_id, "booking_status")] or ["Confirmed", "Soft-Booked"]

    projects = [
        p for p in (sb.table("ll_projects").select("*").eq("is_global", False).eq("status", "Active").execute().data or [])
        if (p.get("tenant_id") or "TENANT-DEFAULT") == tenant_id
    ]
    users = [
        u for u in (sb.table("ll_users").select("*").eq("is_active", True).execute().data or [])
        if (u.get("tenant_id") or "TENANT-DEFAULT") == tenant_id and u.get("role") != "client"
    ]
    allocs = sb.table("ll_allocations").select("*, ll_projects(project_code, project_name, client_name, currency, start_date, end_date, is_global, tenant_id)").execute().data or []
    allocs = [
        a for a in allocs
        if not (a.get("ll_projects") or {}).get("is_global")
        and ((a.get("ll_projects") or {}).get("tenant_id") or "TENANT-DEFAULT") == tenant_id
    ]
    user_name_map = {u["login_id"]: u.get("full_name") or u["login_id"] for u in users}
    hr_cost_map = {p["login_id"]: float(p.get("loaded_hourly_cost") or 0.0) for p in (sb.table("ll_employee_profiles").select("login_id, loaded_hourly_cost").eq("tenant_id", tenant_id).execute().data or [])}
    perms_now = st.session_state.get("active_permissions") or {}
    role_now = (st.session_state.get("auth_user") or {}).get("role", "")
    can_view_comp = bool(perms_now.get("can_view_compensation")) or role_now == "super_admin"


    if can_allocate:
        with st.expander("➕ Allocate / Update Resource Assignment", expanded=True):
            if not projects or not users:
                st.warning("Ensure you have at least one Active Client Project and one Active Employee.")
            else:
                with st.form("new_allocation_form", clear_on_submit=True):
                    p_opts = {f"{p['project_code']} — {p['project_name']} ({p['client_name']})": p for p in projects}
                    u_opts = {f"{u.get('full_name') or u['login_id']} ({u['login_id']} | {u.get('role')})": u for u in users}

                    l1, i1, l2, i2 = form_row_2col()
                    field_label(l1, "Target Project *")
                    sel_p = p_opts[i1.selectbox("Target Project", list(p_opts.keys()), label_visibility="collapsed")]
                    field_label(l2, "Employee *")
                    sel_u = u_opts[i2.selectbox("Employee", list(u_opts.keys()), label_visibility="collapsed")]

                    l3, i3, l4, i4 = form_row_2col()
                    field_label(l3, "Project Role *")
                    proj_role = i3.selectbox("Project Role", roles_list, label_visibility="collapsed")
                    field_label(l4, "Allocation % *")
                    alloc_pct = i4.number_input("Allocation %", min_value=5.0, max_value=100.0, value=100.0, step=5.0, label_visibility="collapsed")

                    l5, i5, l6, i6 = form_row_2col()
                    field_label(l5, "Billability *")
                    bill_type_lbl = i5.selectbox("Billability", list(bill_type_map.keys()), label_visibility="collapsed")
                    field_label(l6, "Booking Status *")
                    booking_st = i6.selectbox("Booking Status", status_list, label_visibility="collapsed")

                    curr = sel_p.get("currency", "INR")
                    l7, i7, l8, i8 = form_row_2col()
                    field_label(l7, f"Bill Rate ({curr})")
                    bill_rate = i7.number_input("Bill Rate", min_value=0.0, value=2500.0, step=100.0, label_visibility="collapsed")
                    field_label(l8, f"Cost Rate ({curr})")
                    auto_cost = hr_cost_map.get(sel_u["login_id"], 0.0)
                    if can_view_comp:
                        cost_rate = i8.number_input("Cost Rate", min_value=0.0, value=auto_cost, step=50.0, label_visibility="collapsed")
                    else:
                        i8.info("🔒 Auto-linked from HR")
                        cost_rate = auto_cost

                    p_start = date.fromisoformat(str(sel_p.get("start_date") or date.today())[:10])
                    p_end = date.fromisoformat(str(sel_p.get("end_date") or date.today())[:10])
                    l9, i9, l10, i10 = form_row_2col()
                    field_label(l9, "Start Date *")
                    a_start = i9.date_input("Start Date", value=max(p_start, date.today()), label_visibility="collapsed")
                    field_label(l10, "End Date *")
                    a_end = i10.date_input("End Date", value=max(p_end, a_start), label_visibility="collapsed")

                    l11, i11, _, _ = form_row_2col()
                    field_label(l11, "Staffing Notes")
                    notes = i11.text_input("Staffing Notes", placeholder="Optional allocation remarks", label_visibility="collapsed")

                    if st.form_submit_button("✅ Save Resource Allocation", type="primary"):
                        if a_end < a_start:
                            st.error("Allocation End Date cannot be earlier than Start Date.")
                        else:
                            is_bill = bill_type_map[bill_type_lbl]
                            eff_bill = float(bill_rate) if is_bill else 0.0
                            emp_id, pid = sel_u["login_id"], sel_p["project_id"]
                            cur_pct = sum(
                                float(x.get("allocation_pct") or 100.0) for x in allocs
                                if x["employee_login_id"] == emp_id and x["project_id"] != pid
                                and str(x.get("end_date") or "2099-12-31")[:10] >= str(a_start)
                            )
                            if not can_view_comp or float(cost_rate) == 0.0:
                                 cost_rate = hr_cost_map.get(emp_id, float(cost_rate))

                            payload = {
                                "tenant_id": tenant_id, "project_id": pid, "employee_login_id": emp_id,
                                "project_role": proj_role, "allocation_pct": float(alloc_pct),
                                "is_billable_resource": is_bill, "booking_status": f"{booking_st} ({bill_type_lbl})",
                                "bill_rate": eff_bill, "cost_rate": float(cost_rate),
                                "start_date": str(a_start), "end_date": str(a_end),
                                "notes": notes.strip(), "allocated_by": actor_login_id,
                                "updated_at": datetime.now(timezone.utc).isoformat(),
                            }
                            existing = [x for x in allocs if x["project_id"] == pid and x["employee_login_id"] == emp_id]
                            if existing:
                                sb.table("ll_allocations").update(payload).eq("alloc_id", existing[0]["alloc_id"]).execute()
                            else:
                                sb.table("ll_allocations").insert(payload).execute()
                                sb.table("ll_rate_history").insert({
                                    "tenant_id": tenant_id, "project_id": pid, "employee_login_id": emp_id,
                                    "bill_rate": eff_bill, "cost_rate": float(cost_rate),
                                    "effective_from": str(a_start), "created_by": actor_login_id,
                                }).execute()
                            if cur_pct + float(alloc_pct) > 100.0:
                                st.warning(f"⚠️ Over-Allocation Alert: **{user_name_map.get(emp_id, emp_id)}** is now at **{cur_pct + float(alloc_pct):.0f}%**!")
                            st.success(f"Allocated **{user_name_map.get(emp_id, emp_id)}** ({alloc_pct:.0f}%) to **{sel_p['project_code']}**!")
                            st.rerun()
    else:
        st.info("🔒 View-only mode: Ask an Admin to enable `can_allocate_resources` on your role in **Admin -> Roles & Permissions**.")

    if not allocs:
        st.info("No client project allocations recorded yet.")
        return

    rows = []
    for a in allocs:
        p = a.get("ll_projects") or {}
        emp_id = a["employee_login_id"]
        b_rate, c_rate = float(a.get("bill_rate") or 0.0), float(a.get("cost_rate") or 0.0)
        margin = ((b_rate - c_rate) / b_rate * 100) if b_rate > 0 else 0.0
        rows.append({
            "Alloc ID": a["alloc_id"], "Project": f"{p.get('project_code')} — {p.get('project_name')}",
            "Client": p.get("client_name", ""), "Employee": user_name_map.get(emp_id, emp_id),
            "Project Role": a.get("project_role") or "Consultant",
            "Allocation %": f"{float(a.get('allocation_pct') or 100):.0f}%",
            "Billability": "Billable" if a.get("is_billable_resource", True) else "Non-Billable / Shadow",
            "Status": a.get("booking_status") or "Confirmed",
            "Start Date": str(a.get("start_date") or "")[:10], "End Date": str(a.get("end_date") or "")[:10],
            "Bill Rate": b_rate, "Cost Rate": c_rate if can_view_comp else "🔒 HR Restricted", "Gross Margin %": f"{margin:.1f}%" if can_view_comp else "🔒 HR Restricted",
        })
    st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)

    if can_allocate:
        with st.expander("🗑️ Remove / Release Allocation", expanded=False):
            del_opts = {f"#{r['Alloc ID']} | {r['Employee']} -> {r['Project']} ({r['Allocation %']})": r["Alloc ID"] for r in rows}
            sel_del = st.selectbox("Select Allocation to Release", list(del_opts.keys()), key="del_alloc_sel")
            if st.button("Release Resource from Project", key="del_alloc_btn"):
                sb.table("ll_allocations").delete().eq("alloc_id", del_opts[sel_del]).execute()
                st.success("Resource allocation released.")
                st.rerun()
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
