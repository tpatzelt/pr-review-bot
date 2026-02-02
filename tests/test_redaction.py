"""Tests for redaction module."""

from __future__ import annotations

import pytest
from pydantic import SecretStr

from pr_review_bot.redaction import (
    create_secret_filter,
    detect_secrets,
    is_likely_secret,
    mask_secret,
    redact_from_dict,
    redact_secrets,
    redact_secrets_simple,
)


class TestDetectSecrets:
    """Tests for detect_secrets function."""

    def test_detect_aws_access_key(self):
        text = "AWS_ACCESS_KEY=AKIAIOSFODNN7EXAMPLE"
        matches = detect_secrets(text)

        assert len(matches) >= 1
        assert any("AWS" in m.secret_type for m in matches)

    def test_detect_github_token(self):
        text = "token = ghp_abc123def456ghi789jkl012mno345pqr678"
        matches = detect_secrets(text)

        assert len(matches) >= 1
        assert any("GitHub" in m.secret_type for m in matches)

    def test_detect_github_oauth_token(self):
        text = "oauth_token = gho_abc123def456ghi789jkl012mno345pqr678"
        matches = detect_secrets(text)

        assert len(matches) >= 1

    def test_detect_private_key(self):
        text = "-----BEGIN RSA PRIVATE KEY-----\nMIIEowIBAAKCA...\n-----END RSA PRIVATE KEY-----"
        matches = detect_secrets(text)

        assert len(matches) >= 1
        assert any("Private Key" in m.secret_type for m in matches)

    def test_detect_jwt_token(self):
        text = "token = eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIiwibmFtZSI6IkpvaG4gRG9lIiwiaWF0IjoxNTE2MjM5MDIyfQ.SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c"
        matches = detect_secrets(text)

        assert len(matches) >= 1
        assert any("JWT" in m.secret_type for m in matches)

    def test_detect_database_url(self):
        text = "DATABASE_URL=postgres://user:password@localhost:5432/dbname"
        matches = detect_secrets(text)

        assert len(matches) >= 1
        assert any("Database" in m.secret_type for m in matches)

    def test_detect_slack_token(self):
        text = "SLACK_TOKEN=xoxb-123456789012-1234567890123-abcdefghijklmnop"
        matches = detect_secrets(text)

        assert len(matches) >= 1
        assert any("Slack" in m.secret_type for m in matches)

    def test_detect_stripe_key(self):
        text = "STRIPE_KEY=sk_live_abc123def456ghi789jkl012"
        matches = detect_secrets(text)

        assert len(matches) >= 1
        assert any("Stripe" in m.secret_type for m in matches)

    def test_detect_generic_api_key(self):
        text = 'api_key = "abc123def456ghi789jkl012mno345"'
        matches = detect_secrets(text)

        assert len(matches) >= 1

    def test_no_false_positives_on_normal_text(self):
        text = "This is a normal text without any secrets."
        matches = detect_secrets(text)

        assert len(matches) == 0

    def test_detect_multiple_secrets(self):
        text = """
        AWS_KEY=AKIAIOSFODNN7EXAMPLE
        GITHUB_TOKEN=ghp_abc123def456ghi789jkl012mno345pqr678
        """
        matches = detect_secrets(text)

        assert len(matches) >= 2


class TestRedactSecrets:
    """Tests for redact_secrets function."""

    def test_redact_single_secret(self):
        text = "token = ghp_abc123def456ghi789jkl012mno345pqr678"
        result, matches = redact_secrets(text)

        assert "ghp_abc" not in result
        assert "[GITHUB_TOKEN_REDACTED]" in result
        assert len(matches) >= 1

    def test_redact_multiple_secrets(self):
        text = """
        GITHUB_TOKEN=ghp_abc123def456ghi789jkl012mno345pqr678
        DATABASE_URL=postgres://user:pass@host:5432/db
        """
        result, matches = redact_secrets(text)

        assert "ghp_abc" not in result
        assert "postgres://" not in result
        assert len(matches) >= 2

    def test_redact_preserves_structure(self):
        text = "The token is: ghp_abc123def456ghi789jkl012mno345pqr678 for auth."
        result, _ = redact_secrets(text)

        assert "The token is:" in result
        assert "for auth." in result

    def test_redact_empty_string(self):
        result, matches = redact_secrets("")

        assert result == ""
        assert len(matches) == 0

    def test_redact_no_secrets(self):
        text = "Just regular text without any secrets."
        result, matches = redact_secrets(text)

        assert result == text
        assert len(matches) == 0


class TestRedactSecretsSimple:
    """Tests for redact_secrets_simple function."""

    def test_simple_redaction(self):
        text = "token = ghp_abc123def456ghi789jkl012mno345pqr678"
        result = redact_secrets_simple(text)

        assert "ghp_abc" not in result

    def test_returns_string(self):
        result = redact_secrets_simple("test")
        assert isinstance(result, str)


