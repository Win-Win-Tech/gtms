"""
Single authoritative backend permission catalogue and validator for detailed Role.page_access.
Empty Role.page_access ({}) means legacy mode (use Role.pages + is_allow_edit / is_allow_create).
"""

from rest_framework.exceptions import PermissionDenied, ValidationError


def _act(key, label, kind):
    return {"key": key, "label": label, "kind": kind}


def _col(key, label):
    return {"key": key, "label": label}


ATTENDANCE_REPORT_COLUMNS = [
    _col("date", "Attendance Date"),
    _col("location", "Location"),
    _col("site", "Site"),
    _col("name", "Name"),
    _col("emp_code", "Employee ID"),
    _col("designation", "Designation"),
    _col("vendor", "Vendor"),
    _col("shift", "Shift"),
    _col("checkin_time", "Check-in Time"),
    _col("checkout_time", "Check-out Time"),
    _col("count", "Punch Count"),
    _col("duration", "Total Duty Hours"),
    _col("status", "Status"),
    _col("live_state", "Live State"),
    _col("media", "Media"),
    _col("sessions", "Sessions / Punch Records (Excel/PDF)"),
    _col("regularised", "Regularised & Reason"),
]

REPORT_COLUMN_CATALOG = {
    "attendance_report": ATTENDANCE_REPORT_COLUMNS,
}


def _tab(key, label, *, actions=None, tabs=None):
    node = {"key": key, "label": label}
    if tabs:
        node["tabs"] = list(tabs)
    if actions:
        node["actions"] = list(actions)
    return node


def _page(key, label, *, tabs=None, actions=None):
    node = {"key": key, "label": label}
    if tabs:
        node["tabs"] = list(tabs)
    if actions:
        node["actions"] = list(actions)
    return node


