"""Tests for production security validator."""

import base64
import random
import secrets
from typing import cast
from unittest.mock import Mock

import pytest

from src.infrastructure.config.base import CoreSettings
from src.infrastructure.config.settings import EnvironmentOption, Settings
from src.infrastructure.security.production_validator import (
    ProductionSecurityError,
    ProductionSecurityValidator,
    validate_production_security,
)
from src.infrastructure.security.secret_key import is_weak_secret_key


class TestProductionSecurityValidator:
    """Test the production security validator."""

    def create_mock_settings(self, **overrides):
        """Create mock settings with defaults and overrides."""
        defaults = {
            "ENVIRONMENT": EnvironmentOption.PRODUCTION,
            "SECRET_KEY": "xF9mWqP3nL7vBfKsRt8HjZ2CyE5QaM6NuV4DgX1SpY7LwB9KzT3RhI0UoJ5PcA2MvS8",
            "POSTGRES_PASSWORD": "secure_db_password",
            "DATABASE_URL_OVERRIDE": None,
            "REDIS_PASSWORD": "secure_redis_password",
            "CACHE_BACKEND": "memcached",
            "RATE_LIMITER_ENABLED": False,
            "RATE_LIMITER_BACKEND": "redis",
            "SESSION_BACKEND": "redis",
            "CORS_ENABLED": True,
            "CORS_ORIGINS": "https://example.com",
            "CORS_ALLOW_CREDENTIALS": False,
            "DEBUG": False,
            "ENABLE_DOCS_IN_PRODUCTION": False,
            "SESSION_SECURE_COOKIES": True,
            "SESSION_TIMEOUT_MINUTES": 30,
            "CSRF_ENABLED": True,
            "CREATE_TABLES_ON_STARTUP": False,
            "EMAIL_BACKEND": "smtp",
            "FRONTEND_URL": "https://app.example.com",
            "ADMIN_ENABLED": True,
            "ADMIN_USERNAME": "secure_admin_user",
            "ADMIN_PASSWORD": "very_secure_admin_password_123",
            "PRODUCTION_SECURITY_VALIDATION_ENABLED": True,
            # Redis settings
            "CACHE_REDIS_HOST": "localhost",
            "CACHE_REDIS_PORT": 6379,
            "CACHE_REDIS_DB": 0,
            "CACHE_REDIS_PASSWORD": None,
            "SESSION_REDIS_URL": "redis://localhost:6379/2",
            "RATE_LIMITER_REDIS_HOST": "localhost",
            "RATE_LIMITER_REDIS_PORT": 6379,
            "RATE_LIMITER_REDIS_DB": 1,
            "RATE_LIMITER_REDIS_PASSWORD": None,
            "CACHE_REDIS_SSL": False,
            "RATE_LIMITER_REDIS_SSL": False,
            "TASKIQ_BROKER_TYPE": "rabbitmq",
            "TASKIQ_RABBITMQ_USER": "queue",
            "TASKIQ_RABBITMQ_PASSWORD": "a-real-password",
            "TASKIQ_REDIS_HOST": "localhost",
            "TASKIQ_REDIS_PORT": 6379,
            "TASKIQ_REDIS_DB": 3,
            "TASKIQ_REDIS_PASSWORD": "secure_redis_password",
            "TASKIQ_REDIS_SSL": False,
        }
        defaults.update(overrides)

        # Create a mock settings object
        settings = Mock(spec=Settings)
        for key, value in defaults.items():
            setattr(settings, key, value)

        # Mock the property methods
        def get_cors_origins_list():
            origins = getattr(settings, "CORS_ORIGINS", "*")
            if not origins:
                return ["*"]
            return [x.strip() for x in origins.split(",") if x.strip()]

        # Add property methods
        settings.CORS_ORIGINS_LIST = get_cors_origins_list()

        return settings

    def test_non_production_environment_skips_validation(self):
        """Test that non-production environments skip validation."""
        settings = self.create_mock_settings(ENVIRONMENT=EnvironmentOption.DEVELOPMENT)
        validator = ProductionSecurityValidator(settings)

        # Should not raise any exceptions
        validator.validate_production_security()

    def test_secure_production_config_passes(self):
        """Test that a secure production configuration passes all checks."""
        settings = self.create_mock_settings()
        validator = ProductionSecurityValidator(settings)

        # Should not raise any exceptions
        validator.validate_production_security()

    def test_insecure_secret_key_raises_error(self):
        """Test that insecure SECRET_KEY raises critical error."""
        test_cases = [
            "insecure-secret-key-change-this",
            "change-me",
            "secret",
            "password",
            "123456",
            "short",  # Too short
            "",  # Empty
            "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",  # Repeated chars
            "abcd1234qwerty",  # Predictable patterns
            "my-company-api-signing-key-for-prod",  # Written by hand
            "0123456789abcdef" * 2,  # One block, twice
        ]

        for insecure_key in test_cases:
            settings = self.create_mock_settings(SECRET_KEY=insecure_key)
            validator = ProductionSecurityValidator(settings)

            with pytest.raises(ProductionSecurityError) as exc_info:
                validator.validate_production_security()

            assert "SECRET_KEY" in str(exc_info.value)
            assert "insecure" in str(exc_info.value).lower()

    def test_admin_disabled_does_not_check_credentials(self):
        """Test that disabled admin doesn't trigger credential checks."""
        settings = self.create_mock_settings(ADMIN_ENABLED=False, ADMIN_USERNAME="admin", ADMIN_PASSWORD="weak")
        validator = ProductionSecurityValidator(settings)

        # Should not raise any exceptions for admin credentials
        validator.validate_production_security()

    def test_default_database_password_raises_error(self):
        """Test that default database password raises critical error."""
        settings = self.create_mock_settings(POSTGRES_PASSWORD="postgres")
        validator = ProductionSecurityValidator(settings)

        with pytest.raises(ProductionSecurityError) as exc_info:
            validator.validate_production_security()

        assert "Database" in str(exc_info.value)
        assert "default credentials" in str(exc_info.value)

    def test_empty_database_password_raises_error(self):
        """Test that empty database password raises critical error."""
        settings = self.create_mock_settings(POSTGRES_PASSWORD="")
        validator = ProductionSecurityValidator(settings)

        with pytest.raises(ProductionSecurityError) as exc_info:
            validator.validate_production_security()

        assert "Database password is empty" in str(exc_info.value)

    def test_database_url_password_overrides_postgres_password(self):
        """Test that credentials in DATABASE_URL are what gets validated.

        A managed provider (Neon, RDS, Cloud SQL) carries its credentials in
        DATABASE_URL while POSTGRES_PASSWORD keeps its default — that must not
        be reported as insecure.
        """
        settings = self.create_mock_settings(
            POSTGRES_PASSWORD="postgres",
            DATABASE_URL_OVERRIDE="postgresql+asyncpg://db_user:not_a_real_password@db.example.com:5432/app?ssl=require",
        )
        validator = ProductionSecurityValidator(settings)

        validator.validate_production_security()

    def test_default_password_in_database_url_raises_error(self):
        """Test that a default password inside DATABASE_URL is still caught."""
        settings = self.create_mock_settings(
            POSTGRES_PASSWORD="secure_db_password",
            DATABASE_URL_OVERRIDE="postgresql+asyncpg://postgres:postgres@db.example.com:5432/app",
        )
        validator = ProductionSecurityValidator(settings)

        with pytest.raises(ProductionSecurityError) as exc_info:
            validator.validate_production_security()

        assert "default credentials" in str(exc_info.value)

    def test_percent_encoded_password_in_database_url_is_decoded(self):
        """Test that a percent-encoded default password is decoded before checking."""
        settings = self.create_mock_settings(
            DATABASE_URL_OVERRIDE="postgresql+asyncpg://postgres:postgre%73@db.example.com:5432/app",
        )
        validator = ProductionSecurityValidator(settings)

        with pytest.raises(ProductionSecurityError) as exc_info:
            validator.validate_production_security()

        assert "default credentials" in str(exc_info.value)

    def test_database_url_without_password_warns_instead_of_failing(self, caplog):
        """Test that a passwordless DATABASE_URL warns but still starts.

        Authentication may be handled outside the connection string (IAM,
        client certificates, a trusted socket), which cannot be verified here.
        """
        settings = self.create_mock_settings(
            POSTGRES_PASSWORD="postgres",
            DATABASE_URL_OVERRIDE="postgresql+asyncpg://app_user@db.example.com:5432/app",
        )
        validator = ProductionSecurityValidator(settings)

        validator.validate_production_security()

        warning_logs = [record for record in caplog.records if record.levelname == "WARNING"]
        password_warnings = [log for log in warning_logs if "DATABASE_URL is set but contains no password" in log.message]
        assert len(password_warnings) > 0

    @pytest.mark.parametrize(
        "frontend_url", ["", "   ", "http://localhost:3000", "http://127.0.0.1:3000", "http://0.0.0.0", "http://[::1]"]
    )
    def test_a_frontend_url_nobody_can_open_raises_error(self, frontend_url: str):
        """Every recovery link is built from it, so a local one makes all of them dead."""
        settings = self.create_mock_settings(FRONTEND_URL=frontend_url)
        validator = ProductionSecurityValidator(settings)

        with pytest.raises(ProductionSecurityError, match="FRONTEND_URL"):
            validator.validate_production_security()

    def test_the_console_email_backend_raises_error(self):
        """It logs every message in full, which would put working reset links in the logs."""
        settings = self.create_mock_settings(EMAIL_BACKEND="console")
        validator = ProductionSecurityValidator(settings)

        with pytest.raises(ProductionSecurityError, match="EMAIL_BACKEND"):
            validator.validate_production_security()

    def test_creating_tables_on_startup_raises_error(self):
        """A boot that runs create_all can change the live schema behind Alembic's back."""
        settings = self.create_mock_settings(CREATE_TABLES_ON_STARTUP=True)
        validator = ProductionSecurityValidator(settings)

        with pytest.raises(ProductionSecurityError, match="CREATE_TABLES_ON_STARTUP"):
            validator.validate_production_security()

    def test_multiple_critical_errors_combined(self):
        """Test that multiple critical errors are combined in one message."""
        settings = self.create_mock_settings(SECRET_KEY="insecure", POSTGRES_PASSWORD="postgres")
        validator = ProductionSecurityValidator(settings)

        with pytest.raises(ProductionSecurityError) as exc_info:
            validator.validate_production_security()

        error_msg = str(exc_info.value)
        assert "SECRET_KEY" in error_msg
        assert "Database" in error_msg

    def test_redis_without_password_logs_warning(self, caplog):
        """Test that Redis without password logs warning."""
        settings = self.create_mock_settings(CACHE_BACKEND="redis", CACHE_REDIS_PASSWORD=None)
        validator = ProductionSecurityValidator(settings)

        validator.validate_production_security()

        # Check that warnings were logged
        warning_logs = [record for record in caplog.records if record.levelname == "WARNING"]
        assert len(warning_logs) > 0

        # Check that Redis password warnings are present
        redis_warnings = [log for log in warning_logs if "Redis instance" in log.message and "no password" in log.message]
        assert len(redis_warnings) > 0

    def test_shared_redis_instance_logs_warning(self, caplog):
        """Test that shared Redis instances log warning."""
        settings = self.create_mock_settings(
            CACHE_BACKEND="redis",
            RATE_LIMITER_ENABLED=True,
            RATE_LIMITER_BACKEND="redis",
            # Both using same Redis instance
            CACHE_REDIS_HOST="localhost",
            CACHE_REDIS_PORT=6379,
            CACHE_REDIS_DB=0,
            RATE_LIMITER_REDIS_HOST="localhost",
            RATE_LIMITER_REDIS_PORT=6379,
            RATE_LIMITER_REDIS_DB=0,  # Same DB to test shared instance warning
        )
        validator = ProductionSecurityValidator(settings)

        validator.validate_production_security()

        # Check for shared instance warning
        warning_logs = [record for record in caplog.records if record.levelname == "WARNING"]
        shared_warnings = [log for log in warning_logs if "sharing the same Redis instance" in log.message]
        assert len(shared_warnings) > 0

    def test_sessions_on_own_redis_db_do_not_warn_about_sharing(self, caplog):
        """Sessions on their own Redis DB are not reported as sharing the cache database."""
        settings = self.create_mock_settings(
            CACHE_BACKEND="redis", CACHE_REDIS_DB=0, SESSION_REDIS_URL="redis://localhost:6379/2"
        )
        validator = ProductionSecurityValidator(settings)

        validator.validate_production_security()

        shared_warnings = [record for record in caplog.records if "sharing the same Redis instance" in record.message]
        assert shared_warnings == []

    @pytest.mark.parametrize(
        ("url", "db"),
        [
            ("redis://:pw@redis:6379/2", 2),
            ("redis://:pw@redis?db=3", 3),
            ("redis://:pw@redis:6379/2?db=3", 3),
            ("redis://:pw@redis/2?db=3&db=4", 3),
            ("redis://:pw@redis/2#fragment", 2),
            ("redis://:pw@redis", 0),
        ],
    )
    def test_a_session_url_s_database_is_the_one_the_client_connects_to(self, url: str, db: int):
        """The client takes ``?db=`` over the path and ignores a fragment, so the sharing check does too."""
        settings = self.create_mock_settings(SESSION_REDIS_URL=url)

        (sessions,) = [
            c for c in ProductionSecurityValidator(settings)._get_redis_configurations() if c["service"] == "sessions"
        ]

        assert sessions["db"] == db

    def test_sessions_on_the_cache_s_database_by_query_share_it(self):
        settings = self.create_mock_settings(
            CACHE_BACKEND="redis", CACHE_REDIS_DB=3, SESSION_REDIS_URL="redis://:pw@localhost?db=3"
        )

        assert any("sharing the same Redis instance" in w for w in ProductionSecurityValidator(settings)._collect_warnings())

    def test_sessions_sharing_cache_redis_db_logs_warning(self, caplog):
        """A session URL pointing at the cache database is reported as sharing."""
        settings = self.create_mock_settings(
            CACHE_BACKEND="redis", CACHE_REDIS_DB=0, SESSION_REDIS_URL="redis://localhost:6379/0"
        )
        validator = ProductionSecurityValidator(settings)

        validator.validate_production_security()

        shared_warnings = [record for record in caplog.records if "sharing the same Redis instance" in record.message]
        assert len(shared_warnings) == 1
        assert "cache, sessions" in shared_warnings[0].message

    def test_sessions_on_separate_redis_host_do_not_warn_about_sharing(self, caplog):
        """Same DB number on a different session Redis host is a different instance, not sharing."""
        settings = self.create_mock_settings(
            CACHE_BACKEND="redis", CACHE_REDIS_DB=0, SESSION_REDIS_URL="redis://sessions-redis:6379/0"
        )
        validator = ProductionSecurityValidator(settings)

        validator.validate_production_security()

        shared_warnings = [record for record in caplog.records if "sharing the same Redis instance" in record.message]
        assert shared_warnings == []

    @pytest.mark.parametrize("backend", ["memory", "database"])
    def test_a_limiter_off_redis_is_not_reported_as_a_redis_connection(self, backend: str):
        """A limiter counting in the process or in the database opens no Redis to check."""
        settings = self.create_mock_settings(
            RATE_LIMITER_ENABLED=True, RATE_LIMITER_BACKEND=backend, SESSION_BACKEND="memory", SESSION_REDIS_URL=""
        )
        validator = ProductionSecurityValidator(settings)

        assert validator._get_redis_configurations() == []

    def test_session_redis_url_with_tls_and_password_passes_redis_checks(self, caplog):
        """A rediss:// session URL with credentials satisfies the password and TLS checks.

        The limiter counts in the database here, so the only Redis to report is the one the
        sessions name.
        """
        settings = self.create_mock_settings(
            SESSION_REDIS_URL="rediss://default:p%40ss@sessions.example.com:6380/0", RATE_LIMITER_BACKEND="database"
        )
        validator = ProductionSecurityValidator(settings)

        assert validator._get_redis_configurations() == [
            {
                "service": "sessions",
                "host": "sessions.example.com",
                "port": 6380,
                "db": 0,
                "password": "p@ss",
                "ssl": True,
            }
        ]

        validator.validate_production_security()

        session_warnings = [record for record in caplog.records if "Redis instance for sessions" in record.message]
        assert session_warnings == []

    @pytest.mark.parametrize(("allow_credentials", "expect_note"), [(True, True), (False, False)])
    def test_cors_wildcard_raises_error(self, allow_credentials, expect_note):
        """Test that CORS_ORIGINS='*' is a critical error, noting credentials when they are allowed."""
        settings = self.create_mock_settings(CORS_ORIGINS="*", CORS_ALLOW_CREDENTIALS=allow_credentials)
        validator = ProductionSecurityValidator(settings)

        with pytest.raises(ProductionSecurityError) as exc_info:
            validator.validate_production_security()

        message = str(exc_info.value)
        assert "CORS_ORIGINS contains '*'" in message
        assert ("drops CORS_ALLOW_CREDENTIALS" in message) is expect_note

    def test_debug_enabled_logs_warning(self, caplog):
        """Test that debug mode enabled logs warning."""
        settings = self.create_mock_settings(DEBUG=True)
        validator = ProductionSecurityValidator(settings)

        validator.validate_production_security()

        # Check for debug warning
        warning_logs = [record for record in caplog.records if record.levelname == "WARNING"]
        debug_warnings = [log for log in warning_logs if "DEBUG mode" in log.message]
        assert len(debug_warnings) > 0

    def test_docs_enabled_logs_warning(self, caplog):
        """Test that docs enabled in production logs warning."""
        settings = self.create_mock_settings(ENABLE_DOCS_IN_PRODUCTION=True)
        validator = ProductionSecurityValidator(settings)

        validator.validate_production_security()

        # Check for docs warning
        warning_logs = [record for record in caplog.records if record.levelname == "WARNING"]
        docs_warnings = [log for log in warning_logs if "API documentation" in log.message]
        assert len(docs_warnings) > 0

    def test_insecure_session_config_logs_warning(self, caplog):
        """Test that insecure session configuration logs warnings."""
        settings = self.create_mock_settings(
            SESSION_SECURE_COOKIES=False,
            SESSION_TIMEOUT_MINUTES=180,  # 3 hours
            CSRF_ENABLED=False,
        )
        validator = ProductionSecurityValidator(settings)

        validator.validate_production_security()

        # Check for session warnings
        warning_logs = [record for record in caplog.records if record.levelname == "WARNING"]

        cookie_warnings = [log for log in warning_logs if "SESSION_SECURE_COOKIES" in log.message]
        timeout_warnings = [log for log in warning_logs if "Session timeout" in log.message]
        csrf_warnings = [log for log in warning_logs if "CSRF protection" in log.message]

        assert len(cookie_warnings) > 0
        assert len(timeout_warnings) > 0
        assert len(csrf_warnings) > 0

    def test_weak_admin_credentials_logs_warning(self, caplog):
        """Test that weak admin credentials log warnings."""
        settings = self.create_mock_settings(ADMIN_USERNAME="admin", ADMIN_PASSWORD="123456")
        validator = ProductionSecurityValidator(settings)

        validator.validate_production_security()

        # Check for admin credential warnings
        warning_logs = [record for record in caplog.records if record.levelname == "WARNING"]

        username_warnings = [log for log in warning_logs if "Admin username" in log.message and "predictable" in log.message]
        password_warnings = [log for log in warning_logs if "Admin password" in log.message]

        assert len(username_warnings) > 0
        assert len(password_warnings) > 0

    def test_convenience_function(self):
        """Test the convenience function validate_production_security."""
        settings = self.create_mock_settings(SECRET_KEY="insecure")

        with pytest.raises(ProductionSecurityError):
            validate_production_security(settings)

    def test_empty_admin_credentials_raises_error(self):
        """Test that an enabled admin interface without credentials is a critical issue."""
        settings = self.create_mock_settings(ADMIN_USERNAME="", ADMIN_PASSWORD="")
        validator = ProductionSecurityValidator(settings)

        with pytest.raises(ProductionSecurityError) as exc_info:
            validator.validate_production_security()

        assert "ADMIN_USERNAME" in str(exc_info.value)
        assert "ADMIN_PASSWORD" in str(exc_info.value)

    def test_redis_ssl_with_external_host(self, caplog):
        """Test that external Redis without SSL logs warning."""
        settings = self.create_mock_settings(
            CACHE_BACKEND="redis",
            CACHE_REDIS_HOST="redis.example.com",  # External host
        )
        validator = ProductionSecurityValidator(settings)

        validator.validate_production_security()

        # Check for SSL warnings
        warning_logs = [record for record in caplog.records if record.levelname == "WARNING"]
        ssl_warnings = [log for log in warning_logs if "not using SSL/TLS" in log.message]
        assert len(ssl_warnings) > 0

    def test_a_redis_on_the_ipv6_loopback_draws_no_tls_warning(self):
        """``::1`` is this machine, as ``127.0.0.1`` is, by host setting or by URL."""
        settings = self.create_mock_settings(
            CACHE_BACKEND="redis", CACHE_REDIS_HOST="::1", SESSION_REDIS_URL="redis://:secure_redis_password@[::1]:6379/2"
        )

        assert not [w for w in ProductionSecurityValidator(settings)._collect_warnings() if "not using SSL/TLS" in w]

    @pytest.mark.parametrize("service", ["CACHE", "RATE_LIMITER", "TASKIQ"])
    def test_the_compose_stack_s_own_redis_draws_no_tls_warning(self, service: str):
        """The generated stacks run Redis as the service ``redis``, plaintext on their own network by design."""
        settings = self.create_mock_settings(
            CACHE_BACKEND="redis",
            RATE_LIMITER_ENABLED=True,
            TASKIQ_BROKER_TYPE="redis",
            SESSION_REDIS_URL="redis://:secure_redis_password@redis:6379/2",
            **{f"{service}_REDIS_HOST": "redis", f"{service}_REDIS_PASSWORD": "secure_redis_password"},
        )

        assert not [w for w in ProductionSecurityValidator(settings)._collect_warnings() if "not using SSL/TLS" in w]

    def test_the_stack_s_redis_named_in_capitals_draws_no_tls_warning_either(self):
        settings = self.create_mock_settings(CACHE_BACKEND="redis", CACHE_REDIS_HOST="REDIS")

        assert not [w for w in ProductionSecurityValidator(settings)._collect_warnings() if "not using SSL/TLS" in w]

    def test_a_redis_on_a_host_that_only_starts_with_the_stack_s_name_still_draws_one(self):
        settings = self.create_mock_settings(CACHE_BACKEND="redis", CACHE_REDIS_HOST="redis.example.com")

        assert any("not using SSL/TLS" in w for w in ProductionSecurityValidator(settings)._collect_warnings())

    @pytest.mark.parametrize("service", ["CACHE", "RATE_LIMITER", "TASKIQ"])
    def test_an_external_redis_over_tls_draws_no_ssl_warning(self, service: str, caplog):
        """The setting each client connects with is the one the check reads."""
        settings = self.create_mock_settings(
            CACHE_BACKEND="redis",
            RATE_LIMITER_ENABLED=True,
            TASKIQ_BROKER_TYPE="redis",
            **{f"{service}_REDIS_HOST": "redis.example.com", f"{service}_REDIS_SSL": True},
        )

        assert not any(
            "not using SSL/TLS" in warning and service.lower() in warning
            for warning in ProductionSecurityValidator(settings)._collect_warnings()
        )

    def test_the_broker_redis_without_a_password_is_warned_about(self):
        """Anybody who reaches the broker's Redis can enqueue a task the worker runs."""
        settings = self.create_mock_settings(TASKIQ_BROKER_TYPE="redis", TASKIQ_REDIS_PASSWORD=None)

        assert any(
            "taskiq" in warning and "no password" in warning
            for warning in ProductionSecurityValidator(settings)._collect_warnings()
        )

    def test_an_external_broker_redis_without_tls_is_warned_about(self):
        settings = self.create_mock_settings(TASKIQ_BROKER_TYPE="redis", TASKIQ_REDIS_HOST="redis.example.com")

        assert any(
            "taskiq" in warning and "not using SSL/TLS" in warning
            for warning in ProductionSecurityValidator(settings)._collect_warnings()
        )

    def test_a_broker_redis_with_a_password_over_tls_draws_no_warning(self):
        settings = self.create_mock_settings(
            TASKIQ_BROKER_TYPE="redis", TASKIQ_REDIS_HOST="redis.example.com", TASKIQ_REDIS_SSL=True
        )

        assert not [warning for warning in ProductionSecurityValidator(settings)._collect_warnings() if "taskiq" in warning]

    def test_the_broker_redis_is_left_alone_on_rabbitmq(self):
        settings = self.create_mock_settings(
            TASKIQ_BROKER_TYPE="rabbitmq", TASKIQ_REDIS_HOST="redis.example.com", TASKIQ_REDIS_PASSWORD=None
        )

        assert not [warning for warning in ProductionSecurityValidator(settings)._collect_warnings() if "taskiq" in warning]

    def test_the_broker_sharing_the_cache_redis_db_is_warned_about(self):
        settings = self.create_mock_settings(CACHE_BACKEND="redis", CACHE_REDIS_DB=3, TASKIQ_BROKER_TYPE="redis")

        assert any(
            "sharing the same Redis instance" in warning and "taskiq" in warning
            for warning in ProductionSecurityValidator(settings)._collect_warnings()
        )

    def test_the_broker_on_another_port_of_the_cache_host_does_not_share_its_db(self):
        settings = self.create_mock_settings(
            CACHE_BACKEND="redis", CACHE_REDIS_DB=3, TASKIQ_BROKER_TYPE="redis", TASKIQ_REDIS_PORT=6380
        )

        assert not [
            warning
            for warning in ProductionSecurityValidator(settings)._collect_warnings()
            if "sharing the same Redis instance" in warning
        ]

    def test_localhost_redis_no_ssl_warning(self, caplog):
        """Test that localhost Redis without SSL doesn't log SSL warning."""
        settings = self.create_mock_settings(CACHE_BACKEND="redis", CACHE_REDIS_HOST="localhost")
        validator = ProductionSecurityValidator(settings)

        validator.validate_production_security()

        # Should not have SSL warnings for localhost
        warning_logs = [record for record in caplog.records if record.levelname == "WARNING"]
        ssl_warnings = [log for log in warning_logs if "not using SSL/TLS" in log.message]
        assert len(ssl_warnings) == 0


