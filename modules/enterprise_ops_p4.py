from datetime import date, datetime, timedelta, timezone
import pandas as pd
import streamlit as st
from shared.db import get_supabase
from shared.custom_fields import render_custom_field_inputs, flatten_custom_columns, log_audit_event
from shared.form_grid import form_row_2col, field_label


def render_capacity_heatmap(tenant_id: str):
    """8-Week Resource Capacity & Over-Allocation Heatmap (under Reports)."""
    sb = get_supabase()
    st.subheader("🔥 8-Week Resource Capacity & Over-Allocation Heatmap")
    st.caption("Tracks active SOW allocations + approved leaves across the next 8 weeks. Highlights >100% over-bookings and bench availability.")

    today = date.today()
    monday = today - timedelta(days=today.weekday())
    weeks = [monday + timedelta(days=7 * i) for i in range(8)]
    week_labels = [w.strftime("%d %b") for w in weeks]

    users = [u for u in (sb.table("ll_users").select("*").eq("is_active", True).execute().data or [])
             if (u.get("tenant_id") or "TENANT-DEFAULT") == tenant_id and u.get("role") != "client"]
    allocs = sb.table("ll_allocations").select("*, ll_projects(status, is_global, tenant_id)").execute().data or []
    active_allocs = [
        a for a in allocs
        if not (a.get("ll_projects") or {}).get("is_global")
        and (a.get("ll_projects") or {}).get("status") == "Active"
        and ((a.get("ll_projects") or {}).get("tenant_id") or "TENANT-DEFAULT") == tenant_id
    ]
    leaves = sb.table("ll_leave_requests").select("*").eq("tenant_id", tenant_id).eq("status", "Approved").execute().data or []

    if not users:
        st.info("No active internal resources found.")
        return

    rows = []
    for u in users:
        lid = u["login_id"]
        row = {"Resource": u.get("full_name") or lid, "Role": u.get("role", "")}
        for w_start, w_lbl in zip(weeks, week_labels):
            w_end = w_start + timedelta(days=4)
            pct = sum(
                float(a.get("allocation_pct") or 100.0)
                for a in active_allocs
                if a["employee_login_id"] == lid
                and str(a.get("start_date") or "2000-01-01")[:10] <= str(w_end)
                and str(a.get("end_date") or "2099-12-31")[:10] >= str(w_start)
            )
            on_leave = any(
                str(l.get("start_date"))[:10] <= str(w_end) and str(l.get("end_date"))[:10] >= str(w_start)
                for l in leaves if l["employee_login_id"] == lid
            )
            tag = f"{pct:.0f}%" + (" 🏖️" if on_leave else "")
            row[w_lbl] = tag
        rows.append(row)

    df_hm = pd.DataFrame(rows)

    def _color_cell(val: str):
        num_str = str(val).split("%")[0].strip()
        try:
            v = float(num_str)
        except ValueError:
            return ""
        if v > 100:
            return "background-color: #FEE2E2; color: #991B1B; font-weight: 700;"
        if v >= 80:
            return "background-color: #DCFCE7; color: #166534; font-weight: 600;"
        if v > 0:
            return "background-color: #FEF3C7; color: #92400E;"
        return "background-color: #F1F5F9; color: #475569;"

    st.dataframe(df_hm.style.map(_color_cell, subset=week_labels), use_container_width=True, hide_index=True)
    st.caption("Legend: 🔴 **>100%** Over-Allocated | 🟢 **80–100%** Optimal | 🟡 **1–79%** Partial Bench | ⚪ **0%** Full Bench | 🏖️ Approved Leave")


