import uuid

from rest_framework import generics, permissions, filters, status, viewsets
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.permissions import IsAuthenticated
from rest_framework.exceptions import ValidationError
from django.contrib.auth import authenticate
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.exceptions import TokenError
from scheduler.models import SiteSetting, Location
from django.db.models import Q, F
from django.utils import timezone
from .models import User, Role
from .serializers import (
    UserSerializer,
    RoleSerializer,
    UserListSerializer,
    MobileSelfProfileSerializer,
    _try_refresh_face_encoding,
)
from patrol_backend.utils.response import api_response
from django.forms.models import model_to_dict
from audit.context import audit_print
from .session_logging import close_login_session, open_login_session


def build_login_user_payload(request, user):
    """Same `user` object shape as login (includes absolute face_photo URL)."""
    face_photo_url = None
    try:
        if getattr(user, "face_photo", None) and user.face_photo.name:
            face_photo_url = request.build_absolute_uri(user.face_photo.url)
    except Exception:
        face_photo_url = None

    return {
        "id": str(user.id),
        "last_login": user.last_login,
        "is_superuser": user.is_superuser,
        "aadhar_no": user.aadhar_no,
        "email": user.email,
        "name": user.name,
        "phone_no": user.phone_no,
        "role": user.role,
        "location": str(user.location_id) if user.location_id else None,
        "employee_code": user.employee_code,
        "timezone": user.timezone,
        "is_active": user.is_active,
        "is_staff": user.is_staff,
        "created_by": str(user.created_by_id) if user.created_by_id else None,
        "modified_by": str(user.modified_by_id) if user.modified_by_id else None,
        "is_deleted": user.is_deleted,
        "deleted_on": user.deleted_on,
        "deleted_by": str(user.deleted_by_id) if user.deleted_by_id else None,
        "face_photo": face_photo_url,
        "is_profile_already_exist": bool(getattr(user, "face_photo", None) and user.face_photo.name),
        "is_consent_submitted": bool(getattr(user, "is_consent_submitted", False)),
    }


def build_flat_profile_data(request, user):
    """Single `data` object: user fields + permissions/flags (no nested `user` key)."""
    return {**build_login_user_payload(request, user), **build_login_client_fields(request, user)}


def build_login_client_fields(request, user):
    """Permissions and flags that login repeats at the top level of `data`."""
    role_permissions = []
    page_access = {}
    is_allow_webapp = False
    is_allow_edit = False
    is_allow_create = False

    role_obj = resolve_role_for_user(user)
    if role_obj:
        role_permissions = list(role_obj.pages or [])
        if isinstance(getattr(role_obj, "page_access", None), dict):
            page_access = dict(role_obj.page_access)
        is_allow_webapp = bool(role_obj.is_allow_webapp)
        is_allow_edit = bool(role_obj.is_allow_edit)
        is_allow_create = bool(role_obj.is_allow_create)

    if user.is_superuser and not role_permissions:
        role_permissions = [
            "Dashboard",
            "Users",
            "Organization",
            "Payslip",
            "Live Tracking",
            "Incident",
            "Support Tickets",
            "Settings",
            "Role Management",
        ]
        is_allow_webapp = True

    if user.is_superuser:
        is_allow_edit = True
        is_allow_create = True

    is_qr_scan_enabled = getattr(user.location, "is_qr_scan_enable", False) if user.location else False

    site_settings_dict = {}
    is_host_approval_enabled = True
    visitor_default_purpose = ""
    visitor_default_remarks = ""
    visitor_expected_out_hours = ""
    try:
        loc_id = user.location_id if user.location_id else None
        settings_qs = SiteSetting.objects.filter(is_deleted=False).filter(
            Q(location_id=loc_id) | Q(location_id__isnull=True)
        ).order_by(F('location_id').asc(nulls_first=True))

        for s in settings_qs:
            site_settings_dict[s.key] = s.value

        val = site_settings_dict.get("is_host_approve_enabled", "true")
        is_host_approval_enabled = str(val).strip().lower() not in ("false", "0", "no", "off")

        visitor_default_purpose = str(
            site_settings_dict.get("visitor_default_purpose_of_visit") or ""
        ).strip()
        visitor_default_remarks = str(
            site_settings_dict.get("visitor_default_remarks") or ""
        ).strip()
        # Hours offset as string number, e.g. "2" / "3" / "6" (empty if unset)
        hours_raw = str(site_settings_dict.get("visitor_expected_out_hours") or "").strip()
        if hours_raw:
            try:
                hours_val = float(hours_raw)
                if hours_val >= 0:
                    # Keep clean string (2 not 2.0 when whole)
                    visitor_expected_out_hours = (
                        str(int(hours_val)) if hours_val == int(hours_val) else str(hours_val)
                    )
            except (TypeError, ValueError):
                visitor_expected_out_hours = ""
    except Exception:
        is_host_approval_enabled = True

    return {
        "user_id": str(user.id),
        "role": user.role,
        "is_allow_webapp": is_allow_webapp,
        "is_allow_edit": is_allow_edit,
        "is_allow_create": is_allow_create,
        "permissions": role_permissions,
        "page_access": page_access,
        "is_superuser": user.is_superuser,
        "location_id": str(user.location.id) if user.location else None,
        "timezone": user.timezone,
        "is_qr_scan_enabled": is_qr_scan_enabled,
        "is_host_approve_enabled": is_host_approval_enabled,
        "visitor_default_purpose_of_visit": visitor_default_purpose,
        "visitor_default_remarks": visitor_default_remarks,
        "visitor_expected_out_hours": visitor_expected_out_hours,
    }