class TestWhatElseProductionRefuses:
    """A configuration that works on one machine and stops working on several."""

    def test_sessions_kept_in_the_process_are_refused(self):
        """Each worker would hold its own, so a session is signed in on one and unknown to the next."""
        validator = ProductionSecurityValidator(
            TestProductionSecurityValidator().create_mock_settings(SESSION_BACKEND="memory")
        )

        errors = validator._validate_critical_security()

        assert any("SESSION_BACKEND" in error for error in errors)

    @pytest.mark.parametrize("throttle", [True, False])
    def test_rate_limits_counted_in_the_process_are_refused(self, throttle: bool):
        """The backend is the switch, and the API throttle is not.

        The limiter that backend builds carries the login lockout, the account-change
        budgets and an API key's windows, so a project that never selected the ratelimit
        feature, or switched its throttle off, counts all of those per process just the
        same.
        """
        validator = ProductionSecurityValidator(
            TestProductionSecurityValidator().create_mock_settings(RATE_LIMITER_ENABLED=throttle, RATE_LIMITER_BACKEND="memory")
        )

        errors = validator._validate_critical_security()

        assert any("RATE_LIMITER_BACKEND" in error for error in errors)

    def test_the_brokers_guest_credentials_are_refused(self):
        """Anybody who reaches the broker could enqueue a task the worker runs."""
        validator = ProductionSecurityValidator(
            TestProductionSecurityValidator().create_mock_settings(
                TASKIQ_BROKER_TYPE="rabbitmq", TASKIQ_RABBITMQ_USER="guest", TASKIQ_RABBITMQ_PASSWORD="guest"
            )
        )

        errors = validator._validate_critical_security()

        assert any("TASKIQ_RABBITMQ" in error for error in errors)

    def test_the_brokers_own_credentials_are_accepted(self):
        """The control: it is the defaults that are refused, not the broker."""
        validator = ProductionSecurityValidator(
            TestProductionSecurityValidator().create_mock_settings(
                TASKIQ_BROKER_TYPE="rabbitmq", TASKIQ_RABBITMQ_USER="queue", TASKIQ_RABBITMQ_PASSWORD="a-real-password"
            )
        )

        assert not [error for error in validator._validate_critical_security() if "TASKIQ_RABBITMQ" in error]

    def test_the_guest_credentials_are_refused_only_where_rabbitmq_is_the_broker(self):
        """They are RabbitMQ's defaults, and a queue on redis never reaches a RabbitMQ at all."""
        validator = ProductionSecurityValidator(
            TestProductionSecurityValidator().create_mock_settings(
                TASKIQ_BROKER_TYPE="redis", TASKIQ_RABBITMQ_USER="guest", TASKIQ_RABBITMQ_PASSWORD="guest"
            )
        )

        assert not [error for error in validator._validate_critical_security() if "TASKIQ_RABBITMQ" in error]

    def test_a_frontend_url_served_over_plaintext_is_refused(self):
        """Every recovery link is built from it, so each one would travel in the clear."""
        validator = ProductionSecurityValidator(
            TestProductionSecurityValidator().create_mock_settings(FRONTEND_URL="http://app.example.com")
        )

        errors = validator._validate_critical_security()

        assert any("FRONTEND_URL" in error for error in errors)


