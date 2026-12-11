from datetime import date, datetime, timezone
import re
import streamlit as st
from shared.db import get_supabase
from shared.form_grid import form_row_2col, field_label

ENTITY_LABELS = {
    "projects": "Projects & SOW Master",
    "employee_profiles": "Employee HR Profiles",
    "allocations": "Resource Allocations",
    "expenses": "Project Expenses",
    "invoices": "Client Invoices",
    "subcontractors": "C2C Subcontractors",
}


def log_audit_event(tenant_id: str, actor_login_id: str, module_name: str, action_type: str, entity_ref: str, details: str):
    """Writes an immutable audit record to ll_audit_logs."""
    try:
        sb = get_supabase()
        sb.table("ll_audit_logs").insert({
            "tenant_id": tenant_id or "TENANT-DEFAULT",
            "actor_login_id": actor_login_id or "system",
            "module_name": module_name,
            "action_type": action_type,
            "entity_ref": str(entity_ref),
            "details": details,
        }).execute()
    except Exception:
        pass


def get_custom_fields(sb, tenant_id: str, target_entity: str, active_only: bool = True) -> list[dict]:
    """Fetches tenant custom field definitions for a given entity."""
    try:
        q = sb.table("ll_custom_fields").select("*").eq("tenant_id", tenant_id).eq("target_entity", target_entity)
        if active_only:
            q = q.eq("is_active", True)
        return q.order("field_id").execute().data or []
    except Exception:
        return []


def render_custom_field_inputs(sb, tenant_id: str, target_entity: str, existing_data: dict | None = None, key_prefix: str = "cf") -> tuple[dict, list[str]]:
    """Renders ll_custom_fields inputs plus any custom columns a published Form Builder layout adds to this built-in form."""
    from shared.form_builder_runtime import render_builtin_form_extensions
    out_data, missing_req = _render_ll_custom_field_inputs(sb, tenant_id, target_entity, existing_data, key_prefix)
    ext_vals, ext_missing = render_builtin_form_extensions(sb, tenant_id, target_entity, dict(existing_data or {}), key_prefix)
    out_data.update(ext_vals)
    return out_data, missing_req + ext_missing


def _render_ll_custom_field_inputs(sb, tenant_id: str, target_entity: str, existing_data: dict | None, key_prefix: str) -> tuple[dict, list[str]]:
    """Renders ERP inline-label 2-column inputs for active custom fields marked show_in_form=True."""
    fields = [f for f in get_custom_fields(sb, tenant_id, target_entity, active_only=True) if f.get("show_in_form", True)]
    if not fields:
        return dict(existing_data or {}), []

    st.markdown("##### 🧩 Additional Organization Fields")
    existing = dict(existing_data or {})
    out_data = dict(existing)
    missing_req = []

    for i in range(0, len(fields), 2):
        l1, inp1, l2, inp2 = form_row_2col()
        for slot_lbl, slot_inp, f in [(l1, inp1, fields[i]), (l2, inp2, fields[i + 1] if i + 1 < len(fields) else None)]:
            if f is None:
                continue
            fkey = f["field_key"]
            flabel = f["field_label"] + (" *" if f.get("is_required") else "")
            ftype = f.get("field_type", "Text")
            cur_val = existing.get(fkey)
            wkey = f"{key_prefix}_{target_entity}_{fkey}"
            field_label(slot_lbl, flabel)

            if ftype == "Number":
                out_data[fkey] = slot_inp.number_input(flabel, value=float(cur_val) if cur_val is not None else 0.0, key=wkey, label_visibility="collapsed")
            elif ftype == "Date":
                def_d = date.fromisoformat(str(cur_val)[:10]) if cur_val else date.today()
                out_data[fkey] = str(slot_inp.date_input(flabel, value=def_d, key=wkey, label_visibility="collapsed"))
            elif ftype == "Dropdown":
                opts = [o.strip() for o in str(f.get("dropdown_options") or "").split(",") if o.strip()] or ["Option 1"]
                def_idx = opts.index(cur_val) if cur_val in opts else 0
                out_data[fkey] = slot_inp.selectbox(flabel, opts, index=def_idx, key=wkey, label_visibility="collapsed")
            elif ftype == "Checkbox":
                out_data[fkey] = slot_inp.checkbox("Enabled", value=bool(cur_val), key=wkey)
            else:
                val = slot_inp.text_input(flabel, value=str(cur_val or ""), key=wkey, label_visibility="collapsed")
                out_data[fkey] = val.strip()
                if f.get("is_required") and not val.strip():
                    missing_req.append(f["field_label"])

    return out_data, missing_req


