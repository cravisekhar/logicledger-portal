# modules/sow_governance.py
import streamlit as st
import pandas as pd
from datetime import date, timedelta, datetime, timezone
from shared.db import get_supabase, upload_contract_pdf, get_contract_download_url

DB_DAY_COLS = ["mon_hrs", "tue_hrs", "wed_hrs", "thu_hrs", "fri_hrs", "sat_hrs", "sun_hrs"]


def _render_change_requests(sb, tenant_id: str, actor_id: str, can_approve: bool):
    st.subheader("📝 SOW Change Requests & Scope Amendments")
    projects = [p for p in (sb.table("ll_projects").select("*").eq("is_global", False).eq("status", "Active").execute().data or [])
                if (p.get("tenant_id") or "TENANT-DEFAULT") == tenant_id]

    if not projects:
        st.info("No active client projects available for Change Requests.")
        return

    with st.expander("➕ Raise New Change Request (CR)", expanded=False):
        with st.form("raise_cr_form", clear_on_submit=True):
            p_map = {f"{p['project_code']} — {p['client_name']} ({p['project_name']})": p for p in projects}
            sel_p = p_map[st.selectbox("Target Active Project *", list(p_map.keys()))]

            c1, c2, c3 = st.columns(3)
            cr_code = c1.text_input("CR Code *", placeholder="e.g., CR-01")
            cr_title = c2.text_input("Amendment Title *", placeholder="e.g., Phase 2 API Scope Expansion")
            add_val = c3.number_input(f"Additional Value ({sel_p['currency']})", min_value=0.0, step=1000.0)

            c4, c5, c6 = st.columns(3)
            add_hrs = c4.number_input("Additional Cap Hours", min_value=0.0, step=10.0)
            cur_end = date.fromisoformat(str(sel_p["end_date"])[:10])
            new_end = c5.date_input("Revised End Date", value=cur_end)
            cr_file = c6.file_uploader("Signed CR Document (PDF/DOCX)", type=["pdf", "docx"])

            pm_notes = st.text_area("Justification & Scope Delta", placeholder="Describe added deliverables or timeline changes...")
            if st.form_submit_button("Submit Change Request for Approval", type="primary"):
                if not cr_code.strip() or not cr_title.strip():
                    st.error("CR Code and Amendment Title are required.")
                elif new_end < cur_end:
                    st.error("Revised End Date cannot be earlier than the current project End Date.")
                else:
                    clean_cr = f"{sel_p['project_code']}-{cr_code.strip().upper()}"
                    file_path = upload_contract_pdf(cr_file.getvalue(), cr_file.name, clean_cr) if cr_file else None
                    sb.table("ll_change_requests").insert({
                        "tenant_id": tenant_id, "project_id": sel_p["project_id"],
                        "cr_code": cr_code.strip().upper(), "cr_title": cr_title.strip(),
                        "added_contract_value": add_val, "added_cap_hours": add_hrs,
                        "new_end_date": str(new_end) if new_end > cur_end else None,
                        "cr_file_path": file_path, "pm_notes": pm_notes.strip(),
                        "status": "Pending Approval", "requested_by": actor_id
                    }).execute()
                    st.success(f"Change Request **{cr_code.upper()}** submitted for Admin approval!")
                    st.rerun()

    crs = sb.table("ll_change_requests").select("*, ll_projects(project_code, project_name, client_name, currency, contract_value, cap_hours, end_date)").order("created_at", desc=True).execute().data or []
    crs = [c for c in crs if (c.get("tenant_id") or "TENANT-DEFAULT") == tenant_id]

    pending_crs = [c for c in crs if c.get("status") == "Pending Approval"]
    if can_approve and pending_crs:
        st.markdown("#### ⏳ Pending CR Approvals (Checker)")
        for cr in pending_crs:
            p = cr.get("ll_projects") or {}
            with st.expander(f"{p.get('project_code')} | {cr['cr_code']} — {cr['cr_title']}", expanded=True):
                m1, m2, m3 = st.columns(3)
                m1.metric("Added Value", f"{p.get('currency', 'INR')} +{float(cr['added_contract_value']):,.2f}")
                m2.metric("Added Cap Hours", f"+{float(cr['added_cap_hours']):,.1f} hrs")
                m3.metric("New End Date", str(cr.get("new_end_date") or "No Change"))
                if cr.get("pm_notes"):
                    st.info(f"PM Notes: {cr['pm_notes']}")
                if cr.get("cr_file_path"):
                    url = get_contract_download_url(cr["cr_file_path"])
                    if url:
                        st.markdown(f"[Download Attached CR Document]({url})")

                with st.form(f"cr_app_form_{cr['cr_id']}"):
                    rem = st.text_input("Admin Remarks", placeholder="Verified against signed CR.")
                    b1, b2 = st.columns(2)
                    app_b = b1.form_submit_button("✅ Approve & Apply to SOW", type="primary", use_container_width=True)
                    rej_b = b2.form_submit_button("❌ Reject CR", use_container_width=True)

                    if app_b:
                        upd_proj = {
                            "contract_value": float(p.get("contract_value") or 0) + float(cr["added_contract_value"] or 0),
                            "cap_hours": float(p.get("cap_hours") or 0) + float(cr["added_cap_hours"] or 0),
                        }
                        if cr.get("new_end_date"):
                            upd_proj["end_date"] = str(cr["new_end_date"])[:10]
                        sb.table("ll_projects").update(upd_proj).eq("project_id", cr["project_id"]).execute()
                        sb.table("ll_change_requests").update({
                            "status": "Approved", "admin_remarks": rem.strip() or "Approved",
                            "reviewed_by": actor_id, "reviewed_at": datetime.now(timezone.utc).isoformat()
                        }).eq("cr_id", cr["cr_id"]).execute()
                        st.success(f"CR {cr['cr_code']} approved & parent SOW updated!")
                        st.rerun()

                    if rej_b and rem.strip():
                        sb.table("ll_change_requests").update({
                            "status": "Rejected", "admin_remarks": rem.strip(),
                            "reviewed_by": actor_id, "reviewed_at": datetime.now(timezone.utc).isoformat()
                        }).eq("cr_id", cr["cr_id"]).execute()
                        st.warning(f"CR {cr['cr_code']} rejected.")
                        st.rerun()

    if crs:
        st.dataframe(pd.DataFrame([{
            "Project": (c.get("ll_projects") or {}).get("project_code", ""),
            "CR Code": c["cr_code"], "Title": c["cr_title"],
            "Added Value": float(c["added_contract_value"]), "Added Hrs": float(c["added_cap_hours"]),
            "New End Date": str(c.get("new_end_date") or "-"), "Status": c["status"]
        } for c in crs]), use_container_width=True, hide_index=True)
