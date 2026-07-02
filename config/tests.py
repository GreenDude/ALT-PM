import os
from unittest import TestCase
from unittest.mock import patch

import config.settings as project_settings


class OidcSettingsTests(TestCase):
    def test_discovery_url_is_joined_from_issuer(self):
        self.assertEqual(
            project_settings._discovery_url_for_issuer("https://identity.example.com/"),
            "https://identity.example.com/.well-known/openid-configuration",
        )

    def test_discovery_url_requires_absolute_issuer(self):
        with self.assertRaisesRegex(project_settings.ConfigurationError, "absolute URL"):
            project_settings._discovery_url_for_issuer("identity.example.com")

    def test_discovery_url_requires_non_empty_issuer(self):
        with self.assertRaisesRegex(project_settings.ConfigurationError, "absolute URL"):
            project_settings._discovery_url_for_issuer("")

    def test_oidc_discovery_url_uses_environment_value(self):
        with (
            patch.dict(os.environ, {"OIDC_DISCOVERY_URL": "https://identity.example.com/discovery"}, clear=True),
            patch.object(project_settings, "DEBUG", False),
            self.assertLogs("config.settings", level="INFO") as logs,
        ):
            discovery_url, source = project_settings._oidc_discovery_url("https://identity.example.com")

        self.assertEqual(discovery_url, "https://identity.example.com/discovery")
        self.assertEqual(source, "environment")
        self.assertIn("from OIDC_DISCOVERY_URL", logs.output[0])

    def test_oidc_discovery_url_derives_from_issuer_when_debug_is_true(self):
        with (
            patch.dict(os.environ, {}, clear=True),
            patch.object(project_settings, "DEBUG", True),
            self.assertLogs("config.settings", level="INFO") as logs,
        ):
            discovery_url, source = project_settings._oidc_discovery_url("https://identity.example.com/")

        self.assertEqual(discovery_url, "https://identity.example.com/.well-known/openid-configuration")
        self.assertEqual(source, "issuer")
        self.assertIn("derived from OIDC_ISSUER", logs.output[0])

    def test_oidc_discovery_url_rejects_invalid_issuer_when_deriving(self):
        with (
            patch.dict(os.environ, {}, clear=True),
            patch.object(project_settings, "DEBUG", True),
            self.assertRaisesRegex(project_settings.ConfigurationError, "absolute URL"),
        ):
            project_settings._oidc_discovery_url("identity.example.com")

    def test_oidc_discovery_url_requires_env_when_debug_is_false(self):
        with (
            patch.dict(os.environ, {}, clear=True),
            patch.object(project_settings, "DEBUG", False),
            self.assertRaisesRegex(project_settings.ConfigurationError, "OIDC_DISCOVERY_URL must be configured"),
        ):
            project_settings._oidc_discovery_url("https://identity.example.com")

    def test_oidc_discovery_url_treats_blank_env_as_missing_when_debug_is_false(self):
        with (
            patch.dict(os.environ, {"OIDC_DISCOVERY_URL": "   "}, clear=True),
            patch.object(project_settings, "DEBUG", False),
            self.assertRaisesRegex(project_settings.ConfigurationError, "OIDC_DISCOVERY_URL must be configured"),
        ):
            project_settings._oidc_discovery_url("https://identity.example.com")

    def test_oidc_env_vars_are_required_when_debug_is_false(self):
        with (
            patch.dict(os.environ, {}, clear=True),
            patch.object(project_settings, "DEBUG", False),
            self.assertRaisesRegex(project_settings.ConfigurationError, "OIDC_ISSUER must be configured"),
        ):
            project_settings._required_setting("OIDC_ISSUER", "http://localhost:8900")

    def test_oidc_env_vars_treat_blank_values_as_missing_when_debug_is_false(self):
        with (
            patch.dict(os.environ, {"OIDC_ISSUER": "   "}, clear=True),
            patch.object(project_settings, "DEBUG", False),
            self.assertRaisesRegex(project_settings.ConfigurationError, "OIDC_ISSUER must be configured"),
        ):
            project_settings._required_setting("OIDC_ISSUER", "http://localhost:8900")

    def test_required_setting_uses_default_only_when_debug_is_true(self):
        with (
            patch.dict(os.environ, {}, clear=True),
            patch.object(project_settings, "DEBUG", True),
        ):
            self.assertEqual(project_settings._required_setting("OIDC_ISSUER", "http://localhost:8900"), "http://localhost:8900")

    def test_required_setting_uses_environment_value_when_debug_is_false(self):
        with (
            patch.dict(os.environ, {"OIDC_ISSUER": "https://identity.example.com"}, clear=True),
            patch.object(project_settings, "DEBUG", False),
        ):
            self.assertEqual(project_settings._required_setting("OIDC_ISSUER", "http://localhost:8900"), "https://identity.example.com")
