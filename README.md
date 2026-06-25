# ALT-PM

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

To pull Linear issue references, prefer `LINEAR_API_KEY` in your shell for shared or deployed environments. For local development only, you can paste your API key into `LOCAL_LINEAR_API_KEY` in `config/settings.py`. If no key is configured, the dashboard still loads and shows a clear Linear refresh error.

### 4. Prepare and run Django

```bash
uv run python manage.py migrate
uv run python manage.py runserver
```

Open the dashboard at:

```text
http://127.0.0.1:8000/dashboard/
```

### Optional: OpenAI transcription mode

```bash
export ALT_PM_TRANSCRIPTION_PROVIDER=openai
export OPENAI_API_KEY=your_api_key_here
uv run python manage.py runserver
```
