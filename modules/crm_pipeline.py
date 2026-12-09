import datetime
import streamlit as st
import pandas as pd
from shared.db import get_supabase
from shared.form_grid import form_row_2col, field_label

STAGE_PROB_MAP = {
    "Lead": 10,
    "Qualified": 25,
    "Proposal Sent": 50,
    "Negotiation": 90,
    "Closed Won": 100,
    "Closed Lost": 0,
}

ACTIVE_STAGES = ["Lead", "Qualified", "Proposal Sent", "Negotiation"]


def _write_audit(sb, tenant_id: str, actor: str, action: str, entity_id: str, details: str):
    try:
        sb.table("ll_audit_logs").insert({
            "tenant_id": tenant_id,
            "actor_login_id": actor,
            "action": action,
            "entity_type": "opportunity",
            "entity_id": entity_id,
            "details": details,
        }).execute()
    except Exception:
        pass


def _next_deal_code(sb, tenant_id: str) -> str:
    yr = datetime.date.today().year
    res = sb.table("ll_opportunities").select("id").eq("tenant_id", tenant_id).execute()
    seq = len(res.data or []) + 1
    return f"OPP-{yr}-{seq:03d}"


def _convert_deal_to_sow(sb, deal: dict, actor_id: str, tenant_id: str):
    """Marks deal 100% Closed Won and creates a Pending Approval SOW record in ll_projects."""
    proj_code = f"PRJ-{datetime.date.today().year}-{str(deal['id'])[:4].upper()}"
    payload = {
        "tenant_id": tenant_id,
        "project_code": proj_code,
        "client_name": deal["prospect_name"],
        "project_name": deal["deal_title"],
        "billing_type": deal.get("billing_model") or "T&M",
        "contract_value": float(deal.get("estimated_value") or 0),
        "currency": deal.get("currency") or "INR",
        "start_date": deal.get("expected_start_date") or str(datetime.date.today()),
        "status": "Pending Approval",
        "created_by": actor_id,
    }
    try:
        ins = sb.table("ll_projects").insert(payload).execute()
        new_pid = ins.data[0]["id"] if ins.data else proj_code
    except Exception:
        fallback = {
            "tenant_id": tenant_id,
            "project_id": proj_code,
            "client_name": deal["prospect_name"],
            "project_name": deal["deal_title"],
            "billing_model": deal.get("billing_model") or "T&M",
            "po_amount": float(deal.get("estimated_value") or 0),
            "status": "Pending Approval",
        }
        ins = sb.table("ll_projects").insert(fallback).execute()
        new_pid = ins.data[0].get("project_id", proj_code) if ins.data else proj_code

    sb.table("ll_opportunities").update({
        "stage": "Closed Won",
        "win_probability": 100,
        "converted_project_id": str(new_pid),
        "updated_at": datetime.datetime.utcnow().isoformat(),
    }).eq("id", deal["id"]).execute()

    _write_audit(
        sb, tenant_id, actor_id, "DEAL_CONVERTED_TO_SOW", deal["deal_code"],
        f"Converted {deal['prospect_name']} ({deal['deal_title']}) -> SOW {new_pid}",
    )
    return new_pid

