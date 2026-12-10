# modules/admin_rbac.py
import uuid
import streamlit as st
from core.module_registry import MODULE_REGISTRY, PERMISSION_REGISTRY


def _seed_default_roles(supabase, tenant_id: str, subscribed_modules: list[str]):
    """Seeds standard starter roles bounded by the tenant's subscribed modules."""
    sub_set = set(subscribed_modules)
    starters = [
        ("admin", ["home", "projects", "resources", "timesheets", "billing", "hr", "reports", "admin"],
         {"can_approve_projects": True, "can_edit_locked_project_fields": True, "can_approve_timesheets": True,
          "can_manage_users_roles": True, "view_financial_rates": True}),
        ("pm", ["home", "projects", "resources", "timesheets", "reports"],
         {"can_approve_projects": False, "can_edit_locked_project_fields": False, "can_approve_timesheets": True,
          "can_manage_users_roles": False, "view_financial_rates": True}),
        ("employee", ["home", "timesheets"],
         {"can_approve_projects": False, "can_edit_locked_project_fields": False, "can_approve_timesheets": False,
          "can_manage_users_roles": False, "view_financial_rates": False}),
        ("client", ["home", "reports"],
         {"can_approve_projects": False, "can_edit_locked_project_fields": False, "can_approve_timesheets": False,
          "can_manage_users_roles": False, "view_financial_rates": False}),
    ]
    for r_name, mods, perms in starters:
        allowed = [m for m in mods if m in sub_set] or ["home"]
        supabase.table("ll_roles").insert({
            "role_id": f"ROLE-{uuid.uuid4().hex[:8].upper()}",
            "tenant_id": tenant_id,
            "role_name": r_name,
            "allowed_modules": allowed,
            "permissions": perms,
            "is_system_role": True,
        }).execute()


def _render_tenant_manager(supabase):
    st.subheader("🏢 Customer Organizations (Tenants)")
    tenants = supabase.table("ll_tenants").select("*").order("created_at", desc=True).execute().data or []

    with st.expander("➕ Onboard New Customer Organization", expanded=False):
        with st.form("new_tenant_form"):
            c1, c2, c3 = st.columns([2, 1, 1.5])
            company_name = c1.text_input("Company / Agency Name *")
            org_curr = c2.selectbox("Org Currency *", ["INR", "USD", "EUR", "GBP"], index=0)
            allow_rb = c3.checkbox("Allow Company Admin to Create Custom Roles", value=True)
            sub_mods = st.multiselect(
                "Subscribed Modules *",
                options=list(MODULE_REGISTRY.keys()),
                default=["home", "pipeline", "projects", "resources", "timesheets", "billing", "hr", "reports", "admin"],
                format_func=lambda k: MODULE_REGISTRY[k]["label"],
            )
            st.markdown("**Initial Company Admin Credentials**")
            a1, a2, a3 = st.columns(3)
            admin_name = a1.text_input("Admin Full Name *")
            admin_email = a2.text_input("Admin Login ID / Email *")
            admin_pass = a3.text_input("Temporary Password *", value="Welcome@2026")

            if st.form_submit_button("Create Organization & Admin", type="primary"):
                if not (company_name and admin_name and admin_email and sub_mods):
                    st.error("Please fill in all required (*) fields.")
                else:
                    tid = f"TEN-{uuid.uuid4().hex[:6].upper()}"
                    supabase.table("ll_tenants").insert({
                        "tenant_id": tid,
                        "company_name": company_name.strip(),
                        "currency": org_curr,
                        "subscribed_modules": sub_mods,
                        "allow_admin_role_builder": allow_rb,
                    }).execute()

                    _seed_default_roles(supabase, tid, sub_mods)
                    supabase.table("ll_users").insert({
                        "login_id": admin_email.strip().lower(),
                        "email": admin_email.strip().lower(),
                        "password": admin_pass.strip(),
                        "full_name": admin_name.strip(),
                        "role": "admin",
                        "tenant_id": tid,
                        "timesheet_enabled": False,
                        "must_reset_password": True,
                        "is_active": True,
                    }).execute()
                    st.success(f"Organization '{company_name}' ({tid}) & Admin created!")
                    st.cache_data.clear()
                    st.rerun()

    if tenants:
        st.dataframe(
            [{"Tenant ID": t["tenant_id"], "Company": t["company_name"],
              "Currency": t.get("currency") or "INR",
              "Admin Role Builder": "✅ Enabled" if t.get("allow_admin_role_builder") else "🔒 Locked",
              "Modules": ", ".join(t.get("subscribed_modules") or [])} for t in tenants],
            use_container_width=True, hide_index=True,
        )
        sel_tid = st.selectbox("Edit Organization Settings", [""] + [t["tenant_id"] for t in tenants],
                               format_func=lambda x: "-- Select Tenant --" if not x else next(
                                   (f"{t['company_name']} ({t['tenant_id']})" for t in tenants if t["tenant_id"] == x), x))
        if sel_tid:
            cur = next(t for t in tenants if t["tenant_id"] == sel_tid)
            cur_c = cur.get("currency") or "INR"
            c_opts = ["INR", "USD", "EUR", "GBP"]
            with st.form("edit_tenant_form"):
                ec1, ec2 = st.columns([1, 2])
                e_curr = ec1.selectbox("Organization Currency", c_opts, index=c_opts.index(cur_c) if cur_c in c_opts else 0)
                e_rb = ec2.checkbox("Allow Company Admin to Create Custom Roles",
                                    value=bool(cur.get("allow_admin_role_builder", True)))
                e_mods = st.multiselect("Subscribed Modules", list(MODULE_REGISTRY.keys()),
                                        default=[m for m in (cur.get("subscribed_modules") or []) if m in MODULE_REGISTRY],
                                        format_func=lambda k: MODULE_REGISTRY[k]["label"])
                if st.form_submit_button("Save Organization Changes", type="primary"):
                    supabase.table("ll_tenants").update({
                        "currency": e_curr,
                        "subscribed_modules": e_mods,
                        "allow_admin_role_builder": e_rb,
                    }).eq("tenant_id", sel_tid).execute()
                    st.success("Organization updated!")
                    st.cache_data.clear()
                    st.rerun()

