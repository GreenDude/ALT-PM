from pathlib import Path
from types import SimpleNamespace
from tempfile import TemporaryDirectory
from unittest.mock import patch

from oidcauth.services import ACCESS_TOKEN_SESSION_KEY, InvalidUserInfoError, USER_PROFILE_SESSION_KEY

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from analysisadapters.models import ProposedIssueUpdate, TranscriptAnalysisRun
from orgadapters.models import TrackerIssue
from voiceadapters.models import Transcript


def _successful_transcription():
    return SimpleNamespace(
        status="transcribed",
        provider="test",
        transcript_path=Path("/tmp/transcript.json"),
        error="",
        text="Transcript text",
    )


def _failed_transcription(audio_path, error="whisper failed"):
    Transcript.objects.create(
        audio_filename=Path(audio_path).name,
        audio_path=str(audio_path),
        provider="test",
        status="failed",
        text="",
        error=error,
        transcript_path="",
        metadata={},
    )
    return SimpleNamespace(
        status="failed",
        provider="test",
        transcript_path=None,
        error=error,
        text="",
    )


def _analysis_run(status="completed", error=""):
    return TranscriptAnalysisRun.objects.create(
        provider="lm_studio",
        model="google/gemma-4-e4b",
        status=status,
        prompt="prompt",
        raw_response="[]",
        error=error,
    )


def _proposed_update(update_type="Status update", status="Pending", proposed_value="In Review", current_value="In Progress"):
    return ProposedIssueUpdate.objects.create(
        analysis_run=_analysis_run(),
        issue_key="ALT-101",
        update_type=update_type,
        confidence="High",
        current_value=current_value,
        proposed_value=proposed_value,
        rationale="Transcript says this is ready for review.",
        status=status,
    )


