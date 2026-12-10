import datetime
import streamlit as st
import pandas as pd
from shared.db import get_supabase
from shared.form_grid import form_row_2col, field_label
from shared.custom_fields import render_custom_field_inputs, flatten_custom_columns
from modules.governance_ops import get_org_settings

STAGE_PROB_MAP = {
    "Lead": 10,
    "Qualified": 25,
    "Proposal Sent": 50,
    "Negotiation": 90,
    "Closed Won": 100,
    "Closed Lost": 0,
}
ACTIVE_STAGES = ["Lead", "Qualified", "Proposal Sent", "Negotiation"]
CURR_SYM = {"INR": "₹", "USD": "$", "EUR": "€", "GBP": "£"}
DEFAULT_ROLES = [
    "Principal Architect", "Lead Data Engineer", "Senior Java Developer",
    "SAP S/4HANA Consultant", "Full Stack React/Node Dev", "DevOps & SRE Specialist",
    "QA Automation Lead", "Business Analyst", "Project Manager", "UI/UX Designer",
]


def _write_audit(sb, tenant_id: str, actor: str, action: str, entity_id: str, details: str):
    try:
        sb.table("ll_audit_logs").insert({
            "tenant_id": tenant_id, "actor_login_id": actor, "action": action,
            "entity_type": "opportunity", "entity_id": entity_id, "details": details,
        }).execute()
    except Exception:
        pass


def _next_deal_code(sb, tenant_id: str) -> str:
    yr = datetime.date.today().year
    res = sb.table("ll_opportunities").select("id").eq("tenant_id", tenant_id).execute()
    return f"OPP-{yr}-{len(res.data or []) + 1:03d}"


def _convert_deal_to_sow(sb, deal: dict, actor_id: str, tenant_id: str, org_curr: str):
    """Marks deal 100% Won and routes project to PM/Delivery Head ('Delivery Review') before Finance approval."""
    proj_code = f"PRJ-{datetime.date.today().year}-{str(deal['id'])[:4].upper()}"
    pm_target = deal.get("assigned_pm_id") or actor_id
    sd = deal.get("expected_start_date") or str(datetime.date.today() + datetime.timedelta(days=14))
    ed = deal.get("expected_end_date") or str(datetime.date.fromisoformat(str(sd)[:10]) + datetime.timedelta(days=180))
    payload = {
        "tenant_id": tenant_id,
        "project_code": proj_code,
        "client_name": deal["prospect_name"],
        "project_name": deal["deal_title"],
        "billing_model": deal.get("billing_model") or "T&M",
        "contract_value": float(deal.get("estimated_value") or 0),
        "client_po_value": float(deal.get("estimated_value") or 0),
        "currency": org_curr,
        "start_date": str(sd)[:10],
        "end_date": str(ed)[:10],
        "pm_login_id": pm_target,
        "status": "Delivery Review",
    }
    ins = sb.table("ll_projects").insert(payload).execute()
    new_pid = ins.data[0].get("project_code", proj_code) if ins.data else proj_code
    sb.table("ll_opportunities").update({
        "stage": "Closed Won", "win_probability": 100, "converted_project_id": str(new_pid),
        "updated_at": datetime.datetime.utcnow().isoformat(),
    }).eq("id", deal["id"]).execute()
    _write_audit(sb, tenant_id, actor_id, "DEAL_WON_TO_DELIVERY", deal["deal_code"], f"Routed {new_pid} to PM {pm_target} (Delivery Review)")
    return new_pid