# Keys must stay synchronized with gtms_frontend/src/config/permissionCatalog.js
PERMISSION_CATALOG = [
    _page(
        "Dashboard",
        "Dashboard",
        tabs=[
            _tab(
                "attendance_report",
                "Attendance Report",
                tabs=[
                    _tab(
                        "attendance_report",
                        "Attendance report",
                        actions=[
                            _act("export", "Export Excel/PDF", "view"),
                            _act("view_punch_count", "View Punch Count", "view"),
                            _act("view_media", "View Media", "view"),
                            _act("mark_checkout", "Mark Checkout", "edit"),
                            _act("edit_boundary", "Edit First Check-In / Last Check-Out", "edit"),
                            _act("punch_timeline_view", "Punch Timeline View", "view"),
                            _act("add_punch", "Add Punch", "create"),
                            _act("edit_punch", "Edit Punch", "edit"),
                            _act("delete_punch", "Delete Punch", "edit"),
                        ],
                    ),
                    _tab(
                        "bulk_attendance_entry",
                        "Bulk attendance entry",
                        actions=[
                            _act("select_rows", "Select Rows", "view"),
                            _act("mark_weekoff", "Mark Weekoff", "create"),
                            _act("assign_shift", "Assign Shift", "create"),
                        ],
                    ),
                ],
            ),
            _tab(
                "monthly_attendance",
                "Monthly Attendance Report",
                tabs=[
                    _tab(
                        "attendance_summary",
                        "Attendance summary",
                        actions=[
                            _act("export", "Export", "view"),
                            _act("select_cells", "Select Day Cells", "edit"),
                            _act("quick_select_ow", "Quick Select All OW", "edit"),
                            _act("quick_select_ld", "Quick Select All LD", "edit"),
                            _act("quick_select_m", "Quick Select All M", "edit"),
                            _act("quick_select_w", "Quick Select All W", "edit"),
                            _act("quick_select_empty", "Quick Select All Empty", "edit"),
                            _act("clear_selection", "Clear Selection", "edit"),
                            _act("mark_present", "Mark Present", "edit"),
                            _act("mark_weekoff", "Mark Week Off", "edit"),
                            _act("mark_empty", "Mark Empty", "edit"),
                        ],
                    ),
                    _tab(
                        "weekoffs",
                        "Weekoffs",
                        actions=[
                            _act("manage_weekoffs", "Manage Weekoffs", "edit"),
                            _act("download_template", "Download Template", "view"),
                            _act("upload_verify", "Upload / Verify", "edit"),
                            _act("save_weekoffs", "Save Weekoffs", "edit"),
                        ],
                    ),
                ],
            ),
            _tab(
                "checkin_report",
                "QR Scan Patrol Report",
                actions=[
                    _act("export", "Export", "view"),
                    _act("view_checklist", "View Checklist", "view"),
                ],
            ),
            _tab(
                "monthly_location",
                "Monthly Location Report",
                actions=[
                    _act("export", "Export", "view"),
                ],
            ),
            _tab(
                "roll_call",
                "Roll Call",
                actions=[
                    _act("export", "Export", "view"),
                    _act("view_photos", "View Start/End Photos", "view"),
                ],
            ),
            _tab(
                "auto_checkout",
                "Auto-Checkout Report",
                actions=[
                    _act("export", "Export", "view"),
                    _act("view_map_location", "View Map Location", "view"),
                ],
            ),
            _tab(
                "public_holiday_worked",
                "Public Holiday Worked",
                actions=[
                    _act("export", "Export", "view"),
                    _act("view_punch_count", "View Punch Count", "view"),
                    _act("punch_timeline_view", "Punch Timeline View", "view"),
                    _act("add_punch", "Add Punch", "create"),
                    _act("edit_punch", "Edit Punch", "edit"),
                    _act("delete_punch", "Delete Punch", "edit"),
                ],
            ),
            _tab(
                "employee_duration",
                "Employee Duration",
                actions=[
                    _act("export", "Export", "view"),
                ],
            ),
        ],
    ),
    _page(
        "Users",
        "Users",
        tabs=[
            _tab(
                "user_list",
                "User list",
                actions=[
                    _act("create", "Create User", "create"),
                    _act("open_assign_shift", "Open Assign Shift", "view"),
                    _act("toggle_active", "Activate / Deactivate", "edit"),
                    _act("edit", "Edit User", "edit"),
                    _act("delete", "Delete User", "edit"),
                    _act("face_photo", "Face Photo Upload / Capture", "edit"),
                ],
            ),
            _tab(
                "assign_shift",
                "Assign Shift",
                actions=[
                    _act("add_checkpoint", "Add Checkpoint", "create"),
                    _act("save_assignment", "Save / Update Assignment", "create"),
                    _act("edit_assignment", "Edit Assignment", "edit"),
                    _act("delete_assignment", "Delete Assignment", "edit"),
                    _act("manage_checkpoint_pills", "Edit / Delete Checkpoint Pills", "edit"),
                ],
            ),
        ],
    ),
    _page(
        "Organization",
        "Organization",
        tabs=[
            _tab(
                "organization_list",
                "Organization list",
                actions=[
                    _act("create", "Create Organization", "create"),
                    _act("manage_sites", "Manage Sites", "view"),
                    _act("edit", "Quick Edit", "edit"),
                    _act("delete", "Delete", "edit"),
                    _act("scan_flags", "QR / Face / AI Scan Flags", "edit"),
                ],
            ),
            _tab(
                "sites",
                "Sites",
                actions=[
                    _act("add_site", "Add Site", "create"),
                    _act("edit_site", "Edit Site", "edit"),
                    _act("deactivate_site", "Deactivate Site", "edit"),
                    _act("site_details_save", "Site Details Save", "edit"),
                    _act("boundary_map_edit", "Boundary Map Edit", "edit"),
                    _act("alert_routing", "Alert Routing", "edit"),
                    _act("cctv_cameras", "CCTV Camera Add / Edit / Remove", "edit"),
                    _act("headcount_caps_save", "Headcount Caps Save", "edit"),
                ],
            ),
            _tab(
                "shifts",
                "Shift",
                actions=[
                    _act("create", "Create / Save", "create"),
                    _act("edit", "Edit", "edit"),
                    _act("delete", "Delete", "edit"),
                ],
            ),
            _tab(
                "checkpoints",
                "Checkpoint",
                actions=[
                    _act("create", "Create / Save", "create"),
                    _act("edit", "Edit", "edit"),
                    _act("delete", "Delete", "edit"),
                ],
            ),
            _tab(
                "checkpoint_templates",
                "Checkpoint Template",
                actions=[
                    _act("create", "Create / Save", "create"),
                    _act("edit", "Edit", "edit"),
                    _act("delete", "Delete", "edit"),
                ],
            ),
            _tab(
                "checklists",
                "Checklist",
                actions=[
                    _act("create", "Create / Save", "create"),
                    _act("edit", "Edit", "edit"),
                    _act("delete", "Delete", "edit"),
                ],
            ),
            _tab(
                "checklist_templates",
                "Checklist Template",
                actions=[
                    _act("create", "Create / Save", "create"),
                    _act("edit", "Edit", "edit"),
                    _act("delete", "Delete", "edit"),
                ],
            ),
            _tab(
                "bulk_assign",
                "Bulk Assign",
                actions=[
                    _act("assign_selected_users", "Assign Selected Users", "create"),
                ],
            ),
            _tab(
                "vendors",
                "Vendors",
                actions=[
                    _act("create", "Create", "create"),
                    _act("edit", "Edit", "edit"),
                    _act("delete", "Delete", "edit"),
                ],
            ),
            _tab(
                "public_holidays",
                "Public Holidays",
                actions=[
                    _act("sample_excel", "Sample Excel", "view"),
                    _act("upload_excel", "Upload Excel", "create"),
                    _act("add_holidays", "Add Holidays", "create"),
                    _act("rename", "Rename", "edit"),
                    _act("delete", "Delete", "edit"),
                ],
            ),
        ],
    ),
    _page(
        "Visitor",
        "Visitor",
        tabs=[
            _tab(
                "visitors",
                "Visitors",
                actions=[
                    _act("export", "Export", "view"),
                    _act("view_details", "View Details", "view"),
                    _act("download_pass", "Download Pass / QR", "view"),
                    _act("cctv_contact_details", "Add / Edit CCTV Visitor Details", "edit"),
                    _act("verify_arrival", "Verify Arrival", "edit"),
                    _act("edit_invite", "Edit Invite", "edit"),
                    _act("approve", "Approve", "edit"),
                    _act("revert", "Revert", "edit"),
                    _act("reschedule", "Reschedule", "edit"),
                    _act("reject", "Reject", "edit"),
                    _act("mark_exit", "Mark Exit", "edit"),
                ],
            ),
            _tab(
                "visitor_registration",
                "Visitor Registration",
                actions=[
                    _act("search_visitor", "Search Visitor", "view"),
                    _act("upload_documents", "Upload Documents", "create"),
                    _act("submit", "Create Invitation / Check In / Submit / Save", "create"),
                    _act("download_pass", "Download Pass", "view"),
                ],
            ),
            _tab(
                "vehicle_movement",
                "Vehicle Movement",
                actions=[
                    _act("export", "Export", "view"),
                ],
            ),
            _tab(
                "vehicle_overstay",
                "Vehicle Overstay",
                actions=[
                    _act("export", "Export", "view"),
                ],
            ),
            _tab(
                "cctv_live",
                "CCTV Live",
                actions=[
                    _act("refresh", "Refresh", "view"),
                    _act("sync", "Sync", "edit"),
                    _act("player_controls", "Mute / Fullscreen", "view"),
                    _act("anpr_geometry", "ANPR Zone Edit / Save", "edit"),
                ],
            ),
            _tab(
                "type_settings",
                "Type Settings",
                tabs=[
                    _tab(
                        "visitor_types",
                        "Visitor Types",
                        actions=[
                            _act("add", "Add", "create"),
                            _act("edit", "Edit", "edit"),
                            _act("delete", "Delete", "edit"),
                        ],
                    ),
                    _tab(
                        "vehicle_types",
                        "Vehicle Types",
                        actions=[
                            _act("add", "Add", "create"),
                            _act("edit", "Edit", "edit"),
                            _act("delete", "Delete", "edit"),
                        ],
                    ),
                ],
            ),
            _tab(
                "overstay_whitelist",
                "Overstay Whitelist",
                actions=[
                    _act("add_vehicle", "Add Vehicle", "create"),
                    _act("remove", "Remove", "edit"),
                ],
            ),
            _tab(
                "overstay_alert_roles",
                "Overstay Alert Roles",
                actions=[
                    _act("save", "Save Role Selection", "edit"),
                ],
            ),
        ],
    ),
    _page(
        "Vehicle Management",
        "Vehicle Management",
        actions=[
            _act("view", "View", "view"),
            _act("checkin", "Check In", "create"),
            _act("checkout", "Check Out", "edit"),
            _act("export", "Export", "view"),
        ],
    ),
    _page(
        "Payslip",
        "Payslip",
        tabs=[
            _tab(
                "payroll_profiles",
                "Payroll Profiles",
                actions=[
                    _act("create", "Create", "create"),
                    _act("edit", "Edit", "edit"),
                ],
            ),
            _tab(
                "quick_pay_report",
                "Quick Pay Report",
                actions=[
                    _act("bulk_export", "Bulk Export", "view"),
                    _act("row_export", "Row Export", "view"),
                    _act("confirm_advance_recovery", "Confirm Advance Recovery", "edit"),
                ],
            ),
            _tab(
                "advances",
                "Advances",
                tabs=[
                    _tab(
                        "settlement_summary",
                        "Settlement Summary",
                        actions=[
                            _act("give_advance", "Give Advance", "create"),
                        ],
                    ),
                    _tab(
                        "recent_advances",
                        "Recent Advances",
                        actions=[
                            _act("give_advance", "Give Advance", "create"),
                            _act("edit", "Edit", "edit"),
                            _act("delete", "Delete", "edit"),
                        ],
                    ),
                ],
            ),
            _tab(
                "employees",
                "Employees",
                actions=[
                    _act("generate_payslip", "Generate Payslip", "create"),
                    _act("bulk_generate", "Bulk Generate", "create"),
                ],
            ),
            _tab(
                "records",
                "Records",
                tabs=[
                    _tab(
                        "monthly_payslips",
                        "Monthly Payslips",
                        actions=[
                            _act("view_pdf", "View PDF", "view"),
                            _act("download_pdf", "Download PDF", "view"),
                            _act("edit_attendance", "Edit Attendance Days", "edit"),
                            _act("approve", "Approve", "edit"),
                            _act("reopen", "Reopen", "edit"),
                            _act("mark_paid", "Mark Paid", "edit"),
                        ],
                    ),
                    _tab(
                        "quick_pay_disbursements",
                        "Quick Pay Disbursements",
                        actions=[
                            _act("view_details", "View Details", "view"),
                            _act("edit", "Edit Recovery / Payment", "edit"),
                            _act("mark_paid", "Mark Paid", "edit"),
                            _act("bulk_mark_paid", "Bulk Mark Paid", "edit"),
                            _act("delete", "Delete", "edit"),
                        ],
                    ),
                ],
            ),
            _tab(
                "salary_setup",
                "Salary Setup",
                actions=[
                    _act("create_default_config", "Create Default / Hourly Config", "create"),
                    _act("add_template", "Add Template", "create"),
                    _act("edit_template", "Edit Template", "edit"),
                    _act("delete_template", "Delete Template", "edit"),
                    _act("add_field", "Add Field", "create"),
                    _act("edit_field", "Edit Field", "edit"),
                    _act("delete_field", "Delete Field", "edit"),
                    _act("save_pending_fields", "Save Pending Fields", "edit"),
                ],
            ),
            _tab(
                "payslip_template",
                "Payslip Template",
                actions=[
                    _act("create", "Create", "create"),
                    _act("edit", "Edit", "edit"),
                ],
            ),
        ],
    ),
    _page(
        "Incident",
        "Incident",
        tabs=[
            _tab(
                "incidents",
                "Incidents",
                actions=[
                    _act("export", "Export", "view"),
                    _act("view_details", "View Details", "view"),
                    _act("assign", "Assign", "edit"),
                ],
            ),
            _tab(
                "my_tickets",
                "My Tickets",
                actions=[
                    _act("export", "Export", "view"),
                    _act("view_details", "View Details", "view"),
                    _act("close_ticket", "Close Ticket", "edit"),
                ],
            ),
        ],
    ),
    _page(
        "Support Tickets",
        "Support Tickets",
        tabs=[
            _tab("dashboard", "Dashboard"),
            _tab(
                "tickets",
                "Tickets",
                actions=[
                    _act("raise_ticket", "Raise Ticket", "create"),
                    _act("comment", "Comment", "edit"),
                    _act("attach", "Attach", "edit"),
                    _act("close_reopen", "Close / Reopen", "edit"),
                    _act("pickup", "Pickup", "edit"),
                    _act("assign", "Assign", "edit"),
                    _act("resolve", "Resolve", "edit"),
                    _act("close", "Close", "edit"),
                    _act("refer_back", "Refer Back", "edit"),
                    _act("reopen", "Reopen", "edit"),
                ],
            ),
            _tab(
                "my_tickets",
                "My Tickets",
                actions=[
                    _act("comment", "Comment", "edit"),
                    _act("attach", "Attach", "edit"),
                    _act("close_reopen", "Close / Reopen", "edit"),
                    _act("pickup", "Pickup", "edit"),
                    _act("assign", "Assign", "edit"),
                    _act("resolve", "Resolve", "edit"),
                    _act("close", "Close", "edit"),
                    _act("refer_back", "Refer Back", "edit"),
                    _act("reopen", "Reopen", "edit"),
                ],
            ),
            _tab(
                "reports",
                "Reports",
                actions=[
                    _act("export", "Export", "view"),
                ],
            ),
        ],
    ),
    _page(
        "Live Tracking",
        "Live Tracking",
        actions=[
            _act("view_history", "View History", "view"),
        ],
    ),
    _page(
        "Settings",
        "Settings",
        actions=[
            _act("add_key", "Add Key", "create"),
            _act("edit_value", "Edit Value", "edit"),
            _act("delete_global_key", "Delete Global Key", "edit"),
            _act("save_boundary_settings", "Save Boundary Settings", "edit"),
            _act("save_labour_law_limits", "Save Labour-Law Limits", "edit"),
        ],
    ),
    _page(
        "Report Email",
        "Report Email",
        actions=[
            _act("test_send", "Test Send", "edit"),
            _act("save_changes", "Save Changes", "edit"),
            _act("auto_email_switch", "Auto Email Switch", "edit"),
            _act("per_report_schedule", "Per-Report Schedule", "edit"),
        ],
    ),
    _page(
        "Role Management",
        "Role Management",
        actions=[
            _act("add_role", "Add Role", "create"),
            _act("edit_role", "Edit Role", "edit"),
        ],
    ),
]