@pytest.mark.parametrize(
    ("url", "plaintext"),
    [
        ("http://app.example.com", True),
        ("staging.internal", True),
        ("ftp://app.example.com", True),
        ("  http://app.example.com  ", True),
        ("https://app.example.com", False),
        ("HTTPS://app.example.com", False),
        ("  https://app.example.com  ", False),
        ("", False),
        ("   ", False),
    ],
)
def test_a_frontend_url_is_plaintext_unless_it_names_https(url: str, plaintext: bool):
    """A link without a scheme or with another one carries its token as openly as ``http``; an empty value
    is the other check's to refuse."""
    settings = TestProductionSecurityValidator().create_mock_settings(FRONTEND_URL=url)

    assert ProductionSecurityValidator(settings)._is_frontend_url_plaintext() is plaintext


class TestWhatStagingRefuses:
    """Staging runs on the internet, often against a copy of production's data."""

    def _staging(self, **overrides):
        return ProductionSecurityValidator(
            TestProductionSecurityValidator().create_mock_settings(ENVIRONMENT=EnvironmentOption.STAGING, **overrides)
        )

    def test_the_default_secret_key_is_refused(self):
        with pytest.raises(ProductionSecurityError, match="SECRET_KEY"):
            self._staging(SECRET_KEY="change-me").validate_production_security()

    def test_the_console_email_backend_is_refused(self):
        with pytest.raises(ProductionSecurityError, match="EMAIL_BACKEND"):
            self._staging(EMAIL_BACKEND="console").validate_production_security()

    def test_building_the_schema_on_a_boot_is_refused(self):
        with pytest.raises(ProductionSecurityError, match="CREATE_TABLES_ON_STARTUP"):
            self._staging(CREATE_TABLES_ON_STARTUP=True).validate_production_security()

    def test_what_only_production_refuses_is_left_to_production(self):
        """Staging is held to the three that make a deployment unsafe to expose, and no more."""
        self._staging(POSTGRES_PASSWORD="postgres", CORS_ORIGINS="*", SESSION_BACKEND="memory").validate_production_security()

    def test_a_staging_deployment_that_holds_up_passes(self):
        self._staging().validate_production_security()

    def test_a_frontend_url_over_http_is_warned_about_not_refused(self, caplog):
        """Plenty of staging deployments answer on an internal http address, so refusing one would
        break them; the links built from it still carry their tokens in the clear, so it is said."""
        self._staging(FRONTEND_URL="http://staging.internal").validate_production_security()

        assert [record for record in caplog.records if record.levelname == "WARNING" and "FRONTEND_URL" in record.message]

    def test_a_frontend_url_over_https_draws_no_warning(self, caplog):
        self._staging().validate_production_security()

        assert not [record for record in caplog.records if record.levelname == "WARNING"]

    def test_what_only_production_warns_about_is_left_to_production(self, caplog):
        self._staging(DEBUG=True, CACHE_BACKEND="redis").validate_production_security()

        assert not [record for record in caplog.records if record.levelname == "WARNING"]

    def test_a_frontend_url_over_http_is_left_alone_without_the_accounts_feature(self):
        """A project with no accounts builds no link from ``FRONTEND_URL``."""
        settings = CoreSettings(ENVIRONMENT=EnvironmentOption.STAGING, FRONTEND_URL="http://staging.internal")

        assert ProductionSecurityValidator(cast(Settings, settings))._collect_staging_warnings() == []