def resolve_role_for_user(user):
    """
    Match User.role to a Role row: prefer location-specific copy, then global template (location=NULL).
    Without this, logins fail open (no webapp / no pages) when a location has no Role rows yet.
    """
    role_name = getattr(user, "role", None) if user else None
    if not isinstance(role_name, str):
        return None
    name = role_name.strip()
    if not name:
        return None
    loc_id = getattr(user, "location_id", None)
    if loc_id:
        try:
            uuid.UUID(str(loc_id))
        except (ValueError, TypeError, AttributeError):
            loc_id = None
    if loc_id:
        role_obj = Role.objects.filter(name__iexact=name, location_id=loc_id).first()
        if role_obj:
            return role_obj
    return Role.objects.filter(name__iexact=name, location__isnull=True).first()


class MobileSelfProfileView(APIView):
    """
    Mobile app: authenticated user uploads/replaces their own face photo (JWT user).

    multipart/form-data:
      - face_photo: image file (required), or alias: image

    If the user already has a face photo, the old file is removed and the new one is stored.
    """

    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request):
        return self._update(request)

    def patch(self, request):
        return self._update(request)

    def _update(self, request):
        user = request.user
        if getattr(user, "is_deleted", False):
            return Response(
                api_response("error", "User not found", None, status.HTTP_404_NOT_FOUND),
                status=status.HTTP_404_NOT_FOUND,
            )

        face_file = request.FILES.get("face_photo") or request.FILES.get("image")
        serializer = MobileSelfProfileSerializer(data={"face_photo": face_file})
        if not serializer.is_valid():
            return Response(
                api_response("error", "Validation failed", serializer.errors, status.HTTP_400_BAD_REQUEST),
                status=status.HTTP_400_BAD_REQUEST,
            )

        validated = serializer.validated_data
        try:
            if user.face_photo:
                user.face_photo.delete(save=False)
                user.face_encoding = None

            user.face_photo = validated["face_photo"]
            user.save()
            _try_refresh_face_encoding(user)

            user.refresh_from_db()
            payload = build_flat_profile_data(request, user)
            return Response(
                api_response("success", "Profile updated successfully", payload, status.HTTP_200_OK),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                api_response("error", str(e), None, status.HTTP_500_INTERNAL_SERVER_ERROR),
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )


