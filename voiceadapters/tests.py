import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.test import TestCase, override_settings

from voiceadapters.adapters.fastrtc_whisper_cpp import FastRtcWhisperCppTranscriptionAdapter
from voiceadapters.adapters.openai_transcription import OpenAITranscriptionAdapter
from voiceadapters.domain import (
    TRANSCRIPTION_STATUS_FAILED,
    TRANSCRIPTION_STATUS_TRANSCRIBED,
    TranscriptionRequest,
    TranscriptionResult,
)
from voiceadapters.models import Transcript
from voiceadapters.services import TranscriptionService


class FastRtcWhisperCppTranscriptionAdapterTests(TestCase):
    def test_formats_command_and_captures_stdout(self):
        request = TranscriptionRequest(audio_path=Path("/tmp/audio.wav"), source_filename="audio.wav")
        adapter = FastRtcWhisperCppTranscriptionAdapter(command=["fastrtc-whisper-cpp", "{audio_path}"])

        with patch("voiceadapters.adapters.fastrtc_whisper_cpp.subprocess.run") as run:
            run.return_value = subprocess.CompletedProcess(
                args=["fastrtc-whisper-cpp", "/tmp/audio.wav"],
                returncode=0,
                stdout="hello world\n",
                stderr="",
            )
            result = adapter.transcribe(request)

        run.assert_called_once()
        self.assertEqual(run.call_args.args[0], ["fastrtc-whisper-cpp", "/tmp/audio.wav"])
        self.assertEqual(result.status, TRANSCRIPTION_STATUS_TRANSCRIBED)
        self.assertEqual(result.text, "hello world")

    def test_missing_command_returns_failed_result(self):
        request = TranscriptionRequest(audio_path=Path("/tmp/audio.wav"), source_filename="audio.wav")
        adapter = FastRtcWhisperCppTranscriptionAdapter(command=["missing-command", "{audio_path}"])

        with patch("voiceadapters.adapters.fastrtc_whisper_cpp.subprocess.run", side_effect=FileNotFoundError()):
            result = adapter.transcribe(request)

        self.assertEqual(result.status, TRANSCRIPTION_STATUS_FAILED)
        self.assertIn("not found", result.error)

    def test_empty_command_returns_configuration_error(self):
        request = TranscriptionRequest(audio_path=Path("/tmp/audio.wav"), source_filename="audio.wav")
        adapter = FastRtcWhisperCppTranscriptionAdapter(command=["", "{audio_path}"])

        result = adapter.transcribe(request)

        self.assertEqual(result.status, TRANSCRIPTION_STATUS_FAILED)
        self.assertIn("ALT_PM_WHISPER_CLI_PATH", result.error)

    def test_missing_configured_model_path_returns_configuration_error(self):
        request = TranscriptionRequest(audio_path=Path("/tmp/audio.wav"), source_filename="audio.wav")
        missing_model = Path("/tmp/missing-whisper-model.bin")
        adapter = FastRtcWhisperCppTranscriptionAdapter(command=["fastrtc-whisper-cpp", "-m", str(missing_model), "{audio_path}"])

        with override_settings(ALT_PM_WHISPER_MODEL_PATH=missing_model):
            result = adapter.transcribe(request)

        self.assertEqual(result.status, TRANSCRIPTION_STATUS_FAILED)
        self.assertIn("ALT_PM_WHISPER_MODEL_PATH does not exist", result.error)

    def test_timeout_returns_failed_result(self):
        request = TranscriptionRequest(audio_path=Path("/tmp/audio.wav"), source_filename="audio.wav")
        adapter = FastRtcWhisperCppTranscriptionAdapter(command=["fastrtc-whisper-cpp", "{audio_path}"], timeout_seconds=1)

        with patch(
            "voiceadapters.adapters.fastrtc_whisper_cpp.subprocess.run",
            side_effect=subprocess.TimeoutExpired(cmd="fastrtc-whisper-cpp", timeout=1),
        ):
            result = adapter.transcribe(request)

        self.assertEqual(result.status, TRANSCRIPTION_STATUS_FAILED)
        self.assertIn("timed out", result.error)

    def test_nonzero_exit_returns_failed_result(self):
        request = TranscriptionRequest(audio_path=Path("/tmp/audio.wav"), source_filename="audio.wav")
        adapter = FastRtcWhisperCppTranscriptionAdapter(command=["fastrtc-whisper-cpp", "{audio_path}"])

        with patch("voiceadapters.adapters.fastrtc_whisper_cpp.subprocess.run") as run:
            run.return_value = subprocess.CompletedProcess(
                args=["fastrtc-whisper-cpp", "/tmp/audio.wav"],
                returncode=2,
                stdout="",
                stderr="bad audio",
            )
            result = adapter.transcribe(request)

        self.assertEqual(result.status, TRANSCRIPTION_STATUS_FAILED)
        self.assertEqual(result.error, "bad audio")

    def test_reads_whisper_cpp_txt_output_when_stdout_is_empty(self):
        with TemporaryDirectory() as temp_dir:
            audio_path = Path(temp_dir) / "audio.wav"
            audio_path.write_bytes(b"RIFFdemoWAVE")
            audio_path.with_name("audio.wav.txt").write_text("txt transcript\n", encoding="utf-8")
            request = TranscriptionRequest(audio_path=audio_path, source_filename="audio.wav")
            adapter = FastRtcWhisperCppTranscriptionAdapter(command=["fastrtc-whisper-cpp", "{audio_path}"])

            with patch("voiceadapters.adapters.fastrtc_whisper_cpp.subprocess.run") as run:
                run.return_value = subprocess.CompletedProcess(
                    args=["fastrtc-whisper-cpp", str(audio_path)],
                    returncode=0,
                    stdout="",
                    stderr="",
                )
                result = adapter.transcribe(request)

        self.assertEqual(result.status, TRANSCRIPTION_STATUS_TRANSCRIBED)
        self.assertEqual(result.text, "txt transcript")