class TestAProjectWithoutTheseFeatures:
    """The validator runs whatever features a project selected, and no more.

    ``CoreSettings`` carries none of the feature mixins, so every check that reads
    one has to answer "nothing to warn about" instead of raising.
    """

    def test_it_validates_settings_that_carry_no_feature(self):
        validator = ProductionSecurityValidator(cast(Settings, CoreSettings(ENVIRONMENT=EnvironmentOption.PRODUCTION)))

        assert validator._check_session_security() == []
        assert validator._check_admin_credentials() == []
        assert validator._get_redis_configurations() == []
        assert validator._counts_rate_limits_in_the_process() is False
        assert validator._keeps_sessions_in_the_process() is False

    def test_the_email_settings_are_left_alone_without_the_accounts_feature(self):
        """``EmailSettings`` is core, and a project with no accounts sends nobody a link.

        Both settings read their defaults there, so checking them would refuse a deployment
        over an address nothing builds and a backend nothing delivers through.
        """
        validator = ProductionSecurityValidator(cast(Settings, CoreSettings(ENVIRONMENT=EnvironmentOption.PRODUCTION)))

        errors = validator._validate_critical_security()

        assert not [error for error in errors if "FRONTEND_URL" in error or "EMAIL_BACKEND" in error]

    def test_the_core_checks_still_run(self):
        """Dropping features must not drop the checks that hold for every project."""
        settings = CoreSettings(ENVIRONMENT=EnvironmentOption.PRODUCTION, SECRET_KEY="change-me")
        validator = ProductionSecurityValidator(cast(Settings, settings))

        errors = validator._validate_critical_security()

        assert any("SECRET_KEY" in error for error in errors)


