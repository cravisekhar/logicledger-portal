import pandas as pd
import streamlit as st
from shared.db import get_supabase


def open_entity(entity_type: str, entity_id, label: str = ""):
    """Pushes a 360-degree entity record onto the global drill-down stack."""
    stack = st.session_state.setdefault("drill_stack", [])
    stack.append({"type": entity_type, "id": entity_id, "label": label or str(entity_id)})
    st.rerun()


def clear_drilldown():
    st.session_state["drill_stack"] = []


def render_active_drilldown(tenant_id: str, actor_login_id: str) -> bool:
    """If drill_stack is non-empty, renders breadcrumb + deep 360 view and returns True."""
    stack = st.session_state.get("drill_stack") or []
    if not stack:
        return False

    top = stack[-1]
    c_back, c_bc, c_close = st.columns([1.1, 6.5, 1.2])
    if c_back.button("← Back", key="dd_back_btn", use_container_width=True):
        stack.pop()
        st.rerun()
    trail = "  ›  ".join([f"{x['type'].title()}: **{x['label']}**" for x in stack])
    c_bc.markdown(f"<div style='padding-top:6px; font-size:0.92rem; color:#475569;'>🏠 Workspace  ›  {trail}</div>", unsafe_allow_html=True)
    if c_close.button("✕ Close 360°", key="dd_close_btn", use_container_width=True):
        st.session_state["drill_stack"] = []
        st.rerun()

    st.divider()
    etype, eid = top["type"], top["id"]
    sb = get_supabase()
    if etype == "project":
        _render_project_360(sb, tenant_id, int(eid))
    elif etype == "resource":
        _render_resource_360(sb, tenant_id, str(eid))
    elif etype == "task":
        _render_task_360(sb, tenant_id, int(eid))
    elif etype == "client":
        _render_client_360(sb, tenant_id, str(eid))
    elif etype == "invoice":
        _render_invoice_360(sb, tenant_id, int(eid))
    return True


