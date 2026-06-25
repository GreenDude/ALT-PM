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

### 3. Configure ALT PM to use the local command

```bash
export ALT_PM_TRANSCRIPTION_PROVIDER=command
export ALT_PM_FASTRTC_WHISPER_CPP_COMMAND="$(which whisper-cli) -m $HOME/whisper-models/ggml-base.en.bin -f {audio_path} -otxt"
```

The `{audio_path}` placeholder is replaced with the uploaded or recorded WAV file path.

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