CATALOG_BY_PAGE = {p["key"]: p for p in PERMISSION_CATALOG}


def is_sub_super_admin_role(role_name):
    if not role_name:
        return False
    normalized = str(role_name).strip().lower().replace("-", "_").replace(" ", "_")
    return normalized in ("sub_super_admin", "subsuperadmin")


def is_super_admin_user(user):
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True
    role_name = (getattr(user, "role", None) or "").strip().lower()
    return role_name in ("superadmin", "super_admin")


def is_detailed_mode(role_obj):
    return bool(
        role_obj
        and isinstance(getattr(role_obj, "page_access", None), dict)
        and len(role_obj.page_access) > 0
    )


def _action_allowed_by_flags(kind, is_allow_edit, is_allow_create):
    if kind == "create":
        return bool(is_allow_create)
    if kind == "edit":
        return bool(is_allow_edit)
    return True


def _build_legacy_tab_node(tab_def, *, page_key, is_allow_edit, is_allow_create, visible):
    node = {"visible": bool(visible)}
    if tab_def.get("tabs"):
        nested_map = {}
        for sub in tab_def["tabs"]:
            sub_visible = bool(visible)
            if page_key == "Dashboard" and sub["key"] in ("bulk_attendance_entry", "weekoffs"):
                sub_visible = bool(visible and is_allow_edit)
            nested_map[sub["key"]] = _build_legacy_tab_node(
                sub,
                page_key=page_key,
                is_allow_edit=is_allow_edit,
                is_allow_create=is_allow_create,
                visible=sub_visible,
            )
        node["tabs"] = nested_map
    if tab_def.get("actions"):
        node["actions"] = {
            act["key"]: bool(visible and _action_allowed_by_flags(act["kind"], is_allow_edit, is_allow_create))
            for act in tab_def["actions"]
        }
    return node


