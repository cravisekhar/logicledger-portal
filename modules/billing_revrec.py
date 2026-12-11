# modules/billing_revrec.py
import streamlit as st
import pandas as pd
from datetime import date, timedelta
from shared.db import get_supabase
from shared.invoice_pdf import generate_invoice_pdf_bytes
from modules.governance_ops import is_date_in_locked_period, get_org_settings
from modules.governance_ops import is_date_in_locked_period, get_org_settings
from modules.revenue_forecast import render_revenue_forecast


DB_DAY_COLS = ["mon_hrs", "tue_hrs", "wed_hrs", "thu_hrs", "fri_hrs", "sat_hrs", "sun_hrs"]


def _get_seller_profile(sb, tenant_id: str) -> dict:
    res = sb.table("ll_tenant_billing_profile").select("*").eq("tenant_id", tenant_id).execute().data
    if res:
        return res[0]
    default_prof = {
        "tenant_id": tenant_id, "legal_name": "LogicLedger Systems",
        "state_name": "Telangana", "address": "Hyderabad, Telangana, India",
        "bank_details": "Bank: HDFC Bank | A/C: XXXXXXXX | IFSC: HDFC000XXXX",
        "invoice_prefix": "INV", "next_invoice_seq": 1001
    }
    sb.table("ll_tenant_billing_profile").insert(default_prof).execute()
    return default_prof


def _compute_taxes(taxable_amt: float, tax_rule: str, seller_state: str, client_state: str) -> tuple[float, float, float]:
    if "18% GST" not in tax_rule:
        return 0.0, 0.0, 0.0
    if seller_state.strip().lower() == client_state.strip().lower():
        half = round(taxable_amt * 0.09, 2)
        return half, half, 0.0
    return 0.0, 0.0, round(taxable_amt * 0.18, 2)