def _render_project_360(sb, tenant_id: str, project_id: int):
    p_res = sb.table("ll_projects").select("*").eq("project_id", project_id).execute().data
    if not p_res:
        st.error("Project not found.")
        return
    p = p_res[0]
    curr = p.get("currency", "INR")
    allocs = sb.table("ll_allocations").select("*").eq("project_id", project_id).execute().data or []
    tasks = sb.table("ll_tasks").select("*").eq("project_id", project_id).execute().data or []
    entries = sb.table("ll_timesheet_entries").select("*").eq("project_id", project_id).execute().data or []
    exps = sb.table("ll_expenses").select("*").eq("project_id", project_id).execute().data or []
    invs = sb.table("ll_invoices").select("*").eq("project_id", project_id).execute().data or []
    users_map = {u["login_id"]: u.get("full_name") or u["login_id"] for u in (sb.table("ll_users").select("login_id, full_name").execute().data or [])}

    day_cols = ["mon_hrs", "tue_hrs", "wed_hrs", "thu_hrs", "fri_hrs", "sat_hrs", "sun_hrs"]
    app_hrs = sum(sum(float(e.get(d) or 0) for d in day_cols) for e in entries if e.get("line_status") == "Approved")
    cap_hrs = float(p.get("cap_hours") or 0)
    prog_pct = min(100.0, round(app_hrs / cap_hrs * 100, 1)) if cap_hrs > 0 else 0.0
    billed_tot = sum(float(i.get("total_amount") or 0) for i in invs if i.get("status") != "Void")
    exp_tot = sum(float(x.get("amount") or 0) for x in exps if x.get("status") in ("Approved", "Reimbursed"))

    h1, h2 = st.columns([4, 1.5])
    h1.markdown(f"### 💼 {p['project_code']} — {p['project_name']}")
    h1.caption(f"Billing Model: **{p.get('billing_model')}** | PO: **`{p.get('client_po_number') or 'Pending'}`** | PM: **{users_map.get(p.get('pm_login_id'), p.get('pm_login_id') or '—')}**")
    if h2.button(f"🏢 Client: {p['client_name']} →", key=f"p360_cli_{project_id}", use_container_width=True):
        open_entity("client", p["client_name"], p["client_name"])

    k1, k2, k3, k4, k5 = st.columns(5)
    k1.metric("SOW Value", f"{curr} {float(p.get('contract_value') or 0):,.0f}")
    k2.metric("Hours Logged / Cap", f"{app_hrs:.1f} / {cap_hrs:.0f}h", f"{prog_pct:.0f}% Burned")
    k3.metric("Total Billed", f"{curr} {billed_tot:,.0f}")
    k4.metric("Approved Expenses", f"{curr} {exp_tot:,.0f}")
    k5.metric("Allocated Team", f"{len(allocs)} Member(s)", p.get("status", "Active"))

    t_ov, t_mem, t_tsk, t_fin = st.tabs([
        "📋 Overview", f"👥 Members ({len(allocs)})", f"✅ Tasks ({len(tasks)})", f"🧾 Invoices & Expenses ({len(invs) + len(exps)})"
    ])
    with t_ov:
        with st.container(border=True):
            st.progress(int(prog_pct), text=f"Hour Utilization: {prog_pct:.1f}%")
            st.write(f"**Start:** `{str(p.get('start_date'))[:10]}` | **End:** `{str(p.get('end_date'))[:10]}` | **Tax:** `{p.get('tax_type', '18% GST')}`")
            st.write(f"**Custom Attributes:** `{p.get('custom_data') or {}}`")

    with t_mem:
        for a in allocs:
            lid = a["employee_login_id"]
            nm = users_map.get(lid, lid)
            with st.container(border=True):
                m1, m2, m3, m4 = st.columns([2.5, 2, 2, 1.5])
                m1.markdown(f"**👤 {nm}** (`{lid}`)")
                m2.write(f"Role: **{a.get('project_role') or 'Consultant'}** ({float(a.get('allocation_pct') or 100):.0f}%)")
                m3.write(f"Rate: **{curr} {float(a.get('bill_rate') or 0):,.0f}/hr**")
                if m4.button("Open Resource →", key=f"p360_mem_{a['alloc_id']}", use_container_width=True):
                    open_entity("resource", lid, nm)

    with t_tsk:
        for t in tasks:
            t_hrs = sum(sum(float(e.get(d) or 0) for d in day_cols) for e in entries if e.get("task_id") == t["task_id"])
            with st.container(border=True):
                c_a, c_b, c_c, c_d = st.columns([3, 1.5, 1.5, 1.5])
                c_a.markdown(f"**#TSK-{t['task_id']} — {t['task_name']}**")
                c_b.write("Billable" if t.get("is_billable") else "Non-Billable")
                c_c.write(f"Logged: **{t_hrs:.1f} hrs**")
                if c_d.button("Open Task 360° →", key=f"p360_tsk_{t['task_id']}", use_container_width=True):
                    open_entity("task", t["task_id"], f"TSK-{t['task_id']}: {t['task_name']}")

    with t_fin:
        for inv in invs:
            with st.container(border=True):
                i1, i2, i3, i4 = st.columns([2.5, 2, 1.5, 1.5])
                i1.markdown(f"**🧾 {inv['invoice_number']}** (`{inv['invoice_date']}`)")
                i2.write(f"Total: **{inv['currency']} {float(inv['total_amount']):,.2f}**")
                i3.write(f"Status: `{inv['status']}`")
                if i4.button("View Invoice →", key=f"p360_inv_{inv['invoice_id']}", use_container_width=True):
                    open_entity("invoice", inv["invoice_id"], inv["invoice_number"])