class TestTheSecretKeyRule:
    """What the validator refuses, and what it must never refuse."""

    def _validator(self, secret: str) -> ProductionSecurityValidator:
        return ProductionSecurityValidator(Settings(SECRET_KEY=secret, ENVIRONMENT=EnvironmentOption.PRODUCTION))

    @pytest.mark.parametrize(
        "shape",
        [
            lambda source: source.randbytes(16).hex(),
            lambda source: source.randbytes(32).hex(),
            lambda source: base64.urlsafe_b64encode(source.randbytes(24)).rstrip(b"=").decode(),
            lambda source: base64.urlsafe_b64encode(source.randbytes(32)).rstrip(b"=").decode(),
        ],
    )
    def test_every_generated_key_is_accepted(self, shape):
        """100,000 keys of each shape a generator produces, drawn from a fixed seed.

        The rules do refuse a few generated keys: one hex key in 12.6 million runs
        through eight consecutive digits, and a ``token_urlsafe`` key walks
        neighbouring keys over 0.6 of its length at around one in ten million (one
        such key in a 10,000,000 sample, none in a second). ``fastro env secret``
        draws again rather than printing those, and the seed here is fixed so that
        this sweep states what the rules do instead of drawing a lottery.
        """
        source = random.Random(20261004)
        refused = [key for _ in range(100_000) if is_weak_secret_key(key := shape(source))]

        assert refused == []

    @pytest.mark.parametrize(
        "secret",
        [
            "e48102bfe6ac2eac3aa8623456789a6030e4fa7dee3cd173bfb7941f2f819678",
            "YERgHz9JxnVgFvhYCDrFVjatUKju6-pj",
        ],
    )
    def test_a_key_a_generator_produced_is_refused_when_it_reads_as_a_pattern(self, secret: str):
        """Both came out of `secrets`: the first runs 2345678, the second walks the keyboard."""
        assert is_weak_secret_key(secret)

    def test_a_generated_key_reaches_the_validator_as_it_reaches_the_rules(self):
        """The validator asks the same question these sweeps ask."""
        key = secrets.token_hex(16)

        assert not self._validator(key)._is_insecure_secret_key()
        assert self._validator("insecure-secret-key-change-this")._is_insecure_secret_key()

    def test_a_passphrase_of_unrelated_words_is_accepted(self):
        assert not self._validator("brook-mellow-tundra-quartz-ripple-42")._is_insecure_secret_key()

    @pytest.mark.parametrize(
        "secret",
        [
            "",
            "short",
            "insecure-secret-key-change-this",
            "change-me-please-change-me-please-change",
            "my-super-secret-production-key-value",
            "my-company-api-signing-key-for-prod",
            "developmentdevelopmentdevelopment1",
            "12345678" * 4,
            "0123456789abcdef" * 2,
            "abcdefgh" * 4,
            "0123456789abcdefghijklmnopqrstuv",
            "a" * 64,
            "abababababababababababababababababababab",
        ],
    )
    def test_a_weak_key_is_refused(self, secret: str):
        assert self._validator(secret)._is_insecure_secret_key()

    @pytest.mark.parametrize(
        "secret",
        [
            "qwertyuiopasdfghjklzxcvbnm123456",
            "1qaz2wsx3edc4rfv5tgb6yhn7ujm8ik,",
            "monkey" * 5 + "12",
            "welcome1" * 4 + "2",
            "hunter2hunter2hunter2hunter2hunter22",
            "prodprodprodprodprodprodprodprod1",
            "Summer2026!Summer2026!Summer2026!!",
            "abc123" * 5 + "ab",
            "MyCompanyApiSigningKeyForProd2026",
            "thisismysupersecurekeyforthisapp",
        ],
    )
    def test_a_key_that_reads_as_typed_is_refused(self, secret: str):
        """Long enough and varied enough to pass an entropy floor, and still hand-written."""
        assert self._validator(secret)._is_insecure_secret_key()

    def test_a_generated_key_that_happens_to_spell_a_weak_word_is_accepted(self):
        """The rules measure a share of the whole value, not any occurrence."""
        assert not self._validator("Kq7-test-2mZr9XbW4nHt6LyPv8CdFgJs1AuEoQiRzN")._is_insecure_secret_key()