class MobileConsentView(APIView):
    """
    Mobile app: submit / view location and camera consent status.
    POST /auth/consent/ - records consent agreement
    GET  /auth/consent/ - retrieves current consent status
    """

    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        user = request.user
        return Response(
            api_response(
                "success",
                "Consent status",
                {
                    "user_id": str(user.id),
                    "is_consent_submitted": bool(getattr(user, "is_consent_submitted", False)),
                    "consent_submitted_on": (
                        user.consent_submitted_on.isoformat()
                        if getattr(user, "consent_submitted_on", None)
                        else None
                    ),
                },
                status.HTTP_200_OK,
            ),
            status=status.HTTP_200_OK,
        )

    def post(self, request):
        try:
            user = request.user
            if getattr(user, "is_deleted", False):
                return Response(
                    api_response("error", "User not found", None, status.HTTP_404_NOT_FOUND),
                    status=status.HTTP_404_NOT_FOUND,
                )

            consent_given = request.data.get("is_consent_submitted")
            if consent_given is None:
                consent_given = request.data.get("consent", True)
            if isinstance(consent_given, str):
                consent_given = consent_given.strip().lower() in ("true", "1", "yes")

            if not consent_given:
                return Response(
                    api_response("error", "Consent was declined", None, status.HTTP_400_BAD_REQUEST),
                    status=status.HTTP_400_BAD_REQUEST,
                )

            from django.utils import timezone

            user.is_consent_submitted = True
            user.consent_submitted_on = timezone.now()
            user.save(update_fields=["is_consent_submitted", "consent_submitted_on", "modified_on"])

            return Response(
                api_response(
                    "success",
                    "Consent submitted successfully",
                    {
                        "user_id": str(user.id),
                        "is_consent_submitted": True,
                        "consent_submitted_on": user.consent_submitted_on.isoformat(),
                    },
                    status.HTTP_200_OK,
                ),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                api_response("error", str(e), None, status.HTTP_500_INTERNAL_SERVER_ERROR),
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )


# 1. Create user
class UserCreateView(generics.CreateAPIView):
    queryset = User.objects.all()
    serializer_class = UserSerializer
    permission_classes = [permissions.AllowAny]
    parser_classes = [JSONParser, MultiPartParser, FormParser]

    def create(self, request, *args, **kwargs):
        # Phase 9 org-users: sparse audit only (never log password/tokens).
        from scheduler.audit_helpers import (
            audit_scheduler_attempt,
            audit_scheduler_failed,
            audit_scheduler_success,
        )

        actor = request.user if getattr(request.user, "is_authenticated", False) else None
        org_id = None
        try:
            org_id = request.data.get("location") or request.data.get("location_id")
        except Exception:
            org_id = None
        audit_scheduler_attempt("user", "create", actor=actor, org_id=org_id)
        try:
            response = super().create(request, *args, **kwargs)
            target_user_id = None
            try:
                target_user_id = (response.data or {}).get("id")
            except Exception:
                target_user_id = None
            audit_scheduler_success(
                "user",
                "create",
                actor=actor,
                org_id=org_id,
                target_user_id=target_user_id,
            )
            return Response(api_response("success", "User created successfully", response.data, status.HTTP_201_CREATED))
        except Exception as e:
            audit_scheduler_failed("user", "create", actor=actor, org_id=org_id)
            return Response(api_response("error", str(e), None, status.HTTP_500_INTERNAL_SERVER_ERROR))

class UserDetailView(generics.RetrieveAPIView):
    queryset = User.objects.filter(is_deleted=False)
    serializer_class = UserSerializer
    permission_classes = [permissions.IsAuthenticated]
    lookup_field = 'id'

    def retrieve(self, request, *args, **kwargs):
        try:
            response = super().retrieve(request, *args, **kwargs)
            return Response(api_response("success", "User details fetched", response.data, status.HTTP_200_OK))
        except User.DoesNotExist:
            return Response(api_response("error", "User not found", None, status.HTTP_404_NOT_FOUND))
        except Exception as e:
            return Response(api_response("error", str(e), None, status.HTTP_500_INTERNAL_SERVER_ERROR))