def _render_opp_resource_breakup(sb, deal: dict, tenant_id: str, can_manage: bool):
    """Expandable staffing plan inside a pipeline deal so Sales can specify proposed roles & rates."""
    opp_id = deal["id"]
    res_rows = (
        sb.table("ll_opportunity_resources")
        .select("*")
        .eq("opportunity_id", opp_id)
        .order("start_date")
        .execute()
        .data or []
    )
    curr = deal.get("currency", "INR")
    with st.expander(f"👥 Proposed Resource Breakup ({len(res_rows)} roles)", expanded=False):
        if res_rows:
            for rr in res_rows:
                rc1, rc2, rc3, rc4 = st.columns([3, 2, 2.5, 0.8])
                rc1.markdown(f"**{rr['role_title']}** ({rr['headcount']} FTE @ {float(rr.get('weekly_hrs') or 40):.0f} hrs/wk)")
                rc2.caption(f"Rate: {curr} {float(rr['bill_rate']):,.0f}/hr")
                rc3.caption(f"{rr['start_date']} → {rr['end_date']}")
                if can_manage and rc4.button("🗑️", key=f"del_ores_{rr['id']}"):
                    sb.table("ll_opportunity_resources").delete().eq("id", rr["id"]).execute()
                    st.rerun()
        else:
            st.caption("No resource breakup added yet. Add roles below for accurate monthly revenue forecasting.")

        if can_manage:
            l1, i1, l2, i2 = form_row_2col()
            field_label(l1, "Role / Skill")
            r_title = i1.text_input("Role", placeholder="e.g., Sr. Java Developer", key=f"rt_{opp_id}", label_visibility="collapsed")
            field_label(l2, "Hourly Bill Rate")
            r_rate = i2.number_input("Rate", min_value=0.0, step=250.0, value=2500.0, key=f"rr_{opp_id}", label_visibility="collapsed")

            l1, i1, l2, i2 = form_row_2col()
            field_label(l1, "Headcount (FTE)")
            r_hc = i1.number_input("FTE", min_value=0.25, max_value=50.0, step=0.25, value=1.0, key=f"rh_{opp_id}", label_visibility="collapsed")
            field_label(l2, "Weekly Hours / FTE")
            r_whrs = i2.number_input("WkHrs", min_value=5.0, max_value=84.0, step=5.0, value=40.0, key=f"ra_{opp_id}", label_visibility="collapsed")


            l1, i1, l2, i2 = form_row_2col()
            field_label(l1, "Start Date")
            default_s = datetime.date.fromisoformat(str(deal["expected_start_date"])) if deal.get("expected_start_date") else datetime.date.today()
            r_sd = i1.date_input("Start", value=default_s, key=f"rs_{opp_id}", label_visibility="collapsed")
            field_label(l2, "End Date")
            r_ed = i2.date_input("End", value=default_s + datetime.timedelta(days=90), key=f"re_{opp_id}", label_visibility="collapsed")

            if st.button("➕ Add Proposed Role", key=f"add_ores_{opp_id}"):
                if not r_title.strip():
                    st.error("Role / Skill is required.")
                elif r_ed < r_sd:
                    st.error("End Date must be after Start Date.")
                else:
                    sb.table("ll_opportunity_resources").insert({
                        "tenant_id": tenant_id,
                        "opportunity_id": opp_id,
                        "role_title": r_title.strip(),
                        "headcount": r_hc,
                        "weekly_hrs": float(r_whrs),
                        "allocation_pct": int(round((float(r_whrs) / 40.0) * 100)),
                        "bill_rate": r_rate,
                        "start_date": str(r_sd),
                        "end_date": str(r_ed),
                    }).execute()

                    st.rerun()


