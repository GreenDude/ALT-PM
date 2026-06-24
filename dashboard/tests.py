from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse


class DashboardViewTests(TestCase):
    def test_dashboard_home_renders(self):
        response = self.client.get(reverse("dashboard:home"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "ALT PM Dashboard")
        self.assertContains(response, "Approve")
        self.assertContains(response, "Generated transcript")

    def test_audio_upload_is_saved_to_temp_directory(self):
        with TemporaryDirectory() as temp_dir:
            upload = SimpleUploadedFile("meeting.wav", b"fake-audio-bytes", content_type="audio/wav")

            with patch("dashboard.views.TEMP_RECORDINGS_DIR", Path(temp_dir)):
                response = self.client.post(reverse("dashboard:home"), {"recording": upload}, follow=True)

            self.assertEqual(response.status_code, 200)
            self.assertContains(response, "Recording saved to temp")
            self.assertContains(response, "meeting.wav")
            self.assertTrue((Path(temp_dir) / "meeting.wav").exists())

    def test_invalid_audio_upload_shows_error(self):
        with TemporaryDirectory() as temp_dir:
            upload = SimpleUploadedFile("notes.txt", b"not-audio", content_type="text/plain")

            with patch("dashboard.views.TEMP_RECORDINGS_DIR", Path(temp_dir)):
                response = self.client.post(reverse("dashboard:home"), {"recording": upload}, follow=True)

            self.assertEqual(response.status_code, 200)
            self.assertContains(response, "Unsupported file type")

    def test_recording_fragment_upload_uses_started_at_naming_convention(self):
        with TemporaryDirectory() as temp_dir:
            upload = SimpleUploadedFile("fragment.wav", b"RIFFdemoWAVE", content_type="audio/wav")

            with patch("dashboard.views.TEMP_RECORDINGS_DIR", Path(temp_dir)):
                response = self.client.post(
                    reverse("dashboard:upload-recording-fragment"),
                    {
                        "recording": upload,
                        "started_at": "2026-06-24T09:45:00+03:00",
                    },
                )

            self.assertEqual(response.status_code, 200)
            self.assertIn("ALTPM-2026-06-24-09-45.wav", response.json()["filename"])
            self.assertTrue((Path(temp_dir) / response.json()["filename"]).exists())