class UserUpdateView(generics.UpdateAPIView):
    queryset = User.objects.all()
    serializer_class = UserSerializer
    permission_classes = [permissions.IsAuthenticated]
    lookup_field = 'id'
    parser_classes = [JSONParser, MultiPartParser, FormParser]

    def update(self, request, *args, **kwargs):
        # Phase 9 org-users: sparse audit only (never log password/tokens).
        from scheduler.audit_helpers import (
            audit_scheduler_attempt,
            audit_scheduler_failed,
            audit_scheduler_success,
        )

        actor = request.user if getattr(request.user, "is_authenticated", False) else None
        target_user_id = kwargs.get("id") or kwargs.get("pk")
        org_id = None
        try:
            org_id = request.data.get("location") or request.data.get("location_id")
        except Exception:
            org_id = None
        audit_scheduler_attempt(
            "user",
            "update",
            actor=actor,
            org_id=org_id,
            target_user_id=target_user_id,
        )
        try:
            response = super().update(request, *args, **kwargs)
            try:
                target_user_id = (response.data or {}).get("id") or target_user_id
            except Exception:
                pass
            audit_scheduler_success(
                "user",
                "update",
                actor=actor,
                org_id=org_id,
                target_user_id=target_user_id,
            )
            return Response(api_response("success", "User updated successfully", response.data, status.HTTP_200_OK))
        except User.DoesNotExist:
            audit_scheduler_failed(
                "user",
                "update",
                actor=actor,
                org_id=org_id,
                target_user_id=target_user_id,
            )
            return Response(api_response("error", "User not found", None, status.HTTP_404_NOT_FOUND))
        except Exception as e:
            audit_scheduler_failed(
                "user",
                "update",
                actor=actor,
                org_id=org_id,
                target_user_id=target_user_id,
            )
            return Response(api_response("error", str(e), None, status.HTTP_500_INTERNAL_SERVER_ERROR))

class UserDeleteView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def delete(self, request, id):
        try:
            from authapp.permission_catalog import require_detailed_permission

            require_detailed_permission(request, "Users", tab="user_list", action="delete")
            user = User.objects.get(id=id)
            user.delete(user=request.user)
            return Response(api_response("success", "User deleted successfully", None), status=status.HTTP_204_NO_CONTENT)
        except PermissionDenied as e:
            return Response(api_response("error", str(e), None, status.HTTP_403_FORBIDDEN), status=status.HTTP_403_FORBIDDEN)
        except User.DoesNotExist:
            return Response(api_response("error", "User not found", None, status.HTTP_404_NOT_FOUND))
        except Exception as e:
            return Response(api_response("error", str(e), None, status.HTTP_500_INTERNAL_SERVER_ERROR))

class ToggleUserActiveView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def patch(self, request, id):
        try:
            from authapp.permission_catalog import require_detailed_permission

            require_detailed_permission(request, "Users", tab="user_list", action="toggle_active")
            user = User.objects.get(id=id)
            user.is_active = not user.is_active
            user.save()
            return Response(api_response("success", "User active status toggled", {
                "id": str(user.id),
                "is_active": user.is_active
            }, status.HTTP_200_OK))
        except PermissionDenied as e:
            return Response(api_response("error", str(e), None, status.HTTP_403_FORBIDDEN), status=status.HTTP_403_FORBIDDEN)
        except User.DoesNotExist:
            return Response(api_response("error", "User not found", None, status.HTTP_404_NOT_FOUND))
        except Exception as e:
            return Response(api_response("error", str(e), None, status.HTTP_500_INTERNAL_SERVER_ERROR))

# 2. Login user
class LoginView(APIView):
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        email = request.data.get('email')
        try:
            password = request.data.get('password')
            audit_print(
                "login attempt received",
                level="INFO",
                context={"email": email},
            )
            user = authenticate(request, email=email, password=password)
            if user:
                # So post-view audit flush / device upsert see the actor (JWT login
                # does not go through session AuthenticationMiddleware).
                request.user = user
                refresh = RefreshToken.for_user(user)
                # Optional auth_sessions row (flag-gated, fail-open).
                open_login_session(request=request, user=user, refresh=refresh)
                audit_print(
                    "login success",
                    level="INFO",
                    context={"email": email, "user_id": str(user.id)},
                )
                return Response(
                    api_response(
                        "success",
                        "Login successful",
                        {
                            "access": str(refresh.access_token),
                            "refresh": str(refresh),
                            **build_flat_profile_data(request, user),
                        },
                        status.HTTP_200_OK,
                    )
                )
            audit_print(
                "login failed: invalid credentials",
                level="WARN",
                context={"email": email},
            )
            return Response(api_response("error", "Invalid credentials", None, status.HTTP_401_UNAUTHORIZED))
        except Exception as e:
            audit_print(
                "login failed: unexpected error",
                level="ERROR",
                context={"email": email, "error": str(e)[:200]},
            )
            return Response(api_response("error", str(e), None, status.HTTP_500_INTERNAL_SERVER_ERROR))