class DashboardViewTests(TestCase):
    def setUp(self):
        session = self.client.session
        session[ACCESS_TOKEN_SESSION_KEY] = "test-access-token"
        session.save()
        self.userinfo_patch = patch(
            "oidcauth.decorators.fetch_user_profile",
            return_value={"sub": "1", "preferred_username": "demo", "learning_goal": "Explore local auth flows"},
        )
        self.discovery_patch = patch(
            "oidcauth.decorators.fetch_discovery_document",
            return_value={"userinfo_endpoint": "http://localhost:8000/auth/userinfo"},
        )
        self.analysis_patch = patch("dashboard.views.analyze_new_transcripts", return_value=None)
        self.userinfo_mock = self.userinfo_patch.start()
        self.discovery_patch.start()
        self.analysis_patch.start()

    def tearDown(self):
        self.analysis_patch.stop()
        self.discovery_patch.stop()
        self.userinfo_patch.stop()

    def test_dashboard_home_renders(self):
        with TemporaryDirectory() as temp_dir:
            with (
                patch("dashboard.views.TEMP_RECORDINGS_DIR", Path(temp_dir)),
                patch("dashboard.views.get_successful_transcripts", return_value=[]),
                patch("dashboard.views.get_failed_transcripts", return_value=[]),
                patch("dashboard.views.refresh_issue_cache"),
                patch("dashboard.views.get_cached_issue_references", return_value=[]),
                patch("dashboard.views.analyze_new_transcripts", return_value=None),
            ):
                response = self.client.get(reverse("dashboard:home"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "ALT PM Dashboard")
        self.assertContains(response, "Generated transcript")
        self.assertContains(response, reverse("oidcauth:logout"))
        self.assertContains(response, "Log out")
        self.assertContains(response, f'data-auth-check-url="{reverse("dashboard:auth-check")}"')
        self.assertContains(response, 'id="recording-upload-trigger"')
        self.assertContains(response, "auth-preflight-2")
        self.assertNotContains(response, 'for="recording-upload"')
        self.assertContains(response, "data-panel-id=\"input-queue\"")
        self.assertContains(response, "id=\"issue-filter-feedback\"")
        self.assertContains(response, "No recordings yet")
        self.assertContains(response, "No transcript yet")
        self.assertContains(response, "No Linear issues cached")
        self.assertContains(response, "No proposed updates")
        self.assertNotContains(response, "sprint-sync-2026-06-24-part-01.wav")
        self.assertNotContains(response, "Linear adapter MVP")

    def test_dashboard_redirects_to_login_when_userinfo_rejects_token(self):
        session = self.client.session
        session[ACCESS_TOKEN_SESSION_KEY] = "stale-access-token"
        session[USER_PROFILE_SESSION_KEY] = {"sub": "1", "preferred_username": "demo"}
        session.save()
        self.userinfo_mock.side_effect = InvalidUserInfoError("invalid_token")

        response = self.client.get(reverse("dashboard:home"))

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], reverse("oidcauth:login"))
        session = self.client.session
        self.assertNotIn(ACCESS_TOKEN_SESSION_KEY, session)
        self.assertNotIn(USER_PROFILE_SESSION_KEY, session)

    def test_dashboard_redirects_to_login_when_access_token_is_missing(self):
        session = self.client.session
        session.pop(ACCESS_TOKEN_SESSION_KEY, None)
        session.save()

        response = self.client.get(reverse("dashboard:home"))

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], reverse("oidcauth:login"))

    def test_auth_check_reports_authenticated_session(self):
        response = self.client.get(reverse("dashboard:auth-check"), HTTP_X_REQUESTED_WITH="XMLHttpRequest")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"authenticated": True})
        self.assertEqual(response["Cache-Control"], "no-store")

    def test_auth_check_requires_authentication_before_recording_or_upload(self):
        session = self.client.session
        session.pop(ACCESS_TOKEN_SESSION_KEY, None)
        session.save()

        response = self.client.get(reverse("dashboard:auth-check"), HTTP_X_REQUESTED_WITH="XMLHttpRequest")

        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()["login_url"], reverse("oidcauth:login"))
        self.assertEqual(response["Cache-Control"], "no-store")

    def test_all_dashboard_button_routes_require_authentication(self):
        proposal = _proposed_update()
        routes = [
            ("get", reverse("dashboard:home")),
            ("get", reverse("dashboard:auth-check")),
            ("post", reverse("dashboard:home")),
            ("get", reverse("dashboard:issue-references-partial")),
            ("post", reverse("dashboard:clear-audio-chunks")),
            ("post", reverse("dashboard:clear-backend-feedback")),
            ("post", reverse("dashboard:clear-proposed-updates")),
            ("post", reverse("dashboard:approve-proposed-update", args=[proposal.id])),
            ("post", reverse("dashboard:reject-proposed-update", args=[proposal.id])),
            ("post", reverse("dashboard:clear-generated-transcript")),
            ("post", reverse("dashboard:upload-recording-fragment")),
            ("post", reverse("dashboard:refresh-linear-issues")),
        ]
        session = self.client.session
        session.pop(ACCESS_TOKEN_SESSION_KEY, None)
        session.save()

        for method, url in routes:
            with self.subTest(method=method, url=url):
                response = getattr(self.client, method)(url)
                self.assertEqual(response.status_code, 302)
                self.assertEqual(response["Location"], reverse("oidcauth:login"))

    def test_dashboard_api_calls_return_json_login_required_without_access_token(self):
        session = self.client.session
        session.pop(ACCESS_TOKEN_SESSION_KEY, None)
        session.save()
        api_calls = [
            ("get", reverse("dashboard:issue-references-partial")),
            ("post", reverse("dashboard:upload-recording-fragment")),
        ]

        for method, url in api_calls:
            with self.subTest(method=method, url=url):
                response = getattr(self.client, method)(url, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
                self.assertEqual(response.status_code, 401)
                self.assertEqual(response.json()["login_url"], reverse("oidcauth:login"))

    def test_dashboard_api_calls_return_json_login_required_when_userinfo_rejects_token(self):
        self.userinfo_mock.side_effect = InvalidUserInfoError("invalid_token")

        response = self.client.get(
            reverse("dashboard:issue-references-partial"),
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )

        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()["login_url"], reverse("oidcauth:login"))

    def test_dashboard_redirects_to_login_when_userinfo_subject_is_missing(self):
        session = self.client.session
        session[ACCESS_TOKEN_SESSION_KEY] = "token-with-bad-profile"
        session.save()
        self.userinfo_mock.return_value = {"preferred_username": "demo"}

        response = self.client.get(reverse("dashboard:home"))

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], reverse("oidcauth:login"))
        session = self.client.session
        self.assertNotIn(ACCESS_TOKEN_SESSION_KEY, session)
        self.assertNotIn(USER_PROFILE_SESSION_KEY, session)

    @override_settings(
        OIDC_ISSUER="http://localhost:8900",
        OIDC_PROVIDER_SESSION_COOKIE_NAME="alt_identity_sessionid",
        ALLOWED_HOSTS=["localhost", "testserver"],
    )
    def test_dashboard_redirects_to_login_when_provider_session_cookie_is_missing(self):
        self.discovery_patch.stop()
        self.discovery_patch = patch(
            "oidcauth.decorators.fetch_discovery_document",
            return_value={
                "issuer": "http://localhost:8900",
                "userinfo_endpoint": "http://localhost:8900/auth/userinfo",
            },
        )
        self.discovery_patch.start()
        session = self.client.session
        session[ACCESS_TOKEN_SESSION_KEY] = "still-valid-access-token"
        session[USER_PROFILE_SESSION_KEY] = {"sub": "1", "preferred_username": "demo"}
        session.save()

        response = self.client.get(reverse("dashboard:home"), HTTP_HOST="localhost:8000")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], reverse("oidcauth:login"))
        session = self.client.session
        self.assertNotIn(ACCESS_TOKEN_SESSION_KEY, session)
        self.assertNotIn(USER_PROFILE_SESSION_KEY, session)

    @override_settings(
        OIDC_ISSUER="http://localhost:8900",
        OIDC_PROVIDER_SESSION_COOKIE_NAME="alt_identity_sessionid",
        ALLOWED_HOSTS=["localhost", "testserver"],
    )
    def test_dashboard_allows_valid_token_when_provider_session_cookie_is_present(self):
        self.client.cookies["alt_identity_sessionid"] = "provider-session"

        with TemporaryDirectory() as temp_dir:
            with (
                patch("dashboard.views.TEMP_RECORDINGS_DIR", Path(temp_dir)),
                patch("dashboard.views.get_successful_transcripts", return_value=[]),
                patch("dashboard.views.get_failed_transcripts", return_value=[]),
                patch("dashboard.views.refresh_issue_cache"),
                patch("dashboard.views.get_cached_issue_references", return_value=[]),
                patch("dashboard.views.analyze_new_transcripts", return_value=None),
            ):
                response = self.client.get(reverse("dashboard:home"), HTTP_HOST="localhost:8000")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "ALT PM Dashboard")

    @override_settings(
        OIDC_ISSUER="http://localhost:8900",
        OIDC_PROVIDER_SESSION_COOKIE_NAME="alt_identity_sessionid",
        ALLOWED_HOSTS=["localhost", "testserver"],
    )
    def test_dashboard_rejects_localhost_127_provider_host_mismatch(self):
        self.discovery_patch.stop()
        self.discovery_patch = patch(
            "oidcauth.decorators.fetch_discovery_document",
            return_value={
                "issuer": "http://127.0.0.1:8900",
                "userinfo_endpoint": "http://127.0.0.1:8900/auth/userinfo",
            },
        )
        self.discovery_patch.start()
        session = self.client.session
        session[ACCESS_TOKEN_SESSION_KEY] = "still-valid-access-token"
        session[USER_PROFILE_SESSION_KEY] = {"sub": "1", "preferred_username": "demo"}
        session.save()

        response = self.client.get(reverse("dashboard:home"), HTTP_HOST="localhost:8000")

        self.assertEqual(response.status_code, 400)
        self.assertContains(response, "OIDC provider host must match ALT-PM host", status_code=400)
        session = self.client.session
        self.assertNotIn(ACCESS_TOKEN_SESSION_KEY, session)
        self.assertNotIn(USER_PROFILE_SESSION_KEY, session)

    def test_dashboard_renders_linear_issue_identifiers_as_links(self):
        TrackerIssue.objects.create(
            provider="linear",
            external_id="id-1",
            identifier="ALT-101",
            title="Linear adapter MVP",
            url="https://linear.app/acme/issue/alt-101/linear-adapter-mvp",
            state="In Progress",
            team_key="ALT",
            raw_payload={},
            last_synced_at=timezone.now(),
        )

        with TemporaryDirectory() as temp_dir:
            with (
                patch("dashboard.views.TEMP_RECORDINGS_DIR", Path(temp_dir)),
                patch("dashboard.views.get_successful_transcripts", return_value=[]),
                patch("dashboard.views.get_failed_transcripts", return_value=[]),
                patch("dashboard.views.refresh_issue_cache"),
                patch("dashboard.views.analyze_new_transcripts", return_value=None),
            ):
                response = self.client.get(reverse("dashboard:home"))

        self.assertContains(response, 'href="https://linear.app/acme/issue/alt-101/linear-adapter-mvp"')
        self.assertContains(response, "ALT-101")
        self.assertContains(response, "In Progress")

    def test_dashboard_filters_linear_issues_by_state(self):
        TrackerIssue.objects.create(
            provider="linear",
            external_id="id-1",
            identifier="ALT-101",
            title="Visible issue",
            url="https://linear.app/acme/issue/alt-101/visible",
            state="In Progress",
            team_key="ALT",
            raw_payload={},
            last_synced_at=timezone.now(),
        )
        TrackerIssue.objects.create(
            provider="linear",
            external_id="id-2",
            identifier="ALT-102",
            title="Hidden issue",
            url="https://linear.app/acme/issue/alt-102/hidden",
            state="Done",
            team_key="ALT",
            raw_payload={},
            last_synced_at=timezone.now(),
        )

        with TemporaryDirectory() as temp_dir:
            with (
                patch("dashboard.views.TEMP_RECORDINGS_DIR", Path(temp_dir)),
                patch("dashboard.views.get_successful_transcripts", return_value=[]),
                patch("dashboard.views.get_failed_transcripts", return_value=[]),
                patch("dashboard.views.refresh_issue_cache"),
                patch("dashboard.views.analyze_new_transcripts", return_value=None),
            ):
                response = self.client.get(reverse("dashboard:home"), {"issue_state": "In Progress"})

        self.assertContains(response, "Visible issue")
        self.assertContains(response, "In Progress")
        self.assertContains(response, "Done")
        self.assertNotContains(response, "Hidden issue")

    def test_issue_reference_partial_filters_without_full_dashboard(self):
        TrackerIssue.objects.create(
            provider="linear",
            external_id="id-1",
            identifier="ALT-101",
            title="Visible issue",
            url="https://linear.app/acme/issue/alt-101/visible",
            state="In Progress",
            team_key="ALT",
            raw_payload={},
            last_synced_at=timezone.now(),
        )
        TrackerIssue.objects.create(
            provider="linear",
            external_id="id-2",
            identifier="ALT-102",
            title="Hidden issue",
            url="https://linear.app/acme/issue/alt-102/hidden",
            state="Done",
            team_key="ALT",
            raw_payload={},
            last_synced_at=timezone.now(),
        )

        response = self.client.get(reverse("dashboard:issue-references-partial"), {"issue_state": "Done"})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["count"], 1)
        self.assertIn("Hidden issue", response.json()["html"])
        self.assertNotIn("Visible issue", response.json()["html"])

    def test_audio_upload_is_saved_to_temp_directory(self):
        with TemporaryDirectory() as temp_dir:
            upload = SimpleUploadedFile("meeting.wav", b"fake-audio-bytes", content_type="audio/wav")

            with (
                patch("dashboard.views.TEMP_RECORDINGS_DIR", Path(temp_dir)),
                patch("dashboard.views.transcribe_audio", return_value=_successful_transcription()),
                patch("dashboard.views.refresh_issue_cache") as refresh_issue_cache,
                patch("dashboard.views.analyze_new_transcripts") as analyze_new_transcripts,
            ):
                response = self.client.post(reverse("dashboard:home"), {"recording": upload}, follow=True)

            self.assertEqual(response.status_code, 200)
            self.assertContains(response, "Recording saved to temp")
            self.assertContains(response, "Transcript generated with test")
            self.assertContains(response, "meeting.wav")
            self.assertTrue((Path(temp_dir) / "meeting.wav").exists())
            refresh_issue_cache.assert_called()
            self.assertGreaterEqual(analyze_new_transcripts.call_count, 1)

    def test_invalid_audio_upload_shows_error(self):
        with TemporaryDirectory() as temp_dir:
            upload = SimpleUploadedFile("notes.txt", b"not-audio", content_type="text/plain")

            with (
                patch("dashboard.views.TEMP_RECORDINGS_DIR", Path(temp_dir)),
                patch("dashboard.views.transcribe_audio") as transcribe_audio,
                patch("dashboard.views.analyze_new_transcripts", return_value=None),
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
                patch("dashboard.views.analyze_new_transcripts") as analyze_new_transcripts,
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
            analyze_new_transcripts.assert_not_called()

    def test_final_recording_fragment_triggers_analysis(self):
        with TemporaryDirectory() as temp_dir:
            upload = SimpleUploadedFile("fragment.wav", b"RIFFdemoWAVE", content_type="audio/wav")

            with (
                patch("dashboard.views.TEMP_RECORDINGS_DIR", Path(temp_dir)),
                patch("dashboard.views.transcribe_audio", return_value=_successful_transcription()),
                patch("dashboard.views.analyze_new_transcripts") as analyze_new_transcripts,
            ):
                analyze_new_transcripts.return_value = SimpleNamespace(status="completed", proposed_updates=SimpleNamespace(count=lambda: 1))
                response = self.client.post(
                    reverse("dashboard:upload-recording-fragment"),
                    {
                        "recording": upload,
                        "started_at": "2026-06-24T09:45:00+03:00",
                        "is_final_fragment": "true",
                    },
                )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["analysis"]["status"], "completed")
        analyze_new_transcripts.assert_called_once()

    def test_dashboard_load_triggers_analysis_when_transcripts_are_ready(self):
        with TemporaryDirectory() as temp_dir:
            with (
                patch("dashboard.views.TEMP_RECORDINGS_DIR", Path(temp_dir)),
                patch("dashboard.views.get_successful_transcripts", return_value=[]),
                patch("dashboard.views.get_failed_transcripts", return_value=[]),
                patch("dashboard.views.refresh_issue_cache"),
                patch("dashboard.views.get_cached_issue_references", return_value=[]),
                patch("dashboard.views.analyze_new_transcripts") as analyze_new_transcripts,
            ):
                analyze_new_transcripts.return_value = SimpleNamespace(status="completed", proposed_updates=SimpleNamespace(count=lambda: 1))
                response = self.client.get(reverse("dashboard:home"))

        self.assertEqual(response.status_code, 200)
        analyze_new_transcripts.assert_called_once()

    def test_temp_audio_chunks_ignore_generated_txt_transcripts(self):
        with TemporaryDirectory() as temp_dir:
            temp_path = Path(temp_dir)
            (temp_path / "meeting.wav").write_bytes(b"RIFFdemoWAVE")
            (temp_path / "meeting.wav.txt").write_text("hello", encoding="utf-8")

            with (
                patch("dashboard.views.TEMP_RECORDINGS_DIR", temp_path),
                patch("dashboard.views.get_transcript_for_audio", return_value=None),
                patch("dashboard.views.refresh_issue_cache"),
                patch("dashboard.views.get_cached_issue_references", return_value=[]),
                patch("dashboard.views.analyze_new_transcripts", return_value=None),
            ):
                response = self.client.get(reverse("dashboard:home"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "meeting.wav")
        self.assertNotContains(response, "meeting.wav.txt")

    def test_manual_linear_refresh_redirects(self):
        with patch("dashboard.views.refresh_issue_cache") as refresh_issue_cache:
            refresh_issue_cache.return_value = SimpleNamespace(succeeded=True, synced_count=3, error="")

            response = self.client.post(reverse("dashboard:refresh-linear-issues"))

        self.assertEqual(response.status_code, 302)
        refresh_issue_cache.assert_called_once()

    def test_manual_linear_refresh_reports_skipped_without_error(self):
        with patch("dashboard.views.refresh_issue_cache") as refresh_issue_cache:
            refresh_issue_cache.return_value = SimpleNamespace(
                succeeded=False,
                skipped=True,
                synced_count=0,
                error="LINEAR_API_KEY is not configured; skipping Linear refresh.",
            )

            response = self.client.post(reverse("dashboard:refresh-linear-issues"), follow=True)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Linear refresh skipped because LINEAR_API_KEY is not configured.")
        self.assertNotContains(response, "Linear refresh failed")

    def test_dashboard_load_does_not_show_backend_error_when_linear_refresh_skips(self):
        with TemporaryDirectory() as temp_dir:
            with (
                patch("dashboard.views.TEMP_RECORDINGS_DIR", Path(temp_dir)),
                patch("dashboard.views.get_successful_transcripts", return_value=[]),
                patch("dashboard.views.get_failed_transcripts", return_value=[]),
                patch("dashboard.views.refresh_issue_cache") as refresh_issue_cache,
                patch("dashboard.views.get_cached_issue_references", return_value=[]),
                patch("dashboard.views.analyze_new_transcripts", return_value=None),
            ):
                refresh_issue_cache.return_value = SimpleNamespace(succeeded=False, skipped=True, error="")
                response = self.client.get(reverse("dashboard:home"))

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Linear refresh failed")

    def test_clear_backend_feedback_deletes_persisted_feedback_and_hides_transient_feedback(self):
        Transcript.objects.create(
            audio_filename="failed.wav",
            audio_path="/tmp/failed.wav",
            provider="test",
            status="failed",
            text="",
            error="bad audio",
            transcript_path="",
            metadata={},
        )
        _analysis_run(status="failed", error="Connection error.")

        with (
            patch("dashboard.views.refresh_issue_cache") as refresh_issue_cache,
            patch("dashboard.views.analyze_new_transcripts", return_value=None),
        ):
            refresh_issue_cache.return_value = SimpleNamespace(succeeded=False, synced_count=0, error="boom")

            clear_response = self.client.post(reverse("dashboard:clear-backend-feedback"), follow=True)
            dashboard_response = self.client.get(reverse("dashboard:home"))

        self.assertEqual(clear_response.status_code, 200)
        self.assertContains(clear_response, "1 failed transcript item(s), 1 failed analysis item(s) deleted")
        self.assertContains(dashboard_response, "Feedback has been cleared for this session.")
        self.assertNotContains(dashboard_response, "Linear refresh failed: boom")
        self.assertFalse(Transcript.objects.filter(status="failed").exists())
        self.assertFalse(TranscriptAnalysisRun.objects.filter(status="failed").exists())

    def test_transcription_failure_reappears_in_backend_feedback_after_clear(self):
        with TemporaryDirectory() as temp_dir:
            upload = SimpleUploadedFile("meeting.wav", b"RIFFdemoWAVE", content_type="audio/wav")

            def fail_transcription(audio_path):
                return _failed_transcription(audio_path, error="whisper model missing")

            with (
                patch("dashboard.views.TEMP_RECORDINGS_DIR", Path(temp_dir)),
                patch("dashboard.views.transcribe_audio", side_effect=fail_transcription),
                patch("dashboard.views.refresh_issue_cache"),
                patch("dashboard.views.analyze_new_transcripts", return_value=None),
            ):
                self.client.post(reverse("dashboard:clear-backend-feedback"), follow=True)
                response = self.client.post(reverse("dashboard:home"), {"recording": upload}, follow=True)

        self.assertContains(response, "Transcript failed for meeting.wav: whisper model missing")
        self.assertNotContains(response, "Feedback has been cleared for this session.")

    def test_clear_audio_chunks_hides_chunks_for_session(self):
        with TemporaryDirectory() as temp_dir:
            temp_path = Path(temp_dir)
            audio_path = temp_path / "meeting.wav"
            audio_path.write_bytes(b"RIFFdemoWAVE")

            with (
                patch("dashboard.views.TEMP_RECORDINGS_DIR", temp_path),
                patch("dashboard.views.get_transcript_for_audio", return_value=None),
                patch("dashboard.views.get_successful_transcripts", return_value=[]),
                patch("dashboard.views.get_failed_transcripts", return_value=[]),
                patch("dashboard.views.refresh_issue_cache"),
                patch("dashboard.views.get_cached_issue_references", return_value=[]),
                patch("dashboard.views.analyze_new_transcripts", return_value=None),
            ):
                initial_response = self.client.get(reverse("dashboard:home"))
                clear_response = self.client.post(reverse("dashboard:clear-audio-chunks"), follow=True)
                file_still_exists = audio_path.exists()

        self.assertContains(initial_response, "meeting.wav")
        self.assertEqual(clear_response.status_code, 200)
        self.assertContains(clear_response, "Audio chunks have been cleared for this session.")
        self.assertNotContains(clear_response, "meeting.wav")
        self.assertTrue(file_still_exists)

    def test_clear_generated_transcript_deletes_transcripts_from_db(self):
        with TemporaryDirectory() as temp_dir:
            Transcript.objects.create(
                audio_filename="meeting.wav",
                audio_path=str(Path(temp_dir) / "meeting.wav"),
                provider="test",
                status="transcribed",
                text="Transcript text",
                error="",
                transcript_path="",
                metadata={},
            )
            with self.settings(ALT_PM_TRANSCRIPTS_DIR=Path(temp_dir) / "transcripts"):
                with (
                    patch("dashboard.views.TEMP_RECORDINGS_DIR", Path(temp_dir)),
                    patch("dashboard.views.get_failed_transcripts", return_value=[]),
                    patch("dashboard.views.refresh_issue_cache"),
                    patch("dashboard.views.get_cached_issue_references", return_value=[]),
                    patch("dashboard.views.analyze_new_transcripts", return_value=None),
                ):
                    initial_response = self.client.get(reverse("dashboard:home"))
                    clear_response = self.client.post(reverse("dashboard:clear-generated-transcript"), follow=True)

        self.assertContains(initial_response, "Transcript text")
        self.assertEqual(clear_response.status_code, 200)
        self.assertContains(clear_response, "Generated transcripts cleared: 1 stored item(s) deleted.")
        self.assertContains(clear_response, "The generated transcript has been cleared for this session.")
        self.assertNotContains(clear_response, "Transcript text")
        self.assertEqual(Transcript.objects.count(), 0)

    def test_transcript_cards_include_full_transcript_modal_payload(self):
        transcript = {
            "audio_filename": "meeting.wav",
            "provider": "test",
            "text": "First transcript line\nSecond transcript line",
            "status": "transcribed",
            "updated_at": "2026-06-25T10:00:00+00:00",
        }

        with TemporaryDirectory() as temp_dir:
            with (
                patch("dashboard.views.TEMP_RECORDINGS_DIR", Path(temp_dir)),
                patch("dashboard.views.get_successful_transcripts", return_value=[transcript]),
                patch("dashboard.views.get_failed_transcripts", return_value=[]),
                patch("dashboard.views.refresh_issue_cache"),
                patch("dashboard.views.get_cached_issue_references", return_value=[]),
                patch("dashboard.views.analyze_new_transcripts", return_value=None),
            ):
                response = self.client.get(reverse("dashboard:home"))

        self.assertContains(response, "meeting.wav")
        self.assertContains(response, "First transcript line")
        self.assertContains(response, "Second transcript line")
        self.assertContains(response, "View full transcript")
        self.assertContains(response, "id=\"transcript-modal\"")
        self.assertContains(response, "dashboard/transcript-modal.js")

    def test_dashboard_renders_persisted_proposals(self):
        _proposed_update()

        with TemporaryDirectory() as temp_dir:
            with (
                patch("dashboard.views.TEMP_RECORDINGS_DIR", Path(temp_dir)),
                patch("dashboard.views.get_successful_transcripts", return_value=[]),
                patch("dashboard.views.get_failed_transcripts", return_value=[]),
                patch("dashboard.views.refresh_issue_cache"),
                patch("dashboard.views.get_cached_issue_references", return_value=[]),
                patch("dashboard.views.analyze_new_transcripts", return_value=None),
            ):
                response = self.client.get(reverse("dashboard:home"))

        self.assertContains(response, "ALT-101")
        self.assertContains(response, "Status update")
        self.assertContains(response, "In Review")
        self.assertContains(response, "Approve")
        self.assertContains(response, "Edit before approval")
        self.assertContains(response, "Reject")
        self.assertContains(response, "id=\"proposal-modal\"")
        self.assertContains(response, "dashboard/proposal-modal.js")

    def test_dashboard_unsupported_proposal_type_hides_apply_controls(self):
        _proposed_update(update_type="title update")

        with TemporaryDirectory() as temp_dir:
            with (
                patch("dashboard.views.TEMP_RECORDINGS_DIR", Path(temp_dir)),
                patch("dashboard.views.get_successful_transcripts", return_value=[]),
                patch("dashboard.views.get_failed_transcripts", return_value=[]),
                patch("dashboard.views.refresh_issue_cache"),
                patch("dashboard.views.get_cached_issue_references", return_value=[]),
                patch("dashboard.views.analyze_new_transcripts", return_value=None),
            ):
                response = self.client.get(reverse("dashboard:home"))

        self.assertContains(response, "title update")
        self.assertContains(response, "Apply not supported yet")
        self.assertNotContains(response, "proposal-edit-button")
        self.assertContains(response, "Reject")

    def test_dashboard_renders_comment_proposal_with_consistent_actions(self):
        _proposed_update(update_type="comment", current_value="", proposed_value="Please add a launch note.")

        with TemporaryDirectory() as temp_dir:
            with (
                patch("dashboard.views.TEMP_RECORDINGS_DIR", Path(temp_dir)),
                patch("dashboard.views.get_successful_transcripts", return_value=[]),
                patch("dashboard.views.get_failed_transcripts", return_value=[]),
                patch("dashboard.views.refresh_issue_cache"),
                patch("dashboard.views.get_cached_issue_references", return_value=[]),
                patch("dashboard.views.analyze_new_transcripts", return_value=None),
            ):
                response = self.client.get(reverse("dashboard:home"))

        self.assertContains(response, "Approve")
        self.assertContains(response, "Edit before approval")
        self.assertContains(response, "Proposed issue value")
        self.assertContains(response, "Please add a launch note.")

    def test_dashboard_renders_description_proposal_with_consistent_actions(self):
        _proposed_update(
            update_type="description update",
            current_value="",
            proposed_value="Mention that ABC is handled by DC.",
        )

        with TemporaryDirectory() as temp_dir:
            with (
                patch("dashboard.views.TEMP_RECORDINGS_DIR", Path(temp_dir)),
                patch("dashboard.views.get_successful_transcripts", return_value=[]),
                patch("dashboard.views.get_failed_transcripts", return_value=[]),
                patch("dashboard.views.refresh_issue_cache"),
                patch("dashboard.views.get_cached_issue_references", return_value=[]),
                patch("dashboard.views.analyze_new_transcripts", return_value=None),
            ):
                response = self.client.get(reverse("dashboard:home"))

        self.assertContains(response, "Approve")
        self.assertContains(response, "Edit before approval")
        self.assertContains(response, "Proposed issue value")
        self.assertContains(response, "Mention that ABC is handled by DC.")
        self.assertNotContains(response, "Apply not supported yet")

    def test_proposal_edit_modal_contains_current_value_and_apply_url(self):
        proposal = _proposed_update(proposed_value="Done")

        with TemporaryDirectory() as temp_dir:
            with (
                patch("dashboard.views.TEMP_RECORDINGS_DIR", Path(temp_dir)),
                patch("dashboard.views.get_successful_transcripts", return_value=[]),
                patch("dashboard.views.get_failed_transcripts", return_value=[]),
                patch("dashboard.views.refresh_issue_cache"),
                patch("dashboard.views.get_cached_issue_references", return_value=[]),
                patch("dashboard.views.analyze_new_transcripts", return_value=None),
            ):
                response = self.client.get(reverse("dashboard:home"))

        self.assertContains(response, f'data-proposed-value="Done"')
        self.assertContains(response, reverse("dashboard:approve-proposed-update", args=[proposal.id]))

    def test_approve_proposed_update_endpoint_calls_service(self):
        proposal = _proposed_update()
        proposal.status = "Applied"

        with (
            patch("dashboard.views.approve_proposed_update", return_value=proposal) as approve_update,
            patch("dashboard.views.refresh_issue_cache"),
            patch("dashboard.views.analyze_new_transcripts", return_value=None),
        ):
            response = self.client.post(
                reverse("dashboard:approve-proposed-update", args=[proposal.id]),
                {"proposed_value": " Done "},
                follow=True,
            )

        self.assertEqual(response.status_code, 200)
        approve_update.assert_called_once_with(proposal.id, " Done ")
        self.assertContains(response, "Applied ALT-101 update to Linear.")

    def test_approve_comment_proposal_endpoint_reports_comment_added(self):
        proposal = _proposed_update(update_type="comment", proposed_value="Please add this note.")
        proposal.status = "Applied"

        with (
            patch("dashboard.views.approve_proposed_update", return_value=proposal) as approve_update,
            patch("dashboard.views.refresh_issue_cache"),
            patch("dashboard.views.analyze_new_transcripts", return_value=None),
        ):
            response = self.client.post(reverse("dashboard:approve-proposed-update", args=[proposal.id]), follow=True)

        self.assertEqual(response.status_code, 200)
        approve_update.assert_called_once_with(proposal.id, None)
        self.assertContains(response, "Added comment to ALT-101 in Linear.")

    def test_approve_description_proposal_endpoint_reports_description_rewritten(self):
        proposal = _proposed_update(update_type="description update", proposed_value="Mention ABC ownership.")
        proposal.status = "Applied"

        with (
            patch("dashboard.views.approve_proposed_update", return_value=proposal) as approve_update,
            patch("dashboard.views.refresh_issue_cache"),
            patch("dashboard.views.analyze_new_transcripts", return_value=None),
        ):
            response = self.client.post(reverse("dashboard:approve-proposed-update", args=[proposal.id]), follow=True)

        self.assertEqual(response.status_code, 200)
        approve_update.assert_called_once_with(proposal.id, None)
        self.assertContains(response, "Rewrote description for ALT-101 in Linear.")

    def test_reject_proposed_update_endpoint_marks_rejected(self):
        proposal = _proposed_update()

        with (
            patch("dashboard.views.refresh_issue_cache"),
            patch("dashboard.views.analyze_new_transcripts", return_value=None),
        ):
            response = self.client.post(reverse("dashboard:reject-proposed-update", args=[proposal.id]), follow=True)

        proposal.refresh_from_db()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(proposal.status, "Rejected")
        self.assertContains(response, "Rejected ALT-101 proposed update.")

    def test_clear_proposed_updates_deletes_persisted_proposals(self):
        _proposed_update()

        with TemporaryDirectory() as temp_dir:
            with (
                patch("dashboard.views.TEMP_RECORDINGS_DIR", Path(temp_dir)),
                patch("dashboard.views.get_successful_transcripts", return_value=[]),
                patch("dashboard.views.get_failed_transcripts", return_value=[]),
                patch("dashboard.views.refresh_issue_cache"),
                patch("dashboard.views.get_cached_issue_references", return_value=[]),
                patch("dashboard.views.analyze_new_transcripts", return_value=None),
            ):
                initial_response = self.client.get(reverse("dashboard:home"))
                clear_response = self.client.post(reverse("dashboard:clear-proposed-updates"), follow=True)

        self.assertContains(initial_response, "Status update")
        self.assertEqual(clear_response.status_code, 200)
        self.assertContains(clear_response, "Proposed issue updates cleared: 1 stored item(s) deleted.")
        self.assertNotContains(clear_response, "Status update")
        self.assertEqual(ProposedIssueUpdate.objects.count(), 0)

    def test_analysis_failure_appears_in_backend_feedback(self):
        _analysis_run(status="failed", error="LM Studio is offline")

        with TemporaryDirectory() as temp_dir:
            with (
                patch("dashboard.views.TEMP_RECORDINGS_DIR", Path(temp_dir)),
                patch("dashboard.views.get_successful_transcripts", return_value=[]),
                patch("dashboard.views.get_failed_transcripts", return_value=[]),
                patch("dashboard.views.refresh_issue_cache"),
                patch("dashboard.views.get_cached_issue_references", return_value=[]),
                patch("dashboard.views.analyze_new_transcripts", return_value=None),
            ):
                response = self.client.get(reverse("dashboard:home"))

        self.assertContains(response, "Transcript analysis failed")
        self.assertContains(response, "LM Studio is offline")

    def test_analysis_failure_reappears_in_backend_feedback_after_clear(self):
        failed_analysis = SimpleNamespace(status="failed", error="Connection error.")
        failed_run = {
            "provider": "lm_studio",
            "model": "google/gemma-4-e4b",
            "error": "Connection error.",
            "created_at": "2026-06-25T10:15:00",
        }

        with TemporaryDirectory() as temp_dir:
            with (
                patch("dashboard.views.TEMP_RECORDINGS_DIR", Path(temp_dir)),
                patch("dashboard.views.get_successful_transcripts", return_value=[]),
                patch("dashboard.views.get_failed_transcripts", return_value=[]),
                patch("dashboard.views.refresh_issue_cache"),
                patch("dashboard.views.get_cached_issue_references", return_value=[]),
                patch("dashboard.views.analyze_new_transcripts", return_value=failed_analysis),
                patch("dashboard.views.get_failed_analysis_runs", return_value=[failed_run]),
            ):
                self.client.post(reverse("dashboard:clear-backend-feedback"), follow=True)
                response = self.client.get(reverse("dashboard:home"))

        self.assertContains(response, "Transcript analysis failed with lm_studio google/gemma-4-e4b: Connection error.")
        self.assertContains(response, "2026-06-25 10:15")
        self.assertNotContains(response, "Feedback has been cleared for this session.")

    def test_analysis_validation_failure_uses_user_friendly_backend_feedback(self):
        _analysis_run(
            status="failed",
            error="Proposed update validation failed; field(s) cannot be blank: rationale.",
        )

        with TemporaryDirectory() as temp_dir:
            with (
                patch("dashboard.views.TEMP_RECORDINGS_DIR", Path(temp_dir)),
                patch("dashboard.views.get_successful_transcripts", return_value=[]),
                patch("dashboard.views.get_failed_transcripts", return_value=[]),
                patch("dashboard.views.refresh_issue_cache"),
                patch("dashboard.views.get_cached_issue_references", return_value=[]),
                patch("dashboard.views.analyze_new_transcripts", return_value=None),
            ):
                response = self.client.get(reverse("dashboard:home"))

        self.assertContains(response, "The LLM returned a response ALT-PM could not convert")
        self.assertContains(response, "blank proposal fields: rationale")
        self.assertNotContains(response, "field(s) cannot be blank")

    def test_analysis_validation_failure_summarizes_missing_and_non_text_fields(self):
        _analysis_run(
            status="failed",
            error=(
                "Proposed update validation failed; "
                "missing required field(s): rationale; "
                "field(s) must be strings: confidence."
            ),
        )

        with TemporaryDirectory() as temp_dir:
            with (
                patch("dashboard.views.TEMP_RECORDINGS_DIR", Path(temp_dir)),
                patch("dashboard.views.get_successful_transcripts", return_value=[]),
                patch("dashboard.views.get_failed_transcripts", return_value=[]),
                patch("dashboard.views.refresh_issue_cache"),
                patch("dashboard.views.get_cached_issue_references", return_value=[]),
                patch("dashboard.views.analyze_new_transcripts", return_value=None),
            ):
                response = self.client.get(reverse("dashboard:home"))

        self.assertContains(response, "missing proposal fields: rationale")
        self.assertContains(response, "non-text proposal fields: confidence")
        self.assertNotContains(response, "field(s) must be strings")