def flatten_custom_columns(sb, tenant_id: str, target_entity: str, rows: list[dict], display_rows: list[dict]) -> list[dict]:
    """Appends custom_data values as readable columns onto table display_rows where show_in_table=True."""
    fields = [f for f in get_custom_fields(sb, tenant_id, target_entity, active_only=True) if f.get("show_in_table", True)]
    if not fields:
        return display_rows
    for raw_r, disp_r in zip(rows, display_rows):
        cdata = raw_r.get("custom_data") or {}
        for f in fields:
            disp_r[f["field_label"]] = cdata.get(f["field_key"], "")
    return display_rows


def render_custom_field_builder(tenant_id: str, actor_login_id: str, can_manage: bool):
    """Admin/Super Admin UI to create, place (Form/Table), and toggle custom fields on any entity."""
    sb = get_supabase()
    st.subheader("🧩 Dynamic Custom Field Builder")
    st.caption("Create organization-specific fields on any module and control whether they appear in **Frontend Forms** and/or **Data Tables**.")
    if not can_manage:
        st.warning("🔒 Custom field creation is restricted to Admins & Super Admins.")
        return

    with st.form("add_custom_field_form", clear_on_submit=True):
        c1, c2, c3 = st.columns([2, 2, 1.5])
        ent = c1.selectbox("Target Module / Table *", list(ENTITY_LABELS.keys()), format_func=lambda k: ENTITY_LABELS[k])
        lbl = c2.text_input("Frontend Field Label *", placeholder="e.g., Cost Center, Laptop Asset ID, Practice Unit")
        ftype = c3.selectbox("Field Type *", ["Text", "Number", "Date", "Dropdown", "Checkbox"])

        opts_txt = st.text_input("Dropdown Options (comma-separated, only if Field Type = Dropdown)", placeholder="e.g., Cloud, Data AI, SAP, FinOps")
        p1, p2, p3 = st.columns(3)
        in_form = p1.checkbox("Place on Frontend Form", value=True)
        in_table = p2.checkbox("Display in Data Tables & Exports", value=True)
        is_req = p3.checkbox("Required Field", value=False)

        if st.form_submit_button("➕ Create Custom Field", type="primary"):
            clean_key = re.sub(r"[^a-z0-9_]+", "_", lbl.strip().lower()).strip("_")
            if not clean_key:
                st.error("Please enter a valid Field Label.")
            else:
                sb.table("ll_custom_fields").upsert({
                    "tenant_id": tenant_id,
                    "target_entity": ent,
                    "field_key": clean_key,
                    "field_label": lbl.strip(),
                    "field_type": ftype,
                    "dropdown_options": opts_txt.strip(),
                    "show_in_form": in_form,
                    "show_in_table": in_table,
                    "is_required": is_req,
                    "is_active": True,
                    "created_by": actor_login_id,
                }, on_conflict="tenant_id,target_entity,field_key").execute()
                log_audit_event(tenant_id, actor_login_id, "Admin", "CREATE", f"{ent}.{clean_key}", f"Created custom field '{lbl.strip()}' ({ftype})")
                st.success(f"Custom field **{lbl.strip()}** added to **{ENTITY_LABELS[ent]}**!")
                st.rerun()

    all_cf = sb.table("ll_custom_fields").select("*").eq("tenant_id", tenant_id).order("target_entity, field_id").execute().data or []
    if all_cf:
        st.markdown("#### Configured Custom Fields & Frontend Placement")
        for f in all_cf:
            r1, r2, r3, r4, r5 = st.columns([2, 2, 1.2, 1.2, 1])
            r1.write(f"**{ENTITY_LABELS.get(f['target_entity'], f['target_entity'])}**")
            r2.write(f"`{f['field_label']}` ({f['field_type']})")
            f_chk = r3.checkbox("In Form", value=bool(f.get("show_in_form", True)), key=f"cf_frm_{f['field_id']}")
            t_chk = r4.checkbox("In Table", value=bool(f.get("show_in_table", True)), key=f"cf_tbl_{f['field_id']}")
            if r5.button("Save", key=f"cf_sv_{f['field_id']}"):
                sb.table("ll_custom_fields").update({"show_in_form": f_chk, "show_in_table": t_chk}).eq("tenant_id", tenant_id).eq("field_id", f["field_id"]).execute()
                st.toast("Placement updated!")
                st.rerun()