class RefreshTokenView(APIView):
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        user_id = request.data.get('user_id')
        try:
            refresh_token = request.data.get('refresh_token') or request.data.get('refresh')
            audit_print(
                "token refresh attempt received",
                level="INFO",
                context={"user_id": str(user_id) if user_id else None},
            )

            if not refresh_token:
                audit_print(
                    "token refresh failed: missing refresh token",
                    level="WARN",
                    context={"user_id": str(user_id) if user_id else None},
                )
                return Response(api_response("error", "Refresh token is required", None, status.HTTP_400_BAD_REQUEST))

            if not user_id:
                audit_print(
                    "token refresh failed: missing user_id",
                    level="WARN",
                    context={},
                )
                return Response(api_response("error", "User ID is required", None, status.HTTP_400_BAD_REQUEST))

            try:
                refresh = RefreshToken(refresh_token)
            except TokenError:
                audit_print(
                    "token refresh failed: invalid or expired refresh token",
                    level="WARN",
                    context={"user_id": str(user_id)},
                )
                return Response(api_response("error", "Invalid or expired refresh token", None, status.HTTP_401_UNAUTHORIZED))

            token_user_id = refresh.payload.get('user_id')
            if str(token_user_id) != str(user_id):
                audit_print(
                    "token refresh failed: token user mismatch",
                    level="WARN",
                    context={"user_id": str(user_id)},
                )
                return Response(api_response("error", "Token does not belong to this user", None, status.HTTP_401_UNAUTHORIZED))

            try:
                user = User.objects.get(id=user_id, is_deleted=False)
                if not user.is_active:
                    audit_print(
                        "token refresh failed: user inactive",
                        level="WARN",
                        context={"user_id": str(user_id)},
                    )
                    return Response(api_response("error", "User is inactive", None, status.HTTP_403_FORBIDDEN))
            except User.DoesNotExist:
                audit_print(
                    "token refresh failed: user not found",
                    level="WARN",
                    context={"user_id": str(user_id)},
                )
                return Response(api_response("error", "User not found", None, status.HTTP_404_NOT_FOUND))

            audit_print(
                "token refresh success",
                level="INFO",
                context={"user_id": str(user.id), "email": user.email},
            )
            return Response(
                api_response(
                    "success",
                    "Token refreshed successfully",
                    {
                        "access": str(refresh.access_token),
                        "refresh": str(refresh),
                        **build_flat_profile_data(request, user),
                    },
                    status.HTTP_200_OK,
                )
            )
        except Exception as e:
            audit_print(
                "token refresh failed: unexpected error",
                level="ERROR",
                context={
                    "user_id": str(user_id) if user_id else None,
                    "error": str(e)[:200],
                },
            )
            return Response(api_response("error", str(e), None, status.HTTP_500_INTERNAL_SERVER_ERROR))