def build_ceiling_from_role(role_obj):
    """
    Build the caller's effective permission tree for org-admin ceiling enforcement.
    If caller is in legacy mode, expands their Role.pages + edit/create flags across the catalogue.
    If caller is in detailed mode, sanitizes their stored page_access against their own flags.
    """
    if not role_obj:
        return {}
    is_edit = bool(role_obj.is_allow_edit)
    is_create = bool(role_obj.is_allow_create)
    if is_detailed_mode(role_obj):
        normalized, _ = normalize_and_validate_page_access(
            role_obj.page_access,
            is_allow_webapp=role_obj.is_allow_webapp,
            is_allow_edit=is_edit,
            is_allow_create=is_create,
            caller_is_superadmin=True,
        )
        return normalized

    allowed_pages = set(role_obj.pages or [])
    tree = {}
    for page_def in PERMISSION_CATALOG:
        pk = page_def["key"]
        page_vis = bool(role_obj.is_allow_webapp and pk in allowed_pages)
        p_node = {"visible": page_vis}
        if page_def.get("tabs"):
            tabs_map = {}
            for tab_def in page_def["tabs"]:
                tab_vis = page_vis
                if pk == "Dashboard" and tab_def["key"] == "monthly_location":
                    tab_vis = bool(page_vis and is_edit)
                tabs_map[tab_def["key"]] = _build_legacy_tab_node(
                    tab_def,
                    page_key=pk,
                    is_allow_edit=is_edit,
                    is_allow_create=is_create,
                    visible=tab_vis,
                )
            p_node["tabs"] = tabs_map
        if page_def.get("actions"):
            p_node["actions"] = {
                act["key"]: bool(page_vis and _action_allowed_by_flags(act["kind"], is_edit, is_create))
                for act in page_def["actions"]
            }
        tree[pk] = p_node
    return tree