def _render_run_billing(sb, tenant_id: str, actor_id: str, seller: dict):
    st.subheader("⚡ Unbilled WIP & Generate Client Invoice")
    projects = sb.table("ll_projects").select("*").eq("is_global", False).in_("status", ["Active", "Closed"]).execute().data or []
    projects = [p for p in projects if (p.get("tenant_id") or "TENANT-DEFAULT") == tenant_id]

    if not projects:
        st.info("No active client projects available for billing.")
        return

    p_map = {f"{p['project_code']} — {p['client_name']} ({p['project_name']})": p for p in projects}
    sel_p_label = st.selectbox("Select Engagement / SOW to Bill *", list(p_map.keys()))
    proj = p_map[sel_p_label]
    pid = proj["project_id"]

    c1, c2, c3, c4 = st.columns(4)
    p_start = c1.date_input("Billing Period Start", value=date.today().replace(day=1))
    p_end = c2.date_input("Billing Period End", value=date.today())
    client_state = c3.text_input("Client Place of Supply (State)", value=seller.get("state_name", "Telangana"))
    client_gstin = c4.text_input("Client GSTIN (Optional)", placeholder="e.g., 36AABCU9603R1ZM")

    # Fetch Approved, Unbilled entries for this project
    raw_entries = sb.table("ll_timesheet_entries").select(
        "*, ll_timesheets(employee_login_id, week_start_date), ll_tasks(task_name, is_billable)"
    ).eq("project_id", pid).eq("line_status", "Approved").is_("invoice_id", "null").execute().data or []

    allocs = sb.table("ll_allocations").select("*").eq("project_id", pid).execute().data or []
    rate_map = {a["employee_login_id"]: float(a.get("bill_rate") or 0) for a in allocs}
    users_map = {u["login_id"]: u["full_name"] for u in (sb.table("ll_users").select("login_id, full_name").eq("tenant_id", tenant_id).execute().data or [])}


    unbilled_rows, entry_ids_to_lock = [], []
    for e in raw_entries:
        t_info = e.get("ll_tasks") or {}
        if not t_info.get("is_billable"):
            continue
        wk = e.get("ll_timesheets") or {}
        wk_start = date.fromisoformat(str(wk.get("week_start_date", p_start))[:10])
        if wk_start > p_end or (wk_start + timedelta(days=6)) < p_start:
            continue
        hrs = sum(float(e.get(d) or 0.0) for d in DB_DAY_COLS)
        if hrs <= 0:
            continue
        emp_id = wk.get("employee_login_id", "")
        rate = rate_map.get(emp_id, 0.0)
        entry_ids_to_lock.append(e["entry_id"])
        unbilled_rows.append({
            "Employee": users_map.get(emp_id, emp_id), "Task": t_info.get("task_name"),
            "Week": str(wk_start), "Hours": hrs, "Rate": rate, "Amount": round(hrs * rate, 2)
        })

    df_wip = pd.DataFrame(unbilled_rows)
    total_wip_hrs = float(df_wip["Hours"].sum()) if not df_wip.empty else 0.0
    total_wip_amt = float(df_wip["Amount"].sum()) if not df_wip.empty else 0.0

    b_model = proj.get("billing_model", "T&M")
    cap_hrs = float(proj.get("cap_hours") or 0)
    ovg_rate = float(proj.get("overage_rate") or 0)
    curr = proj.get("currency", "INR")

    st.markdown(f"**Billing Model:** `{b_model}` | **Cap Hours:** `{cap_hrs:.1f} hrs` | **Overage Rate:** `{curr} {ovg_rate:,.2f}/hr` | **Tax Rule:** `{proj.get('tax_type', '18% GST')}`")

    if not df_wip.empty:
        st.dataframe(df_wip, use_container_width=True, hide_index=True)
    else:
        st.info("No unbilled approved hours in this date window (you can still raise a Retainer or Fixed Milestone invoice below).")
    # Fetch Approved, Unbilled Billable Expenses for this project & period
    raw_exps = (
        sb.table("ll_expenses")
        .select("*")
        .eq("project_id", pid)
        .eq("status", "Approved")
        .eq("is_billable", True)
        .is_("invoice_id", "null")
        .gte("expense_date", str(p_start))
        .lte("expense_date", str(p_end))
        .execute()
        .data
        or []
    )
    exp_ids_to_lock = [x["expense_id"] for x in raw_exps]
    if raw_exps:
        st.markdown("#### 💳 Approved Unbilled Pass-Through Expenses")
        df_exp_wip = pd.DataFrame([
            {
                "Date": x["expense_date"],
                "Employee": users_map.get(x["employee_login_id"], x["employee_login_id"]),
                "Category": x["category"],
                "Description": x["description"],
                "Currency": x["currency"],
                "Amount": float(x["amount"]),
            }
            for x in raw_exps
        ])
        st.dataframe(df_exp_wip, use_container_width=True, hide_index=True)

    with st.form("generate_invoice_form"):
        fx_rate = 1.0
        if curr != "INR":
            fx_rate = st.number_input(f"FX Rate (1 {curr} to INR)", min_value=0.01, value=84.50, step=0.25)

        include_exps = True
        if raw_exps:
            include_exps = st.checkbox(f"Include {len(raw_exps)} Approved Pass-Through Expense(s) on this Invoice", value=True)

        milestone_amt, milestone_desc = 0.0, ""
        if b_model in ("Monthly Retainer", "Fixed Milestone"):
            m1, m2 = st.columns([2, 1])
            def_fee = float(proj.get("contract_value") or 0) if b_model == "Monthly Retainer" else 0.0
            milestone_desc = m1.text_input("Fee Line Description", value=f"{b_model} Fee ({p_start.strftime('%b %Y')})")
            milestone_amt = m2.number_input(f"Base Fee ({curr})", min_value=0.0, value=def_fee, step=1000.0)

        inv_notes = st.text_input("Invoice Notes / Client PO Reference", placeholder="e.g., PO #PO-88412")
        if st.form_submit_button("🧾 Generate & Issue Tax Invoice", type="primary"):
            inv_dt = date.today()
            locked, lock_lbl = is_date_in_locked_period(sb, tenant_id, inv_dt)
            if locked:
                st.error(f"Cannot issue invoice in locked accounting period **{lock_lbl}**.")
                st.stop()

            lines_to_save = []
            subtotal, overage_amt = 0.0, 0.0

            if b_model == "T&M":
                if df_wip.empty and not (include_exps and raw_exps):
                    st.error("T&M billing requires at least one approved unbilled timesheet or expense row.")
                    st.stop()
                if not df_wip.empty:
                    for (emp, task, rate), grp in df_wip.groupby(["Employee", "Task", "Rate"]):
                        h = float(grp["Hours"].sum())
                        amt = round(h * float(rate), 2)
                        subtotal += amt
                        lines_to_save.append({
                            "description": f"{emp} - {task}", "hsn_sac": "998314",
                            "quantity_hrs": h, "unit_rate": float(rate), "line_amount": amt, "line_type": "Billable Hours"
                        })
            elif b_model == "Monthly Retainer":
                subtotal = round(milestone_amt, 2)
                lines_to_save.append({
                    "description": milestone_desc or "Monthly Retainer Fee", "hsn_sac": "998314",
                    "quantity_hrs": min(total_wip_hrs, cap_hrs) if cap_hrs > 0 else total_wip_hrs,
                    "unit_rate": subtotal, "line_amount": subtotal, "line_type": "Retainer Fee"
                })
                if cap_hrs > 0 and total_wip_hrs > cap_hrs:
                    ovg_hrs = round(total_wip_hrs - cap_hrs, 2)
                    overage_amt = round(ovg_hrs * ovg_rate, 2)
                    lines_to_save.append({
                        "description": f"Overage ({ovg_hrs:.1f} hrs above {cap_hrs:.1f} cap)",
                        "hsn_sac": "998314", "quantity_hrs": ovg_hrs, "unit_rate": ovg_rate,
                        "line_amount": overage_amt, "line_type": "Overage Hours"
                    })
            else:
                if milestone_amt <= 0 and not (include_exps and raw_exps):
                    st.error("Please enter a Milestone Fee Amount greater than 0.")
                    st.stop()
                if milestone_amt > 0:
                    subtotal = round(milestone_amt, 2)
                    lines_to_save.append({
                        "description": milestone_desc or "Fixed Milestone Deliverable", "hsn_sac": "998314",
                        "quantity_hrs": total_wip_hrs, "unit_rate": subtotal, "line_amount": subtotal, "line_type": "Milestone"
                    })

            if include_exps and raw_exps:
                for x in raw_exps:
                    e_amt = round(float(x["amount"]), 2)
                    subtotal = round(subtotal + e_amt, 2)
                    lines_to_save.append({
                        "description": f"Expense ({x['category']} - {x['expense_date']}): {x['description']}",
                        "hsn_sac": "998314", "quantity_hrs": 1.0, "unit_rate": e_amt,
                        "line_amount": e_amt, "line_type": "Pass-Through Expense"
                    })

            org_cfg = get_org_settings(sb, tenant_id)
            pay_days = int(org_cfg.get("default_payment_terms_days") or 30)
            taxable = round(subtotal + overage_amt, 2)
            tax_rule = proj.get("tax_type", "18% GST")
            cgst, sgst, igst = _compute_taxes(taxable, tax_rule, seller.get("state_name", "Telangana"), client_state)
            grand_total = round(taxable + cgst + sgst + igst, 2)
            inr_equiv = round(grand_total * fx_rate, 2)
            seq = int(seller.get("next_invoice_seq") or 1001)
            inv_num = f"{seller.get('invoice_prefix', 'INV')}-{inv_dt.year}-{seq}"

            inserted = sb.table("ll_invoices").insert({
                "tenant_id": tenant_id, "invoice_number": inv_num, "doc_type": "Invoice",
                "project_id": pid, "client_name": proj["client_name"], "client_gstin": client_gstin.strip(),
                "client_state": client_state.strip(), "billing_period_start": str(p_start),
                "billing_period_end": str(p_end), "invoice_date": str(inv_dt),
                "due_date": str(inv_dt + timedelta(days=pay_days)), "currency": curr,
                "fx_rate_to_inr": fx_rate, "subtotal_amount": subtotal, "overage_amount": overage_amt,
                "tax_rule": tax_rule, "cgst_amount": cgst, "sgst_amount": sgst, "igst_amount": igst,
                "total_amount": grand_total, "inr_equivalent_total": inr_equiv,
                "status": "Issued", "notes": inv_notes.strip(), "created_by": actor_id
            }).execute().data[0]

            new_inv_id = inserted["invoice_id"]
            for ln in lines_to_save:
                ln["invoice_id"] = new_inv_id
                sb.table("ll_invoice_lines").insert(ln).execute()
            for eid in entry_ids_to_lock:
                sb.table("ll_timesheet_entries").update({"invoice_id": new_inv_id}).eq("entry_id", eid).execute()
            if include_exps and exp_ids_to_lock:
                for xid in exp_ids_to_lock:
                    sb.table("ll_expenses").update({"invoice_id": new_inv_id}).eq("expense_id", xid).execute()

            sb.table("ll_tenant_billing_profile").update({"next_invoice_seq": seq + 1}).eq("tenant_id", tenant_id).execute()
            st.success(f"Invoice **{inv_num}** generated for **{curr} {grand_total:,.2f}**!")
            st.rerun()


