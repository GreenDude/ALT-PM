"""Authentication guard for all dashboard views.

The guard intentionally revalidates each protected request against UserInfo.
ALT-Identity access tokens are opaque, so local JWT parsing would not prove that
the provider still accepts the token or that the user is still logged in.
"""

from functools import wraps
from urllib.parse import urlparse

from django.http import HttpResponseBadRequest, JsonResponse
from django.shortcuts import redirect
from django.urls import reverse

from .services import (
    ACCESS_TOKEN_SESSION_KEY,
    USER_PROFILE_SESSION_KEY,
    InvalidUserInfoError,
    OidcError,
    clear_auth_session,
    fetch_discovery_document,
    fetch_user_profile,
    get_oidc_settings,
)


def _request_hostname(request):
    return request.get_host().split(":", 1)[0]


def _local_host_alias_mismatch(request, discovery):
    """Fail closed when local cookie hosts would make logout detection unreliable."""
    issuer_hostname = urlparse(discovery.get("issuer", "")).hostname
    request_hostname = _request_hostname(request)
    local_aliases = {"localhost", "127.0.0.1"}
    return issuer_hostname in local_aliases and request_hostname in local_aliases and issuer_hostname != request_hostname


def _provider_session_cookie_required(request, discovery):
    """Only check the provider cookie when browser cookie scope makes it visible."""
    issuer_hostname = urlparse(discovery.get("issuer", "")).hostname
    return bool(issuer_hostname and issuer_hostname == _request_hostname(request))


def _provider_session_cookie_present(request):
    oidc = get_oidc_settings()
    return bool(request.COOKIES.get(oidc.provider_session_cookie_name))


def _validate_user_profile(profile):
    if not isinstance(profile, dict) or not profile.get("sub"):
        raise InvalidUserInfoError("UserInfo response did not include required subject.")
    return profile


def _wants_json(request):
    """Dashboard JavaScript expects JSON 401s; normal navigation expects redirects."""
    return request.headers.get("X-Requested-With") == "XMLHttpRequest" or "application/json" in request.headers.get("Accept", "")


def _login_required_response(request):
    login_url = reverse("oidcauth:login")
    if _wants_json(request):
        response = JsonResponse({"error": "Authentication required.", "login_url": login_url}, status=401)
        response["Cache-Control"] = "no-store"
        return response
    return redirect(login_url)


def _configuration_error_response(request, message):
    if _wants_json(request):
        response = JsonResponse({"error": message}, status=400)
        response["Cache-Control"] = "no-store"
        return response
    return HttpResponseBadRequest(message)


def require_oidc_auth(view_func):
    @wraps(view_func)
    def wrapped(request, *args, **kwargs):
        access_token = request.session.get(ACCESS_TOKEN_SESSION_KEY)
        if not access_token:
            return _login_required_response(request)

        try:
            discovery = fetch_discovery_document()
            if _local_host_alias_mismatch(request, discovery):
                clear_auth_session(request.session)
                return _configuration_error_response(
                    request,
                    "OIDC provider host must match ALT-PM host for local logout detection. "
                    "Run ALT-Identity on localhost:8900 and open ALT-PM at localhost:8000.",
                )
            if _provider_session_cookie_required(request, discovery) and not _provider_session_cookie_present(request):
                clear_auth_session(request.session)
                return _login_required_response(request)
            request.session[USER_PROFILE_SESSION_KEY] = _validate_user_profile(fetch_user_profile(discovery, access_token))
        except (InvalidUserInfoError, OidcError):
            clear_auth_session(request.session)
            return _login_required_response(request)

        return view_func(request, *args, **kwargs)

    return wrapped
