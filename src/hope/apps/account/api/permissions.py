from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import BasePermission
from rest_framework.request import Request
from rest_framework.views import APIView

from hope.apps.account.permissions import check_permissions


class BaseRestPermission(BasePermission):
    """Base class for custom permissions."""

    def has_permission(self, request: Request, view: APIView) -> bool:
        user = request.user
        # Returning False (not raising) lets DRF turn this into NotAuthenticated, a 401 the frontend sends to login.
        if not user.is_authenticated:
            return False
        permissions = view.get_permissions_for_action()
        kwargs = {
            "business_area": request.parser_context.get("kwargs", {}).get("business_area_slug"),
            "program": request.parser_context.get("kwargs", {}).get("program_code")
            or request.query_params.get("program"),
        }

        if check_permissions(user, permissions, **kwargs):
            return True

        required_permissions = [getattr(permission, "value", str(permission)) for permission in permissions or []]
        raise PermissionDenied(
            detail={
                "detail": str(PermissionDenied.default_detail),
                "required_permissions": required_permissions,
            }
        )