def _render_invoice_ledger(sb, tenant_id: str, actor_id: str, seller: dict):
    from shared.mailer import send_invoice_email
    from shared.custom_fields import log_audit_event

    st.subheader("📄 Invoices, AR Aging & Client PDF Dispatch")
    invoices = sb.table("ll_invoices").select("*, ll_projects(project_code, project_name, billing_model)").order("created_at", desc=True).execute().data or []
    invoices = [i for i in invoices if (i.get("tenant_id") or "TENANT-DEFAULT") == tenant_id]
    if not invoices:
        st.info("No invoices generated yet.")
        return

    # Accounts Receivable (AR) Aging Calculation
    today = date.today()
    b_curr, b_30, b_60, b_90 = 0.0, 0.0, 0.0, 0.0
    inv_rows = []
    for i in invoices:
        bal = max(0.0, float(i["total_amount"]) - float(i["amount_paid"])) if i["doc_type"] == "Invoice" and i["status"] not in ("Paid", "Cancelled") else 0.0
        due_str = str(i.get("due_date") or i["invoice_date"])[:10]
        days_past = (today - date.fromisoformat(due_str)).days if bal > 0 else 0
        if bal > 0:
            if days_past <= 0:
                b_curr += bal
                aging = "🟢 Current"
            elif days_past <= 30:
                b_30 += bal
                aging = f"🟡 {days_past}d Overdue"
            elif days_past <= 60:
                b_60 += bal
                aging = f"🟠 {days_past}d Overdue"
            else:
                b_90 += bal
                aging = f"🔴 {days_past}d Overdue"
        else:
            aging = "✅ Settled" if i["status"] == "Paid" else "—"

        inv_rows.append({
            "Doc #": i["invoice_number"], "Type": i["doc_type"], "Client": i["client_name"],
            "Project": (i.get("ll_projects") or {}).get("project_code", ""),
            "Date": str(i["invoice_date"])[:10], "Due Date": due_str, "Currency": i["currency"],
            "Total": float(i["total_amount"]), "Balance Due": bal, "Status": i["status"], "AR Aging": aging,
        })

    a1, a2, a3, a4 = st.columns(4)
    a1.metric("Current (Not Due)", f"{b_curr:,.0f}")
    a2.metric("1–30 Days Overdue", f"{b_30:,.0f}")
    a3.metric("31–60 Days Overdue", f"{b_60:,.0f}")
    a4.metric("60+ Days Overdue", f"{b_90:,.0f}")

    st.dataframe(pd.DataFrame(inv_rows), use_container_width=True, hide_index=True)

    sel_num = st.selectbox("Select Document for PDF, Email Dispatch, Payment or Credit Note", [i["invoice_number"] for i in invoices])
    cur_inv = next(i for i in invoices if i["invoice_number"] == sel_num)
    from shared.drilldown_hub import open_entity
    if st.button(f"🔍 Open Full 360° View for {cur_inv['invoice_number']} →", key=f"inv_360_{cur_inv['invoice_id']}"):
        open_entity("invoice", cur_inv["invoice_id"], cur_inv["invoice_number"])

    inv_lines = sb.table("ll_invoice_lines").select("*").eq("invoice_id", cur_inv["invoice_id"]).execute().data or []
    pdf_bytes = generate_invoice_pdf_bytes(cur_inv, inv_lines, seller, cur_inv.get("ll_projects") or {})

    col_pdf, col_mail, col_pay, col_cn = st.columns([1.1, 1.3, 1.3, 1.3])
    with col_pdf:
        st.download_button(f"⬇️ Download PDF", data=pdf_bytes,
                           file_name=f"{cur_inv['invoice_number']}.pdf", mime="application/pdf", type="primary", use_container_width=True)
    with col_mail:
        with st.expander("📧 Email PDF to Client"):
            client_users = [u for u in (sb.table("ll_users").select("email, client_name").eq("role", "client").execute().data or [])
                            if str(u.get("client_name") or "").strip().lower() == str(cur_inv["client_name"]).strip().lower()]
            def_email = client_users[0].get("email", "") if client_users else ""
            to_addr = st.text_input("Client Billing Email *", value=def_email, key=f"mail_to_{cur_inv['invoice_id']}")
            if st.button("Send Invoice PDF", key=f"btn_mail_{cur_inv['invoice_id']}", type="primary"):
                ok, msg = send_invoice_email(
                    to_addr.strip(), cur_inv["client_name"], cur_inv["invoice_number"],
                    f"{cur_inv['currency']} {float(cur_inv['total_amount']):,.2f}",
                    str(cur_inv.get("due_date") or cur_inv["invoice_date"])[:10],
                    pdf_bytes, seller.get("legal_name", "LogicLedger Systems"),
                )
                if ok:
                    if cur_inv["status"] == "Issued":
                        sb.table("ll_invoices").update({"status": "Sent"}).eq("invoice_id", cur_inv["invoice_id"]).execute()
                    log_audit_event(tenant_id, actor_id, "Billing", "UPDATE", cur_inv["invoice_number"], f"Emailed PDF invoice to {to_addr.strip()}")
                    st.success(msg)
                    st.rerun()
                else:
                    st.error(msg)

    with col_pay:
        if cur_inv["doc_type"] == "Invoice" and cur_inv["status"] not in ("Paid", "Cancelled"):
            with st.expander("💰 Record Payment Received"):
                bal = max(0.0, float(cur_inv["total_amount"]) - float(cur_inv["amount_paid"]))
                pay_amt = st.number_input("Amount Received", min_value=0.0, max_value=bal, value=bal, key=f"pay_{cur_inv['invoice_id']}")
                if st.button("Post Payment", key=f"btn_pay_{cur_inv['invoice_id']}"):
                    new_paid = round(float(cur_inv["amount_paid"]) + pay_amt, 2)
                    new_st = "Paid" if new_paid >= float(cur_inv["total_amount"]) else "Partially Paid"
                    sb.table("ll_invoices").update({"amount_paid": new_paid, "status": new_st}).eq("invoice_id", cur_inv["invoice_id"]).execute()
                    st.success(f"Payment posted! Status: {new_st}")
                    st.rerun()

    with col_cn:
        if cur_inv["doc_type"] == "Invoice" and cur_inv["status"] != "Cancelled":
            with st.expander("↩️ Issue Credit Note"):
                cn_amt = st.number_input("Credit Taxable Amount", min_value=0.0, max_value=float(cur_inv["subtotal_amount"]), step=500.0, key=f"cn_{cur_inv['invoice_id']}")
                cn_reason = st.text_input("Reason *", key=f"cnr_{cur_inv['invoice_id']}")
                if st.button("Issue Credit Note", key=f"btn_cn_{cur_inv['invoice_id']}") and cn_amt > 0 and cn_reason.strip():
                    cgst, sgst, igst = _compute_taxes(cn_amt, cur_inv["tax_rule"], seller.get("state_name", "Telangana"), cur_inv.get("client_state", "Telangana"))
                    cn_tot = round(cn_amt + cgst + sgst + igst, 2)
                    cn_num = f"CN-{cur_inv['invoice_number']}"
                    cn_rec = sb.table("ll_invoices").insert({
                        "tenant_id": tenant_id, "invoice_number": cn_num, "doc_type": "Credit Note",
                        "ref_invoice_number": cur_inv["invoice_number"], "project_id": cur_inv["project_id"],
                        "client_name": cur_inv["client_name"], "client_gstin": cur_inv.get("client_gstin", ""),
                        "client_state": cur_inv.get("client_state", "Telangana"),
                        "billing_period_start": cur_inv["billing_period_start"], "billing_period_end": cur_inv["billing_period_end"],
                        "currency": cur_inv["currency"], "fx_rate_to_inr": cur_inv["fx_rate_to_inr"],
                        "subtotal_amount": cn_amt, "tax_rule": cur_inv["tax_rule"],
                        "cgst_amount": cgst, "sgst_amount": sgst, "igst_amount": igst,
                        "total_amount": cn_tot, "inr_equivalent_total": round(cn_tot * float(cur_inv["fx_rate_to_inr"]), 2),
                        "status": "Issued", "notes": cn_reason.strip(), "created_by": actor_id
                    }).execute().data[0]
                    sb.table("ll_invoice_lines").insert({
                        "invoice_id": cn_rec["invoice_id"], "description": f"Credit Adjustment: {cn_reason.strip()}",
                        "quantity_hrs": 0, "unit_rate": cn_amt, "line_amount": cn_amt, "line_type": "Adjustment"
                    }).execute()
                    st.success(f"Credit Note {cn_num} issued!")
                    st.rerun()