def _sanitize_tab_node(tab_def, raw_tab, *, is_allow_edit, is_allow_create, parent_visible, ceiling_tab=None):
    if raw_tab is not None and not isinstance(raw_tab, dict):
        raise ValidationError({"page_access": f"Invalid permission structure for tab '{tab_def['key']}'."})
    raw_tab = raw_tab or {}
    tab_visible = bool(parent_visible and raw_tab.get("visible", False))
    if ceiling_tab is not None:
        tab_visible = tab_visible and bool(ceiling_tab.get("visible", False))

    node = {"visible": tab_visible}
    if tab_def.get("tabs"):
        raw_nested = raw_tab.get("tabs") or {}
        if not isinstance(raw_nested, dict):
            raise ValidationError({"page_access": f"Invalid nested tabs for '{tab_def['key']}'."})
        ceiling_nested = (ceiling_tab or {}).get("tabs") or {}
        node["tabs"] = {
            sub["key"]: _sanitize_tab_node(
                sub,
                raw_nested.get(sub["key"]),
                is_allow_edit=is_allow_edit,
                is_allow_create=is_allow_create,
                parent_visible=tab_visible,
                ceiling_tab=ceiling_nested.get(sub["key"]) if ceiling_tab is not None else None,
            )
            for sub in tab_def["tabs"]
        }

    if tab_def.get("actions"):
        raw_actions = raw_tab.get("actions") or {}
        if not isinstance(raw_actions, dict):
            raise ValidationError({"page_access": f"Invalid actions map for '{tab_def['key']}'."})
        ceiling_actions = (ceiling_tab or {}).get("actions") or {}
        actions_out = {}
        for act in tab_def["actions"]:
            ak = act["key"]
            allowed = bool(
                tab_visible
                and raw_actions.get(ak, False)
                and _action_allowed_by_flags(act["kind"], is_allow_edit, is_allow_create)
            )
            if ceiling_tab is not None:
                allowed = allowed and bool(ceiling_actions.get(ak, False))
            actions_out[ak] = allowed
        node["actions"] = actions_out

    return node


