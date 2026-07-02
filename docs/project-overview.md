# ALT-PM Project Overview

ALT-PM is a local product-management assistant. It records or uploads meeting audio, transcribes it, analyzes the transcript for issue updates, and lets the user review changes before applying them to Linear.

## Application Boundaries

```text
config/             Django settings and root URL routing
oidcauth/           ALT-Identity OpenID Connect login, callback, logout, and guards
dashboard/          Browser UI, protected dashboard views, recording upload endpoints
voiceadapters/      Audio transcription domain, ports, adapters, and persistence
analysisadapters/   Transcript analysis domain, LM Studio adapter, proposal persistence
orgadapters/        Issue tracker domain, Linear adapter, cached issue references
docs/               Human-readable project and auth documentation
```

The code follows a simple port-and-adapter shape. The dashboard calls service functions. Services select a provider adapter based on Django settings. Domain objects describe requests and results so provider-specific code stays at the edges.

## Request Flow

1. The user opens `/`.
2. The public page links to `/auth/login/`.
3. ALT-PM completes OIDC login with ALT-Identity.
4. Authenticated users land on `/dashboard/`.
5. The dashboard records microphone audio fragments or accepts an uploaded audio file.
6. `voiceadapters` transcribes the audio and stores transcript records.
7. `orgadapters` refreshes cached Linear issue references when configured.
8. `analysisadapters` sends transcript text plus cached issue context to LM Studio.
9. Proposed issue updates are shown in the dashboard.
10. The user approves, edits, or rejects each proposal.
11. Approved supported updates are applied through the Linear adapter.

## Authentication

Authentication details live in [authentication.md](authentication.md). The short version:

```text
Provider:      ALT-Identity
Flow:          Authorization code + PKCE S256
Client ID:     alt-pm
Access token:  Opaque; checked through UserInfo
id_token:      RS256 JWT; checked with JWKS, issuer, audience, nonce, and expiry
```

Every dashboard route is wrapped with `require_oidc_auth`. Browser navigation redirects to login when auth is missing. JavaScript requests receive JSON `401` responses with a `login_url`.

## Recording And Transcription

The browser recorder lives in `dashboard/static/dashboard/recorder.js`.

Before recording starts or the upload picker opens, the script calls:

```text
/dashboard/auth-check/
```

That check prevents microphone prompts or file selection after the provider session has ended.

Recordings are saved to the operating-system temp directory:

```text
alt-pm-recordings
```

Transcripts are saved both as database records and sidecar JSON files. Sidecars make local development more resilient because previous transcript output can be rehydrated if the database record is missing.

## Analysis

`analysisadapters.services.TranscriptAnalysisService` gathers new successful transcripts and cached issue references, builds a strict JSON-only prompt, calls the configured analysis adapter, and persists `ProposedIssueUpdate` records.

By default the analysis provider is LM Studio:

```text
ALT_PM_ANALYSIS_PROVIDER=lm_studio
ALT_PM_LM_STUDIO_BASE_URL=http://localhost:1234/v1
ALT_PM_LM_STUDIO_API_KEY=lm-studio
ALT_PM_LM_STUDIO_MODEL=google/gemma-4-e4b
```

Set `ALT_PM_ANALYSIS_LOG_LEVEL=DEBUG` to log the generated prompt and raw model response.

## Linear Integration

`orgadapters` caches issue references from Linear so analysis can resolve spoken issue names or identifiers to stable issue keys. Applying updates requires a cached issue because the cached record contains the external Linear ID.

Local development can run without Linear:

```text
LINEAR_API_KEY=
```

When the key is missing, refreshes are skipped and the dashboard continues using any cached issues already stored in the database.

## Provider Settings

Common local settings:

```text
ALT_PM_TRANSCRIPTION_PROVIDER=command
ALT_PM_WHISPER_CLI_PATH=/opt/homebrew/bin/whisper-cli
ALT_PM_WHISPER_MODEL_PATH=$HOME/whisper-models/ggml-base.en.bin
ALT_PM_ANALYSIS_PROVIDER=lm_studio
ALT_PM_TRACKER_PROVIDER=linear
```

The current providers are:

```text
Transcription: command/local whisper.cpp, OpenAI transcription
Analysis:      LM Studio OpenAI-compatible API
Tracker:       Linear
Auth:          ALT-Identity OIDC
```

## Testing

Run the full suite with:

```bash
uv run python manage.py test
```

Focused suites:

```bash
uv run python manage.py test config oidcauth dashboard
uv run python manage.py test voiceadapters analysisadapters orgadapters
```

Check JavaScript syntax for the recorder with:

```bash
node --check dashboard/static/dashboard/recorder.js
```
