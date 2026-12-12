"""Staff TOTP MFA (RFC 6238) and Campus OIDC SSO authentication views."""
from datetime import timedelta

import base64
import hashlib
import hmac
import json
import secrets
import struct
import time
from urllib.error import URLError
from urllib.parse import quote, urlencode, urlparse
from urllib.request import Request, urlopen

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login, views as auth_views
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.hashers import check_password, make_password
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import Http404, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods

from .models import CampusIdentity, StaffMFA

MFA_SESSION_KEY = "staff_mfa_verified_user"
MFA_MAX_ATTEMPTS = 6
MFA_LOCKOUT_SECONDS = 300


def generate_secret():
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")


def totp_code(secret, step):
    padded = secret.upper() + "=" * ((8 - len(secret) % 8) % 8)
    key = base64.b32decode(padded, casefold=True)
    digest = hmac.new(key, struct.pack(">Q", step), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code_int = (int.from_bytes(digest[offset:offset + 4], "big") & 0x7FFFFFFF) % 1_000_000
    return f"{code_int:06d}"


def verify_totp(secret, raw_code, last_used_step=None, timestamp=None):
    code = (raw_code or "").strip().replace(" ", "")
    if not (code.isascii() and code.isdigit() and len(code) == 6):
        return None
    now_step = int((timestamp if timestamp is not None else time.time()) // 30)
    for step in (now_step - 1, now_step, now_step + 1):
        if last_used_step is not None and step <= last_used_step:
            continue
        if hmac.compare_digest(totp_code(secret, step), code):
            return step
    return None


def provisioning_uri(username, secret, issuer="Online Examination System"):
    label = quote(f"{issuer}:{username}", safe=":")
    return (
        f"otpauth://totp/{label}?secret={secret}&issuer={quote(issuer)}"
        "&algorithm=SHA1&digits=6&period=30"
    )


def generate_recovery_codes(count=8):
    codes = [f"{secrets.token_hex(2).upper()}-{secrets.token_hex(2).upper()}" for _ in range(count)]
    hashes = [make_password(code) for code in codes]
    return codes, hashes


def consume_recovery_code(mfa, raw_code):
    candidate = (raw_code or "").strip().upper()
    if not candidate:
        return False
    for idx, hashed in enumerate(mfa.recovery_hashes):
        if check_password(candidate, hashed):
            updated = list(mfa.recovery_hashes)
            updated.pop(idx)
            mfa.recovery_hashes = updated
            mfa.save(update_fields=["recovery_hashes"])
            return True
    return False


def _safe_next(request, default="/"):
    target = request.POST.get("next") or request.GET.get("next") or ""
    if target and url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return target
    return default


def _sso_ready():
    return bool(
        settings.SSO_ENABLED
        and settings.SSO_CLIENT_ID
        and settings.SSO_AUTH_URL
        and settings.SSO_TOKEN_URL
        and settings.SSO_USERINFO_URL
    )


class ExamLoginView(auth_views.LoginView):
    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["sso_enabled"] = _sso_ready()
        context["sso_name"] = settings.SSO_PROVIDER_NAME
        return context


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
@transaction.atomic
def mfa_setup(request):
    if not request.user.is_staff:
        raise PermissionDenied
    mfa = StaffMFA.objects.select_for_update().filter(user=request.user).first()
    verified = request.session.get(MFA_SESSION_KEY) == str(request.user.pk)
    if mfa and mfa.enabled and not verified:
        return redirect("mfa-verify")

    next_url = _safe_next(request, "/admin/")
    if mfa and mfa.enabled:
        if request.method == "POST":
            action = request.POST.get("action")
            code = request.POST.get("code", "")
            step = verify_totp(mfa.secret, code, last_used_step=mfa.last_used_step)
            if step is None:
                messages.error(request, "Enter a valid current 6-digit authenticator code.")
            elif action == "regenerate":
                codes, hashes = generate_recovery_codes()
                mfa.recovery_hashes = hashes
                mfa.last_used_step = step
                mfa.save(update_fields=["recovery_hashes", "last_used_step"])
                return render(request, "registration/mfa_setup.html", {
                    "enabled": True, "recovery_codes": codes, "next": next_url,
                    "mfa_required": settings.STAFF_MFA_REQUIRED,
                })
            elif action == "disable":
                if settings.STAFF_MFA_REQUIRED:
                    messages.error(request, "Two-factor authentication is mandatory under current policy.")
                else:
                    mfa.enabled = False
                    mfa.recovery_hashes = []
                    mfa.save(update_fields=["enabled", "recovery_hashes"])
                    request.session.pop(MFA_SESSION_KEY, None)
                    messages.success(request, "Two-factor authentication disabled.")
                    return redirect("mfa-setup")
        return render(request, "registration/mfa_setup.html", {
            "enabled": True, "remaining_codes": len(mfa.recovery_hashes), "next": next_url,
            "mfa_required": settings.STAFF_MFA_REQUIRED,
        })

    secret = request.session.get("pending_mfa_secret")
    if not secret:
        secret = generate_secret()
        request.session["pending_mfa_secret"] = secret
    if request.method == "POST":
        step = verify_totp(secret, request.POST.get("code", ""))
        if step is None:
            messages.error(request, "Invalid 6-digit code. Check your device clock and try again.")
        else:
            codes, hashes = generate_recovery_codes()
            StaffMFA.objects.update_or_create(
                user=request.user,
                defaults={
                    "secret": secret,
                    "enabled": True,
                    "recovery_hashes": hashes,
                    "confirmed_at": timezone.now(),
                    "last_used_step": step,
                },
            )
            request.session.pop("pending_mfa_secret", None)
            request.session[MFA_SESSION_KEY] = str(request.user.pk)
            return render(request, "registration/mfa_setup.html", {
                "enabled": True, "recovery_codes": codes, "just_enabled": True, "next": next_url,
                "mfa_required": settings.STAFF_MFA_REQUIRED,
            })
    return render(request, "registration/mfa_setup.html", {
        "enabled": False,
        "secret": secret,
        "otpauth_uri": provisioning_uri(request.user.username, secret),
        "next": next_url,
        "mfa_required": settings.STAFF_MFA_REQUIRED,
    })


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
@transaction.atomic
def mfa_verify(request):
    if not request.user.is_staff:
        raise PermissionDenied
    mfa = StaffMFA.objects.select_for_update().filter(user=request.user, enabled=True).first()
    next_url = _safe_next(request, "/admin/")
    if not mfa:
        return redirect("mfa-setup" if settings.STAFF_MFA_REQUIRED else next_url)
    if request.session.get(MFA_SESSION_KEY) == str(request.user.pk):
        return redirect(next_url)

    now = timezone.now()
    if mfa.locked_until and mfa.locked_until > now:
        return render(request, "registration/mfa_verify.html", {
            "error": "Too many failed verification attempts. Wait a few minutes and try again.",
            "next": next_url, "locked": True,
        }, status=429)

    error = ""
    if request.method == "POST":
        code = request.POST.get("code", "")
        step = verify_totp(mfa.secret, code, last_used_step=mfa.last_used_step)
        recovered = step is None and consume_recovery_code(mfa, code)
        if step is not None or recovered:
            if recovered:
                messages.warning(request, "Signed in using a one-time recovery code.")
            else:
                mfa.last_used_step = step
            mfa.failed_attempts = 0
            mfa.locked_until = None
            mfa.save(update_fields=["last_used_step", "failed_attempts", "locked_until"])
            request.session[MFA_SESSION_KEY] = str(request.user.pk)
            return redirect(next_url)
        if mfa.locked_until:
            mfa.failed_attempts = 0
            mfa.locked_until = None
        mfa.failed_attempts += 1
        if mfa.failed_attempts >= MFA_MAX_ATTEMPTS:
            mfa.locked_until = now + timedelta(seconds=MFA_LOCKOUT_SECONDS)
        mfa.save(update_fields=["failed_attempts", "locked_until"])
        if mfa.locked_until:
            return render(request, "registration/mfa_verify.html", {
                "error": "Too many failed verification attempts. Wait a few minutes and try again.",
                "next": next_url, "locked": True,
            }, status=429)
        error = "Invalid authenticator or recovery code."
    return render(request, "registration/mfa_verify.html", {"error": error, "next": next_url})


def _pkce_challenge(verifier):
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def _require_https_if_remote(url):
    parsed = urlparse(url)
    if parsed.scheme == "https":
        return
    if parsed.scheme == "http" and parsed.hostname in ("127.0.0.1", "localhost"):
        return
    raise ValueError("SSO endpoints must use HTTPS.")


def _exchange_oidc_code(code, redirect_uri, code_verifier):
    _require_https_if_remote(settings.SSO_TOKEN_URL)
    payload = urlencode({
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri,
        "client_id": settings.SSO_CLIENT_ID,
        "client_secret": settings.SSO_CLIENT_SECRET,
        "code_verifier": code_verifier,
    }).encode("utf-8")
    req = Request(
        settings.SSO_TOKEN_URL,
        data=payload,
        headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
    )
    with urlopen(req, timeout=10) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _fetch_userinfo(access_token):
    _require_https_if_remote(settings.SSO_USERINFO_URL)
    req = Request(
        settings.SSO_USERINFO_URL,
        headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"},
    )
    with urlopen(req, timeout=10) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _match_campus_user(claims):
    subject = claims.get("sub") if isinstance(claims, dict) else None
    if not isinstance(subject, str) or not subject or len(subject) > 255:
        return None
    identity = CampusIdentity.objects.select_related("user").filter(
        provider=settings.SSO_USERINFO_URL, subject=subject, user__is_active=True
    ).first()
    return identity.user if identity else None


@never_cache
@require_GET
def sso_login(request):
    if not _sso_ready():
        raise Http404
    state = secrets.token_urlsafe(24)
    nonce = secrets.token_urlsafe(24)
    verifier = secrets.token_urlsafe(48)
    request.session["sso_auth"] = {
        "state": state,
        "nonce": nonce,
        "verifier": verifier,
        "next": _safe_next(request, "/"),
    }
    redirect_uri = request.build_absolute_uri(reverse("sso-callback"))
    params = urlencode({
        "response_type": "code",
        "client_id": settings.SSO_CLIENT_ID,
        "redirect_uri": redirect_uri,
        "scope": settings.SSO_SCOPES,
        "state": state,
        "nonce": nonce,
        "code_challenge": _pkce_challenge(verifier),
        "code_challenge_method": "S256",
    })
    separator = "&" if "?" in settings.SSO_AUTH_URL else "?"
    return redirect(f"{settings.SSO_AUTH_URL}{separator}{params}")


@never_cache
@require_GET
def sso_callback(request):
    if not _sso_ready():
        raise Http404
    saved = request.session.pop("sso_auth", None)
    code = request.GET.get("code", "")
    state = request.GET.get("state", "")
    if not saved or not code or not hmac.compare_digest(state, saved.get("state", "")):
        return render(request, "registration/login.html", {
            "form": AuthenticationForm(request),
            "sso_enabled": True, "sso_name": settings.SSO_PROVIDER_NAME,
            "sso_error": "Campus sign-in could not be verified. Please try again.",
        }, status=400)
    redirect_uri = request.build_absolute_uri(reverse("sso-callback"))
    try:
        tokens = _exchange_oidc_code(code, redirect_uri, saved["verifier"])
        access_token = tokens.get("access_token")
        if not access_token:
            raise ValueError("Missing access token")
        claims = _fetch_userinfo(access_token)
    except (URLError, ValueError, KeyError, json.JSONDecodeError):
        return render(request, "registration/login.html", {
            "form": AuthenticationForm(request),
            "sso_enabled": True, "sso_name": settings.SSO_PROVIDER_NAME,
            "sso_error": "Campus identity provider could not be reached. Use your local account or retry.",
        }, status=502)

    user = _match_campus_user(claims)
    if not user:
        return render(request, "registration/login.html", {
            "form": AuthenticationForm(request),
            "sso_enabled": True, "sso_name": settings.SSO_PROVIDER_NAME,
            "sso_error": "No active examination account matches your campus identity.",
        }, status=403)
    login(request, user, backend="django.contrib.auth.backends.ModelBackend")
    request.session.pop(MFA_SESSION_KEY, None)
    return redirect(saved.get("next") or "/")
