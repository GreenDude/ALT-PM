# ALT-PM Overview

I have been building ALT-PM, a local product-management assistant that turns meeting audio into reviewable project updates.

The core flow is intentionally practical:

1. Record or upload a meeting clip.
2. Transcribe it locally with Whisper or through a configured transcription provider.
3. Analyze the transcript against cached Linear issue context.
4. Generate proposed issue updates.
5. Let a human approve, edit, or reject each update before anything is applied.

The architecture is built around clear provider boundaries:

- Django dashboard for the user workflow.
- ALT-Identity for OpenID Connect authentication with authorization code + PKCE.
- Local Whisper or OpenAI for transcription.
- LM Studio for local analysis through an OpenAI-compatible API.
- Linear as the issue tracker adapter.

One lesson from the build: local auth is only simple when hostnames are boring. `localhost` and `127.0.0.1` are different cookie scopes, so ALT-PM now documents and enforces a consistent local topology. The app also revalidates protected dashboard requests against UserInfo because the access tokens are opaque.

The result is a small but realistic product workflow: local-first, human-reviewed, and designed so the risky steps are explicit instead of magical.

Useful technical highlights:

- OIDC authorization-code flow with PKCE S256.
- RS256 `id_token` validation through JWKS.
- Opaque access token checks through UserInfo.
- Protected dashboard routes with JSON 401 behavior for browser API calls.
- Auth preflight before microphone recording or file upload.
- Adapter boundaries for auth, transcription, analysis, and tracker integrations.

Next areas I would explore:

- More provider adapters.
- Richer proposal diffing before approval.
- Better observability around analysis quality.
- Packaging the local development topology into a smoother one-command setup.
