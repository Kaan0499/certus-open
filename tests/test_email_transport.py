"""Tests for core/email transport layer."""

from __future__ import annotations

import logging
import os
import smtplib
from unittest.mock import MagicMock, patch

import httpx
import pytest

from core.email.service import EmailService
from core.email.transport import (
    DryRunTransport,
    EmailTransportError,
    HttpApiTransport,
    MessageRef,
    SmtpTransport,
    make_transport,
)

# ---------------------------------------------------------------------------
# DryRunTransport
# ---------------------------------------------------------------------------


class TestDryRunTransport:
    def test_dryrun_never_raises(self):
        transport = DryRunTransport()
        ref = transport.send(to="test@example.com", subject="Test", body_text="Hello")
        assert ref.message_id.startswith("dryrun-")
        assert ref.transport == "none"

    def test_dryrun_is_configured_false(self):
        svc = EmailService(transport_factory=lambda: DryRunTransport())
        assert not svc.is_configured()
        assert isinstance(svc.transport, DryRunTransport)

    def test_dryrun_logs_message(self):
        """DRY RUN logs to the module logger (handler-based, immune to caplog
        root-level interference from earlier tests that call setup_logging)."""
        transport = DryRunTransport()
        logger = logging.getLogger("core.email.transport")
        records: list[logging.LogRecord] = []

        class _Capture(logging.Handler):
            def emit(self, record: logging.LogRecord) -> None:
                records.append(record)

        handler = _Capture(level=logging.INFO)
        old_level = logger.level
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        try:
            transport.send(to="test@example.com", subject="Test", body_text="Hello")
        finally:
            logger.removeHandler(handler)
            logger.setLevel(old_level)
        assert any("DRY RUN" in r.getMessage() for r in records)


# ---------------------------------------------------------------------------
# SmtpTransport
# ---------------------------------------------------------------------------


class TestSmtpTransport:
    def test_smtp_name(self):
        transport = SmtpTransport()
        assert transport.name == "smtp"

    def test_smtp_missing_host_raises(self):
        with patch.dict(os.environ, {"EMAIL_SMTP_HOST": ""}):
            transport = SmtpTransport()
            with pytest.raises(EmailTransportError):
                transport.send(to="test@example.com", subject="Test", body_text="Hello")

    def test_smtp_send_success(self):
        with patch.dict(
            os.environ,
            {
                "EMAIL_SMTP_HOST": "smtp.example.com",
                "EMAIL_SMTP_PORT": "587",
                "EMAIL_USER": "user",
                "EMAIL_PASS": "pass",
                "EMAIL_USE_TLS": "1",
            },
        ):
            transport = SmtpTransport()
            mock_ref = MessageRef(message_id="msg_1", transport="smtp")
            with patch.object(transport, "_send_one", return_value=mock_ref) as mock_send:
                ref = transport.send(to="test@example.com", subject="Test", body_text="Hello")
                mock_send.assert_called_once()
                assert ref.message_id == "msg_1"

    def test_smtp_retry_on_failure(self):
        with patch.dict(
            os.environ,
            {
                "EMAIL_SMTP_HOST": "smtp.example.com",
                "EMAIL_SMTP_PORT": "587",
                "EMAIL_USER": "user",
                "EMAIL_PASS": "pass",
            },
        ):
            transport = SmtpTransport()
            mock_ref = MessageRef(message_id="msg_1", transport="smtp")
            with patch.object(
                transport,
                "_send_one",
                side_effect=[
                    smtplib.SMTPException("fail"),
                    smtplib.SMTPException("fail"),
                    mock_ref,
                ],
            ) as mock_send:
                ref = transport.send(to="test@example.com", subject="Test", body_text="Hello")
                assert mock_send.call_count == 3
                assert ref.message_id == "msg_1"

    def test_smtp_permanent_failure(self):
        with patch.dict(
            os.environ,
            {
                "EMAIL_SMTP_HOST": "smtp.example.com",
                "EMAIL_SMTP_PORT": "587",
                "EMAIL_USER": "user",
                "EMAIL_PASS": "pass",
            },
        ):
            transport = SmtpTransport()
            with (
                patch.object(transport, "_send_one", side_effect=smtplib.SMTPException("fail")),
                pytest.raises(EmailTransportError),
            ):
                transport.send(to="test@example.com", subject="Test", body_text="Hello")


# ---------------------------------------------------------------------------
# HttpApiTransport
# ---------------------------------------------------------------------------


class TestHttpApiTransport:
    def test_resend_name(self):
        with patch.dict(os.environ, {"EMAIL_API_KEY": "key_test"}):
            transport = HttpApiTransport()
            assert transport.name == "resend"

    def test_resend_missing_key_raises(self):
        with patch.dict(os.environ, {"EMAIL_API_KEY": ""}):
            transport = HttpApiTransport()
            with pytest.raises(EmailTransportError):
                transport.send(to="test@example.com", subject="Test", body_text="Hello")

    def test_resend_send_success(self):
        with patch.dict(os.environ, {"EMAIL_API_KEY": "key_test"}):
            transport = HttpApiTransport()
            mock_resp = MagicMock()
            mock_resp.json.return_value = {"id": "re_123"}
            mock_resp.raise_for_status = MagicMock()
            with patch.object(transport._client, "post", return_value=mock_resp):
                ref = transport.send(to="test@example.com", subject="Test", body_text="Hello")
                assert ref.message_id == "re_123"
                assert ref.transport == "resend"

    def test_resend_retry_on_failure(self):
        with patch.dict(os.environ, {"EMAIL_API_KEY": "key_test"}):
            transport = HttpApiTransport()
            mock_resp = MagicMock()
            mock_resp.raise_for_status.side_effect = httpx.HTTPError("fail")
            with (
                patch.object(transport._client, "post", return_value=mock_resp),
                pytest.raises(EmailTransportError),
            ):
                transport.send(to="test@example.com", subject="Test", body_text="Hello")

    def test_resend_api_key_fallback(self):
        with patch.dict(os.environ, {"RESEND_API_KEY": "resend_key"}):
            transport = HttpApiTransport()
            assert transport._api_key == "resend_key"