class LogoutView(APIView):
    """
    POST /auth/logout/ — logout for audit + optional refresh blacklist.

    Preferred: Bearer access token (JWTAuthentication) so ApiAuditMiddleware
    records USER. If access is expired, a valid refresh / refresh_token in the
    body is accepted so 401-teardown paths can still audit + blacklist.
    Blacklists when simplejwt token_blacklist is available; otherwise no-ops.
    """

    permission_classes = [permissions.AllowAny]

    def post(self, request):
        refresh_raw = request.data.get("refresh_token") or request.data.get("refresh")
        blacklisted = False
        user = None

        try:
            auth_user = getattr(request, "user", None)
            if auth_user is not None and getattr(auth_user, "is_authenticated", False):
                user = auth_user

            refresh_obj = None
            if refresh_raw:
                try:
                    refresh_obj = RefreshToken(refresh_raw)
                except TokenError:
                    refresh_obj = None
                    if user is None:
                        audit_print(
                            "logout failed: invalid refresh and no access user",
                            level="WARN",
                            context={},
                        )
                        return Response(
                            api_response(
                                "error",
                                "Authentication required",
                                None,
                                status.HTTP_401_UNAUTHORIZED,
                            )
                        )

            if user is None and refresh_obj is not None:
                token_user_id = refresh_obj.payload.get("user_id")
                if not token_user_id:
                    return Response(
                        api_response(
                            "error",
                            "Authentication required",
                            None,
                            status.HTTP_401_UNAUTHORIZED,
                        )
                    )
                try:
                    user = User.objects.get(id=token_user_id, is_deleted=False)
                except User.DoesNotExist:
                    return Response(
                        api_response(
                            "error",
                            "User not found",
                            None,
                            status.HTTP_401_UNAUTHORIZED,
                        )
                    )

            if user is None:
                audit_print(
                    "logout failed: missing credentials",
                    level="WARN",
                    context={},
                )
                return Response(
                    api_response(
                        "error",
                        "Authentication required",
                        None,
                        status.HTTP_401_UNAUTHORIZED,
                    )
                )

            # Ensure middleware flush sees the actor (mirrors LoginView).
            request.user = user

            if refresh_obj is not None:
                token_user_id = refresh_obj.payload.get("user_id")
                if token_user_id is not None and str(token_user_id) != str(user.id):
                    audit_print(
                        "logout: refresh token user mismatch (ignored)",
                        level="WARN",
                        context={"user_id": str(user.id)},
                    )
                else:
                    blacklist_fn = getattr(refresh_obj, "blacklist", None)
                    if callable(blacklist_fn):
                        try:
                            blacklist_fn()
                            blacklisted = True
                        except Exception as bl_err:
                            # token_blacklist app not installed / already blacklisted
                            audit_print(
                                "logout: refresh blacklist skipped",
                                level="INFO",
                                context={
                                    "user_id": str(user.id),
                                    "reason": str(bl_err)[:160],
                                },
                            )

            # Optional auth_sessions close (flag-gated, fail-open).
            logout_reason = (
                request.data.get("logout_reason")
                or request.data.get("end_reason")
                or "unknown"
            )
            close_login_session(
                request=request,
                user=user,
                refresh=refresh_obj,
                end_reason=logout_reason,
            )

            audit_print(
                "logout success",
                level="INFO",
                context={
                    "user_id": str(user.id),
                    "email": getattr(user, "email", None),
                    "refresh_blacklisted": blacklisted,
                },
            )
            return Response(
                api_response(
                    "success",
                    "Logout successful",
                    {"refresh_blacklisted": blacklisted},
                    status.HTTP_200_OK,
                )
            )
        except Exception as e:
            audit_print(
                "logout failed: unexpected error",
                level="ERROR",
                context={
                    "user_id": str(getattr(user, "id", None)) if user is not None else None,
                    "error": str(e)[:200],
                },
            )
            return Response(
                api_response("error", str(e), None, status.HTTP_500_INTERNAL_SERVER_ERROR)
            )


# 3. List users with search and filter
class UserListView(generics.ListAPIView):
    serializer_class = UserListSerializer
    permission_classes = [permissions.IsAuthenticated]
    filter_backends = [filters.SearchFilter]
    search_fields = ['name', 'email', 'employee_code']

    def get_queryset(self):
        queryset = User.objects.filter(is_deleted=False)
        role = self.request.query_params.get('role')
        location_id = self.request.query_params.get('location_id')
        user_id = self.request.query_params.get('user_id') or self.request.query_params.get('id') or self.request.query_params.get('guard')
        
        # Admin restriction: Only superusers can see Admin users
        if not self.request.user.is_superuser:
            queryset = queryset.exclude(role__iexact='admin')

        if user_id:
            queryset = queryset.filter(id=user_id)
        else:
            if role and role.lower() != 'all':
                queryset = queryset.filter(role__iexact=role)
            if location_id:
                queryset = queryset.filter(location_id=location_id)
            vendor_id = self.request.query_params.get('vendor_id') or self.request.query_params.get('vendor')
            if vendor_id:
                if str(vendor_id).lower() in ('none', 'unassigned', 'null'):
                    queryset = queryset.filter(vendor__isnull=True)
                elif str(vendor_id).lower() != 'all':
                    queryset = queryset.filter(vendor_id=vendor_id)
        return queryset

    def list(self, request, *args, **kwargs):
        try:
            queryset = self.filter_queryset(self.get_queryset())
            page = self.paginate_queryset(queryset)
            if page is not None:
                serializer = self.get_serializer(page, many=True)
                return self.get_paginated_response(api_response("success", "Users fetched", serializer.data, status.HTTP_200_OK))
            serializer = self.get_serializer(queryset, many=True)
            return Response(api_response("success", "Users fetched", serializer.data, status.HTTP_200_OK))
        except Exception as e:
            return Response(api_response("error", str(e), None, status.HTTP_500_INTERNAL_SERVER_ERROR))
        