def _render_revrec_ledger(sb, tenant_id: str):
    st.subheader("📊 Earned vs. Billed — Unbilled WIP & Deferred Revenue")
    projects = [p for p in (sb.table("ll_projects").select("*").eq("is_global", False).execute().data or [])
                if (p.get("tenant_id") or "TENANT-DEFAULT") == tenant_id]
    entries = sb.table("ll_timesheet_entries").select("*, ll_timesheets(employee_login_id), ll_tasks(is_billable)").eq("line_status", "Approved").execute().data or []
    allocs = sb.table("ll_allocations").select("*").execute().data or []
    invoices = [i for i in (sb.table("ll_invoices").select("*").neq("status", "Cancelled").execute().data or [])
            if (i.get("tenant_id") or "TENANT-DEFAULT") == tenant_id]


    rate_map = {(a["project_id"], a["employee_login_id"]): float(a.get("bill_rate") or 0) for a in allocs}
    rows = []
    for p in projects:
        pid = p["project_id"]
        earned = sum(
            sum(float(e.get(d) or 0.0) for d in DB_DAY_COLS) * rate_map.get((pid, (e.get("ll_timesheets") or {}).get("employee_login_id", "")), 0.0)
            for e in entries if e["project_id"] == pid and (e.get("ll_tasks") or {}).get("is_billable")
        )
        billed = sum(
            (float(i["subtotal_amount"]) + float(i["overage_amount"])) * (-1 if i["doc_type"] == "Credit Note" else 1)
            for i in invoices if i["project_id"] == pid
        )
        rows.append({
            "Project": f"{p['project_code']} — {p['project_name']}", "Client": p["client_name"],
            "Model": p["billing_model"], "Currency": p["currency"],
            "Contract Value": float(p.get("contract_value") or 0),
            "Earned Revenue": round(earned, 2), "Net Billed": round(billed, 2),
            "Unbilled WIP (Asset)": max(0.0, round(earned - billed, 2)),
            "Deferred Rev (Liability)": max(0.0, round(billed - earned, 2))
        })

    if not rows:
        st.info("No engagement data available yet.")
        return

    df_rr = pd.DataFrame(rows)
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Total Earned Revenue", f"{df_rr['Earned Revenue'].sum():,.0f}")
    k2.metric("Total Net Billed", f"{df_rr['Net Billed'].sum():,.0f}")
    k3.metric("Unbilled WIP", f"{df_rr['Unbilled WIP (Asset)'].sum():,.0f}")
    k4.metric("Deferred Revenue", f"{df_rr['Deferred Rev (Liability)'].sum():,.0f}")
    st.dataframe(df_rr, use_container_width=True, hide_index=True)


