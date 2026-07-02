"""OpenID Connect helpers for ALT-Identity.

ALT-Identity uses opaque access tokens and RS256-signed id tokens. This module
therefore treats UserInfo as the access-token authority and validates only the
id token locally with discovery metadata plus JWKS.
"""

import base64
import hashlib
import json
import logging
import secrets
import time
from dataclasses import dataclass
from typing import Any
from urllib import error, parse, request

from django.conf import settings

logger = logging.getLogger(__name__)


OIDC_STATE_SESSION_KEY = "oidc_state"
OIDC_NONCE_SESSION_KEY = "oidc_nonce"
OIDC_CODE_VERIFIER_SESSION_KEY = "oidc_code_verifier"
ACCESS_TOKEN_SESSION_KEY = "oidc_access_token"
ID_TOKEN_SESSION_KEY = "oidc_id_token"
REFRESH_TOKEN_SESSION_KEY = "oidc_refresh_token"
USER_PROFILE_SESSION_KEY = "oidc_user_profile"


class OidcError(Exception):
    pass


class InvalidTokenError(OidcError):
    pass


class InvalidUserInfoError(OidcError):
    pass


@dataclass(frozen=True)
class OidcSettings:
    issuer: str
    discovery_url: str
    client_id: str
    redirect_uri: str
    provider_session_cookie_name: str
    scope: str


def get_oidc_settings() -> OidcSettings:
    return OidcSettings(
        issuer=settings.OIDC_ISSUER.rstrip("/"),
        discovery_url=settings.OIDC_DISCOVERY_URL,
        client_id=settings.OIDC_CLIENT_ID,
        redirect_uri=settings.OIDC_REDIRECT_URI,
        provider_session_cookie_name=settings.OIDC_PROVIDER_SESSION_COOKIE_NAME,
        scope=settings.OIDC_SCOPE,
    )


def _base64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _base64url_decode(value: str) -> bytes:
    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(value + padding)


def generate_token_urlsafe() -> str:
    return secrets.token_urlsafe(32)


def generate_code_verifier() -> str:
    return secrets.token_urlsafe(64)[:128]


def derive_code_challenge(code_verifier: str) -> str:
    digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
    return _base64url_encode(digest)


def _fetch_json(url: str, *, headers: dict[str, str] | None = None) -> dict[str, Any]:
    http_request = request.Request(url, headers=headers or {})
    try:
        with request.urlopen(http_request, timeout=10) as response:
            return json.loads(response.read().decode("utf-8"))
    except error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        if exc.code == 401:
            raise InvalidUserInfoError(body or "UserInfo request was unauthorized.") from exc
        raise OidcError(f"OIDC request failed with HTTP {exc.code}: {body}") from exc
    except (OSError, json.JSONDecodeError) as exc:
        raise OidcError(f"OIDC request failed: {exc}") from exc


def fetch_discovery_document() -> dict[str, Any]:
    oidc = get_oidc_settings()
    return _fetch_json(oidc.discovery_url)


def build_authorization_url(discovery: dict[str, Any], *, state: str, nonce: str, code_challenge: str) -> str:
    oidc = get_oidc_settings()
    authorization_endpoint = discovery["authorization_endpoint"]
    query = parse.urlencode(
        {
            "client_id": oidc.client_id,
            "redirect_uri": oidc.redirect_uri,
            "response_type": "code",
            "scope": oidc.scope,
            "state": state,
            "nonce": nonce,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
        }
    )
    return f"{authorization_endpoint}?{query}"