def normalize_and_validate_page_access(
    raw_page_access,
    *,
    is_allow_webapp,
    is_allow_edit,
    is_allow_create,
    caller_role_obj=None,
    caller_is_superadmin=False,
):
    """
    Validate and normalize Role.page_access against PERMISSION_CATALOG.
    Returns (normalized_dict, synced_pages_list).
    When raw_page_access is empty/None, returns ({}, None) so legacy pages remain untouched.
    """
    if raw_page_access in (None, {}):
        return {}, None
    if not isinstance(raw_page_access, dict):
        raise ValidationError({"page_access": "page_access must be a JSON object."})
    if len(raw_page_access) == 0:
        return {}, None

    ceiling = None if caller_is_superadmin else build_ceiling_from_role(caller_role_obj)
    normalized = {}
    synced_pages = []

    for page_def in PERMISSION_CATALOG:
        pk = page_def["key"]
        raw_page = raw_page_access.get(pk)
        if raw_page is not None and not isinstance(raw_page, dict):
            raise ValidationError({"page_access": f"Invalid permission object for page '{pk}'."})
        raw_page = raw_page or {}

        ceiling_page = ceiling.get(pk) if ceiling is not None else None
        page_visible = bool(is_allow_webapp and raw_page.get("visible", False))
        if ceiling is not None:
            page_visible = page_visible and bool((ceiling_page or {}).get("visible", False))

        if page_visible:
            synced_pages.append(pk)

        page_out = {"visible": page_visible}
        if page_def.get("tabs"):
            raw_tabs = raw_page.get("tabs") or {}
            if not isinstance(raw_tabs, dict):
                raise ValidationError({"page_access": f"Invalid tabs object for page '{pk}'."})
            ceiling_tabs = (ceiling_page or {}).get("tabs") or {}
            page_out["tabs"] = {
                tab_def["key"]: _sanitize_tab_node(
                    tab_def,
                    raw_tabs.get(tab_def["key"]),
                    is_allow_edit=is_allow_edit,
                    is_allow_create=is_allow_create,
                    parent_visible=page_visible,
                    ceiling_tab=ceiling_tabs.get(tab_def["key"]) if ceiling is not None else None,
                )
                for tab_def in page_def["tabs"]
            }

        if page_def.get("actions"):
            raw_actions = raw_page.get("actions") or {}
            if not isinstance(raw_actions, dict):
                raise ValidationError({"page_access": f"Invalid actions object for page '{pk}'."})
            ceiling_actions = (ceiling_page or {}).get("actions") or {}
            page_out["actions"] = {
                act["key"]: bool(
                    page_visible
                    and raw_actions.get(act["key"], False)
                    and _action_allowed_by_flags(act["kind"], is_allow_edit, is_allow_create)
                    and (ceiling is None or ceiling_actions.get(act["key"], False))
                )
                for act in page_def["actions"]
            }

        normalized[pk] = page_out

    return normalized, synced_pages