def _render_opp_resource_breakup(sb, deal: dict, tenant_id: str, org_curr: str, can_manage: bool, use_bulk_grid: bool = True):
    opp_id = deal["id"]
    sym = CURR_SYM.get(org_curr, org_curr + " ")
    bm = deal.get("billing_model") or "T&M"
    rate_col_lbl = "Hourly Bill Rate" if bm == "T&M" else ("Monthly Fee / FTE" if bm == "Monthly Retainer" else "Est. Effort Rate/Hr")

    res_rows = sb.table("ll_opportunity_resources").select("*").eq("opportunity_id", opp_id).order("start_date").execute().data or []
    with st.expander(f"👥 Proposed Resource Breakup ({len(res_rows)} roles · {bm})", expanded=False):
        if res_rows:
            for rr in res_rows:
                rc1, rc2, rc3, rc4 = st.columns([3, 2.2, 2.3, 0.7])
                rc1.markdown(f"**{rr['role_title']}** ({rr['headcount']} FTE @ {float(rr.get('weekly_hrs') or 40):.0f}h/wk)")
                unit_suffix = "/hr" if bm != "Monthly Retainer" else "/mo"
                rc2.caption(f"{rate_col_lbl}: {sym}{float(rr['bill_rate']):,.0f}{unit_suffix}")
                rc3.caption(f"{rr['start_date']} → {rr['end_date']}")
                if can_manage and rc4.button("🗑️", key=f"del_ores_{rr['id']}"):
                    sb.table("ll_opportunity_resources").delete().eq("id", rr["id"]).execute()
                    st.rerun()

        if can_manage and use_bulk_grid:
            st.caption("Set Headcount > 0 for required roles and click **Save All Roles at Once**:")
            default_s = datetime.date.fromisoformat(str(deal["expected_start_date"])[:10]) if deal.get("expected_start_date") else datetime.date.today()
            default_e = datetime.date.fromisoformat(str(deal["expected_end_date"])[:10]) if deal.get("expected_end_date") else (default_s + datetime.timedelta(days=90))
            seed_grid = pd.DataFrame([
                {"Role / Skill": r_nm, "Headcount (FTE)": 0.0, "Weekly Hrs": 40.0, rate_col_lbl: 0.0, "Start Date": default_s, "End Date": default_e}
                for r_nm in DEFAULT_ROLES
            ])
            edited = st.data_editor(seed_grid, num_rows="dynamic", use_container_width=True, hide_index=True, key=f"bulk_grid_{opp_id}")
            if st.button("💾 Save All Roles at Once", key=f"save_bulk_{opp_id}", type="primary"):
                to_insert = []
                for _, er in edited.iterrows():
                    hc = float(er.get("Headcount (FTE)") or 0)
                    r_name = str(er.get("Role / Skill") or "").strip()
                    if hc > 0 and r_name:
                        wh = float(er.get("Weekly Hrs") or 40.0)
                        raw_rate = float(er.get(rate_col_lbl) or 0.0)
                        hr_equiv = round(raw_rate / 160.0, 2) if bm == "Monthly Retainer" else raw_rate
                        to_insert.append({
                            "tenant_id": tenant_id, "opportunity_id": opp_id, "role_title": r_name,
                            "headcount": hc, "weekly_hrs": wh, "allocation_pct": int(round((wh / 40.0) * 100)),
                            "bill_rate": hr_equiv, "start_date": str(er.get("Start Date") or default_s),
                            "end_date": str(er.get("End Date") or default_e),
                        })
                if not to_insert:
                    st.warning("Set Headcount > 0 for at least one role before saving.")
                else:
                    sb.table("ll_opportunity_resources").insert(to_insert).execute()
                    st.toast(f"Added {len(to_insert)} roles to {deal['deal_code']}!", icon="✅")
                    st.rerun()