def _render_seller_settings(sb, tenant_id: str, seller: dict):
    st.subheader("🏛️ Organization Tax, GST/LUT & Bank Profile")
    with st.form("seller_profile_form"):
        c1, c2, c3 = st.columns(3)
        legal_name = c1.text_input("Legal Entity Name *", value=seller.get("legal_name", ""))
        gstin = c2.text_input("GSTIN", value=seller.get("gstin", ""))
        pan = c3.text_input("PAN", value=seller.get("pan", ""))
        c4, c5, c6 = st.columns(3)
        state_name = c4.text_input("Registered Home State *", value=seller.get("state_name", "Telangana"))
        lut_number = c5.text_input("Export LUT Bond Number", value=seller.get("lut_number", ""))
        inv_prefix = c6.text_input("Invoice Prefix", value=seller.get("invoice_prefix", "INV"))
        address = st.text_input("Registered Office Address", value=seller.get("address", ""))
        bank_details = st.text_area("Bank & Remittance Instructions", value=seller.get("bank_details", ""))
        if st.form_submit_button("💾 Save Billing Profile", type="primary"):
            sb.table("ll_tenant_billing_profile").update({
                "legal_name": legal_name.strip(), "gstin": gstin.strip(), "pan": pan.strip(),
                "state_name": state_name.strip(), "lut_number": lut_number.strip(),
                "invoice_prefix": inv_prefix.strip() or "INV", "address": address.strip(), "bank_details": bank_details.strip()
            }).eq("tenant_id", tenant_id).execute()
            st.success("Billing & Tax profile updated!")
            st.rerun()