def _apply_flag_pruning_to_tab(tab_def, tab_node, *, clear_edit, clear_create, admin_tab=None):
    if not isinstance(tab_node, dict):
        return tab_node
    out = dict(tab_node)
    out.pop("columns", None)
    if admin_tab is not None and not admin_tab.get("visible", True):
        out["visible"] = False
    if tab_def.get("tabs") and isinstance(out.get("tabs"), dict):
        admin_nested = (admin_tab or {}).get("tabs") or {}
        out["tabs"] = {
            sub["key"]: _apply_flag_pruning_to_tab(
                sub,
                out["tabs"].get(sub["key"], {}),
                clear_edit=clear_edit,
                clear_create=clear_create,
                admin_tab=admin_nested.get(sub["key"]) if admin_tab is not None else None,
            )
            for sub in tab_def["tabs"]
            if sub["key"] in out["tabs"]
        }
    if tab_def.get("actions") and isinstance(out.get("actions"), dict):
        admin_actions = (admin_tab or {}).get("actions") or {}
        actions_out = dict(out["actions"])
        for act in tab_def["actions"]:
            ak = act["key"]
            if ak not in actions_out:
                continue
            if clear_edit and act["kind"] == "edit":
                actions_out[ak] = False
            if clear_create and act["kind"] == "create":
                actions_out[ak] = False
            if admin_tab is not None and ak in admin_actions and not admin_actions[ak]:
                actions_out[ak] = False
        out["actions"] = actions_out
    return out


def prune_revoked_page_access(
    target_page_access,
    *,
    removed_pages=None,
    clear_edit=False,
    clear_create=False,
    admin_page_access=None,
):
    """
    Prune pages/flags/detailed permissions revoked from the Global 'admin' role
    from any existing role that uses detailed page_access.
    """
    if not isinstance(target_page_access, dict) or len(target_page_access) == 0:
        return target_page_access

    removed_set = set(removed_pages or [])
    admin_tree = admin_page_access if isinstance(admin_page_access, dict) and len(admin_page_access) > 0 else None
    pruned = {}
    for page_def in PERMISSION_CATALOG:
        pk = page_def["key"]
        if pk not in target_page_access:
            continue
        p_node = dict(target_page_access[pk] or {})
        admin_page = (admin_tree or {}).get(pk) if admin_tree is not None else None
        if pk in removed_set or (admin_page is not None and not admin_page.get("visible", True)):
            p_node["visible"] = False
        if page_def.get("tabs") and isinstance(p_node.get("tabs"), dict):
            admin_tabs = (admin_page or {}).get("tabs") or {}
            p_node["tabs"] = {
                tab_def["key"]: _apply_flag_pruning_to_tab(
                    tab_def,
                    p_node["tabs"].get(tab_def["key"], {}),
                    clear_edit=clear_edit,
                    clear_create=clear_create,
                    admin_tab=admin_tabs.get(tab_def["key"]) if admin_page is not None else None,
                )
                for tab_def in page_def["tabs"]
                if tab_def["key"] in p_node["tabs"]
            }
        if page_def.get("actions") and isinstance(p_node.get("actions"), dict):
            admin_actions = (admin_page or {}).get("actions") or {}
            actions_out = dict(p_node["actions"])
            for act in page_def["actions"]:
                ak = act["key"]
                if ak not in actions_out:
                    continue
                if clear_edit and act["kind"] == "edit":
                    actions_out[ak] = False
                if clear_create and act["kind"] == "create":
                    actions_out[ak] = False
                if admin_page is not None and ak in admin_actions and not admin_actions[ak]:
                    actions_out[ak] = False
            p_node["actions"] = actions_out
        pruned[pk] = p_node
    return pruned


def _build_action_kind_map():
    kind_map = {}
    for page_def in PERMISSION_CATALOG:
        pk = page_def["key"]
        for act in page_def.get("actions") or []:
            kind_map[(pk, None, None, act["key"])] = act["kind"]
        for tab_def in page_def.get("tabs") or []:
            tk = tab_def["key"]
            for act in tab_def.get("actions") or []:
                kind_map[(pk, tk, None, act["key"])] = act["kind"]
            for ntab_def in tab_def.get("tabs") or []:
                ntk = ntab_def["key"]
                for act in ntab_def.get("actions") or []:
                    kind_map[(pk, tk, ntk, act["key"])] = act["kind"]
    return kind_map


_ACTION_KIND_MAP = _build_action_kind_map()


