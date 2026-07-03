# ALT-PM

ALT-PM is a local product-management assistant. It records or uploads meeting audio, transcribes it, analyzes the transcript for issue updates, and lets the user approve changes before applying them to Linear.

## Documentation

- [Project overview](docs/project-overview.md): architecture, request flow, provider boundaries, and testing map.
- [Authentication](docs/authentication.md): ALT-Identity OIDC setup, callback host rules, protected routes, and troubleshooting.
- [Project overview](docs/overview.md): reusable public-facing project write-up.

## Quick Start

Install dependencies, prepare the database, and run ALT-PM on the host expected by the local ALT-Identity client:

```bash
uv run python manage.py migrate
uv run python manage.py runserver localhost:8000
```

Open:

```text
http://localhost:8000/
```

For the default local auth flow, ALT-Identity should be running at:

```text
http://localhost:8900
```

Use `localhost` consistently. The registered local callback is `http://localhost:8000/auth/callback`, and browser cookies do not treat `localhost` and `127.0.0.1` as the same host.

## Local Audio Transcription

ALT-PM uses local `whisper.cpp` transcription by default.

```bash
brew install whisper-cpp
mkdir -p ~/whisper-models
curl -L -o ~/whisper-models/ggml-base.en.bin \
  https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-base.en.bin
```

Optional overrides:

```bash
export ALT_PM_WHISPER_CLI_PATH=/opt/homebrew/bin/whisper-cli
export ALT_PM_WHISPER_MODEL_PATH=$HOME/whisper-models/ggml-base.en.bin
```

Missing or invalid Whisper paths are shown as transcript failures in the dashboard rather than blocking Django startup.

## Optional Providers

Linear is optional for local development. Without `LINEAR_API_KEY`, ALT-PM skips Linear refreshes and continues with cached issues.

```bash
export LINEAR_API_KEY=your_linear_key
```

OpenAI transcription can be enabled instead of local Whisper:

```bash
export ALT_PM_TRANSCRIPTION_PROVIDER=openai
export OPENAI_API_KEY=your_api_key
uv run python manage.py runserver localhost:8000
```

LM Studio is the default analysis provider. Enable debug logging to inspect prompts and raw responses:

```bash
ALT_PM_ANALYSIS_LOG_LEVEL=DEBUG uv run python manage.py runserver localhost:8000
```

## Tests

```bash
uv run python manage.py test
node --check dashboard/static/dashboard/recorder.js
```