def render_crm_pipeline(actor_id: str, tenant_id: str, can_manage: bool = True, active_sub: str = "📊 Pipeline Board"):
    sb = get_supabase()
    tenant_id = tenant_id or "TENANT-DEFAULT"
    st.markdown("### 🎯 Sales Pipeline & Pre-Sales CRM")
    st.caption("Track leads from initial discovery through proposal & probability weighting, then convert Closed-Won deals into SOWs.")

    try:
        rows = (
            sb.table("ll_opportunities")
            .select("*")
            .eq("tenant_id", tenant_id)
            .order("created_at", desc=True)
            .execute()
            .data or []
        )
    except Exception as e:
        st.error(f"Supabase error on `ll_opportunities`: {getattr(e, 'message', str(e))}")
        return
    df = pd.DataFrame(rows) if rows else pd.DataFrame()

    # KPI Summary Strip
    open_df = df[df["stage"].isin(ACTIVE_STAGES)] if not df.empty else pd.DataFrame()
    won_df = df[df["stage"] == "Closed Won"] if not df.empty else pd.DataFrame()
    closed_df = df[df["stage"].isin(["Closed Won", "Closed Lost"])] if not df.empty else pd.DataFrame()

    total_open = float(open_df["estimated_value"].sum()) if not open_df.empty else 0.0
    weighted_val = float((open_df["estimated_value"] * (open_df["win_probability"] / 100.0)).sum()) if not open_df.empty else 0.0
    won_val = float(won_df["estimated_value"].sum()) if not won_df.empty else 0.0
    win_rate = (len(won_df) / len(closed_df) * 100.0) if not closed_df.empty else 0.0

    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Open Pipeline", f"₹{total_open:,.0f}", f"{len(open_df)} active deals")
    k2.metric("Weighted Forecast", f"₹{weighted_val:,.0f}", "Probability-adjusted")
    k3.metric("Closed-Won SOWs", f"₹{won_val:,.0f}", f"{len(won_df)} converted")
    k4.metric("Win Rate", f"{win_rate:.1f}%", f"{len(closed_df)} closed deals")
    st.divider()
    if active_sub == "➕ New Lead / Deal":
        if not can_manage:
            st.warning("🔒 You have read-only access to the Sales Pipeline.")
            return
        st.markdown("#### ➕ Capture New Lead / Opportunity")
        with st.form("new_opp_form", clear_on_submit=True):
            l1, i1, l2, i2 = form_row_2col()
            field_label(l1, "Prospect / Company *")
            prospect_name = i1.text_input("Prospect", placeholder="e.g., FinEdge Technologies", label_visibility="collapsed")
            field_label(l2, "Opportunity Title *")
            deal_title = i2.text_input("Title", placeholder="e.g., Cloud ERP Migration Phase 1", label_visibility="collapsed")

            l1, i1, l2, i2 = form_row_2col()
            field_label(l1, "Primary Contact")
            contact_name = i1.text_input("Contact", placeholder="Full name", label_visibility="collapsed")
            field_label(l2, "Contact Email")
            contact_email = i2.text_input("Email", placeholder="name@company.com", label_visibility="collapsed")

            l1, i1, l2, i2 = form_row_2col()
            field_label(l1, "Pipeline Stage")
            stage = i1.selectbox("Stage", list(STAGE_PROB_MAP.keys())[:4], label_visibility="collapsed")
            field_label(l2, "Billing Model")
            billing_model = i2.selectbox("Billing", ["T&M", "Monthly Retainer", "Fixed Milestone"], label_visibility="collapsed")

            l1, i1, l2, i2 = form_row_2col()
            field_label(l1, "Est. Deal Value")
            est_val = i1.number_input("Value", min_value=0.0, step=50000.0, value=500000.0, label_visibility="collapsed")
            field_label(l2, "Currency")
            currency = i2.selectbox("Currency", ["INR", "USD", "EUR", "GBP"], label_visibility="collapsed")

            l1, i1, l2, i2 = form_row_2col()
            field_label(l1, "Expected Start")
            exp_start = i1.date_input("Start", value=datetime.date.today() + datetime.timedelta(days=14), label_visibility="collapsed")
            field_label(l2, "Expected Close")
            exp_close = i2.date_input("Close", value=datetime.date.today() + datetime.timedelta(days=10), label_visibility="collapsed")

            notes = st.text_area("Scope & Qualification Notes", placeholder="Key deliverables, required roles, or client budget notes...")
            if st.form_submit_button("💾 Save Opportunity", type="primary"):
                if not prospect_name.strip() or not deal_title.strip():
                    st.error("Prospect / Company and Opportunity Title are required.")
                else:
                    code = _next_deal_code(sb, tenant_id)
                    sb.table("ll_opportunities").insert({
                        "tenant_id": tenant_id,
                        "deal_code": code,
                        "prospect_name": prospect_name.strip(),
                        "contact_name": contact_name.strip(),
                        "contact_email": contact_email.strip(),
                        "deal_title": deal_title.strip(),
                        "stage": stage,
                        "win_probability": STAGE_PROB_MAP[stage],
                        "estimated_value": est_val,
                        "currency": currency,
                        "billing_model": billing_model,
                        "expected_start_date": str(exp_start),
                        "expected_close_date": str(exp_close),
                        "owner_login_id": actor_id,
                        "notes": notes.strip(),
                    }).execute()
                    _write_audit(sb, tenant_id, actor_id, "OPP_CREATED", code, f"{prospect_name} - {deal_title}")
                    st.success(f"Opportunity **{code}** added at **{STAGE_PROB_MAP[stage]}%** probability!")
                    st.rerun()
        return

    # Default View: Pipeline Board & Stage Progression
    if df.empty:
        st.info("No deals in the pipeline yet. Switch to **➕ New Lead / Deal** in the sidebar to add your first prospect.")
        return

    f1, f2 = st.columns([2, 3])
    stage_filter = f1.multiselect("Filter by Stage", list(STAGE_PROB_MAP.keys()), default=ACTIVE_STAGES)
    search_q = f2.text_input("Search Prospect or Deal", placeholder="Type company or project name...")

    view_df = df[df["stage"].isin(stage_filter)] if stage_filter else df
    if search_q.strip():
        q = search_q.strip().lower()
        view_df = view_df[
            view_df["prospect_name"].str.lower().str.contains(q, na=False)
            | view_df["deal_title"].str.lower().str.contains(q, na=False)
        ]

    for _, r in view_df.iterrows():
        prob = int(r.get("win_probability") or 0)
        weighted = float(r.get("estimated_value") or 0) * (prob / 100.0)
        with st.container(border=True):
            c1, c2, c3, c4 = st.columns([3, 1.5, 1.5, 2])
            c1.markdown(f"**{r['prospect_name']}** — {r['deal_title']}")
            c1.caption(f"`{r['deal_code']}` · {r.get('billing_model', 'T&M')} · Start: {r.get('expected_start_date') or 'TBD'}")
            c2.metric("Deal Value", f"{r.get('currency', 'INR')} {float(r['estimated_value']):,.0f}", f"Weighted: {weighted:,.0f}")
            c3.markdown(f"**Stage:** `{r['stage']}`")
            c3.progress(min(max(prob, 0), 100) / 100.0, text=f"{prob}% Win Prob")

            if can_manage and r["stage"] not in ("Closed Won", "Closed Lost"):
                new_st = c4.selectbox(
                    "Move Stage",
                    list(STAGE_PROB_MAP.keys()),
                    index=list(STAGE_PROB_MAP.keys()).index(r["stage"]),
                    key=f"st_{r['id']}",
                    label_visibility="collapsed",
                )
                b1, b2 = c4.columns(2)
                if b1.button("Update", key=f"upd_{r['id']}", use_container_width=True):
                    if new_st == "Closed Won":
                        pid = _convert_deal_to_sow(sb, r.to_dict(), actor_id, tenant_id)
                        st.success(f"Converted to SOW `{pid}`!")
                    else:
                        sb.table("ll_opportunities").update({
                            "stage": new_st,
                            "win_probability": STAGE_PROB_MAP[new_st],
                            "updated_at": datetime.datetime.utcnow().isoformat(),
                        }).eq("id", r["id"]).execute()
                    st.rerun()
                if b2.button("✅ 100% Won", key=f"won_{r['id']}", type="primary", use_container_width=True):
                    pid = _convert_deal_to_sow(sb, r.to_dict(), actor_id, tenant_id)
                    st.success(f"Converted to Client & SOW `{pid}`!")
                    st.rerun()
            elif r["stage"] == "Closed Won":
                c4.success(f"✅ Converted -> `{r.get('converted_project_id') or 'SOW Created'}`")
            elif r["stage"] == "Closed Lost":
                c4.error("Closed Lost (0%)")
        
            _render_opp_resource_breakup(sb, r.to_dict(), tenant_id, can_manage)
