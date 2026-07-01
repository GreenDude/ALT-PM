from functools import wraps
from urllib.parse import urlparse

from django.http import HttpResponseBadRequest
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
    issuer_hostname = urlparse(discovery.get("issuer", "")).hostname
    request_hostname = _request_hostname(request)
    local_aliases = {"localhost", "127.0.0.1"}
    return issuer_hostname in local_aliases and request_hostname in local_aliases and issuer_hostname != request_hostname


def _provider_session_cookie_required(request, discovery):
    issuer_hostname = urlparse(discovery.get("issuer", "")).hostname
    return bool(issuer_hostname and issuer_hostname == _request_hostname(request))


def _provider_session_cookie_present(request):
    oidc = get_oidc_settings()
    return bool(request.COOKIES.get(oidc.provider_session_cookie_name))


def _validate_user_profile(profile):
    if not isinstance(profile, dict) or not profile.get("sub"):
        raise InvalidUserInfoError("UserInfo response did not include required subject.")
    return profile


def require_oidc_auth(view_func):
    @wraps(view_func)
    def wrapped(request, *args, **kwargs):
        access_token = request.session.get(ACCESS_TOKEN_SESSION_KEY)
        if not access_token:
            return redirect(reverse("oidcauth:login"))

        try:
            discovery = fetch_discovery_document()
            if _local_host_alias_mismatch(request, discovery):
                clear_auth_session(request.session)
                return HttpResponseBadRequest(
                    "OIDC provider host must match ALT-PM host for local logout detection. "
                    "Run ALT-Identity on localhost:8900 and open ALT-PM at localhost:8000."
                )
            if _provider_session_cookie_required(request, discovery) and not _provider_session_cookie_present(request):
                clear_auth_session(request.session)
                return redirect(reverse("oidcauth:login"))
            request.session[USER_PROFILE_SESSION_KEY] = _validate_user_profile(fetch_user_profile(discovery, access_token))
        except (InvalidUserInfoError, OidcError):
            clear_auth_session(request.session)
            return redirect(reverse("oidcauth:login"))

        return view_func(request, *args, **kwargs)

    return wrapped
