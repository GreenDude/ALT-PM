from pathlib import Path
from types import SimpleNamespace
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse


def _successful_transcription():
    return SimpleNamespace(
        status="transcribed",
        provider="test",
        transcript_path=Path("/tmp/transcript.json"),
        error="",
        text="Transcript text",
    )


class DashboardViewTests(TestCase):
    def test_dashboard_home_renders(self):
        with TemporaryDirectory() as temp_dir:
            with (
                patch("dashboard.views.TEMP_RECORDINGS_DIR", Path(temp_dir)),
                patch("dashboard.views.get_newest_successful_transcript", return_value=None),
                patch("dashboard.views.get_failed_transcripts", return_value=[]),
            ):
                response = self.client.get(reverse("dashboard:home"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "ALT PM Dashboard")
        self.assertContains(response, "Approve")
        self.assertContains(response, "Generated transcript")
        self.assertContains(response, "data-panel-id=\"input-queue\"")
        self.assertContains(response, "No recordings yet")
        self.assertContains(response, "No transcript yet")
        self.assertNotContains(response, "sprint-sync-2026-06-24-part-01.wav")

    def test_audio_upload_is_saved_to_temp_directory(self):
        with TemporaryDirectory() as temp_dir:
            upload = SimpleUploadedFile("meeting.wav", b"fake-audio-bytes", content_type="audio/wav")

            with (
                patch("dashboard.views.TEMP_RECORDINGS_DIR", Path(temp_dir)),
                patch("dashboard.views.transcribe_audio", return_value=_successful_transcription()),
            ):
                response = self.client.post(reverse("dashboard:home"), {"recording": upload}, follow=True)

            self.assertEqual(response.status_code, 200)
            self.assertContains(response, "Recording saved to temp")
            self.assertContains(response, "Transcript generated with test")
            self.assertContains(response, "meeting.wav")
            self.assertTrue((Path(temp_dir) / "meeting.wav").exists())

    def test_invalid_audio_upload_shows_error(self):
        with TemporaryDirectory() as temp_dir:
            upload = SimpleUploadedFile("notes.txt", b"not-audio", content_type="text/plain")

            with (
                patch("dashboard.views.TEMP_RECORDINGS_DIR", Path(temp_dir)),
                patch("dashboard.views.transcribe_audio") as transcribe_audio,
            ):
                response = self.client.post(reverse("dashboard:home"), {"recording": upload}, follow=True)

            self.assertEqual(response.status_code, 200)
            self.assertContains(response, "Unsupported file type")
            transcribe_audio.assert_not_called()

    def test_recording_fragment_upload_uses_started_at_naming_convention(self):
        with TemporaryDirectory() as temp_dir:
            upload = SimpleUploadedFile("fragment.wav", b"RIFFdemoWAVE", content_type="audio/wav")

            with (
                patch("dashboard.views.TEMP_RECORDINGS_DIR", Path(temp_dir)),
                patch("dashboard.views.transcribe_audio", return_value=_successful_transcription()),
            ):
                response = self.client.post(
                    reverse("dashboard:upload-recording-fragment"),
                    {
                        "recording": upload,
                        "started_at": "2026-06-24T09:45:00+03:00",
                    },
                )

            self.assertEqual(response.status_code, 200)
            self.assertIn("ALTPM-2026-06-24-09-45.wav", response.json()["filename"])
            self.assertEqual(response.json()["transcription"]["status"], "transcribed")
            self.assertTrue((Path(temp_dir) / response.json()["filename"]).exists())

    def test_temp_audio_chunks_ignore_generated_txt_transcripts(self):
        with TemporaryDirectory() as temp_dir:
            temp_path = Path(temp_dir)
            (temp_path / "meeting.wav").write_bytes(b"RIFFdemoWAVE")
            (temp_path / "meeting.wav.txt").write_text("hello", encoding="utf-8")

            with (
                patch("dashboard.views.TEMP_RECORDINGS_DIR", temp_path),
                patch("dashboard.views.get_transcript_for_audio", return_value=None),
            ):
                response = self.client.get(reverse("dashboard:home"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "meeting.wav")
        self.assertNotContains(response, "meeting.wav.txt")
