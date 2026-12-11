# modules/admin_rbac.py
import uuid
import streamlit as st
from core.module_registry import MODULE_REGISTRY, PERMISSION_REGISTRY, DEFAULT_EMPLOYEE_MODULES
from shared.form_grid import form_row_2col, field_label
from modules.form_builder import FB_FLAG, FB_MIGRATION_SQL, default_form_builder_access

PLAN_TIERS = ["Starter", "Professional", "Enterprise"]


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
        ("employee", DEFAULT_EMPLOYEE_MODULES,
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


def _save_tenant(supabase, payload: dict, tenant_id: str | None = None) -> bool:
    """Insert (tenant_id=None) or update ll_tenants; retries without the Form Builder flag if its column is missing.

    Returns False when the flag could not be saved, so callers can keep the warning on screen instead of rerunning.
    """
    def _run(p):
        q = supabase.table("ll_tenants")
        (q.update(p).eq("tenant_id", tenant_id) if tenant_id else q.insert(p)).execute()
    try:
        _run(payload)
        return True
    except Exception:
        if FB_FLAG not in payload:
            raise
        _run({k: v for k, v in payload.items() if k != FB_FLAG})
        st.warning(f"Saved without the Form Builder setting — `ll_tenants.{FB_FLAG}` is missing. Run: `{FB_MIGRATION_SQL}`")
        return False


def _sync_new_tenant_fb_default():
    st.session_state["new_tenant_fb"] = default_form_builder_access(st.session_state.get("new_tenant_plan_tier"))


def _render_tenant_manager(supabase):
    st.subheader("🏢 Customer Organizations (Tenants)")
    tenants = supabase.table("ll_tenants").select("*").order("created_at", desc=True).execute().data or []

    with st.expander("➕ Onboard New Customer Organization", expanded=False):
        # Plan tier + Form Builder access sit outside the form so the tier can auto-default the checkbox.
        if "new_tenant_fb" not in st.session_state:
            st.session_state["new_tenant_plan_tier"] = PLAN_TIERS[0]
            _sync_new_tenant_fb_default()
        pl1, pi1, pl2, pi2 = form_row_2col()
        field_label(pl1, "Plan Tier *")
        plan_tier = pi1.selectbox("Plan Tier", PLAN_TIERS, key="new_tenant_plan_tier",
                                  on_change=_sync_new_tenant_fb_default, label_visibility="collapsed")
        field_label(pl2, "Form Builder")
        allow_fb = pi2.checkbox("Enable Form Builder for Tenant Admins", key="new_tenant_fb")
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
                    fb_saved = _save_tenant(supabase, {
                        "tenant_id": tid,
                        "company_name": company_name.strip(),
                        "currency": org_curr,
                        "plan_tier": plan_tier,
                        "subscribed_modules": sub_mods,
                        "allow_admin_role_builder": allow_rb,
                        FB_FLAG: allow_fb,
                    })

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
                    st.session_state.pop("new_tenant_fb", None)
                    st.cache_data.clear()
                    if fb_saved:
                        st.rerun()

    if tenants:
        st.dataframe(
            [{"Tenant ID": t["tenant_id"], "Company": t["company_name"],
              "Currency": t.get("currency") or "INR",
              "Plan": t.get("plan_tier") or "—",
              "Admin Role Builder": "✅ Enabled" if t.get("allow_admin_role_builder") else "🔒 Locked",
              "Form Builder": "✅ Enabled" if t.get(FB_FLAG) else "🔒 Disabled",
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
                fl1, fi1, _fl2, _fi2 = form_row_2col()
                field_label(fl1, "Form Builder")
                cur_fb = bool(cur.get(FB_FLAG))
                e_fb = fi1.checkbox("Enable Form Builder for Tenant Admins", value=cur_fb)
                e_mods = st.multiselect("Subscribed Modules", list(MODULE_REGISTRY.keys()),
                                        default=[m for m in (cur.get("subscribed_modules") or []) if m in MODULE_REGISTRY],
                                        format_func=lambda k: MODULE_REGISTRY[k]["label"])
                if st.form_submit_button("Save Organization Changes", type="primary"):
                    e_payload = {"currency": e_curr, "subscribed_modules": e_mods, "allow_admin_role_builder": e_rb}
                    # Only write the flag when changed here, so a stale form can't undo a Platform Studio toggle.
                    if e_fb != cur_fb:
                        e_payload[FB_FLAG] = e_fb
                    fb_saved = _save_tenant(supabase, e_payload, tenant_id=sel_tid)
                    st.success("Organization updated!")
                    st.cache_data.clear()
                    if fb_saved:
                        st.rerun()

def _module_checkboxes(available_mods: list[str], selected: list[str], key_prefix: str) -> list[str]:
    st.markdown("**Module Access**")
    cols = st.columns(3)
    return [m for idx, m in enumerate(available_mods)
            if cols[idx % 3].checkbox(MODULE_REGISTRY[m]["label"], value=m in selected, key=f"{key_prefix}_{m}")]


def _render_group_assignment(supabase, effective_tenant_id: str, roles: list[dict], actor: dict):
    st.markdown("#### 👤 Assign Users to Permission Groups")
    users = [u for u in (supabase.table("ll_users").select("login_id, full_name, role, role_id, tenant_id, is_active").eq("tenant_id", effective_tenant_id).execute().data or [])
             if u.get("role") != "super_admin"]
    if not users or not roles:
        st.info("Create users in HR → Team Directory and at least one group to assign access.")
        return
    role_by_id = {r["role_id"]: r["role_name"] for r in roles}
    role_names = [r["role_name"] for r in roles]
    grid = [{
        "Login ID": u["login_id"], "Name": u.get("full_name") or u["login_id"],
        "Active": bool(u.get("is_active", True)),
        "Permission Group": role_by_id.get(u.get("role_id")) or (u.get("role") if u.get("role") in role_names else role_names[0]),
    } for u in users]
    edited = st.data_editor(
        grid, hide_index=True, use_container_width=True, key=f"grp_assign_{effective_tenant_id}",
        disabled=["Login ID", "Name", "Active"],
        column_config={"Permission Group": st.column_config.SelectboxColumn("Permission Group", options=role_names, required=True)},
    )
    if st.button("💾 Save Group Assignments", type="primary", key="save_grp_assign"):
        name_to_id = {r["role_name"]: r["role_id"] for r in roles}
        cur = {g["Login ID"]: g["Permission Group"] for g in grid}
        changed = 0
        for row in edited:
            if row["Login ID"] == actor.get("login_id") and row["Permission Group"] != cur[row["Login ID"]]:
                st.warning("You cannot change your own permission group.")
                continue
            if row["Permission Group"] != cur[row["Login ID"]]:
                supabase.table("ll_users").update({
                    "role": row["Permission Group"], "role_id": name_to_id[row["Permission Group"]],
                }).eq("login_id", row["Login ID"]).execute()
                changed += 1
        st.success(f"Updated {changed} user assignment(s).")
        st.cache_data.clear()
        st.rerun()


def _render_role_builder(supabase, user: dict, effective_tenant_id: str | None, permissions: dict):
    st.subheader("🛡️ Permission Groups & Roles (ll_roles)")
    st.caption("Create groups such as sales_exec, delivery_manager, finance_lead or hr_manager, toggle module access, then assign users. New employees default to Home + Timesheets only.")
    if not permissions.get("can_manage_users_roles") and user.get("role") != "super_admin":
        st.warning("Role creation is disabled for your account. Contact your Super Admin to enable this privilege.")
        return

    if not effective_tenant_id:
        st.info("Select a customer organization above to manage its roles.")
        return

    tenant = supabase.table("ll_tenants").select("*").eq("tenant_id", effective_tenant_id).single().execute().data
    available_mods = [m for m in MODULE_REGISTRY if m in (tenant.get("subscribed_modules") or [])]
    roles = supabase.table("ll_roles").select("*").eq("tenant_id", effective_tenant_id).order("created_at").execute().data or []

    with st.expander("➕ Create New Permission Group", expanded=False):
        with st.form("create_role_form"):
            r_name = st.text_input("Group Name * (e.g., sales_exec, delivery_manager, finance_lead, hr_manager)")
            r_mods = _module_checkboxes(available_mods, DEFAULT_EMPLOYEE_MODULES, "new_mod")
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
                    st.success(f"Permission group '{clean_name}' created!")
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
        edit_rid = st.selectbox("Edit Existing Group", [""] + [r["role_id"] for r in roles],
                                format_func=lambda x: "-- Select Group to Edit --" if not x else next(
                                    (r["role_name"] for r in roles if r["role_id"] == x), x))
        if edit_rid:
            cur_r = next(r for r in roles if r["role_id"] == edit_rid)
            with st.form(f"edit_role_form_{edit_rid}"):
                u_mods = _module_checkboxes(available_mods, cur_r.get("allowed_modules") or [], f"ed_mod_{edit_rid}")
                u_perms = {}
                cols = st.columns(2)
                cur_p = cur_r.get("permissions") or {}
                for idx, (pkey, plabel) in enumerate(PERMISSION_REGISTRY.items()):
                    u_perms[pkey] = cols[idx % 2].checkbox(plabel, value=bool(cur_p.get(pkey)), key=f"ed_perm_{edit_rid}_{pkey}")
                if st.form_submit_button("Update Group Access", type="primary"):
                    if not u_mods:
                        st.error("Select at least one module.")
                        st.stop()
                    supabase.table("ll_roles").update({
                        "allowed_modules": u_mods, "permissions": u_perms
                    }).eq("role_id", edit_rid).execute()
                    st.success(f"Updated role '{cur_r['role_name']}'!")
                    st.cache_data.clear()
                    st.rerun()

    st.divider()
    _render_group_assignment(supabase, effective_tenant_id, roles, user)


def render_admin_rbac(supabase, user: dict, effective_tenant_id: str | None, permissions: dict):
    if user.get("role") == "super_admin":
        t_org, t_roles = st.tabs(["🏢 Organizations & Subscriptions", "🛡️ Permission Groups & Roles (ll_roles)"])
        with t_org:
            _render_tenant_manager(supabase)
        with t_roles:
            _render_role_builder(supabase, user, effective_tenant_id, permissions)
    else:
        _render_role_builder(supabase, user, effective_tenant_id, permissions)