from django.http import JsonResponse
from django.views import View
from .models import User

class UserByRoleView(View):
    def get(self, request):
        roles = request.GET.getlist('roles')
        location_id = request.GET.get('location_id', None)
        
        # We no longer strictly validate against hardcoded User.ROLE_CHOICES natively
        if not roles:
            return JsonResponse({'error': 'No roles provided.'}, status=400)
        
        # User.get_by_roles now filters by matching string names
        users = User.get_by_roles(roles)
            
        if location_id:
            users = users.filter(location_id=location_id)
            
        # users = User.get_by_roles(roles)
        data = [
            {
                'id': str(user.id),
                'email': user.email,
                'name': user.name,
                'role': user.role,
                'phone_no': user.phone_no,
                'employee_code': user.employee_code,
            }
            for user in users
        ]
        return JsonResponse(data, safe=False)


class TimezoneListView(APIView):
    """
    API endpoint to get all available timezones from pytz.
    Returns timezones in a flat list for easy dropdown usage.
    """
    permission_classes = [IsAuthenticated]  # Only authenticated users can access
    
    def get(self, request):
        import pytz
        
        # Get all timezones from pytz
        all_timezones = pytz.all_timezones
        
        # Return flat list with formatted labels
        timezones_list = [
            {'value': tz, 'label': tz.replace('_', ' ')}
            for tz in all_timezones
        ]
        
        return Response(api_response(
            "success",
            "Timezones fetched successfully",
            {
                'timezones': timezones_list,
                'total_count': len(all_timezones)
            },
            status.HTTP_200_OK
        ))