def _render_po_and_burn_monitor(sb, tenant_id: str, can_approve: bool):
    st.subheader("🚨 Client PO Ceilings & 80% Burn-Rate Alerts")
    actor_id = st.session_state.get("user", {}).get("login_id", "system")
    projects = [p for p in (sb.table("ll_projects").select("*").eq("is_global", False).eq("status", "Active").execute().data or [])
                if (p.get("tenant_id") or "TENANT-DEFAULT") == tenant_id]
    entries = sb.table("ll_timesheet_entries").select("project_id, mon_hrs, tue_hrs, wed_hrs, thu_hrs, fri_hrs, sat_hrs, sun_hrs, ll_tasks(is_billable)").eq("line_status", "Approved").execute().data or []

    if not projects:
        st.info("No active projects to monitor.")
        return

    health_rows = []
    for p in projects:
        pid = p["project_id"]
        burned_hrs = sum(
            sum(float(e.get(d) or 0.0) for d in DB_DAY_COLS)
            for e in entries if e["project_id"] == pid and (e.get("ll_tasks") or {}).get("is_billable")
        )
        cap = float(p.get("cap_hours") or 0)
        burn_pct = round((burned_hrs / cap * 100), 1) if cap > 0 else 0.0
        po_exp = str(p.get("po_expiry_date") or "")[:10]
        po_val = float(p.get("client_po_value") or 0.0)
        days_left = (date.fromisoformat(po_exp) - date.today()).days if po_exp else None

        alert = "🟢 Healthy"
        if burn_pct >= 100:
            alert = "🔴 Cap Exceeded (Overage)"
        elif burn_pct >= 80:
            alert = "🟠 ≥80% Cap Burned"
        elif days_left is not None and days_left <= 15:
            alert = f"🟠 PO Expires in {days_left}d"

        health_rows.append({
            "Project": f"{p['project_code']} — {p['project_name']}", "Client": p["client_name"],
            "PO Number": p.get("client_po_number") or "Missing PO",
            "PO Value": f"{p.get('currency', 'INR')} {po_val:,.2f}" if po_val > 0 else "—",
            "PO Expiry": po_exp or "-", "Cap Hrs": cap, "Burned Hrs": round(burned_hrs, 1),
            "Burn %": f"{burn_pct:.1f}%", "Health Alert": alert
        })

    st.dataframe(pd.DataFrame(health_rows), use_container_width=True, hide_index=True)

    # Admin Checker Queue for PM-submitted PO updates
    pending_pos = [p for p in projects if p.get("pending_po_payload")]
    if can_approve and pending_pos:
        st.markdown("#### ⏳ Pending Client PO Approvals (Maker-Checker)")
        for p in pending_pos:
            req = p["pending_po_payload"]
            with st.container(border=True):
                st.write(
                    f"**{p['project_code']} — {p['project_name']} ({p['client_name']})** | "
                    f"Proposed PO: **`{req.get('po_number')}`** | Value: **{p.get('currency', 'INR')} {float(req.get('po_value', 0)):,.2f}** | "
                    f"Expiry: **{req.get('po_expiry')}** (Submitted by `{req.get('requested_by')}`)"
                )
                c_a, c_r = st.columns(2)
                if c_a.button("✅ Approve Client PO", key=f"app_po_{p['project_id']}", type="primary"):
                    sb.table("ll_projects").update({
                        "client_po_number": req.get("po_number"),
                        "client_po_value": float(req.get("po_value") or 0.0),
                        "po_expiry_date": req.get("po_expiry"),
                        "pending_po_payload": None,
                    }).eq("project_id", p["project_id"]).execute()
                    st.success("Client PO approved & activated!")
                    st.rerun()
                if c_r.button("❌ Reject PO Request", key=f"rej_po_{p['project_id']}"):
                    sb.table("ll_projects").update({"pending_po_payload": None}).eq("project_id", p["project_id"]).execute()
                    st.warning("Client PO request rejected.")
                    st.rerun()

    with st.expander("✏️ Assign / Submit Client PO Number, Value & Expiry", expanded=False):
        with st.form("update_po_form"):
            p_map = {f"{p['project_code']} — {p['project_name']} ({p['client_name']})": p for p in projects}
            sel_p = p_map[st.selectbox("Select Project *", list(p_map.keys()))]
            c1, c2, c3 = st.columns(3)
            po_num = c1.text_input("Client PO Number *", value=str(sel_p.get("client_po_number") or ""))
            po_val = c2.number_input(f"PO Value ({sel_p.get('currency', 'INR')})", min_value=0.0, value=float(sel_p.get("client_po_value") or sel_p.get("contract_value") or 0.0), step=5000.0)
            def_exp = date.fromisoformat(str(sel_p["po_expiry_date"])[:10]) if sel_p.get("po_expiry_date") else date.fromisoformat(str(sel_p["end_date"])[:10])
            po_exp = c3.date_input("PO Expiry Date *", value=def_exp)
            btn_lbl = "Save & Activate PO Details" if can_approve else "Submit PO for Admin Approval"
            if st.form_submit_button(btn_lbl, type="primary"):
                if not po_num.strip():
                    st.error("Client PO Number is required.")
                elif can_approve:
                    sb.table("ll_projects").update({
                        "client_po_number": po_num.strip(),
                        "client_po_value": float(po_val),
                        "po_expiry_date": str(po_exp),
                        "pending_po_payload": None,
                    }).eq("project_id", sel_p["project_id"]).execute()
                    st.success("Client PO details saved & activated!")
                    st.rerun()
                else:
                    sb.table("ll_projects").update({
                        "pending_po_payload": {
                            "po_number": po_num.strip(),
                            "po_value": float(po_val),
                            "po_expiry": str(po_exp),
                            "requested_by": actor_id,
                        }
                    }).eq("project_id", sel_p["project_id"]).execute()
                    st.success("Client PO submitted for Admin approval!")
                    st.rerun()


