from typing import TYPE_CHECKING, Any

from django.core.exceptions import ImproperlyConfigured
from django.http import Http404
from hope_api_auth.auth import LoggingTokenAuthentication
from rest_framework.permissions import SAFE_METHODS, BasePermission, IsAuthenticated
from rest_framework.request import Request

from hope.models.business_area import ALL_EXCEPT_CW_INGEST_REJECT_MSG, CW_ONLY_INGEST_REJECT_MSG

if TYPE_CHECKING:
    from hope.models import BusinessArea


def _view_business_area(view: Any) -> "BusinessArea":
    """Resolve the business area the ingest permissions should check.

    The token API resolves it from the token scope (`selected_business_area`, see
    `SelectedBusinessAreaMixin`), the internal API from the URL or the program
    (`business_area`, see `BusinessAreaMixin` / `ProgramMixin`). Prefer the
    token-scoped one: it is the stricter source.
    """
    for attr in ("selected_business_area", "business_area"):
        if (business_area := getattr(view, attr, None)) is not None:
            return business_area
    raise ImproperlyConfigured(
        f"{type(view).__name__} exposes neither `selected_business_area` nor `business_area`, "
        "so RDI ingest permissions cannot resolve the business area to check."
    )


class HOPEAuthentication(LoggingTokenAuthentication):
    keyword = "Token"


class HOPEPermission(IsAuthenticated):
    def has_permission(self, request: Request, view: Any) -> bool:
        if not bool(request.auth):
            return False
        if not view.permission or view.permission.name not in request.auth.grants:
            return False
        # token must be valid for the business area in the URL (skipped when there is none)
        ba_slug = view.kwargs.get("business_area_slug")
        if ba_slug and not request.auth.valid_for.filter(slug=ba_slug).exists():
            raise Http404
        return True


class BusinessAreaIngestCWOnlyPermission(BasePermission):
    message = CW_ONLY_INGEST_REJECT_MSG

    def has_permission(self, request: Request, view: Any) -> bool:
        return _view_business_area(view).is_rdi_ingest_source_country_workspace_only


class BusinessAreaIngestAllExceptCWPermission(BasePermission):
    message = ALL_EXCEPT_CW_INGEST_REJECT_MSG

    def has_permission(self, request: Request, view: Any) -> bool:
        if request.method in SAFE_METHODS:
            return True
        return not _view_business_area(view).is_rdi_ingest_source_country_workspace_only