def _render_resource_360(sb, tenant_id: str, login_id: str):
    from datetime import date
    u_res = sb.table("ll_users").select("*").eq("login_id", login_id).execute().data
    if not u_res:
        st.error("Resource not found.")
        return
    u = u_res[0]
    prof_res = sb.table("ll_employee_profiles").select("*").eq("login_id", login_id).execute().data
    prof = prof_res[0] if prof_res else {}
    allocs = sb.table("ll_allocations").select("*, ll_projects(project_id, project_code, project_name, client_name, currency, is_global)").eq("employee_login_id", login_id).execute().data or []
    client_allocs = [a for a in allocs if not (a.get("ll_projects") or {}).get("is_global")]
    bals = sb.table("ll_leave_balances").select("*").eq("employee_login_id", login_id).eq("leave_year", date.today().year).execute().data or []

    tot_alloc_pct = sum(float(a.get("allocation_pct") or 100) for a in client_allocs if str(a.get("end_date") or "2099-12-31")[:10] >= str(date.today()))
    st.markdown(f"### 👤 {u.get('full_name') or login_id} (`{login_id}`)")
    st.caption(f"Designation: **{prof.get('designation', 'Consultant')}** | Dept: **{prof.get('department', 'Delivery')}** | Location: **{prof.get('work_location', 'Hyderabad - India')}**")

    k1, k2, k3 = st.columns(3)
    k1.metric("Active Allocation", f"{tot_alloc_pct:.0f}%", f"{max(0.0, 100.0 - tot_alloc_pct):.0f}% Bench")
    k2.metric("Assigned Projects", len(client_allocs))
    k3.metric("System Role", u.get("role", "").upper())

    for a in client_allocs:
        p = a.get("ll_projects") or {}
        with st.container(border=True):
            c1, c2, c3, c4 = st.columns([2.5, 2, 2, 1.5])
            c1.markdown(f"**💼 {p.get('project_code')} — {p.get('project_name')}**")
            c2.write(f"Role: **{a.get('project_role') or 'Consultant'}** ({float(a.get('allocation_pct') or 100):.0f}%)")
            c3.write(f"`{str(a.get('start_date'))[:10]} → {str(a.get('end_date'))[:10]}`")
            if c4.button("Open Project →", key=f"r360_p_{a['alloc_id']}", use_container_width=True):
                open_entity("project", p["project_id"], f"{p.get('project_code')} — {p.get('project_name')}")

    if bals:
        st.markdown("#### 🏖️ Leave Balances")
        st.dataframe(pd.DataFrame([{
            "Leave Type": b["leave_type"], "Quota": float(b["allocated_days"]),
            "Used": float(b["used_days"]), "Available": float(b["allocated_days"]) - float(b["used_days"])
        } for b in bals]), use_container_width=True, hide_index=True)


def _render_task_360(sb, tenant_id: str, task_id: int):
    t_res = sb.table("ll_tasks").select("*, ll_projects(project_id, project_code, project_name, client_name, start_date, end_date)").eq("task_id", task_id).execute().data
    if not t_res:
        st.error("Task not found.")
        return
    t = t_res[0]
    p = t.get("ll_projects") or {}
    entries = sb.table("ll_timesheet_entries").select("*, ll_timesheets(employee_login_id, week_start_date, status)").eq("task_id", task_id).execute().data or []
    users_map = {u["login_id"]: u.get("full_name") or u["login_id"] for u in (sb.table("ll_users").select("login_id, full_name").execute().data or [])}

    day_cols = ["mon_hrs", "tue_hrs", "wed_hrs", "thu_hrs", "fri_hrs", "sat_hrs", "sun_hrs"]
    tot_hrs = sum(sum(float(e.get(d) or 0) for d in day_cols) for e in entries)

    st.markdown(f"### Task # TSK-{task_id} — {t['task_name']}")
    left_card, right_card = st.columns([2.3, 1.2])
    with left_card.container(border=True):
        if p and st.button(f"🔵 Project: {p.get('project_code')} — {p.get('project_name')} →", key=f"t360_p_{task_id}"):
            open_entity("project", p["project_id"], f"{p.get('project_code')} — {p.get('project_name')}")
        st.write(f"**Billing:** {'Billable' if t.get('is_billable') else 'Non-Billable'} | **Client:** {p.get('client_name', 'Internal')}")
    with right_card.container(border=True):
        st.metric("Total Hours Logged", f"{tot_hrs:.1f} hrs")
        st.write(f"**Dates:** `{str(p.get('start_date') or '—')[:10]}` → `{str(p.get('end_date') or '—')[:10]}`")

    contribs = sorted({(e.get("ll_timesheets") or {}).get("employee_login_id") for e in entries if (e.get("ll_timesheets") or {}).get("employee_login_id")})
    for lid in contribs:
        nm = users_map.get(lid, lid)
        if st.button(f"👤 Contributor: {nm} (`{lid}`) →", key=f"t360_u_{task_id}_{lid}"):
            open_entity("resource", lid, nm)