class TestMaskSecret:
    """Tests for mask_secret function."""

    def test_mask_long_secret(self):
        result = mask_secret("ghp_abc123def456ghi789")

        assert isinstance(result, SecretStr)
        assert result.get_secret_value() == "ghp_****************"
        assert len(result.get_secret_value()) == len("ghp_abc123def456ghi789")

    def test_mask_short_secret(self):
        result = mask_secret("abc")

        assert result.get_secret_value() == "***"

    def test_mask_empty_string(self):
        result = mask_secret("")

        assert result.get_secret_value() == ""

    def test_mask_custom_visible_chars(self):
        result = mask_secret("secretvalue", visible_chars=6)

        assert result.get_secret_value().startswith("secret")
        assert result.get_secret_value() == "secret*****"


class TestIsLikelySecret:
    """Tests for is_likely_secret function."""

    def test_detects_password_keyword(self):
        assert is_likely_secret("password=secret123") is True

    def test_detects_token_keyword(self):
        assert is_likely_secret("api_token=xyz") is True

    def test_detects_github_token_pattern(self):
        assert is_likely_secret("ghp_abc123") is True

    def test_detects_stripe_pattern(self):
        assert is_likely_secret("sk_live_abc") is True

    def test_detects_private_key(self):
        assert is_likely_secret("-----BEGIN RSA PRIVATE KEY-----") is True

    def test_normal_text_returns_false(self):
        assert is_likely_secret("Hello, this is normal text.") is False


class TestCreateSecretFilter:
    """Tests for create_secret_filter function."""

    def test_default_filter(self):
        filter_func = create_secret_filter()
        text = "token = ghp_abc123def456ghi789jkl012mno345pqr678"
        result = filter_func(text)

        assert "ghp_abc" not in result

    def test_custom_pattern(self):
        custom_patterns = [
            ("Custom Secret", r"CUSTOM_[A-Z0-9]{10}", "CUSTOM_REDACTED"),
        ]
        filter_func = create_secret_filter(additional_patterns=custom_patterns)

        text = "secret = CUSTOM_ABC1234567"
        result = filter_func(text)

        assert "CUSTOM_ABC" not in result
        assert "[CUSTOM_REDACTED]" in result


class TestRedactFromDict:
    """Tests for redact_from_dict function."""

    def test_redact_simple_dict(self):
        data = {
            "username": "john",
            "password": "secret123",
            "token": "abc123xyz",
        }
        result = redact_from_dict(data)

        assert result["username"] == "john"
        assert isinstance(result["password"], SecretStr)
        assert isinstance(result["token"], SecretStr)
        assert result["password"].get_secret_value() == "secr*****"
        assert result["token"].get_secret_value() == "abc1*****"

    def test_redact_nested_dict(self):
        data = {
            "config": {
                "api_key": "secret_key_here",
                "host": "localhost",
            }
        }
        result = redact_from_dict(data)

        assert isinstance(result["config"]["api_key"], SecretStr)
        assert "secret_key" not in result["config"]["api_key"].get_secret_value()
        assert result["config"]["host"] == "localhost"

    def test_redact_list_values(self):
        data = {
            "tokens": ["token1", "token2"],
            "passwords": [{"pass": "secret"}],
        }
        result = redact_from_dict(data)

        assert isinstance(result["tokens"], list)
        assert isinstance(result["passwords"], list)

    def test_redact_preserves_non_sensitive(self):
        data = {
            "name": "Test",
            "count": 42,
            "enabled": True,
        }
        result = redact_from_dict(data)

        assert result == data

    def test_redact_custom_keys(self):
        data = {
            "custom_secret": "mysecret",
            "normal": "value",
        }
        result = redact_from_dict(data, keys_to_redact={"custom_secret"})

        assert isinstance(result["custom_secret"], SecretStr)
        assert result["custom_secret"].get_secret_value() == "myse****"
        assert result["normal"] == "value"


class TestEdgeCases:
    """Tests for edge cases and boundary conditions."""

    def test_overlapping_patterns(self):
        # JWT contains base64 which might match other patterns
        text = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U"
        matches = detect_secrets(text)

        # Should detect JWT, not multiple overlapping matches
        assert len(matches) == 1
        assert "JWT" in matches[0].secret_type

    def test_unicode_text(self):
        text = "密码=ghp_abc123def456ghi789jkl012mno345pqr678"
        result = redact_secrets_simple(text)

        assert "ghp_abc" not in result
        assert "密码=" in result

    def test_very_long_text(self):
        text = "a" * 10000 + "ghp_abc123def456ghi789jkl012mno345pqr678" + "b" * 10000
        result = redact_secrets_simple(text)

        assert "ghp_abc" not in result
        assert len(result) > 20000

    def test_special_characters(self):
        text = 'token = "ghp_abc123def456ghi789jkl012mno345pqr678"'
        result = redact_secrets_simple(text)

        assert "ghp_abc" not in result
