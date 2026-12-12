from urllib.parse import quote

from django.conf import settings
from django.http import JsonResponse
from django.shortcuts import redirect
from django.urls import reverse

from .auth_security import MFA_SESSION_KEY
from .models import StaffMFA

PROTECTED_PREFIXES = ("/admin/", "/monitor/", "/results/", "/enrollment/", "/questions/")
EXEMPT_PREFIXES = ("/admin/login/", "/admin/logout/", "/accounts/")


class StaffMFAMiddleware:
    """Enforce TOTP 2FA on staff/admin routes when enrolled or globally required."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        path = request.path_info
        if (
            request.user.is_authenticated
            and request.user.is_staff
            and path.startswith(PROTECTED_PREFIXES)
            and not path.startswith(EXEMPT_PREFIXES)
        ):
            verified = request.session.get(MFA_SESSION_KEY) == str(request.user.pk)
            if not verified:
                has_mfa = StaffMFA.objects.filter(user_id=request.user.pk, enabled=True).exists()
                if has_mfa or getattr(settings, "STAFF_MFA_REQUIRED", False):
                    if request.headers.get("Accept") == "application/json":
                        return JsonResponse({"error": "Two-factor authentication required."}, status=403)
                    target = reverse("mfa-verify" if has_mfa else "mfa-setup")
                    return redirect(f"{target}?next={quote(request.get_full_path())}")
        return self.get_response(request)
