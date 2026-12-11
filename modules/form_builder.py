# modules/form_builder.py
import streamlit as st
from shared.db import get_supabase
from shared.custom_fields import render_custom_field_builder, log_audit_event
from shared.form_grid import form_row_2col, field_label

FB_FLAG = "allow_tenant_admin_form_builder"
FB_MIGRATION_SQL = f"ALTER TABLE ll_tenants ADD COLUMN IF NOT EXISTS {FB_FLAG} BOOLEAN NOT NULL DEFAULT FALSE;"


def default_form_builder_access(plan_tier: str | None) -> bool:
    """Enterprise tenants get Form Builder for their admins by default; lower tiers do not."""
    return str(plan_tier or "").strip().lower() == "enterprise"


def can_access_form_builder(user: dict, tenant_rec: dict | None) -> bool:
    """super_admin: always. admin: only if the tenant has allow_tenant_admin_form_builder. Others: never."""
    role = user.get("role")
    if role == "super_admin":
        return True
    return role == "admin" and bool((tenant_rec or {}).get(FB_FLAG))


def set_form_builder_access(sb, tenant_id: str, enabled: bool, actor_login_id: str) -> bool:
    """Persists the tenant flag. Returns False (with guidance) if the column is missing."""
    try:
        sb.table("ll_tenants").update({FB_FLAG: bool(enabled)}).eq("tenant_id", tenant_id).execute()
    except Exception:
        st.error(f"Could not save. `ll_tenants.{FB_FLAG}` is missing — run:\n\n`{FB_MIGRATION_SQL}`")
        return False
    log_audit_event(tenant_id, actor_login_id, "Platform Studio", "UPDATE", tenant_id,
                    f"{'Enabled' if enabled else 'Disabled'} Form Builder for Tenant Admins")
    st.cache_data.clear()
    return True


def _on_quick_toggle(tenant_id: str, actor_login_id: str, key: str):
    sb = get_supabase()
    if not set_form_builder_access(sb, tenant_id, st.session_state[key], actor_login_id):
        st.session_state[key] = not st.session_state[key]


def render_form_builder(user: dict, sidebar_tenant_id: str | None, tenants: list[dict]):
    """Platform Studio -> Form Builder."""
    sb = get_supabase()
    role = user.get("role")

    if role == "super_admin":
        if not tenants:
            st.info("Create a customer organization first (Admin & Roles → Orgs & Roles).")
            return
        t_ids = [t["tenant_id"] for t in tenants]
        t_names = {t["tenant_id"]: f"{t['company_name']} ({t['tenant_id']})" for t in tenants}
        l1, i1, l2, i2 = form_row_2col()
        field_label(l1, "🎯 Target Tenant")
        target_tid = i1.selectbox(
            "Target Tenant", t_ids, format_func=lambda k: t_names[k],
            index=t_ids.index(sidebar_tenant_id) if sidebar_tenant_id in t_ids else 0,
            key="fb_target_tenant", label_visibility="collapsed",
        )
        # Re-read the flag so the mirror checkbox reflects the latest saved value, not the 60s cache.
        try:
            fresh = sb.table("ll_tenants").select(FB_FLAG).eq("tenant_id", target_tid).execute().data or []
            cur_flag = bool((fresh[0] if fresh else {}).get(FB_FLAG))
        except Exception:
            cur_flag = False
        tog_key = f"fb_allow_admin_{target_tid}"
        st.session_state[tog_key] = cur_flag
        field_label(l2, "Tenant Admin Access")
        i2.checkbox(
            "Allow Tenant Admin to access Form Builder", key=tog_key,
            on_change=_on_quick_toggle, args=(target_tid, user["login_id"], tog_key),
        )
    elif role == "admin":
        target_tid = user.get("tenant_id")
        try:
            own = sb.table("ll_tenants").select(f"company_name, {FB_FLAG}").eq("tenant_id", target_tid).execute().data or []
        except Exception:
            own = []
        if not (target_tid and own and own[0].get(FB_FLAG)):
            st.warning("🔒 Form Builder is not enabled for your organization. Contact your Super Admin.")
            return
        st.caption(f"🏢 Target Tenant: **{own[0].get('company_name') or target_tid}** ({target_tid})")
    else:
        st.warning("🔒 Platform Studio is restricted to Super Admins and authorized Tenant Admins.")
        return

    st.divider()
    render_custom_field_builder(target_tid, user["login_id"], True)