def _render_role_builder(supabase, user: dict, effective_tenant_id: str | None, permissions: dict):
    st.subheader("🛡️ Custom Role & Permission Builder")
    if not permissions.get("can_manage_users_roles") and user.get("role") != "super_admin":
        st.warning("Role creation is disabled for your account. Contact your Super Admin to enable this privilege.")
        return

    if not effective_tenant_id:
        st.info("Select a customer organization above to manage its roles.")
        return

    tenant = supabase.table("ll_tenants").select("*").eq("tenant_id", effective_tenant_id).single().execute().data
    available_mods = [m for m in MODULE_REGISTRY if m in (tenant.get("subscribed_modules") or [])]
    roles = supabase.table("ll_roles").select("*").eq("tenant_id", effective_tenant_id).order("created_at").execute().data or []

    with st.expander("➕ Create New Custom Role", expanded=False):
        with st.form("create_role_form"):
            r_name = st.text_input("Role Name * (e.g., finance_lead, team_lead, hr_manager)")
            r_mods = st.multiselect(
                "Allowed Modules *",
                options=available_mods,
                default=["home", "timesheets"] if "timesheets" in available_mods else ["home"],
                format_func=lambda k: MODULE_REGISTRY[k]["label"],
            )
            st.markdown("**Granular Action Permissions**")
            r_perms = {}
            cols = st.columns(2)
            for idx, (pkey, plabel) in enumerate(PERMISSION_REGISTRY.items()):
                r_perms[pkey] = cols[idx % 2].checkbox(plabel, key=f"new_perm_{pkey}")

            if st.form_submit_button("Create Role", type="primary"):
                clean_name = r_name.strip().lower().replace(" ", "_")
                if not clean_name or not r_mods:
                    st.error("Role Name and at least one Module are required.")
                elif any(r["role_name"].lower() == clean_name for r in roles):
                    st.error(f"Role '{clean_name}' already exists in this organization.")
                else:
                    supabase.table("ll_roles").insert({
                        "role_id": f"ROLE-{uuid.uuid4().hex[:8].upper()}",
                        "tenant_id": effective_tenant_id,
                        "role_name": clean_name,
                        "allowed_modules": r_mods,
                        "permissions": r_perms,
                        "is_system_role": False,
                    }).execute()
                    st.success(f"Custom role '{clean_name}' created!")
                    st.cache_data.clear()
                    st.rerun()

    if roles:
        st.dataframe(
            [{"Role": r["role_name"],
              "Type": "System" if r.get("is_system_role") else "Custom",
              "Modules": ", ".join(r.get("allowed_modules") or []),
              "Permissions": ", ".join([k for k, v in (r.get("permissions") or {}).items() if v]) or "View Only"}
             for r in roles],
            use_container_width=True, hide_index=True,
        )
        edit_rid = st.selectbox("Edit Existing Role", [""] + [r["role_id"] for r in roles],
                                format_func=lambda x: "-- Select Role to Edit --" if not x else next(
                                    (r["role_name"] for r in roles if r["role_id"] == x), x))
        if edit_rid:
            cur_r = next(r for r in roles if r["role_id"] == edit_rid)
            with st.form("edit_role_form"):
                u_mods = st.multiselect("Allowed Modules", options=available_mods,
                                        default=[m for m in (cur_r.get("allowed_modules") or []) if m in available_mods],
                                        format_func=lambda k: MODULE_REGISTRY[k]["label"])
                u_perms = {}
                cols = st.columns(2)
                cur_p = cur_r.get("permissions") or {}
                for idx, (pkey, plabel) in enumerate(PERMISSION_REGISTRY.items()):
                    u_perms[pkey] = cols[idx % 2].checkbox(plabel, value=bool(cur_p.get(pkey)), key=f"ed_perm_{pkey}")
                if st.form_submit_button("Update Role Permissions", type="primary"):
                    supabase.table("ll_roles").update({
                        "allowed_modules": u_mods, "permissions": u_perms
                    }).eq("role_id", edit_rid).execute()
                    st.success(f"Updated role '{cur_r['role_name']}'!")
                    st.cache_data.clear()
                    st.rerun()


def render_admin_rbac(supabase, user: dict, effective_tenant_id: str | None, permissions: dict):
    if user.get("role") == "super_admin":
        t_org, t_roles = st.tabs(["🏢 Organizations & Subscriptions", "🛡️ Role & Permission Builder"])
        with t_org:
            _render_tenant_manager(supabase)
        with t_roles:
            _render_role_builder(supabase, user, effective_tenant_id, permissions)
    else:
        _render_role_builder(supabase, user, effective_tenant_id, permissions)