class OpenAITranscriptionAdapterTests(TestCase):
    def test_calls_openai_client_with_configured_model(self):
        with TemporaryDirectory() as temp_dir:
            audio_path = Path(temp_dir) / "audio.wav"
            audio_path.write_bytes(b"RIFFdemoWAVE")
            request = TranscriptionRequest(audio_path=audio_path, source_filename="audio.wav")
            client = Mock()
            client.audio.transcriptions.create.return_value = SimpleNamespace(text="openai transcript")
            adapter = OpenAITranscriptionAdapter(client=client, model="gpt-4o-transcribe")

            result = adapter.transcribe(request)

        self.assertEqual(result.status, TRANSCRIPTION_STATUS_TRANSCRIBED)
        self.assertEqual(result.text, "openai transcript")
        self.assertEqual(client.audio.transcriptions.create.call_args.kwargs["model"], "gpt-4o-transcribe")

    def test_missing_api_key_returns_failed_result(self):
        request = TranscriptionRequest(audio_path=Path("/tmp/audio.wav"), source_filename="audio.wav")
        adapter = OpenAITranscriptionAdapter(api_key="")

        result = adapter.transcribe(request)

        self.assertEqual(result.status, TRANSCRIPTION_STATUS_FAILED)
        self.assertIn("OPENAI_API_KEY", result.error)


