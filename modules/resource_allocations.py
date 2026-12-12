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


@st.dialog("➕ Quick Allocate Remaining Capacity")
def _open_quick_alloc_modal(tenant_id: str, actor_login_id: str, emp_id: str, emp_name: str,
                            wk_start_str: str, rem_pct: float, visible_projs: list[dict],
                            roles_list: list[str], bill_type_map: dict, status_list: list[str],
                            hr_cost_map: dict, all_allocs: list[dict], enforce_cap: bool):
    from modules.governance_ops import is_date_in_locked_period

    sb = get_supabase()
    p_opts = {f"{p['project_code']} — {p['project_name']} ({p['client_name']})": p for p in visible_projs}
    sel_p = p_opts[st.selectbox("Target Project *", list(p_opts.keys()), key="mdl_alloc_proj")]

    proj_start = date.fromisoformat(str(sel_p.get("start_date") or date.today())[:10])
    proj_end = date.fromisoformat(str(sel_p.get("end_date") or "2099-12-31")[:10])
    clicked_dt = date.fromisoformat(wk_start_str[:10])
    def_start = min(max(clicked_dt, proj_start), proj_end)
    def_end = proj_end if proj_end >= def_start else def_start

    st.caption(f"**Resource:** {emp_name} (`{emp_id}`) · **SOW Window:** `{proj_start}` → `{proj_end}`")

    l1, i1, l2, i2 = form_row_2col()
    field_label(l1, "Start Date *")
    a_start = i1.date_input("Start", value=def_start, min_value=proj_start, max_value=proj_end, key="mdl_sd", label_visibility="collapsed")
    field_label(l2, "End Date *")
    a_end = i2.date_input("End", value=max(def_end, a_start), min_value=proj_start, max_value=proj_end, key="mdl_ed", label_visibility="collapsed")

    cur_used = _overlapping_alloc_pct(all_allocs, emp_id, str(a_start), str(a_end))
    live_rem = max(0.0, 100.0 - cur_used)
    if enforce_cap and live_rem <= 0:
        st.error(f"⛔ **0% Capacity Available:** {emp_name} is already 100% allocated between `{a_start}` and `{a_end}`.")
    else:
        st.info(f"📊 **Live Availability ({a_start} → {a_end}):** `{live_rem:.0f}%` free (`{cur_used:.0f}%` already allocated)")

    leaves_hit = sb.table("ll_leave_requests").select("leave_type, start_date, end_date").eq("tenant_id", tenant_id).eq("employee_login_id", emp_id).eq("status", "Approved").lte("start_date", str(a_end)).gte("end_date", str(a_start)).execute().data or []
    if leaves_hit:
        st.warning(f"🏖️ **Leave Overlap Notice:** Approved leave ({leaves_hit[0]['leave_type']}: {leaves_hit[0]['start_date']} → {leaves_hit[0]['end_date']}) during this window.")

    l3, i3, l4, i4 = form_row_2col()
    field_label(l3, "Allocation % *")
    default_pct = min(100.0, max(5.0, live_rem if live_rem > 0 else rem_pct))
    alloc_pct = i3.number_input("Allocation %", min_value=5.0, max_value=100.0, value=default_pct, step=5.0, key="mdl_pct", label_visibility="collapsed")
    field_label(l4, "Project Role *")
    proj_role = i4.selectbox("Project Role", roles_list, key="mdl_role", label_visibility="collapsed")

    curr = sel_p.get("currency", "INR")
    l5, i5, l6, i6 = form_row_2col()
    field_label(l5, "Billability *")
    bill_lbl = i5.selectbox("Billability", list(bill_type_map.keys()), key="mdl_bill", label_visibility="collapsed")
    field_label(l6, f"Bill Rate ({curr})")
    bill_rate = i6.number_input("Bill Rate", min_value=0.0, value=2500.0, step=100.0, key="mdl_rate", label_visibility="collapsed")

    field_label(st.container(), "Booking Status")
    booking_st = st.selectbox("Booking Status", status_list, key="mdl_st", label_visibility="collapsed")

    if st.button("✅ Allocate Remaining Capacity", type="primary", use_container_width=True, key="mdl_save_btn"):
        locked, lock_lbl = is_date_in_locked_period(sb, tenant_id, a_start)
        same_proj_overlap = [
            a for a in all_allocs
            if a["employee_login_id"] == emp_id
            and a["project_id"] == sel_p["project_id"]
            and str(a.get("start_date") or "2000-01-01")[:10] <= str(a_end)
            and str(a.get("end_date") or "2099-12-31")[:10] >= str(a_start)
        ]

        if locked:
            st.error(f"Blocked: Start Date falls inside locked accounting period **{lock_lbl}**.")
        elif a_end < a_start:
            st.error("End Date cannot be earlier than Start Date.")
        elif a_start < proj_start or a_end > proj_end:
            st.error(f"Allocation dates must stay within project SOW dates (`{proj_start}` → `{proj_end}`).")
        elif same_proj_overlap:
            st.error(f"{emp_name} is already assigned to **{sel_p['project_code']}** during these dates. Use **✏️ Update Existing Assignment** to adjust their %.")
        elif enforce_cap and (cur_used + float(alloc_pct) > 100.0):
            st.error(f"Blocked: Only **{live_rem:.0f}%** capacity is available across `{a_start}` → `{a_end}`.")
        else:
            is_bill = bill_type_map[bill_lbl]
            sb.table("ll_allocations").insert({
                "tenant_id": tenant_id, "project_id": sel_p["project_id"], "employee_login_id": emp_id,
                "project_role": proj_role, "allocation_pct": float(alloc_pct),
                "weekly_cap_hrs": round(40.0 * float(alloc_pct) / 100.0, 1),
                "is_billable_resource": is_bill, "booking_status": f"{booking_st} ({bill_lbl})",
                "bill_rate": float(bill_rate) if is_bill else 0.0, "cost_rate": hr_cost_map.get(emp_id, 0.0),
                "start_date": str(a_start), "end_date": str(a_end), "allocated_by": actor_login_id,
            }).execute()
            st.query_params.clear()
            st.toast(f"Allocated {emp_name} ({alloc_pct:.0f}%) to {sel_p['project_code']}!", icon="✅")
            st.rerun()