def _render_client_360(sb, tenant_id: str, client_name: str):
    projs = [p for p in (sb.table("ll_projects").select("*").eq("client_name", client_name).execute().data or [])
             if (p.get("tenant_id") or "TENANT-DEFAULT") == tenant_id]
    invs = [i for i in (sb.table("ll_invoices").select("*").eq("client_name", client_name).execute().data or [])
            if (i.get("tenant_id") or "TENANT-DEFAULT") == tenant_id]

    st.markdown(f"### 🏢 Client Account 360° — {client_name}")
    k1, k2, k3 = st.columns(3)
    k1.metric("Engagements / SOWs", len(projs))
    k2.metric("Total Contract Value", f"{sum(float(p.get('contract_value') or 0) for p in projs):,.2f}")
    k3.metric("Total Invoiced", f"{sum(float(i.get('total_amount') or 0) for i in invs if i.get('status') != 'Void'):,.2f}")

    for p in projs:
        with st.container(border=True):
            c1, c2, c3 = st.columns([3, 2, 1.5])
            c1.markdown(f"**{p['project_code']} — {p['project_name']}** (`{p['billing_model']}`)")
            c2.write(f"Value: **{p.get('currency', 'INR')} {float(p.get('contract_value') or 0):,.2f}**")
            if c3.button("Open Project 360° →", key=f"c360_p_{p['project_id']}", use_container_width=True):
                open_entity("project", p["project_id"], f"{p['project_code']} — {p['project_name']}")


def _render_invoice_360(sb, tenant_id: str, invoice_id: int):
    inv_res = sb.table("ll_invoices").select("*").eq("invoice_id", invoice_id).execute().data
    if not inv_res:
        st.error("Invoice not found.")
        return
    inv = inv_res[0]
    lines = sb.table("ll_invoice_lines").select("*").eq("invoice_id", invoice_id).execute().data or []

    st.markdown(f"### 🧾 Invoice 360° — {inv['invoice_number']}")
    c1, c2, c3 = st.columns(3)
    c1.metric("Grand Total", f"{inv['currency']} {float(inv['total_amount']):,.2f}")
    c2.metric("Taxable Subtotal", f"{inv['currency']} {float(inv['subtotal_amount']):,.2f}")
    c3.metric("Status", inv["status"], f"Due: {inv.get('due_date', '')}")

    b1, b2 = st.columns(2)
    if b1.button(f"🏢 Client: {inv['client_name']} →", key=f"i360_c_{invoice_id}"):
        open_entity("client", inv["client_name"], inv["client_name"])
    if inv.get("project_id") and b2.button("💼 Open Linked Project 360° →", key=f"i360_p_{invoice_id}"):
        open_entity("project", inv["project_id"], f"Project #{inv['project_id']}")

    if lines:
        st.dataframe(pd.DataFrame([{
            "Type": l.get("line_type", ""), "Description": l["description"],
            "Hours/Qty": float(l.get("quantity_hrs") or 0), "Rate": float(l.get("unit_rate") or 0), "Amount": float(l.get("line_amount") or 0)
        } for l in lines]), use_container_width=True, hide_index=True)