class TranscriptionServiceTests(TestCase):
    @override_settings(ALT_PM_TRANSCRIPTION_PROVIDER="fastrtc_whisper_cpp")
    def test_provider_selection_defaults_to_local_adapter(self):
        service = TranscriptionService()

        self.assertIsInstance(service._select_adapter(), FastRtcWhisperCppTranscriptionAdapter)

    @override_settings(ALT_PM_TRANSCRIPTION_PROVIDER="command")
    def test_provider_selection_accepts_command_alias(self):
        service = TranscriptionService()

        self.assertIsInstance(service._select_adapter(), FastRtcWhisperCppTranscriptionAdapter)

    def test_transcript_sidecar_write_and_read_success(self):
        with TemporaryDirectory() as temp_dir:
            audio_path = Path(temp_dir) / "audio.wav"
            audio_path.write_bytes(b"RIFFdemoWAVE")
            service = TranscriptionService(transcripts_dir=Path(temp_dir) / "transcripts")

            with patch.object(service, "_select_adapter") as select_adapter:
                adapter = Mock()
                adapter.transcribe.return_value = TranscriptionResult(
                    audio_filename="audio.wav",
                    audio_path=audio_path,
                    provider="test",
                    status=TRANSCRIPTION_STATUS_TRANSCRIBED,
                    text="saved transcript",
                    error="",
                    transcript_path=None,
                    created_at="",
                    metadata={},
                )
                select_adapter.return_value = adapter

                result = service.transcribe(audio_path)
                sidecar = service.get_transcript_for_audio(audio_path)

        self.assertEqual(result.status, TRANSCRIPTION_STATUS_TRANSCRIBED)
        self.assertEqual(sidecar["text"], "saved transcript")
        self.assertEqual(sidecar["status"], TRANSCRIPTION_STATUS_TRANSCRIBED)
        self.assertEqual(Transcript.objects.get(audio_path=str(audio_path)).text, "saved transcript")

    def test_transcript_sidecar_write_and_read_failure(self):
        with TemporaryDirectory() as temp_dir:
            audio_path = Path(temp_dir) / "audio.wav"
            audio_path.write_bytes(b"RIFFdemoWAVE")
            service = TranscriptionService(transcripts_dir=Path(temp_dir) / "transcripts")

            with patch.object(service, "_select_adapter", side_effect=ValueError("bad provider")):
                result = service.transcribe(audio_path)
                sidecar = service.get_transcript_for_audio(audio_path)

        self.assertEqual(result.status, TRANSCRIPTION_STATUS_FAILED)
        self.assertIn("bad provider", sidecar["error"])
        self.assertEqual(Transcript.objects.get(audio_path=str(audio_path)).status, TRANSCRIPTION_STATUS_FAILED)

    def test_read_sidecar_hydrates_empty_text_from_generated_txt_file(self):
        with TemporaryDirectory() as temp_dir:
            audio_path = Path(temp_dir) / "audio.wav"
            audio_path.write_bytes(b"RIFFdemoWAVE")
            audio_path.with_name("audio.wav.txt").write_text("hydrated transcript", encoding="utf-8")
            service = TranscriptionService(transcripts_dir=Path(temp_dir) / "transcripts")

            with patch.object(service, "_select_adapter") as select_adapter:
                adapter = Mock()
                adapter.transcribe.return_value = TranscriptionResult(
                    audio_filename="audio.wav",
                    audio_path=audio_path,
                    provider="test",
                    status=TRANSCRIPTION_STATUS_TRANSCRIBED,
                    text="",
                    error="",
                    transcript_path=None,
                    created_at="",
                    metadata={},
                )
                select_adapter.return_value = adapter

                service.transcribe(audio_path)
                sidecar = service.get_transcript_for_audio(audio_path)

        self.assertEqual(sidecar["text"], "hydrated transcript")
        self.assertEqual(sidecar["metadata"]["text_source"], str(audio_path.with_name("audio.wav.txt")))

    def test_clear_successful_transcripts_deletes_db_records_and_sidecars(self):
        with TemporaryDirectory() as temp_dir:
            sidecar_path = Path(temp_dir) / "audio.wav.transcript.json"
            sidecar_path.write_text("{}", encoding="utf-8")
            Transcript.objects.create(
                audio_filename="audio.wav",
                audio_path=str(Path(temp_dir) / "audio.wav"),
                provider="test",
                status=TRANSCRIPTION_STATUS_TRANSCRIBED,
                text="saved transcript",
                error="",
                transcript_path=str(sidecar_path),
                metadata={},
            )
            Transcript.objects.create(
                audio_filename="failed.wav",
                audio_path=str(Path(temp_dir) / "failed.wav"),
                provider="test",
                status=TRANSCRIPTION_STATUS_FAILED,
                text="",
                error="bad audio",
                transcript_path="",
                metadata={},
            )
            service = TranscriptionService(transcripts_dir=Path(temp_dir))

            deleted_count = service.clear_successful_transcripts()
            sidecar_deleted = not sidecar_path.exists()

        self.assertEqual(deleted_count, 1)
        self.assertFalse(Transcript.objects.filter(status=TRANSCRIPTION_STATUS_TRANSCRIBED).exists())
        self.assertTrue(Transcript.objects.filter(status=TRANSCRIPTION_STATUS_FAILED).exists())
        self.assertTrue(sidecar_deleted)

    def test_clear_failed_transcripts_deletes_db_records_and_sidecars(self):
        with TemporaryDirectory() as temp_dir:
            failed_sidecar_path = Path(temp_dir) / "failed.wav.transcript.json"
            failed_sidecar_path.write_text(
                '{"status": "failed", "audio_path": "/tmp/failed.wav", "error": "bad audio"}',
                encoding="utf-8",
            )
            orphan_sidecar_path = Path(temp_dir) / "orphan.wav.transcript.json"
            orphan_sidecar_path.write_text(
                '{"status": "failed", "audio_path": "/tmp/orphan.wav", "error": "missing model"}',
                encoding="utf-8",
            )
            successful_sidecar_path = Path(temp_dir) / "audio.wav.transcript.json"
            successful_sidecar_path.write_text(
                '{"status": "transcribed", "audio_path": "/tmp/audio.wav", "text": "hello"}',
                encoding="utf-8",
            )
            Transcript.objects.create(
                audio_filename="failed.wav",
                audio_path=str(Path(temp_dir) / "failed.wav"),
                provider="test",
                status=TRANSCRIPTION_STATUS_FAILED,
                text="",
                error="bad audio",
                transcript_path=str(failed_sidecar_path),
                metadata={},
            )
            Transcript.objects.create(
                audio_filename="audio.wav",
                audio_path=str(Path(temp_dir) / "audio.wav"),
                provider="test",
                status=TRANSCRIPTION_STATUS_TRANSCRIBED,
                text="saved transcript",
                error="",
                transcript_path=str(successful_sidecar_path),
                metadata={},
            )
            service = TranscriptionService(transcripts_dir=Path(temp_dir))

            deleted_count = service.clear_failed_transcripts()
            failed_sidecar_deleted = not failed_sidecar_path.exists()
            orphan_sidecar_deleted = not orphan_sidecar_path.exists()
            successful_sidecar_kept = successful_sidecar_path.exists()

        self.assertEqual(deleted_count, 2)
        self.assertFalse(Transcript.objects.filter(status=TRANSCRIPTION_STATUS_FAILED).exists())
        self.assertTrue(Transcript.objects.filter(status=TRANSCRIPTION_STATUS_TRANSCRIBED).exists())
        self.assertTrue(failed_sidecar_deleted)
        self.assertTrue(orphan_sidecar_deleted)
        self.assertTrue(successful_sidecar_kept)