def render_billing_revrec(actor_login_id: str, sub_view: str | None = None):
    sb = get_supabase()
    tenant_id = st.session_state.get("active_tenant_id") or "TENANT-DEFAULT"
    seller = _get_seller_profile(sb, tenant_id)
    clean_sub = (sub_view or "").strip()

    if clean_sub == "⚡ Unbilled WIP":
        _render_run_billing(sb, tenant_id, actor_id=actor_login_id, seller=seller)
    elif clean_sub == "📄 Invoices & Credit Notes":
        _render_invoice_ledger(sb, tenant_id, actor_id=actor_login_id, seller=seller)
    elif clean_sub == "📊 RevRec & Deferred":
        _render_revrec_ledger(sb, tenant_id)
    elif clean_sub == "📈 Revenue Forecast":
        render_revenue_forecast(sb, tenant_id)
    elif clean_sub == "🏛️ Tax & Bank Profile":
        _render_seller_settings(sb, tenant_id, seller)
    else:
        t_wip, t_inv, t_rr, t_fc, t_cfg = st.tabs([
            "⚡ Unbilled WIP & Run Billing", "📄 Invoice & Credit Note Ledger",
            "📊 RevRec & Deferred Revenue", "📈 Revenue Forecast", "🏛️ Tax & Bank Profile"
        ])
        with t_wip:
            _render_run_billing(sb, tenant_id, actor_login_id, seller)
        with t_inv:
            _render_invoice_ledger(sb, tenant_id, actor_login_id, seller)
        with t_rr:
            _render_revrec_ledger(sb, tenant_id)
        with t_fc:
            render_revenue_forecast(sb, tenant_id)
        with t_cfg:
            _render_seller_settings(sb, tenant_id, seller)