def exchange_authorization_code(discovery: dict[str, Any], *, code: str, code_verifier: str) -> dict[str, Any]:
    oidc = get_oidc_settings()
    form_fields = {
        "grant_type": "authorization_code",
        "code": code,
        "client_id": oidc.client_id,
        "redirect_uri": oidc.redirect_uri,
        "code_verifier": code_verifier,
    }
    form = parse.urlencode(form_fields).encode("utf-8")
    logger.debug(
        "Exchanging OIDC authorization code: token_endpoint=%s grant_type=%s "
        "code_present=%s client_id=%s redirect_uri=%s code_verifier_present=%s code_verifier_length=%s",
        discovery["token_endpoint"],
        form_fields["grant_type"],
        bool(code),
        oidc.client_id,
        oidc.redirect_uri,
        bool(code_verifier),
        len(code_verifier or ""),
    )
    http_request = request.Request(
        discovery["token_endpoint"],
        data=form,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    try:
        with request.urlopen(http_request, timeout=10) as response:
            return json.loads(response.read().decode("utf-8"))
    except error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        logger.warning(
            "OIDC token exchange failed: token_endpoint=%s status=%s response_body=%s "
            "client_id=%s redirect_uri=%s code_present=%s code_verifier_present=%s",
            discovery["token_endpoint"],
            exc.code,
            body,
            oidc.client_id,
            oidc.redirect_uri,
            bool(code),
            bool(code_verifier),
        )
        raise OidcError(f"Token exchange failed with HTTP {exc.code}: {body}") from exc
    except (OSError, json.JSONDecodeError) as exc:
        raise OidcError(f"Token exchange failed: {exc}") from exc


def _jwt_parts(token: str) -> tuple[dict[str, Any], dict[str, Any], bytes, bytes]:
    try:
        encoded_header, encoded_payload, encoded_signature = token.split(".")
        header = json.loads(_base64url_decode(encoded_header))
        payload = json.loads(_base64url_decode(encoded_payload))
        signature = _base64url_decode(encoded_signature)
        signed_data = f"{encoded_header}.{encoded_payload}".encode("ascii")
        return header, payload, signature, signed_data
    except (ValueError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise InvalidTokenError("id_token is not a valid JWT.") from exc


def _find_jwk(jwks: dict[str, Any], header: dict[str, Any]) -> dict[str, Any]:
    kid = header.get("kid")
    keys = jwks.get("keys", [])
    if kid:
        for key in keys:
            if key.get("kid") == kid:
                return key
        raise InvalidTokenError("No JWKS key matched the id_token kid.")
    for key in keys:
        if key.get("kty") == "RSA":
            return key
    raise InvalidTokenError("JWKS does not contain an RSA signing key.")


def _verify_rs256_signature(jwk: dict[str, Any], signed_data: bytes, signature: bytes) -> bool:
    """Verify RSASSA-PKCS1-v1_5 with SHA-256 using only the standard library."""
    try:
        n = int.from_bytes(_base64url_decode(jwk["n"]), "big")
        e = int.from_bytes(_base64url_decode(jwk["e"]), "big")
    except KeyError as exc:
        raise InvalidTokenError("JWKS RSA key is missing modulus or exponent.") from exc

    modulus_size = (n.bit_length() + 7) // 8
    if len(signature) != modulus_size:
        return False

    encoded_signature = pow(int.from_bytes(signature, "big"), e, n).to_bytes(modulus_size, "big")
    digest = hashlib.sha256(signed_data).digest()
    digest_info = bytes.fromhex("3031300d060960864801650304020105000420") + digest
    expected = b"\x00\x01" + (b"\xff" * (modulus_size - len(digest_info) - 3)) + b"\x00" + digest_info
    return secrets.compare_digest(encoded_signature, expected)


def validate_id_token(id_token: str, *, expected_nonce: str, discovery: dict[str, Any] | None = None) -> dict[str, Any]:
    oidc = get_oidc_settings()
    discovery = discovery or fetch_discovery_document()
    header, payload, signature, signed_data = _jwt_parts(id_token)

    if header.get("alg") != "RS256":
        raise InvalidTokenError("id_token must be signed with RS256.")

    jwks = _fetch_json(discovery["jwks_uri"])
    jwk = _find_jwk(jwks, header)
    if not _verify_rs256_signature(jwk, signed_data, signature):
        raise InvalidTokenError("id_token signature validation failed.")

    expected_issuer = discovery.get("issuer", oidc.issuer)
    if payload.get("iss") != expected_issuer:
        raise InvalidTokenError("id_token issuer is invalid.")

    audience = payload.get("aud")
    if isinstance(audience, list):
        audience_valid = oidc.client_id in audience
    else:
        audience_valid = audience == oidc.client_id
    if not audience_valid:
        raise InvalidTokenError("id_token audience is invalid.")

    if payload.get("nonce") != expected_nonce:
        raise InvalidTokenError("id_token nonce is invalid.")

    expires_at = payload.get("exp")
    if expires_at is not None and int(expires_at) <= int(time.time()):
        raise InvalidTokenError("id_token is expired.")

    return payload


def fetch_user_profile(discovery: dict[str, Any], access_token: str) -> dict[str, Any]:
    try:
        return _fetch_json(discovery["userinfo_endpoint"], headers={"Authorization": f"Bearer {access_token}"})
    except InvalidUserInfoError as exc:
        if "invalid_token" in str(exc):
            raise
        raise


def clear_auth_session(session) -> None:
    """Remove both in-progress login material and established OIDC credentials."""
    for key in (
        OIDC_STATE_SESSION_KEY,
        OIDC_NONCE_SESSION_KEY,
        OIDC_CODE_VERIFIER_SESSION_KEY,
        ACCESS_TOKEN_SESSION_KEY,
        ID_TOKEN_SESSION_KEY,
        REFRESH_TOKEN_SESSION_KEY,
        USER_PROFILE_SESSION_KEY,
    ):
        session.pop(key, None)