def has_detailed_permission(user, page, tab=None, nested_tab=None, action=None):
    """
    Evaluate detailed permissions for backend enforcement.
    - Legacy roles (empty page_access) always return True so existing API behaviour is undisturbed.
    - Super Admin always returns True.
    - Sub Super Admin is read-only on Dashboard (allows view actions, blocks edit/create) and blocked from Role Management.
    """
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if is_super_admin_user(user):
        return True
    if is_sub_super_admin_role(getattr(user, "role", None)):
        if page == "Role Management":
            return False
        if page == "Dashboard" and action is not None:
            kind = _ACTION_KIND_MAP.get((page, tab, nested_tab, action), "edit")
            return kind == "view"
        return True

    from authapp.views import resolve_role_for_user

    role_obj = resolve_role_for_user(user)
    if not is_detailed_mode(role_obj):
        return True

    node = role_obj.page_access.get(page)
    if not isinstance(node, dict) or not node.get("visible", False):
        return False

    if tab:
        tabs = node.get("tabs") or {}
        node = tabs.get(tab)
        if not isinstance(node, dict) or not node.get("visible", False):
            return False

    if nested_tab:
        tabs = node.get("tabs") or {}
        node = tabs.get(nested_tab)
        if not isinstance(node, dict) or not node.get("visible", False):
            return False

    if action:
        actions = node.get("actions") or {}
        return bool(actions.get(action, False))

    return True


def actor_can_use_dashboard_ops(user, *, tab=None, nested_tab=None, action=None):
    """
    Dashboard ops APIs historically allowed only admin/SO/FO/superuser.

    Custom roles are allowed when Role Management grants Dashboard and, when
    requested, the matching tab/action. Legacy admin/SO/FO stay allowed.
    """
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if is_super_admin_user(user):
        return True

    role_name = (getattr(user, "role", None) or "").strip().lower()
    is_sub = is_sub_super_admin_role(role_name)

    from authapp.views import resolve_role_for_user

    role_obj = resolve_role_for_user(user)

    if is_detailed_mode(role_obj):
        return has_detailed_permission(
            user, "Dashboard", tab=tab, nested_tab=nested_tab, action=action
        )

    if is_sub:
        if action:
            kind = _ACTION_KIND_MAP.get(("Dashboard", tab, nested_tab, action), "edit")
            return kind == "view"
        return True

    if role_name in ("admin", "so", "fo"):
        return True

    if not role_obj or not role_obj.is_allow_webapp:
        return False
    if "Dashboard" not in (role_obj.pages or []):
        return False

    # Legacy custom roles: bulk/weekoff/location tabs historically required edit.
    if nested_tab in ("bulk_attendance_entry", "weekoffs") or tab == "monthly_location":
        if action:
            kind = _ACTION_KIND_MAP.get(("Dashboard", tab, nested_tab, action), "edit")
            return _action_allowed_by_flags(kind, role_obj.is_allow_edit, role_obj.is_allow_create)
        return bool(role_obj.is_allow_edit)

    if action:
        kind = _ACTION_KIND_MAP.get(("Dashboard", tab, nested_tab, action), "view")
        return _action_allowed_by_flags(kind, role_obj.is_allow_edit, role_obj.is_allow_create)
    return True


def require_detailed_permission(request, page, tab=None, nested_tab=None, action=None):
    """Raise PermissionDenied only when the user's role fails a detailed-mode check."""
    user = getattr(request, "user", None)
    if not has_detailed_permission(user, page, tab=tab, nested_tab=nested_tab, action=action):
        raise PermissionDenied("You do not have permission to perform this action.")


def require_any_detailed_permission(request, checks):
    """Raise PermissionDenied only if none of the given (page, tab, nested_tab, action) tuples pass."""
    user = getattr(request, "user", None)
    for page, tab, nested_tab, action in checks:
        if has_detailed_permission(user, page, tab=tab, nested_tab=nested_tab, action=action):
            return
    raise PermissionDenied("You do not have permission to perform this action.")


def get_allowed_columns(
    user,
    page="Dashboard",
    tab="attendance_report",
    nested_tab="attendance_report",
    report_key="attendance_report",
):
    """
    Return the set of column keys allowed for the user's role on the given report,
    or None when column filtering is disabled/unconfigured (meaning all default columns).
    Returns empty set() if user is unauthenticated or report_key is unsupported.
    """
    if not user or not getattr(user, "is_authenticated", False):
        return set()
    if is_super_admin_user(user) or is_sub_super_admin_role(getattr(user, "role", None)):
        return None

    col_defs = REPORT_COLUMN_CATALOG.get(report_key)
    if not col_defs:
        return set()
    valid_keys = {c["key"] for c in col_defs}

    from authapp.models import RoleReportColumnConfig
    from authapp.views import resolve_role_for_user

    role_obj = resolve_role_for_user(user)
    if not role_obj:
        return None

    cfg = RoleReportColumnConfig.objects.filter(
        role=role_obj,
        report_key=report_key,
    ).first()
    if not cfg or not cfg.enabled:
        return None

    raw_cols = cfg.columns if isinstance(cfg.columns, dict) else {}
    return {k for k in valid_keys if bool(raw_cols.get(k))}