def render_client_portal_reports(client_name: str):
    sb = get_supabase()
    tenant_id = st.session_state.get("active_tenant_id") or "TENANT-DEFAULT"
    seller = _get_seller_profile(sb, tenant_id)
    clean_client = client_name.strip().lower()

    t_bill, t_log = st.tabs(["💰 Billing & Scope Summary", "🕒 Verified Timesheet Log"])

    with t_bill:
        all_invs = sb.table("ll_invoices").select("*, ll_projects(project_code, project_name, billing_model)").order("invoice_date", desc=True).execute().data or []
        c_invs = [i for i in all_invs if str(i.get("client_name") or "").strip().lower() == clean_client and i.get("status") != "Draft"]

        if c_invs:
            tot_billed = sum(float(i["total_amount"]) * (-1 if i["doc_type"] == "Credit Note" else 1) for i in c_invs)
            tot_paid = sum(float(i.get("amount_paid") or 0) for i in c_invs if i["doc_type"] == "Invoice")
            bal_due = max(0.0, tot_billed - tot_paid)
            curr = c_invs[0].get("currency", "INR")

            k1, k2, k3 = st.columns(3)
            k1.metric("Total Billed (Incl. Tax)", f"{curr} {tot_billed:,.2f}")
            k2.metric("Total Paid", f"{curr} {tot_paid:,.2f}")
            k3.metric("Balance Outstanding", f"{curr} {bal_due:,.2f}")

            df_c = pd.DataFrame([{
                "Doc #": i["invoice_number"], "Type": i["doc_type"],
                "Project": (i.get("ll_projects") or {}).get("project_code", ""),
                "Period": f"{str(i['billing_period_start'])[:10]} to {str(i['billing_period_end'])[:10]}",
                "Taxable": float(i["subtotal_amount"]) + float(i["overage_amount"]),
                "Total": float(i["total_amount"]), "Status": i["status"]
            } for i in c_invs])
            st.dataframe(df_c, use_container_width=True, hide_index=True)

            pick_doc = st.selectbox("Download Official Tax Invoice / Credit Note PDF", [i["invoice_number"] for i in c_invs], key="client_pdf_pick")
            sel_i = next(i for i in c_invs if i["invoice_number"] == pick_doc)
            i_lines = sb.table("ll_invoice_lines").select("*").eq("invoice_id", sel_i["invoice_id"]).execute().data or []
            pdf_bytes = generate_invoice_pdf_bytes(sel_i, i_lines, seller, sel_i.get("ll_projects") or {})
            st.download_button(f"⬇️ Download {pick_doc}.pdf", data=pdf_bytes, file_name=f"{pick_doc}.pdf", mime="application/pdf", type="primary")
        else:
            
            st.info("No invoices issued yet for your account.")

    with t_log:
        entries = sb.table("ll_timesheet_entries").select(
            "*, ll_timesheets(employee_login_id, week_start_date), ll_projects(project_code, project_name, client_name), ll_tasks(task_name, is_billable)"
        ).eq("line_status", "Approved").execute().data or []
        users_map = {u["login_id"]: u["full_name"] for u in (sb.table("ll_users").select("login_id, full_name").execute().data or [])}

        c_rows, pending_ack_ids = [], []
        for e in entries:
            p = e.get("ll_projects") or {}
            t = e.get("ll_tasks") or {}
            if str(p.get("client_name") or "").strip().lower() != clean_client or not t.get("is_billable"):
                continue
            hrs = sum(float(e.get(d) or 0.0) for d in DB_DAY_COLS)
            if hrs <= 0:
                continue
            wk = e.get("ll_timesheets") or {}
            ack_st = e.get("client_ack_status") or "Pending Client Review"
            if ack_st == "Pending Client Review":
                pending_ack_ids.append(e["entry_id"])
            c_rows.append({
                "Week": str(wk.get("week_start_date", ""))[:10],
                "Consultant": users_map.get(wk.get("employee_login_id", ""), wk.get("employee_login_id", "")),
                "Project": f"{p.get('project_code')} — {p.get('project_name')}",
                "Task": t.get("task_name"), "Approved Hrs": hrs,
                "Work Notes": e.get("work_notes") or "", "Client Sign-Off": ack_st
            })

        if c_rows:
            df_log = pd.DataFrame(c_rows)
            st.dataframe(df_log, use_container_width=True, hide_index=True)
            st.download_button("⬇️ Download Verified Timesheet Log (.csv)", data=df_log.to_csv(index=False).encode("utf-8"),
                               file_name=f"{client_name.replace(' ', '_')}_Verified_Logs.csv", mime="text/csv")

            if pending_ack_ids:
                with st.expander(f"✍️ Client Sign-Off ({len(pending_ack_ids)} unacknowledged log entries)", expanded=True):
                    ack_note = st.text_input("Optional Sign-Off Note or Query Details", key="client_ack_note")
                    b1, b2 = st.columns(2)
                    if b1.button("✅ Acknowledge All Verified Logs", type="primary", use_container_width=True):
                        for eid in pending_ack_ids:
                            sb.table("ll_timesheet_entries").update({
                                "client_ack_status": "Acknowledged", "client_ack_notes": ack_note.strip() or "Acknowledged by client"
                            }).eq("entry_id", eid).execute()
                        st.success("Thank you! Logs acknowledged.")
                        st.rerun()
                    if b2.button("🚩 Flag Query for Account Manager", use_container_width=True) and ack_note.strip():
                        for eid in pending_ack_ids:
                            sb.table("ll_timesheet_entries").update({
                                "client_ack_status": "Query Flagged", "client_ack_notes": ack_note.strip()
                            }).eq("entry_id", eid).execute()
                        st.warning("Query flagged for your Project Manager.")
                        st.rerun()
        else:
            st.info("No verified timesheet logs published yet for your account.")