def _render_rate_card_history(sb, tenant_id: str, actor_id: str, can_approve: bool):
    st.subheader("📈 Effective-Dated Consultant Rate Revisions")
    st.caption("Revise bill or cost rates from a specific effective date without overwriting historical rate periods.")

    allocs = sb.table("ll_allocations").select("*, ll_projects(project_code, project_name, currency, is_global, tenant_id)").execute().data or []
    allocs = [a for a in allocs if not (a.get("ll_projects") or {}).get("is_global")
              and ((a.get("ll_projects") or {}).get("tenant_id") or "TENANT-DEFAULT") == tenant_id]

    if can_approve and allocs:
        with st.expander("➕ Record Mid-Project Rate Revision", expanded=False):
            with st.form("rate_revision_form"):
                a_map = {
                    f"{(a.get('ll_projects') or {}).get('project_code')} | {a['employee_login_id']} (Current: {a['bill_rate']}/hr)": a
                    for a in allocs
                }
                sel_a = a_map[st.selectbox("Select Resource Allocation *", list(a_map.keys()))]
                c1, c2, c3 = st.columns(3)
                new_bill = c1.number_input("New Bill Rate / Hr *", min_value=0.0, value=float(sel_a["bill_rate"]), step=100.0)
                new_cost = c2.number_input("New Cost Rate / Hr *", min_value=0.0, value=float(sel_a["cost_rate"]), step=50.0)
                eff_from = c3.date_input("Effective From Date *", value=date.today())

                if st.form_submit_button("Apply Rate Revision", type="primary"):
                    pid, emp_id = sel_a["project_id"], sel_a["employee_login_id"]
                    prev_day = str(eff_from - timedelta(days=1))
                    # Close previous open rate row
                    sb.table("ll_rate_history").update({"effective_to": prev_day}).eq("project_id", pid).eq("employee_login_id", emp_id).is_("effective_to", "null").execute()
                    # Insert new effective rate row
                    sb.table("ll_rate_history").insert({
                        "tenant_id": tenant_id, "project_id": pid, "employee_login_id": emp_id,
                        "bill_rate": new_bill, "cost_rate": new_cost, "effective_from": str(eff_from), "created_by": actor_id
                    }).execute()
                    # Sync active allocation rate
                    sb.table("ll_allocations").update({"bill_rate": new_bill, "cost_rate": new_cost}).eq("alloc_id", sel_a["alloc_id"]).execute()
                    st.success(f"Rate updated for {emp_id} effective {eff_from}!")
                    st.rerun()

    hist = sb.table("ll_rate_history").select("*, ll_projects(project_code, project_name, currency)").order("effective_from", desc=True).execute().data or []
    hist = [h for h in hist if (h.get("tenant_id") or "TENANT-DEFAULT") == tenant_id]
    if hist:
        st.dataframe(pd.DataFrame([{
            "Project": (h.get("ll_projects") or {}).get("project_code", ""),
            "Consultant": h["employee_login_id"],
            "Bill Rate": float(h["bill_rate"]), "Cost Rate": float(h["cost_rate"]),
            "Effective From": str(h["effective_from"])[:10],
            "Effective To": str(h.get("effective_to") or "Present")[:10]
        } for h in hist]), use_container_width=True, hide_index=True)
    else:
        st.info("No rate history records yet.")


def render_sow_governance(actor_login_id: str, can_approve: bool, sub_view: str | None = None):
    sb = get_supabase()
    tenant_id = st.session_state.get("active_tenant_id") or "TENANT-DEFAULT"
    if sub_view == "📝 Change Requests":
        _render_change_requests(sb, tenant_id, actor_login_id, can_approve)
    elif sub_view == "🚨 PO & Burn Alerts":
        _render_po_and_burn_monitor(sb, tenant_id, can_approve)
    elif sub_view == "📈 Rate Card History":
        _render_rate_card_history(sb, tenant_id, actor_login_id, can_approve)
    else:
        t_cr, t_po, t_rate = st.tabs(["📝 Change Requests (CRs)", "🚨 PO & Burn Alerts", "📈 Rate Card History"])
        with t_cr:
            _render_change_requests(sb, tenant_id, actor_login_id, can_approve)
        with t_po:
            _render_po_and_burn_monitor(sb, tenant_id, can_approve)
        with t_rate:
            _render_rate_card_history(sb, tenant_id, actor_login_id, can_approve)
