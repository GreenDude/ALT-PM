# ALT-PM

See [docs/project-overview.md](docs/project-overview.md) for the project architecture, request flow, provider boundaries, and test map.

## Run locally with Whisper transcription

ALT PM records audio in the browser, saves WAV fragments locally, and transcribes them with a configurable local command by default.

### 1. Install whisper.cpp

On macOS with Homebrew:

```bash
brew install whisper-cpp
```

Confirm the CLI is available:

```bash
which whisper-cli
```

### 2. Download a Whisper model

```bash
mkdir -p ~/whisper-models
curl -L -o ~/whisper-models/ggml-base.en.bin \
  https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-base.en.bin
```

### 3. Configure ALT PM

The default local configuration lives in `config/settings.py`. Django reads shell environment variables first, then falls back to the local settings values:

```text
ALT_PM_TRANSCRIPTION_PROVIDER = "command"
ALT_PM_WHISPER_CLI_PATH = shutil.which("whisper-cli")
ALT_PM_WHISPER_MODEL_PATH = ~/whisper-models/ggml-base.en.bin
```

Use shell variables for shared, CI, staging, or production environments:

```bash
export ALT_PM_WHISPER_CLI_PATH=/opt/homebrew/bin/whisper-cli
export ALT_PM_WHISPER_MODEL_PATH=$HOME/whisper-models/ggml-base.en.bin
```

For local-only development, you can instead edit the matching values in `config/settings.py`. If `whisper-cli` is not on your `PATH`, `ALT_PM_WHISPER_CLI_PATH` must point to the executable. If the model is somewhere else, `ALT_PM_WHISPER_MODEL_PATH` must point to the `.bin` model file. Missing or invalid paths will show as transcript failures in the dashboard instead of preventing Django from starting.

To pull Linear issue references, set `LINEAR_API_KEY` in your shell or paste it into `LINEAR_API_KEY` in `config/settings.py`. If no key is configured, ALT PM skips Linear refreshes and continues using any cached issues already in the database.

ALT PM uses ALT-Identity for local OpenID Connect authentication. The registered local redirect URI is `http://localhost:8000/auth/callback`, so open ALT PM at `http://localhost:8000`, not `http://127.0.0.1:8000`, when using the default client:

```bash
uv run python manage.py runserver localhost:8000
```

ALT-Identity is expected at `http://localhost:8900` by default. If your ALT-Identity discovery document is served from another URL, set `OIDC_DISCOVERY_URL` to that exact endpoint. Keep `OIDC_ISSUER` set to the issuer value contained in ALT-Identity's `id_token`, which is `http://localhost:8900` for the default local provider.

The root page at `/` is a public entry point that shows login or session actions; authenticated project work lives under `/dashboard/`. For any non-debug deployment, set `OIDC_ISSUER`, `OIDC_DISCOVERY_URL`, `OIDC_CLIENT_ID`, and `OIDC_REDIRECT_URI` explicitly. The localhost defaults are development-only and intentionally fail fast when `DEBUG=False` so a deployed app cannot silently trust a local issuer, callback URL, or client registration.

See [docs/authentication.md](docs/authentication.md) for the full ALT-Identity flow, session-cookie rules, protected route behavior, and troubleshooting notes.

ALT PM sends transcript analysis prompts to LM Studio by default through its OpenAI-compatible API. The default local values live in `config/settings.py` and can be overridden from the shell:

```text
ALT_PM_LM_STUDIO_BASE_URL = "http://localhost:1234/v1"
ALT_PM_LM_STUDIO_API_KEY = "lm-studio"
ALT_PM_LM_STUDIO_MODEL = "google/gemma-4-e4b"
ALT_PM_ANALYSIS_TIMEOUT_SECONDS = 300
ALT_PM_ANALYSIS_LOG_LEVEL = "INFO"
```

To inspect the exact prompt sent to LM Studio and the raw response returned by LM Studio, run Django with analysis debug logging enabled:

```bash
ALT_PM_ANALYSIS_LOG_LEVEL=DEBUG uv run python manage.py runserver
```

Constructor arguments inside the LM Studio adapter are mainly for tests and advanced callers. Omitted arguments fall back to Django settings; explicitly passed values, including `None`, are treated as intentional overrides.

Linear refreshes are skipped when `LINEAR_API_KEY` is missing so local development can continue with cached issues. Applying approved updates to Linear still requires a configured key and will report a clear failure if credentials or cached issue data are missing.

### 4. Prepare and run Django

```bash
uv run python manage.py migrate
uv run python manage.py runserver localhost:8000
```

Open the dashboard at:

```text
http://localhost:8000/dashboard/
```

### Optional: OpenAI transcription mode

```bash
export ALT_PM_TRANSCRIPTION_PROVIDER=openai
export OPENAI_API_KEY=your_api_key_here
uv run python manage.py runserver
```