# ---------------------------------------------------------------------------
# make_transport factory
# ---------------------------------------------------------------------------


class TestMakeTransport:
    def test_none_provider_returns_dryrun(self):
        with patch.dict(os.environ, {"EMAIL_PROVIDER": "none"}):
            transport = make_transport()
            assert isinstance(transport, DryRunTransport)

    def test_unconfigured_returns_dryrun(self):
        with patch.dict(os.environ, {}, clear=True):
            transport = make_transport()
            assert isinstance(transport, DryRunTransport)

    def test_smtp_without_host_falls_back_to_dryrun(self):
        with patch.dict(os.environ, {"EMAIL_PROVIDER": "smtp", "EMAIL_SMTP_HOST": ""}):
            transport = make_transport()
            assert isinstance(transport, DryRunTransport)

    def test_smtp_with_host_returns_smtp(self):
        with patch.dict(
            os.environ,
            {
                "EMAIL_PROVIDER": "smtp",
                "EMAIL_SMTP_HOST": "smtp.example.com",
            },
        ):
            transport = make_transport()
            assert isinstance(transport, SmtpTransport)

    def test_resend_without_key_falls_back_to_dryrun(self):
        with patch.dict(os.environ, {"EMAIL_PROVIDER": "resend", "EMAIL_API_KEY": ""}):
            transport = make_transport()
            assert isinstance(transport, DryRunTransport)

    def test_resend_with_key_returns_httpapi(self):
        with patch.dict(os.environ, {"EMAIL_PROVIDER": "resend", "EMAIL_API_KEY": "key_test"}):
            transport = make_transport()
            assert isinstance(transport, HttpApiTransport)


# ---------------------------------------------------------------------------
# EmailService
# ---------------------------------------------------------------------------


class TestEmailService:
    def test_service_is_configured_when_not_dryrun(self):
        with patch.dict(
            os.environ, {"EMAIL_PROVIDER": "smtp", "EMAIL_SMTP_HOST": "smtp.example.com"}
        ):
            svc = EmailService()
            assert svc.is_configured()

    def test_service_not_configured_with_none(self):
        svc = EmailService(transport_factory=lambda: DryRunTransport())
        assert not svc.is_configured()

    def test_enqueue_creates_row(self, db_isolation, db_session):
        svc = EmailService(transport_factory=lambda: DryRunTransport(), org_id=db_isolation)
        row = svc.enqueue(
            db_session,
            to="test@example.com",
            subject="Test",
            body="Hello",
            pipeline_id="pipe_1",
            request_id="req_1",
            dedup_key="test_dedup",
        )
        assert row.status == "queued"
        assert row.email_to == "test@example.com"
        assert row.email_subject == "Test"

    def test_enqueue_dedup(self, db_isolation, db_session):
        svc = EmailService(transport_factory=lambda: DryRunTransport(), org_id=db_isolation)
        row1 = svc.enqueue(
            db_session,
            to="test@example.com",
            subject="Test",
            body="Hello",
            dedup_key="test_dedup",
        )
        row2 = svc.enqueue(
            db_session,
            to="test@example.com",
            subject="Test",
            body="Hello",
            dedup_key="test_dedup",
        )
        assert row1.id == row2.id

    def test_process_outbox_dryrun_marks_sent(self, db_isolation, db_session):
        svc = EmailService(transport_factory=lambda: DryRunTransport(), org_id=db_isolation)
        svc.enqueue(
            db_session,
            to="test@example.com",
            subject="Test",
            body="Hello",
            pipeline_id="pipe_1",
            request_id="req_1",
        )
        result = svc.process_outbox(db_session)
        assert result["sent"] == 1
        assert result["failed"] == 0

    def test_process_outbox_with_real_transport(self, db_isolation, db_session):
        mock_transport = MagicMock()
        mock_transport.send.return_value = MessageRef(message_id="msg_1", transport="smtp")
        mock_transport.name = "smtp"

        svc = EmailService(transport_factory=lambda: mock_transport, org_id=db_isolation)
        svc.enqueue(
            db_session,
            to="test@example.com",
            subject="Test",
            body="Hello",
            pipeline_id="pipe_1",
            request_id="req_1",
        )
        result = svc.process_outbox(db_session)
        assert result["sent"] == 1

    def test_process_outbox_failure_sets_failed(self, db_isolation, db_session):
        mock_transport = MagicMock()
        mock_transport.send.side_effect = EmailTransportError("fail")
        mock_transport.name = "smtp"

        svc = EmailService(transport_factory=lambda: mock_transport, org_id=db_isolation)
        svc.enqueue(
            db_session,
            to="test@example.com",
            subject="Test",
            body="Hello",
            pipeline_id="pipe_1",
            request_id="req_1",
        )
        result = svc.process_outbox(db_session, limit=100)
        assert result["skipped"] == 1


# ---------------------------------------------------------------------------
# make_transport factory
# ---------------------------------------------------------------------------


class TestMakeTransportFactory:
    def test_none_provider_returns_dryrun(self):
        with patch.dict(os.environ, {"EMAIL_PROVIDER": "none"}):
            transport = make_transport()
            assert isinstance(transport, DryRunTransport)

    def test_unconfigured_returns_dryrun(self):
        with patch.dict(os.environ, {}, clear=True):
            transport = make_transport()
            assert isinstance(transport, DryRunTransport)
