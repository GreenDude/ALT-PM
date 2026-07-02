"""OIDC entry points for public home, login, callback, and local logout."""

import logging
from urllib.parse import urlparse

from django.contrib import messages
from django.http import HttpResponseBadRequest
from django.shortcuts import redirect, render
from django.urls import reverse

from .services import (
    ACCESS_TOKEN_SESSION_KEY,
    ID_TOKEN_SESSION_KEY,
    OIDC_CODE_VERIFIER_SESSION_KEY,
    OIDC_NONCE_SESSION_KEY,
    OIDC_STATE_SESSION_KEY,
    REFRESH_TOKEN_SESSION_KEY,
    USER_PROFILE_SESSION_KEY,
    OidcError,
    build_authorization_url,
    clear_auth_session,
    derive_code_challenge,
    exchange_authorization_code,
    fetch_discovery_document,
    fetch_user_profile,
    generate_code_verifier,
    generate_token_urlsafe,
    get_oidc_settings,
    validate_id_token,
)

logger = logging.getLogger(__name__)


def _canonical_login_redirect(request):
    """Keep the login host aligned with the registered callback URI."""
    redirect_uri = get_oidc_settings().redirect_uri
    parsed_redirect_uri = urlparse(redirect_uri)
    if request.get_host() == parsed_redirect_uri.netloc:
        return None
    return redirect(f"{parsed_redirect_uri.scheme}://{parsed_redirect_uri.netloc}{request.get_full_path()}")


def public_home(request):
    profile = request.session.get(USER_PROFILE_SESSION_KEY) or {}
    username = profile.get("preferred_username") or profile.get("sub")
    return render(
        request,
        "oidcauth/public_home.html",
        {
            "page_title": "ALT PM",
            "workspace_name": "ALT PM MVP Review Queue",
            "username": username,
            "learning_goal": profile.get("learning_goal", ""),
            "dashboard_url": reverse("dashboard:home"),
            "login_url": reverse("oidcauth:login"),
            "logout_url": reverse("oidcauth:logout"),
        },
    )


def login(request):
    canonical_redirect = _canonical_login_redirect(request)
    if canonical_redirect:
        return canonical_redirect

    try:
        discovery = fetch_discovery_document()
    except OidcError as exc:
        return HttpResponseBadRequest(str(exc))

    state = generate_token_urlsafe()
    nonce = generate_token_urlsafe()
    code_verifier = generate_code_verifier()
    request.session[OIDC_STATE_SESSION_KEY] = state
    request.session[OIDC_NONCE_SESSION_KEY] = nonce
    request.session[OIDC_CODE_VERIFIER_SESSION_KEY] = code_verifier
    request.session.modified = True
    # The browser immediately leaves ALT-PM for ALT-Identity, so persist the
    # state/nonce/verifier before the redirect response is returned.
    request.session.save()

    redirect_url = build_authorization_url(
        discovery,
        state=state,
        nonce=nonce,
        code_challenge=derive_code_challenge(code_verifier),
    )
    logger.debug(
        "Starting OIDC login: state=%s nonce_present=%s pkce_verifier_present=%s "
        "session_key=%s session_keys=%s request_host=%s redirect_uri=%s authorization_url_host=%s",
        state,
        bool(nonce),
        bool(code_verifier),
        request.session.session_key,
        sorted(request.session.keys()),
        request.get_host(),
        get_oidc_settings().redirect_uri,
        urlparse(redirect_url).netloc,
    )
    return redirect(redirect_url)


def callback(request):
    code = request.GET.get("code")
    returned_state = request.GET.get("state")
    expected_state = request.session.get(OIDC_STATE_SESSION_KEY)
    callback_context = {
        "returned_state": returned_state,
        "expected_state": expected_state,
        "code_present": bool(code),
        "session_key": request.session.session_key,
        "session_keys": sorted(request.session.keys()),
        "cookies_present": sorted(request.COOKIES.keys()),
        "request_host": request.get_host(),
        "query_string": request.META.get("QUERY_STRING", ""),
    }
    logger.debug("Handling OIDC callback: %s", callback_context)
    if not code:
        return HttpResponseBadRequest("Missing authorization code.")
    # State is the CSRF binding between the login request and callback. A miss
    # here means the browser did not return with the same ALT-PM session.
    if not returned_state or not expected_state or returned_state != expected_state:
        logger.warning("Invalid OIDC state: %s", callback_context)
        clear_auth_session(request.session)
        return HttpResponseBadRequest("Invalid OIDC state.")

    code_verifier = request.session.get(OIDC_CODE_VERIFIER_SESSION_KEY)
    nonce = request.session.get(OIDC_NONCE_SESSION_KEY)
    if not code_verifier or not nonce:
        clear_auth_session(request.session)
        return HttpResponseBadRequest("Missing OIDC login session.")

    try:
        discovery = fetch_discovery_document()
        token_response = exchange_authorization_code(discovery, code=code, code_verifier=code_verifier)
        access_token = token_response["access_token"]
        id_token = token_response["id_token"]
        validate_id_token(id_token, expected_nonce=nonce, discovery=discovery)
        profile = fetch_user_profile(discovery, access_token)
    except (KeyError, OidcError) as exc:
        clear_auth_session(request.session)
        return HttpResponseBadRequest(str(exc))

    clear_auth_session(request.session)
    request.session[ACCESS_TOKEN_SESSION_KEY] = access_token
    request.session[ID_TOKEN_SESSION_KEY] = id_token
    if token_response.get("refresh_token"):
        request.session[REFRESH_TOKEN_SESSION_KEY] = token_response["refresh_token"]
    request.session[USER_PROFILE_SESSION_KEY] = profile
    request.session.modified = True
    return redirect(reverse("dashboard:home"))


def logout(request):
    clear_auth_session(request.session)
    messages.success(request, "Logged out.")
    return redirect(reverse("public-home"))