def render_resource_allocations(actor_login_id: str, tenant_id: str, can_allocate: bool, can_manage_master: bool = False):
    """Enterprise Resource Allocation Manager with Top Tabs, Clickable Timeline & 100% Cap Guard."""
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
            sample_row={"project_code": "PRJ-01", "employee_login_id": "priya.k", "project_role": "Senior Developer", "allocation_pct": 50, "billability": "Billable", "bill_rate": 2800, "start_date": str(date.today()), "end_date": str(date.today() + timedelta(days=90))},
            export_df=pd.DataFrame(), file_prefix="Resource_Allocations", on_import_callback=_bulk_import_allocs,
        )
    top_tab_labels = []
    if cfg.get("enable_visual_scheduler", True):
        top_tab_labels.append("🗓️ Visual Resource Scheduler")
    top_tab_labels.append("📋 Allocation Ledger")
    if can_allocate and visible_projs and users:
        top_tab_labels.extend(["➕ New Resource Allocation (<100% Available)", "✏️ Update Existing Assignment"])

    top_tabs = st.tabs(top_tab_labels)
    tab_map = dict(zip(top_tab_labels, top_tabs))

    proj_filter_opts = {"All Accessible Projects": None}
    for p in visible_projs:
        proj_filter_opts[f"{p['project_code']} — {p['project_name']} ({p['client_name']})"] = p["project_id"]

    if "🗓️ Visual Resource Scheduler" in tab_map:
        with tab_map["🗓️ Visual Resource Scheduler"]:
            import html as _html

            if "sched_anchor_mon" not in st.session_state:
                st.session_state.sched_anchor_mon = date.today() - timedelta(days=date.today().weekday())

            c_prev, c_tod, c_next, c_hz, c_grp, c_flt, c_prj = st.columns([0.75, 0.85, 0.75, 1.15, 1.3, 1.5, 1.8])
            if c_prev.button("◀ Prev", use_container_width=True, key="sch_prev"):
                st.session_state.sched_anchor_mon -= timedelta(days=7)
                st.rerun()
            if c_tod.button("Today", use_container_width=True, key="sch_today"):
                st.session_state.sched_anchor_mon = date.today() - timedelta(days=date.today().weekday())
                st.rerun()
            if c_next.button("Next ▶", use_container_width=True, key="sch_next"):
                st.session_state.sched_anchor_mon += timedelta(days=7)
                st.rerun()
            num_wks = c_hz.selectbox("Horizon", [8, 12, 16], index=1, format_func=lambda n: f"{n} Weeks", key="sch_hz", label_visibility="collapsed")
            group_mode = c_grp.selectbox("Grouping", ["Group by Role", "Flat Team List"], key="sch_grp", label_visibility="collapsed")
            cap_flt = c_flt.selectbox("Filter", ["All Staff", "Over-Allocated (>100%)", "Under-Allocated (<100%)", "On Bench (0%)"], key="sch_flt", label_visibility="collapsed")
            sch_proj_lbl = c_prj.selectbox("Project", list(proj_filter_opts.keys()), key="sch_proj_flt", label_visibility="collapsed")
            sch_pid = proj_filter_opts[sch_proj_lbl]

            sch_scoped = [
                a for a in all_allocs
                if (sch_pid is None and a["project_id"] in visible_pids) or (a["project_id"] == sch_pid)
            ]
            cur_mon = st.session_state.sched_anchor_mon
            weeks = [cur_mon + timedelta(days=7 * i) for i in range(num_wks)]

            qp = st.query_params
            if qp.get("qa_emp") and can_allocate and visible_projs:
                qa_emp = str(qp.get("qa_emp"))
                qa_wk = str(qp.get("qa_wk") or cur_mon)
                qa_rem = float(qp.get("qa_rem") or 100.0)
                st.query_params.clear()
                _open_quick_alloc_modal(
                    tenant_id, actor_login_id, qa_emp, user_name_map.get(qa_emp, qa_emp),
                    qa_wk, qa_rem, visible_projs, roles_list, bill_type_map, status_list,
                    hr_cost_map, all_allocs, bool(cfg.get("enforce_100pct_alloc_cap", True)),
                )

            profs = {p["login_id"]: p for p in (sb.table("ll_employee_profiles").select("login_id, designation, department").eq("tenant_id", tenant_id).execute().data or [])}
            leaves = sb.table("ll_leave_requests").select("employee_login_id, start_date, end_date, leave_type, day_portion").eq("tenant_id", tenant_id).eq("status", "Approved").execute().data or []

            def _pill(pct: float, on_leave: bool = False, is_group: bool = False, emp_id: str = "", wk_str: str = "") -> str:
                if on_leave and pct == 0 and not is_group:
                    return '<span class="fs-pill fs-off">Time Off</span>'
                if pct > 100:
                    return f'<span class="fs-pill fs-over">{pct:.0f}%</span>'
                if pct >= 100:
                    return '<span class="fs-pill fs-full">✓ Full</span>' if not is_group else f'<span class="fs-pill fs-full">{pct:.0f}%</span>'
                cls = "fs-opt" if pct >= 80 else ("fs-low" if pct > 0 else "fs-zero")
                badge = f'<span class="fs-pill {cls}">{pct:.0f}%</span>'
                if not is_group and can_allocate and emp_id and wk_str:
                    rem = max(5.0, 100.0 - pct)
                    href = f"?qa_emp={_html.escape(emp_id)}&qa_wk={_html.escape(wk_str)}&qa_rem={rem:.0f}"
                    return f'<a href="{href}" target="_self" title="Click to allocate remaining {rem:.0f}%" style="text-decoration:none;">{badge}</a>'
                return badge

            bar_palette = ["#a855f7", "#ec4899", "#3b82f6", "#10b981", "#f59e0b", "#6366f1"]
            emp_records = []
            for u in users:
                eid = u["login_id"]
                u_allocs = [a for a in sch_scoped if a["employee_login_id"] == eid]
                if sch_pid is not None and not u_allocs:
                    continue
                p_meta = profs.get(eid) or {}
                role_lbl = p_meta.get("designation") or (u_allocs[0].get("project_role") if u_allocs else None) or str(u.get("role") or "Consultant").title()
                wk_pcts, wk_leaves = [], []
                for w_dt in weeks:
                    ws, we = str(w_dt), str(w_dt + timedelta(days=6))
                    matches = [a for a in u_allocs if str(a.get("start_date") or "2000-01-01")[:10] <= we and str(a.get("end_date") or "2099-12-31")[:10] >= ws]
                    wk_pcts.append(sum(float(m.get("allocation_pct") or 100.0) for m in matches))
                    has_lv = any(str(l.get("start_date") or "")[:10] <= we and str(l.get("end_date") or "")[:10] >= ws for l in leaves if l["employee_login_id"] == eid)
                    wk_leaves.append(has_lv)
                max_p, avg_p = max(wk_pcts or [0]), (sum(wk_pcts) / len(wk_pcts)) if wk_pcts else 0
                if cap_flt == "Over-Allocated (>100%)" and max_p <= 100:
                    continue
                if cap_flt == "Under-Allocated (<100%)" and not (0 < avg_p < 100):
                    continue
                if cap_flt == "On Bench (0%)" and max_p > 0:
                    continue
                emp_records.append({
                    "eid": eid, "name": user_name_map.get(eid, eid), "role": role_lbl,
                    "allocs": u_allocs, "wk_pcts": wk_pcts, "wk_leaves": wk_leaves,
                })

            if not emp_records:
                st.info("No resources match the selected filter.")
            else:
                groups = {}
                for er in emp_records:
                    groups.setdefault(er["role"] if group_mode == "Group by Role" else "All Team Members", []).append(er)

                css = """<style>
                .fs-wrap{overflow-x:auto;border:1px solid #e2e8f0;border-radius:10px;background:#fff;font-family:Inter,sans-serif;}
                .fs-tbl{width:100%;border-collapse:collapse;font-size:12.5px;}
                .fs-tbl th{background:#f8fafc;color:#475569;font-weight:600;padding:8px 6px;border-bottom:1px solid #e2e8f0;text-align:center;min-width:74px;white-space:nowrap;}
                .fs-tbl th.fs-sticky,.fs-tbl td.fs-sticky{position:sticky;left:0;background:#fff;z-index:2;text-align:left;min-width:225px;max-width:240px;padding:8px 12px;border-right:1px solid #e2e8f0;}
                .fs-tbl th.fs-sticky{background:#f8fafc;z-index:3;}
                .fs-grp td{background:#f1f5f9!important;font-weight:700;color:#1e293b;border-top:1px solid #cbd5e1;border-bottom:1px solid #e2e8f0;padding:7px 6px;}
                .fs-emp td{border-bottom:1px solid #f1f5f9;padding:6px 5px;text-align:center;}
                .fs-pill{display:inline-block;width:64px;padding:4px 0;border-radius:6px;font-weight:600;font-size:11.5px;text-align:center;}
                .fs-low{background:#e0f2fe;color:#0369a1;cursor:pointer;}
                .fs-opt{background:#dcfce7;color:#15803d;cursor:pointer;}
                .fs-full{background:#bbf7d0;color:#14532d;border:1px solid #86efac;}
                .fs-over{background:#fecdd3;color:#be123c;font-weight:700;}
                .fs-off{background:#e2e8f0;color:#475569;}
                .fs-zero{background:#f8fafc;color:#94a3b8;cursor:pointer;}
                .fs-sub td{background:#fafaf9!important;border-bottom:1px solid #f1f5f9;padding:4px 4px;}
                .fs-bar{border-radius:999px;color:#fff;font-size:11px;font-weight:600;padding:3px 10px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;text-align:left;}
                .fs-lvbar{border-radius:999px;background:#cbd5e1;color:#334155;font-size:11px;font-weight:600;padding:3px 10px;text-align:center;}
                </style>"""

                th_cells = "".join(f"<th>{w.strftime('%d %b')}<br><span style='font-weight:400;font-size:10px;color:#94a3b8;'>W{w.isocalendar()[1]}</span></th>" for w in weeks)
                body_html = []
                for g_name, members in groups.items():
                    if group_mode == "Group by Role":
                        g_cells = "".join(f"<td>{_pill(sum(m['wk_pcts'][i] for m in members) / len(members), is_group=True)}</td>" for i in range(num_wks))
                        body_html.append(f"<tr class='fs-grp'><td class='fs-sticky'>▾ {_html.escape(g_name)} ({len(members)})</td>{g_cells}</tr>")
                    for m in members:
                        e_cells = "".join(f"<td>{_pill(m['wk_pcts'][i], m['wk_leaves'][i], emp_id=m['eid'], wk_str=str(weeks[i]))}</td>" for i in range(num_wks))
                        body_html.append(f"<tr class='fs-emp'><td class='fs-sticky'><b>{_html.escape(m['name'])}</b><br><span style='font-size:11px;color:#64748b;'>{_html.escape(m['role'])}</span></td>{e_cells}</tr>")
            bar_palette = ["#a855f7", "#ec4899", "#3b82f6", "#10b981", "#f59e0b", "#6366f1"]
            emp_records = []
            for u in users:
                eid = u["login_id"]
                u_allocs = [a for a in sch_scoped if a["employee_login_id"] == eid]
                if sch_pid is not None and not u_allocs:
                    continue
                p_meta = profs.get(eid) or {}
                role_lbl = p_meta.get("designation") or (u_allocs[0].get("project_role") if u_allocs else None) or str(u.get("role") or "Consultant").title()
                wk_pcts, wk_leaves = [], []
                for w_dt in weeks:
                    ws, we = str(w_dt), str(w_dt + timedelta(days=6))
                    matches = [a for a in u_allocs if str(a.get("start_date") or "2000-01-01")[:10] <= we and str(a.get("end_date") or "2099-12-31")[:10] >= ws]
                    wk_pcts.append(sum(float(m.get("allocation_pct") or 100.0) for m in matches))
                    has_lv = any(str(l.get("start_date") or "")[:10] <= we and str(l.get("end_date") or "")[:10] >= ws for l in leaves if l["employee_login_id"] == eid)
                    wk_leaves.append(has_lv)
                max_p, avg_p = max(wk_pcts or [0]), (sum(wk_pcts) / len(wk_pcts)) if wk_pcts else 0
                if cap_flt == "Over-Allocated (>100%)" and max_p <= 100:
                    continue
                if cap_flt == "Under-Allocated (<100%)" and not (0 < avg_p < 100):
                    continue
                if cap_flt == "On Bench (0%)" and max_p > 0:
                    continue
                emp_records.append({
                    "eid": eid, "name": user_name_map.get(eid, eid), "role": role_lbl,
                    "allocs": u_allocs, "wk_pcts": wk_pcts, "wk_leaves": wk_leaves,
                })

            if not emp_records:
                st.info("No resources match the selected filter.")
            else:
                groups = {}
                for er in emp_records:
                    groups.setdefault(er["role"] if group_mode == "Group by Role" else "All Team Members", []).append(er)

                css = (
                    "<style>"
                    ".fs-wrap{overflow-x:auto;border:1px solid #e2e8f0;border-radius:10px;background:#fff;font-family:Inter,sans-serif;}"
                    ".fs-tbl{width:100%;border-collapse:collapse;font-size:12.5px;}"
                    ".fs-tbl th{background:#f8fafc;color:#475569;font-weight:600;padding:8px 6px;border-bottom:1px solid #e2e8f0;text-align:center;min-width:74px;white-space:nowrap;}"
                    ".fs-tbl th.fs-sticky,.fs-tbl td.fs-sticky{position:sticky;left:0;background:#fff;z-index:2;text-align:left;min-width:225px;max-width:240px;padding:8px 12px;border-right:1px solid #e2e8f0;}"
                    ".fs-tbl th.fs-sticky{background:#f8fafc;z-index:3;}"
                    ".fs-grp td{background:#f1f5f9!important;font-weight:700;color:#1e293b;border-top:1px solid #cbd5e1;border-bottom:1px solid #e2e8f0;padding:7px 6px;}"
                    ".fs-emp td{border-bottom:1px solid #f1f5f9;padding:6px 5px;text-align:center;}"
                    ".fs-pill{display:inline-block;width:64px;padding:4px 0;border-radius:6px;font-weight:600;font-size:11.5px;text-align:center;}"
                    ".fs-low{background:#e0f2fe;color:#0369a1;cursor:pointer;}"
                    ".fs-opt{background:#dcfce7;color:#15803d;cursor:pointer;}"
                    ".fs-full{background:#bbf7d0;color:#14532d;border:1px solid #86efac;}"
                    ".fs-over{background:#fecdd3;color:#be123c;font-weight:700;}"
                    ".fs-off{background:#e2e8f0;color:#475569;}"
                    ".fs-zero{background:#f8fafc;color:#94a3b8;cursor:pointer;}"
                    ".fs-sub td{background:#fafaf9!important;border-bottom:1px solid #f1f5f9;padding:4px 4px;}"
                    ".fs-bar{border-radius:999px;color:#fff;font-size:11px;font-weight:600;padding:3px 10px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;text-align:left;}"
                    ".fs-lvbar{border-radius:999px;background:#cbd5e1;color:#334155;font-size:11px;font-weight:600;padding:3px 10px;text-align:center;}"
                    "</style>"
                )

                th_cells = "".join(f"<th>{w.strftime('%d %b')}<br><span style='font-weight:400;font-size:10px;color:#94a3b8;'>W{w.isocalendar()[1]}</span></th>" for w in weeks)
                body_html = []
                for g_name, members in groups.items():
                    if group_mode == "Group by Role":
                        g_cells = "".join(f"<td>{_pill(sum(m['wk_pcts'][i] for m in members) / len(members), is_group=True)}</td>" for i in range(num_wks))
                        body_html.append(f"<tr class='fs-grp'><td class='fs-sticky'>▾ {_html.escape(g_name)} ({len(members)})</td>{g_cells}</tr>")
                    for m in members:
                        e_cells = "".join(f"<td>{_pill(m['wk_pcts'][i], m['wk_leaves'][i], emp_id=m['eid'], wk_str=str(weeks[i]))}</td>" for i in range(num_wks))
                        body_html.append(f"<tr class='fs-emp'><td class='fs-sticky'><b>{_html.escape(m['name'])}</b><br><span style='font-size:11px;color:#64748b;'>{_html.escape(m['role'])}</span></td>{e_cells}</tr>")
                        for idx_a, a in enumerate(m["allocs"]):
                            p = a.get("ll_projects") or {}
                            a_s = str(a.get("start_date") or "2000-01-01")[:10]
                            a_e = str(a.get("end_date") or "2099-12-31")[:10]
                            flags = [a_s <= str(w + timedelta(days=6)) and a_e >= str(w) for w in weeks]
                            if not any(flags):
                                continue
                            first_i, last_i = flags.index(True), len(flags) - 1 - flags[::-1].index(True)
                            span = last_i - first_i + 1
                            wk_h = float(a.get("weekly_cap_hrs") or 40.0)
                            color = bar_palette[idx_a % len(bar_palette)]
                            lbl = f"{wk_h:.0f}h | {wk_h / 5.0:.1f}h/day · {p.get('project_code', '')} {p.get('project_name', '')}"
                            cells = ["<td></td>"] * first_i + [f"<td colspan='{span}'><div class='fs-bar' style='background:{color};' title='{_html.escape(lbl)}'>{_html.escape(lbl)}</div></td>"] + ["<td></td>"] * (num_wks - last_i - 1)
                            body_html.append(f"<tr class='fs-sub'><td class='fs-sticky' style='padding-left:24px;'><span style='background:{color};color:#fff;padding:1px 6px;border-radius:4px;font-size:10px;font-weight:700;'>{_html.escape(str(p.get('project_code') or 'PRJ'))}</span> <span style='font-size:11.5px;color:#334155;'>{_html.escape(str(p.get('project_name') or ''))}</span></td>{''.join(cells)}</tr>")
                        if any(m["wk_leaves"]):
                            l_first = m["wk_leaves"].index(True)
                            l_last = len(m["wk_leaves"]) - 1 - m["wk_leaves"][::-1].index(True)
                            l_span = l_last - l_first + 1
                            l_cells = ["<td></td>"] * l_first + ["<td colspan='" + str(l_span) + "'><div class='fs-lvbar'>🏖️ Approved Leave / Time Off</div></td>"] + ["<td></td>"] * (num_wks - l_last - 1)
                            body_html.append(f"<tr class='fs-sub'><td class='fs-sticky' style='padding-left:24px;color:#64748b;font-size:11px;'>Non-project time</td>{''.join(l_cells)}</tr>")

                st.markdown(f"{css}<div class='fs-wrap'><table class='fs-tbl'><thead><tr><th class='fs-sticky'>Role / Consultant</th>{th_cells}</tr></thead><tbody>{''.join(body_html)}</tbody></table></div>", unsafe_allow_html=True)
                st.caption("Tip: Click any **< 100%** badge (`0%`, blue `1–79%`, or green `80–99%`) to allocate remaining capacity. Legend: 🟢 **✓ Full** 100% | 🔴 **>100%** Over-Allocated | ⚪ **Time Off** Approved Leave")
    with tab_map["📋 Allocation Ledger"]:
        picked_proj_lbl = st.selectbox("🔍 Filter Allocations by Project", list(proj_filter_opts.keys()), key="alloc_proj_scope_flt")
        picked_pid = proj_filter_opts[picked_proj_lbl]
        scoped_allocs = [
            a for a in all_allocs
            if (picked_pid is None and a["project_id"] in visible_pids) or (a["project_id"] == picked_pid)
        ]
        if not scoped_allocs:
            st.info("No active resource allocations found for this selection.")
        else:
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

    if "➕ New Resource Allocation (<100% Available)" in tab_map:
        with tab_map["➕ New Resource Allocation (<100% Available)"]:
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
                    a_start = i7.date_input("Start", value=max(p_start, date.today()), min_value=p_start, max_value=p_end, label_visibility="collapsed")
                    field_label(l8, "End Date *")
                    a_end = i8.date_input("End", value=max(p_end, a_start), min_value=p_start, max_value=p_end, label_visibility="collapsed")

                    if st.form_submit_button("✅ Allocate Resource", type="primary"):
                        emp_id = sel_u["login_id"]
                        cur_used = _overlapping_alloc_pct(all_allocs, emp_id, str(a_start), str(a_end))
                        if a_end < a_start:
                            st.error("End Date cannot be earlier than Start Date.")
                        elif a_start < p_start or a_end > p_end:
                            st.error(f"Allocation dates must stay within project SOW dates (`{p_start}` → `{p_end}`).")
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
    if "✏️ Update Existing Assignment" in tab_map:
        with tab_map["✏️ Update Existing Assignment"]:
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