def render_subcontractor_ledger(actor_login_id: str, tenant_id: str, can_manage: bool):
    """C2C / Subcontractor Vendor Cost & Margin Tracker (under Projects)."""
    sb = get_supabase()
    st.subheader("🤝 C2C Subcontractor & Vendor Cost Tracking")
    st.caption("Track third-party vendor contracts, contractor cost rates vs. client bill rates, and net pass-through margins.")

    projects = [p for p in (sb.table("ll_projects").select("*").eq("is_global", False).eq("status", "Active").execute().data or [])
                if (p.get("tenant_id") or "TENANT-DEFAULT") == tenant_id]
    proj_map = {p["project_id"]: p for p in projects}

    if can_manage and projects:
        with st.expander("➕ Onboard C2C / Subcontractor Assignment", expanded=False):
            with st.form("add_sub_form", clear_on_submit=True):
                p_opts = {f"{p['project_code']} — {p['project_name']} ({p['client_name']})": p for p in projects}
                l1, i1, l2, i2 = form_row_2col()
                field_label(l1, "Client Project *")
                sel_p = p_opts[i1.selectbox("Client Project", list(p_opts.keys()), label_visibility="collapsed")]
                field_label(l2, "Vendor Agency *")
                v_name = i2.text_input("Vendor Agency", placeholder="e.g., Apex Tech Staffing Pvt Ltd", label_visibility="collapsed")

                l3, i3, l4, i4 = form_row_2col()
                field_label(l3, "Contractor Name *")
                c_name = i3.text_input("Contractor Name", placeholder="e.g., Karthik Reddy", label_visibility="collapsed")
                field_label(l4, "Role Title")
                r_title = i4.text_input("Role Title", value="External Senior Engineer", label_visibility="collapsed")

                curr = sel_p.get("currency", "INR")
                l5, i5, l6, i6 = form_row_2col()
                field_label(l5, f"Vendor Cost/Hr ({curr}) *")
                v_rate = i5.number_input("Vendor Cost", min_value=0.0, value=1500.0, step=100.0, label_visibility="collapsed")
                field_label(l6, f"Client Bill/Hr ({curr}) *")
                b_rate = i6.number_input("Client Bill", min_value=0.0, value=2800.0, step=100.0, label_visibility="collapsed")

                l7, i7, l8, i8 = form_row_2col()
                field_label(l7, "Contract Start *")
                s_dt = i7.date_input("Contract Start", value=date.today(), label_visibility="collapsed")
                field_label(l8, "Contract End *")
                e_dt = i8.date_input("Contract End", value=date.today() + timedelta(days=90), label_visibility="collapsed")

                l9, i9, _, _ = form_row_2col()
                field_label(l9, "Vendor PO Ref")
                po_ref = i9.text_input("Vendor PO", placeholder="e.g., VPO-2026-14", label_visibility="collapsed")


                cf_vals, missing_cf = render_custom_field_inputs(sb, tenant_id, "subcontractors", {}, key_prefix="sub_cf")

                if st.form_submit_button("Save C2C Subcontractor", type="primary"):
                    if not (v_name.strip() and c_name.strip()):
                        st.error("Vendor Name and Contractor Name are required.")
                    elif missing_cf:
                        st.error(f"Missing required custom fields: {', '.join(missing_cf)}")
                    else:
                        sb.table("ll_subcontractors").insert({
                            "tenant_id": tenant_id, "project_id": sel_p["project_id"],
                            "vendor_name": v_name.strip(), "contractor_name": c_name.strip(),
                            "role_title": r_title.strip(), "currency": curr,
                            "vendor_cost_rate": float(v_rate), "client_bill_rate": float(b_rate),
                            "contract_start": str(s_dt), "contract_end": str(e_dt),
                            "po_reference": po_ref.strip(), "status": "Active",
                            "custom_data": cf_vals, "created_by": actor_login_id,
                        }).execute()
                        log_audit_event(tenant_id, actor_login_id, "Projects", "CREATE", v_name.strip(), f"Added C2C contractor {c_name.strip()} on {sel_p['project_code']}")
                        st.success("C2C subcontractor added!")
                        st.rerun()

    subs = sb.table("ll_subcontractors").select("*").eq("tenant_id", tenant_id).order("sub_id", desc=True).execute().data or []
    if not subs:
        st.info("No C2C subcontractors recorded yet.")
        return

    disp_rows = []
    for s in subs:
        p = proj_map.get(s["project_id"], {})
        vr, br = float(s["vendor_cost_rate"]), float(s["client_bill_rate"])
        net_margin = ((br - vr) / br * 100) if br > 0 else 0.0
        disp_rows.append({
            "ID": s["sub_id"], "Project": f"{p.get('project_code', s['project_id'])} — {p.get('project_name', '')}",
            "Vendor Agency": s["vendor_name"], "Contractor": s["contractor_name"], "Role": s.get("role_title", ""),
            "Vendor Cost/Hr": f"{s['currency']} {vr:,.2f}", "Client Bill/Hr": f"{s['currency']} {br:,.2f}",
            "Net Spread %": f"{net_margin:.1f}%", "Vendor PO": s.get("po_reference") or "—",
            "Start": str(s["contract_start"])[:10], "End": str(s["contract_end"])[:10], "Status": s["status"],
        })
    disp_rows = flatten_custom_columns(sb, tenant_id, "subcontractors", subs, disp_rows)
    st.dataframe(pd.DataFrame(disp_rows), use_container_width=True, hide_index=True)
def render_audit_log_viewer(tenant_id: str):
    """Immutable Enterprise Audit Trail Viewer (under Admin)."""
    sb = get_supabase()
    st.subheader("📜 Immutable Enterprise Audit Trail")
    st.caption("Read-only compliance log recording creates, edits, approvals, period locks/unlocks, and custom field changes.")

    logs = sb.table("ll_audit_logs").select("*").eq("tenant_id", tenant_id).order("created_at", desc=True).limit(500).execute().data or []
    if not logs:
        st.info("No audit events recorded yet. Actions across HR, Custom Fields, Projects, and Locks will appear here automatically.")
        return

    df = pd.DataFrame([{
        "Timestamp (UTC)": str(r.get("created_at") or "")[:19].replace("T", " "),
        "Actor": r.get("actor_login_id", ""),
        "Module": r.get("module_name", ""),
        "Action": r.get("action_type", ""),
        "Entity Ref": r.get("entity_ref", ""),
        "Details": r.get("details", ""),
    } for r in logs])

    c1, c2 = st.columns(2)
    mod_flt = c1.multiselect("Filter by Module", sorted(df["Module"].unique()), key="aud_mod_flt")
    act_flt = c2.multiselect("Filter by Action", sorted(df["Action"].unique()), key="aud_act_flt")
    if mod_flt:
        df = df[df["Module"].isin(mod_flt)]
    if act_flt:
        df = df[df["Action"].isin(act_flt)]

    st.dataframe(df, use_container_width=True, hide_index=True)
    st.download_button("Export Audit Trail (.csv)", df.to_csv(index=False).encode("utf-8"), f"Audit_Trail_{date.today()}.csv", "text/csv")
