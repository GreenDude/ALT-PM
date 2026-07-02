import base64
import json
import time
from urllib import parse
from urllib.error import HTTPError
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.urls import reverse

from .services import (
    ACCESS_TOKEN_SESSION_KEY,
    ID_TOKEN_SESSION_KEY,
    OIDC_CODE_VERIFIER_SESSION_KEY,
    OIDC_NONCE_SESSION_KEY,
    OIDC_STATE_SESSION_KEY,
    USER_PROFILE_SESSION_KEY,
    exchange_authorization_code,
    fetch_discovery_document,
    validate_id_token,
)


DISCOVERY = {
    "issuer": "http://localhost:8900",
    "authorization_endpoint": "http://localhost:8900/auth/authorize",
    "token_endpoint": "http://localhost:8900/auth/token",
    "userinfo_endpoint": "http://localhost:8900/auth/userinfo",
    "jwks_uri": "http://localhost:8900/.well-known/jwks.json",
}


def _base64url(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _unsigned_jwt(header, payload):
    return ".".join(
        [
            _base64url(json.dumps(header).encode("utf-8")),
            _base64url(json.dumps(payload).encode("utf-8")),
            _base64url(b"signature"),
        ]
    )


@override_settings(
    OIDC_ISSUER="http://localhost:8900",
    OIDC_DISCOVERY_URL="http://localhost:8900/.well-known/openid-configuration",
    OIDC_CLIENT_ID="alt-pm",
    OIDC_REDIRECT_URI="http://localhost:8000/auth/callback",
    OIDC_SCOPE="openid profile",
    ALLOWED_HOSTS=["localhost", "127.0.0.1", "testserver"],
)
class OidcAuthTests(TestCase):
    @patch("oidcauth.views.generate_code_verifier", return_value="verifier")
    @patch("oidcauth.views.generate_token_urlsafe", side_effect=["state-value", "nonce-value"])
    @patch("oidcauth.views.fetch_discovery_document", return_value=DISCOVERY)
    def test_login_redirects_to_alt_identity_with_state_nonce_and_pkce(self, _discovery, _token, _verifier):
        response = self.client.get(reverse("oidcauth:login"), HTTP_HOST="localhost:8000")

        self.assertEqual(response.status_code, 302)
        parsed = parse.urlparse(response["Location"])
        params = parse.parse_qs(parsed.query)
        self.assertEqual(f"{parsed.scheme}://{parsed.netloc}{parsed.path}", "http://localhost:8900/auth/authorize")
        self.assertEqual(params["client_id"], ["alt-pm"])
        self.assertEqual(params["redirect_uri"], ["http://localhost:8000/auth/callback"])
        self.assertEqual(params["response_type"], ["code"])
        self.assertEqual(params["scope"], ["openid profile"])
        self.assertEqual(params["state"], ["state-value"])
        self.assertEqual(params["nonce"], ["nonce-value"])
        self.assertEqual(params["code_challenge_method"], ["S256"])
        self.assertTrue(params["code_challenge"][0])

        session = self.client.session
        self.assertEqual(session[OIDC_STATE_SESSION_KEY], "state-value")
        self.assertEqual(session[OIDC_NONCE_SESSION_KEY], "nonce-value")
        self.assertEqual(session[OIDC_CODE_VERIFIER_SESSION_KEY], "verifier")
        self.assertTrue(session.session_key)

    def test_public_home_uses_dashboard_stylesheet(self):
        response = self.client.get(reverse("public-home"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'href="/static/dashboard/dashboard.css"')
        self.assertContains(response, "ALT-Identity required")
        self.assertContains(response, "Log in")

    @patch("oidcauth.views.generate_code_verifier", return_value="verifier")
    @patch("oidcauth.views.generate_token_urlsafe", side_effect=["state-value", "nonce-value"])
    @patch("oidcauth.views.fetch_discovery_document", return_value=DISCOVERY)
    def test_login_stores_state_in_session_before_redirect(self, _discovery, _token, _verifier):
        response = self.client.get(reverse("oidcauth:login"), HTTP_HOST="localhost:8000")

        self.assertEqual(response.status_code, 302)
        session = self.client.session
        self.assertEqual(session[OIDC_STATE_SESSION_KEY], "state-value")
        self.assertTrue(session.session_key)

    @patch("oidcauth.views.generate_token_urlsafe")
    @patch("oidcauth.views.fetch_discovery_document")
    def test_login_canonicalizes_to_redirect_uri_host_before_generating_state(self, fetch_discovery, generate_token):
        response = self.client.get(reverse("oidcauth:login"), HTTP_HOST="127.0.0.1:8000")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "http://localhost:8000/auth/login/")
        self.assertNotIn(OIDC_STATE_SESSION_KEY, self.client.session)
        fetch_discovery.assert_not_called()
        generate_token.assert_not_called()

    @override_settings(OIDC_DISCOVERY_URL="http://localhost:8900/.well-known/openid-configuration")
    @patch("oidcauth.services._fetch_json", return_value=DISCOVERY)
    def test_discovery_url_is_configurable_independently_from_issuer(self, fetch_json):
        self.assertEqual(fetch_discovery_document(), DISCOVERY)

        fetch_json.assert_called_once_with("http://localhost:8900/.well-known/openid-configuration")

    def test_callback_rejects_invalid_state(self):
        session = self.client.session
        session[OIDC_STATE_SESSION_KEY] = "expected-state"
        session.save()

        response = self.client.get(reverse("oidcauth:callback"), {"code": "abc", "state": "wrong-state"})

        self.assertEqual(response.status_code, 400)
        self.assertNotIn(OIDC_STATE_SESSION_KEY, self.client.session)

    def test_callback_route_matches_registered_redirect_uri_without_slash(self):
        self.assertEqual(reverse("oidcauth:callback"), "/auth/callback")

    def test_callback_logs_debug_context_when_state_is_invalid(self):
        session = self.client.session
        session[OIDC_STATE_SESSION_KEY] = "expected-state"
        session.save()

        with self.assertLogs("oidcauth.views", level="WARNING") as logs:
            response = self.client.get(reverse("oidcauth:callback"), {"code": "abc", "state": "wrong-state"})

        self.assertEqual(response.status_code, 400)
        log_output = "\n".join(logs.output)
        self.assertIn("Invalid OIDC state", log_output)
        self.assertIn("wrong-state", log_output)
        self.assertIn("expected-state", log_output)
        self.assertIn("code_present", log_output)

    @patch("oidcauth.views.fetch_user_profile", return_value={"sub": "1", "preferred_username": "demo"})
    @patch("oidcauth.views.validate_id_token")
    @patch(
        "oidcauth.views.exchange_authorization_code",
        return_value={"access_token": "access-token", "id_token": "id-token", "refresh_token": "refresh-token"},
    )
    @patch("oidcauth.views.fetch_discovery_document", return_value=DISCOVERY)
    def test_callback_accepts_matching_state_and_exchanges_code_for_tokens(self, _discovery, exchange, _validate, _profile):
        session = self.client.session
        session[OIDC_STATE_SESSION_KEY] = "state-value"
        session[OIDC_NONCE_SESSION_KEY] = "nonce-value"
        session[OIDC_CODE_VERIFIER_SESSION_KEY] = "verifier"
        session.save()

        response = self.client.get(reverse("oidcauth:callback"), {"code": "auth-code", "state": "state-value"})

        self.assertEqual(response.status_code, 302)
        exchange.assert_called_once_with(DISCOVERY, code="auth-code", code_verifier="verifier")
        session = self.client.session
        self.assertEqual(session[ACCESS_TOKEN_SESSION_KEY], "access-token")
        self.assertEqual(session[ID_TOKEN_SESSION_KEY], "id-token")

    @patch("oidcauth.services._verify_rs256_signature", return_value=True)
    @patch("oidcauth.services._fetch_json", return_value={"keys": [{"kty": "RSA", "kid": "key-1", "n": "AQAB", "e": "AQAB"}]})
    def test_id_token_validation_uses_jwks(self, fetch_json, verify_signature):
        token = _unsigned_jwt(
            {"alg": "RS256", "kid": "key-1"},
            {
                "iss": "http://localhost:8900",
                "aud": "alt-pm",
                "nonce": "nonce-value",
                "exp": int(time.time()) + 300,
            },
        )

        claims = validate_id_token(token, expected_nonce="nonce-value", discovery=DISCOVERY)

        self.assertEqual(claims["aud"], "alt-pm")
        fetch_json.assert_called_once_with("http://localhost:8900/.well-known/jwks.json")
        verify_signature.assert_called_once()

    @override_settings(OIDC_ISSUER="http://localhost:8900")
    @patch("oidcauth.services._verify_rs256_signature", return_value=True)
    @patch("oidcauth.services._fetch_json", return_value={"keys": [{"kty": "RSA", "kid": "key-1", "n": "AQAB", "e": "AQAB"}]})
    def test_id_token_validation_accepts_discovery_issuer(self, _fetch_json, _verify_signature):
        discovery = {
            **DISCOVERY,
            "issuer": "http://127.0.0.1:8900",
            "jwks_uri": "http://127.0.0.1:8900/.well-known/jwks.json",
        }
        token = _unsigned_jwt(
            {"alg": "RS256", "kid": "key-1"},
            {
                "iss": "http://127.0.0.1:8900",
                "aud": "alt-pm",
                "nonce": "nonce-value",
                "exp": int(time.time()) + 300,
            },
        )

        claims = validate_id_token(token, expected_nonce="nonce-value", discovery=discovery)

        self.assertEqual(claims["iss"], "http://127.0.0.1:8900")

    @patch("oidcauth.services.request.urlopen")
    def test_token_exchange_uses_configured_redirect_uri(self, urlopen):
        response = urlopen.return_value.__enter__.return_value
        response.read.return_value = json.dumps({"access_token": "access-token", "id_token": "id-token"}).encode("utf-8")

        exchange_authorization_code(DISCOVERY, code="auth-code", code_verifier="verifier")

        request = urlopen.call_args.args[0]
        body = parse.parse_qs(request.data.decode("utf-8"))
        self.assertEqual(body["grant_type"], ["authorization_code"])
        self.assertEqual(body["code"], ["auth-code"])
        self.assertEqual(body["client_id"], ["alt-pm"])
        self.assertEqual(body["redirect_uri"], ["http://localhost:8000/auth/callback"])
        self.assertEqual(body["code_verifier"], ["verifier"])

    @patch("oidcauth.services.request.urlopen")
    def test_token_exchange_logs_sanitized_context_on_http_error(self, urlopen):
        class ErrorBody:
            def read(self):
                return b'{"error": "server_error"}'

            def close(self):
                pass

        error = HTTPError(
            DISCOVERY["token_endpoint"],
            500,
            "server_error",
            hdrs=None,
            fp=ErrorBody(),
        )
        urlopen.side_effect = error

        with self.assertLogs("oidcauth.services", level="WARNING") as logs:
            with self.assertRaisesMessage(Exception, "Token exchange failed with HTTP 500"):
                exchange_authorization_code(DISCOVERY, code="auth-code", code_verifier="secret-verifier")

        log_output = "\n".join(logs.output)
        self.assertIn("OIDC token exchange failed", log_output)
        self.assertIn(DISCOVERY["token_endpoint"], log_output)
        self.assertIn("client_id=alt-pm", log_output)
        self.assertIn("redirect_uri=http://localhost:8000/auth/callback", log_output)
        self.assertIn("code_verifier_present=True", log_output)
        self.assertNotIn("secret-verifier", log_output)

    def test_protected_routes_require_authentication(self):
        response = self.client.get(reverse("dashboard:home"))

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], reverse("oidcauth:login"))

    @patch("oidcauth.views.fetch_user_profile", return_value={"sub": "1", "preferred_username": "demo"})
    @patch("oidcauth.views.validate_id_token")
    @patch("oidcauth.views.exchange_authorization_code", return_value={"access_token": "access-token", "id_token": "id-token"})
    @patch("oidcauth.views.fetch_discovery_document", return_value=DISCOVERY)
    def test_user_profile_is_loaded_from_userinfo(self, _discovery, _exchange, _validate, fetch_profile):
        session = self.client.session
        session[OIDC_STATE_SESSION_KEY] = "state-value"
        session[OIDC_NONCE_SESSION_KEY] = "nonce-value"
        session[OIDC_CODE_VERIFIER_SESSION_KEY] = "verifier"
        session.save()

        self.client.get(reverse("oidcauth:callback"), {"code": "auth-code", "state": "state-value"})

        fetch_profile.assert_called_once_with(DISCOVERY, "access-token")
        self.assertEqual(self.client.session[USER_PROFILE_SESSION_KEY]["preferred_username"], "demo")