class RoleViewSet(viewsets.ModelViewSet):
    """
    CRUD endpoint for Roles. Filters by the token's user.location or Global (superadmin).
    Superadmin: omit location_id (or location_id=all) for global templates; pass location_id for org-scoped roles.
    """
    serializer_class = RoleSerializer
    permission_classes = [permissions.IsAuthenticated]

    @staticmethod
    def _normalize_location_id(raw):
        if raw is None:
            return None
        s = str(raw).strip()
        if not s or s.lower() == 'all':
            return None
        return s

    @classmethod
    def _ensure_location_roles(cls, location_id):
        """Copy global role templates to an org when it has no role rows yet."""
        if not location_id:
            return
        if Role.objects.filter(location_id=location_id).exists():
            return
        loc = Location.objects.filter(id=location_id, is_deleted=False).first()
        if not loc:
            return
        global_roles = Role.objects.filter(location__isnull=True)
        if not global_roles.exists():
            return
        for g_role in global_roles:
            # SUPPORT stays global-only; never seed into organisation role lists.
            if (g_role.name or "").strip().lower() == "support":
                continue
            Role.objects.get_or_create(
                name=g_role.name,
                location=loc,
                defaults={
                    'is_default': g_role.is_default,
                    'is_allow_webapp': g_role.is_allow_webapp,
                    'is_allow_edit': g_role.is_allow_edit,
                    'is_allow_create': g_role.is_allow_create,
                    'pages': g_role.pages or [],
                    'page_access': g_role.page_access or {},
                },
            )

    def get_queryset(self):
        user = self.request.user
        location_id = self._normalize_location_id(self.request.query_params.get('location_id'))

        if location_id:
            # Security: Non-superadmins should only fetch for their own location
            if user.location and str(user.location.id) != location_id and not user.is_superuser:
                return Role.objects.none()
            self._ensure_location_roles(location_id)
            queryset = Role.objects.filter(location_id=location_id)
        elif user.is_superuser or not user.location or (user.role and user.role.lower() == 'superadmin'):
            # Superuser or Global admin: See global roles by default if no location specified
            queryset = Role.objects.filter(location__isnull=True)
        else:
            # Org admin: own location's roles only (auto-seed from global templates if missing)
            self._ensure_location_roles(user.location_id)
            queryset = Role.objects.filter(location=user.location)

        # Admin restriction: Only superusers can see Admin role
        if not user.is_superuser:
            queryset = queryset.exclude(name__iexact='admin')
            # SUPPORT role is Super-Admin managed only
            queryset = queryset.exclude(name__iexact='support')
        
        return queryset

    def _resolve_create_location(self, user):
        """Return Location instance for org-scoped create, or None for global template."""
        location_id = self._normalize_location_id(self.request.query_params.get('location_id'))
        if location_id:
            if not user.is_superuser:
                if not user.location or str(user.location.id) != location_id:
                    return None
            return Location.objects.filter(id=location_id, is_deleted=False).first()
        if user.is_superuser or not user.location or (user.role and user.role.lower() == 'superadmin'):
            return None
        return user.location

    def perform_create(self, serializer):
        from .permission_catalog import require_detailed_permission

        require_detailed_permission(self.request, "Role Management", action="add_role")
        user = self.request.user
        loc = self._resolve_create_location(user)
        if loc is None and self._normalize_location_id(self.request.query_params.get('location_id')):
            raise ValidationError({'location_id': 'Invalid organisation for role create.'})
        if loc is None:
            serializer.save(location=None, is_default=True)
        else:
            serializer.save(location=loc, is_default=False)
            
    def perform_update(self, serializer):
        from .permission_catalog import require_detailed_permission

        require_detailed_permission(self.request, "Role Management", action="edit_role")
        user = self.request.user
        instance = self.get_object()
        old_name = instance.name
        old_pages = instance.pages or []
        old_is_allow_edit = bool(instance.is_allow_edit)
        old_is_allow_create = bool(instance.is_allow_create)
        
        updated = serializer.save()
        new_name = updated.name
        new_pages = updated.pages or []
        new_is_allow_webapp = updated.is_allow_webapp
        new_is_allow_edit = bool(updated.is_allow_edit)
        new_is_allow_create = bool(updated.is_allow_create)
        new_page_access = updated.page_access or {}

        # 1. CASCADE SYSTEM: If a Global Role Template (location=None) is modified
        if updated.location is None:
            # Sync by name: Update all roles with the same name across all locations
            local_roles = Role.objects.filter(name__iexact=old_name).exclude(id=updated.id)
            local_roles.update(
                name=new_name,
                pages=new_pages,
                page_access=new_page_access,
                is_allow_webapp=new_is_allow_webapp,
                is_allow_edit=new_is_allow_edit,
                is_allow_create=new_is_allow_create,
            )

            # Special case: Global Revocation
            # If pages were REMOVED from the Global 'Admin' role, remove them from ALL roles globally
            if old_name.lower() == 'admin':
                from .permission_catalog import prune_revoked_page_access

                removed_pages = [p for p in old_pages if p not in new_pages]
                clear_edit = old_is_allow_edit and not new_is_allow_edit
                clear_create = old_is_allow_create and not new_is_allow_create
                if removed_pages or clear_edit or clear_create or new_page_access:
                    all_roles = Role.objects.all().exclude(id=updated.id)
                    for role in all_roles:
                        changed_fields = []
                        if removed_pages and role.pages:
                            updated_pages = [p for p in role.pages if p not in removed_pages]
                            if len(updated_pages) != len(role.pages):
                                role.pages = updated_pages
                                changed_fields.append("pages")
                        if isinstance(role.page_access, dict) and len(role.page_access) > 0:
                            pruned = prune_revoked_page_access(
                                role.page_access,
                                removed_pages=removed_pages,
                                clear_edit=clear_edit,
                                clear_create=clear_create,
                                admin_page_access=new_page_access,
                            )
                            if pruned != role.page_access:
                                role.page_access = pruned
                                changed_fields.append("page_access")
                        if changed_fields:
                            role.save(update_fields=changed_fields)

                if clear_edit:
                    Role.objects.exclude(id=updated.id).update(is_allow_edit=False)
                if clear_create:
                    Role.objects.exclude(id=updated.id).update(is_allow_create=False)

        # 2. USER SYNC: If the role name changed, update the string field in the User model
        if old_name.lower() != new_name.lower():
            qs = User.objects.filter(role__iexact=old_name)
            if updated.location_id:
                qs = qs.filter(location_id=updated.location_id)
            elif user.location and not user.is_superuser:
                qs = qs.filter(location=user.location)
            qs.update(role=new_name)
