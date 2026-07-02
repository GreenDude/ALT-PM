# ALT-PM Authentication

ALT-PM uses ALT-Identity as an OpenID Connect provider with authorization-code flow and PKCE S256. ALT-Identity issues opaque access tokens and RS256-signed `id_token` values, so ALT-PM validates the `id_token` with the provider JWKS and checks the access token by calling UserInfo.

## Local Development Topology

Use `localhost` consistently for the default local flow:

```text
ALT-PM:       http://localhost:8000
ALT-Identity: http://localhost:8900
Redirect URI: http://localhost:8000/auth/callback
```

Do not mix `localhost` and `127.0.0.1` for this flow. Browser cookies are scoped by host, and ALT-PM intentionally treats `localhost` and `127.0.0.1` as different hosts so a local logout can be detected reliably.

```mermaid
sequenceDiagram
    participant Browser
    participant PM as "ALT-PM localhost:8000"
    participant ID as "ALT-Identity localhost:8900"

    Browser->>PM: GET /auth/login/
    PM->>PM: Save state, nonce, PKCE verifier in alt_pm_sessionid
    PM-->>Browser: Redirect to /auth/authorize
    Browser->>ID: Authorize with state and PKCE challenge
    ID-->>Browser: Redirect to /auth/callback?code=...&state=...
    Browser->>PM: GET /auth/callback with alt_pm_sessionid
    PM->>ID: Exchange code with original PKCE verifier
    PM->>ID: Fetch UserInfo with opaque access token
    PM-->>Browser: Redirect to /dashboard/
```

Run ALT-PM with:

```bash
uv run python manage.py runserver localhost:8000
```

ALT-PM uses a distinct session cookie:

```text
alt_pm_sessionid
```

ALT-Identity should use:

```text
alt_identity_sessionid
```

## Settings

The OIDC settings live in `config/settings.py` and can be overridden by environment variables:

```text
OIDC_ISSUER=http://localhost:8900
OIDC_DISCOVERY_URL=http://localhost:8900/.well-known/openid-configuration
OIDC_CLIENT_ID=alt-pm
OIDC_REDIRECT_URI=http://localhost:8000/auth/callback
OIDC_PROVIDER_SESSION_COOKIE_NAME=alt_identity_sessionid
OIDC_SCOPE=openid profile
```

When `DEBUG=False`, `OIDC_ISSUER`, `OIDC_DISCOVERY_URL`, `OIDC_CLIENT_ID`, and `OIDC_REDIRECT_URI` must be configured explicitly. The development defaults are not allowed in non-debug mode because production must not silently trust a local issuer or callback URL.

## Routes

Public and authentication routes:

```text
/                    Public home page
/auth/login/         Starts the OIDC authorization request
/auth/callback       Handles the exact registered redirect URI
/auth/callback/      Fallback callback route for slash-normalized requests
/auth/logout/        Clears the local ALT-PM session
```

Protected dashboard routes:

```text
/dashboard/                         Dashboard home
/dashboard/auth-check/              JSON authentication preflight
/dashboard/recordings/upload/       Recorded or uploaded audio fragments
/dashboard/issue-references/        Issue filter JSON partial
/dashboard/*                        Dashboard form actions
```

All dashboard routes are wrapped with `require_oidc_auth`.

## Login Flow

`/auth/login/` fetches the discovery document, generates `state`, `nonce`, and a PKCE `code_verifier`, stores them in the Django session, explicitly saves the session, then redirects to ALT-Identity.

The authorization request includes:

```text
client_id=alt-pm
redirect_uri=http://localhost:8000/auth/callback
response_type=code
scope=openid profile
state=<generated state>
nonce=<generated nonce>
code_challenge=<S256 challenge>
code_challenge_method=S256
```

The explicit session save is important: the browser leaves ALT-PM immediately after the redirect response, and the callback must be able to read the same `state` from the same session cookie.

## Configuration Flow

```mermaid
flowchart TD
    A["DEBUG=True"] --> B["Allow local defaults"]
    B --> C["Derive discovery URL from OIDC_ISSUER when OIDC_DISCOVERY_URL is empty"]
    D["DEBUG=False"] --> E["Require explicit OIDC_ISSUER"]
    D --> F["Require explicit OIDC_DISCOVERY_URL"]
    D --> G["Require explicit OIDC_CLIENT_ID"]
    D --> H["Require explicit OIDC_REDIRECT_URI"]
```

## Callback Flow

`/auth/callback` reads `code` and `state` from the query string, then compares the returned state with the value saved by `/auth/login/`. Missing or mismatched state clears the local auth session and returns `400 Invalid OIDC state`.

When state is valid, ALT-PM exchanges the authorization code at the discovered token endpoint using `application/x-www-form-urlencoded`:

```text
grant_type=authorization_code
code=<authorization code>
client_id=alt-pm
redirect_uri=http://localhost:8000/auth/callback
code_verifier=<original PKCE verifier>
```

The callback then validates the `id_token`:

```text
alg must be RS256
signature must validate against the discovered JWKS
iss must match the discovery issuer
aud must include alt-pm
nonce must match the login nonce
exp must not be expired
```

Finally, ALT-PM calls the discovered UserInfo endpoint with:

```text
Authorization: Bearer <access_token>
```

The profile must contain `sub`. The expected local shape is:

```json
{
  "sub": "1",
  "preferred_username": "demo",
  "learning_goal": "Explore local auth flows"
}
```

## Protected Requests

The dashboard guard does more than check whether `oidc_access_token` exists in the local session:

1. Fetches discovery metadata.
2. Rejects local `localhost` versus `127.0.0.1` host mismatches.
3. Requires ALT-Identity's session cookie when the provider issuer host matches the ALT-PM request host.
4. Calls UserInfo with the opaque access token.
5. Requires a valid UserInfo profile with `sub`.

Normal browser requests redirect to `/auth/login/` when authentication is missing or stale. JavaScript and JSON requests receive:

```json
{
  "error": "Authentication required.",
  "login_url": "/auth/login/"
}
```

with HTTP `401` and `Cache-Control: no-store`.

## Recording And Upload Auth Checks

The recording UI calls `/dashboard/auth-check/` before requesting microphone access and before opening the file picker. This prevents recording or selecting an upload after the ALT-Identity session has ended.

Recording fragment uploads and ordinary upload form submissions are also protected server-side by the same dashboard guard.

## Troubleshooting

`Invalid OIDC state` usually means the callback arrived without the same ALT-PM session cookie that started login. Check that ALT-PM was opened at `http://localhost:8000`, that the registered redirect URI is `http://localhost:8000/auth/callback`, and that the ALT-PM cookie is named `alt_pm_sessionid`.

`id_token issuer is invalid` means the issuer inside the token did not match the issuer in discovery. Keep `OIDC_ISSUER`, `OIDC_DISCOVERY_URL`, and ALT-Identity's configured issuer on the same host.

`Token exchange failed with HTTP 500` is usually a provider-side signing or token endpoint problem. Confirm ALT-Identity has RSA signing keys configured and is running on the expected host.

If the dashboard stays accessible after logging out of ALT-Identity, verify that ALT-PM and ALT-Identity are both using `localhost` and that the provider session cookie name matches `OIDC_PROVIDER_SESSION_COOKIE_NAME`.