def render_crm_pipeline(actor_id: str, tenant_id: str, can_manage: bool = True, active_sub: str = "📊 Pipeline Board"):
    sb = get_supabase()
    tenant_id = tenant_id or "TENANT-DEFAULT"
    cfg = get_org_settings(sb, tenant_id)
    t_row = sb.table("ll_tenants").select("currency").eq("tenant_id", tenant_id).execute().data
    org_curr = (t_row[0].get("currency") if t_row else None) or "INR"
    sym = CURR_SYM.get(org_curr, org_curr + " ")

    st.markdown("### 🎯 Sales Pipeline & Pre-Sales CRM")
    if "opp_saved_toast" in st.session_state:
        st.success(st.session_state.pop("opp_saved_toast"))

    rows = sb.table("ll_opportunities").select("*").eq("tenant_id", tenant_id).order("created_at", desc=True).execute().data or []
    df = pd.DataFrame(rows) if rows else pd.DataFrame()

    if not df.empty:
        open_df = df[df["stage"].isin(ACTIVE_STAGES)]
        won_df = df[df["stage"] == "Closed Won"]
        lost_df = df[df["stage"] == "Closed Lost"]
        closed_df = df[df["stage"].isin(["Closed Won", "Closed Lost"])]
        tot_open = float(open_df["estimated_value"].sum())
        w_val = float((open_df["estimated_value"] * (open_df["win_probability"] / 100.0)).sum())
        won_val = float(won_df["estimated_value"].sum())
        win_rate = (len(won_df) / len(closed_df) * 100.0) if not closed_df.empty else 0.0
    else:
        tot_open = w_val = won_val = win_rate = 0.0
        open_df = won_df = lost_df = pd.DataFrame()

    k1, k2, k3, k4, k5 = st.columns(5)
    k1.metric(f"Open Pipeline ({org_curr})", f"{sym}{tot_open:,.0f}", f"{len(open_df)} active deals")
    k2.metric(f"Weighted Forecast ({org_curr})", f"{sym}{w_val:,.0f}", "Probability-adjusted")
    k3.metric(f"Closed-Won ({org_curr})", f"{sym}{won_val:,.0f}", f"{len(won_df)} won")
    k4.metric("Closed-Lost Deals", f"{len(lost_df)} deals", f"Win Rate: {win_rate:.0f}%")
    k5.metric("Organization Currency", org_curr, "Set in Admin -> Orgs")
    st.divider()
    users = sb.table("ll_users").select("login_id, full_name, role").eq("tenant_id", tenant_id).eq("is_active", True).execute().data or []
    pm_opts = {f"{u.get('full_name') or u['login_id']} ({u['login_id']})": u["login_id"] for u in users if str(u.get("role", "")).lower() in ("pm", "admin", "super_admin")} or {actor_id: actor_id}

    if can_manage:
        with st.expander("➕ Capture New Lead / Opportunity", expanded=(active_sub == "➕ New Lead / Deal")):
            with st.form("new_opp_form", clear_on_submit=True):
                l1, i1, l2, i2 = form_row_2col()
                field_label(l1, "Prospect / Company *")
                prospect_name = i1.text_input("Prospect", placeholder="e.g., FinEdge Technologies", label_visibility="collapsed")
                field_label(l2, "Opportunity Title *")
                deal_title = i2.text_input("Title", placeholder="e.g., Cloud ERP Migration", label_visibility="collapsed")

                l1, i1, l2, i2 = form_row_2col()
                field_label(l1, "Primary Contact")
                contact_name = i1.text_input("Contact", placeholder="Full name", label_visibility="collapsed")
                field_label(l2, "Contact Email")
                contact_email = i2.text_input("Email", placeholder="name@company.com", label_visibility="collapsed")

                l1, i1, l2, i2 = form_row_2col()
                field_label(l1, "Pipeline Stage")
                stage = i1.selectbox("Stage", ACTIVE_STAGES, label_visibility="collapsed")
                field_label(l2, "Billing Model")
                billing_model = i2.selectbox("Billing", ["T&M", "Monthly Retainer", "Fixed Milestone"], label_visibility="collapsed")

                l1, i1, l2, i2 = form_row_2col()
                field_label(l1, f"Est. Deal Value ({org_curr})")
                est_val = i1.number_input("Value", min_value=0.0, step=50000.0, value=500000.0, label_visibility="collapsed")
                field_label(l2, "Target Delivery PM")
                pm_lbl = i2.selectbox("PM", list(pm_opts.keys()), label_visibility="collapsed")

                l1, i1, l2, i2 = form_row_2col()
                field_label(l1, "Expected Start Date")
                exp_start = i1.date_input("Start", value=datetime.date.today() + datetime.timedelta(days=14), label_visibility="collapsed")
                field_label(l2, "Expected End Date")
                exp_end = i2.date_input("End", value=datetime.date.today() + datetime.timedelta(days=194), label_visibility="collapsed")

                notes = st.text_input("Scope & Commercial Notes", placeholder="Key deliverables or client notes...")
                cf_data, cf_missing = render_custom_field_inputs(sb, tenant_id, "opportunities", key_prefix="new_opp")
                if st.form_submit_button("💾 Save Opportunity", type="primary"):
                    if not prospect_name.strip() or not deal_title.strip():
                        st.error("Prospect / Company and Opportunity Title are required.")
                    elif cf_missing:
                        st.error(f"Missing required fields: {', '.join(cf_missing)}")
                    else:
                        code = _next_deal_code(sb, tenant_id)
                        sb.table("ll_opportunities").insert({
                            "tenant_id": tenant_id, "deal_code": code, "prospect_name": prospect_name.strip(),
                            "contact_name": contact_name.strip(), "contact_email": contact_email.strip(),
                            "deal_title": deal_title.strip(), "stage": stage, "win_probability": STAGE_PROB_MAP[stage],
                            "estimated_value": est_val, "currency": org_curr, "billing_model": billing_model,
                            "expected_start_date": str(exp_start), "expected_end_date": str(exp_end),
                            "assigned_pm_id": pm_opts[pm_lbl], "owner_login_id": actor_id,
                            "notes": notes.strip(), "custom_data": cf_data,
                        }).execute()
                        _write_audit(sb, tenant_id, actor_id, "OPP_CREATED", code, f"{prospect_name} - {deal_title}")
                        st.session_state["opp_saved_toast"] = f"✅ Opportunity **{code}** ({prospect_name}) saved!"
                        st.rerun()

    if df.empty:
        st.info("No deals in the pipeline yet. Use **➕ Capture New Lead / Opportunity** above to add your first prospect.")
        return
    modes = ["🗂️ Visual Kanban Board", "📋 Detailed Deal Cards", "📊 All-Stages Ledger & Export"]
    if not cfg.get("enable_pipeline_kanban", True):
        modes.remove("🗂️ Visual Kanban Board")
    v_mode = st.radio("Workspace View", modes, horizontal=True, label_visibility="collapsed")

    if v_mode == "🗂️ Visual Kanban Board":
        k_cols = st.columns(len(ACTIVE_STAGES))
        for idx, stg in enumerate(ACTIVE_STAGES):
            stg_df = df[df["stage"] == stg]
            stg_tot = float(stg_df["estimated_value"].sum()) if not stg_df.empty else 0.0
            with k_cols[idx]:
                st.markdown(f"**{stg}** ({STAGE_PROB_MAP[stg]}%) · `{len(stg_df)}`")
                st.caption(f"Total: {sym}{stg_tot:,.0f}")
                for _, kr in stg_df.iterrows():
                    with st.container(border=True):
                        st.markdown(f"**{kr['prospect_name']}**")
                        st.caption(f"{kr['deal_title']}\n`{kr['deal_code']}` · **{sym}{float(kr['estimated_value']):,.0f}** ({kr.get('billing_model', 'T&M')})")
                        if can_manage:
                            kb1, kb2 = st.columns(2)
                            if idx < len(ACTIVE_STAGES) - 1:
                                nxt = ACTIVE_STAGES[idx + 1]
                                if kb1.button("Next →", key=f"k_nxt_{kr['id']}", use_container_width=True):
                                    sb.table("ll_opportunities").update({"stage": nxt, "win_probability": STAGE_PROB_MAP[nxt]}).eq("id", kr["id"]).execute()
                                    st.rerun()
                            if kb2.button("✅ Won", key=f"k_won_{kr['id']}", type="primary", use_container_width=True):
                                pid = _convert_deal_to_sow(sb, kr.to_dict(), actor_id, tenant_id, org_curr)
                                st.session_state["opp_saved_toast"] = f"🎉 Converted to `{pid}` -> Routed to Delivery Review!"
                                st.rerun()
        return

    if v_mode == "📊 All-Stages Ledger & Export":
        st.markdown("#### 📊 Complete Opportunity Ledger (All Stages Including Closed-Won & Closed-Lost)")
        s_cols = st.columns(len(STAGE_PROB_MAP))
        for i, (s_nm, s_pr) in enumerate(STAGE_PROB_MAP.items()):
            sub_s = df[df["stage"] == s_nm]
            s_cols[i].metric(f"{s_nm} ({s_pr}%)", f"{len(sub_s)} deals", f"{sym}{float(sub_s['estimated_value'].sum()):,.0f}")
        disp = [
            {
                "Deal Code": r["deal_code"], "Prospect": r["prospect_name"], "Title": r["deal_title"],
                "Stage": r["stage"], "Prob %": r["win_probability"], "Currency": org_curr,
                "Deal Value": float(r["estimated_value"]), "Billing": r.get("billing_model", "T&M"),
                "Start": r.get("expected_start_date", ""), "End": r.get("expected_end_date", ""),
                "Converted SOW": r.get("converted_project_id") or "",
            }
            for _, r in df.iterrows()
        ]
        disp = flatten_custom_columns(sb, tenant_id, "opportunities", rows, disp)
        df_led = pd.DataFrame(disp)
        st.dataframe(df_led, use_container_width=True, hide_index=True)
        st.download_button("⬇️ Download All Opportunities (.csv)", df_led.to_csv(index=False).encode("utf-8"), "LogicLedger_Pipeline_Ledger.csv", "text/csv")
        return

    f1, f2 = st.columns([2, 3])
    stage_filter = f1.multiselect("Filter by Stage", list(STAGE_PROB_MAP.keys()), default=ACTIVE_STAGES)
    search_q = f2.text_input("Search Prospect or Deal", placeholder="Type company or project name...")
    view_df = df[df["stage"].isin(stage_filter)] if stage_filter else df
    if search_q.strip():
        q = search_q.strip().lower()
        view_df = view_df[view_df["prospect_name"].str.lower().str.contains(q, na=False) | view_df["deal_title"].str.lower().str.contains(q, na=False)]

    for _, r in view_df.iterrows():
        prob = int(r.get("win_probability") or 0)
        weighted = float(r.get("estimated_value") or 0) * (prob / 100.0)
        with st.container(border=True):
            c1, c2, c3, c4 = st.columns([3, 1.5, 1.5, 2])
            c1.markdown(f"**{r['prospect_name']}** — {r['deal_title']}")
            c1.caption(f"`{r['deal_code']}` · {r.get('billing_model', 'T&M')} · {r.get('expected_start_date') or 'TBD'} → {r.get('expected_end_date') or 'TBD'}")
            c2.metric("Deal Value", f"{sym}{float(r['estimated_value']):,.0f}", f"Weighted: {sym}{weighted:,.0f}")
            c3.markdown(f"**Stage:** `{r['stage']}`")
            c3.progress(min(max(prob, 0), 100) / 100.0, text=f"{prob}% Win Prob")

            if can_manage and r["stage"] not in ("Closed Won", "Closed Lost"):
                new_st = c4.selectbox("Move Stage", list(STAGE_PROB_MAP.keys()), index=list(STAGE_PROB_MAP.keys()).index(r["stage"]), key=f"st_{r['id']}", label_visibility="collapsed")
                b1, b2 = c4.columns(2)
                if b1.button("Update", key=f"upd_{r['id']}", use_container_width=True):
                    if new_st == "Closed Won":
                        pid = _convert_deal_to_sow(sb, r.to_dict(), actor_id, tenant_id, org_curr)
                        st.session_state["opp_saved_toast"] = f"🎉 Converted to `{pid}` -> Routed to PM/Delivery Review!"
                    else:
                        sb.table("ll_opportunities").update({"stage": new_st, "win_probability": STAGE_PROB_MAP[new_st], "updated_at": datetime.datetime.utcnow().isoformat()}).eq("id", r["id"]).execute()
                    st.rerun()
                if b2.button("✅ 100% Won", key=f"won_{r['id']}", type="primary", use_container_width=True):
                    pid = _convert_deal_to_sow(sb, r.to_dict(), actor_id, tenant_id, org_curr)
                    st.session_state["opp_saved_toast"] = f"🎉 Converted to `{pid}` -> Routed to PM/Delivery Review!"
                    st.rerun()
            elif r["stage"] == "Closed Won":
                c4.success(f"✅ Won -> `{r.get('converted_project_id') or 'In Delivery Review'}`")
            elif r["stage"] == "Closed Lost":
                c4.error("Closed Lost (0%)")
            _render_opp_resource_breakup(sb, r.to_dict(), tenant_id, org_curr, can_manage, bool(cfg.get("enable_bulk_role_grid", True)))
