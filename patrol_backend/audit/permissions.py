from rest_framework.permissions import BasePermission

from support.permissions import is_super_admin_user


class IsSuperAdmin(BasePermission):
    """Approach-1 audit ledger is Super Admin only (sensitive req/res bodies)."""

    message = "Super Admin required."

    def has_permission(self, request, view):
        return is_super_admin_user(request.user)
