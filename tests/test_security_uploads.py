"""WS-P4: upload validation guard tests.

Covers size cap, extension allow-list, magic-byte sniffing (renamed .zip and
fake .onlv), and path-traversal rejection. Builds nothing HTTP-side; the
validator is a pure function.
"""

from __future__ import annotations

import pytest

from app.api.security import (
    UploadMagicMismatchError,
    UploadPathTraversalError,
    UploadTooLargeError,
    UploadTypeNotAllowedError,
    validate_upload,
)

ONLV_XML = b'<?xml version="1.0" encoding="UTF-8"?><LV><Kopf/></LV>'
ZIP_BYTES = b"PK\x03\x04\x14\x00\x00\x00\x00\x00" + b"\x00" * 40


def test_onlv_accepts_xml() -> None:
    result = validate_upload(filename="tender.onlv", content=ONLV_XML)
    assert result.safe_filename == "tender.onlv"
    assert result.is_zip is False
    assert result.size_bytes == len(ONLV_XML)


def test_onlv_with_utf8_bom_ok() -> None:
    result = validate_upload(filename="tender.onlv", content=b"\xef\xbb\xbf" + ONLV_XML)
    assert result.is_zip is False


def test_zip_accepts_pk_magic() -> None:
    result = validate_upload(filename="replies.zip", content=ZIP_BYTES)
    assert result.is_zip is True


def test_oversize_rejected() -> None:
    with pytest.raises(UploadTooLargeError):
        validate_upload(
            filename="big.onlv",
            content=ONLV_XML * 1000,
            max_size_mb=0,  # force the cap below any payload
        )


def test_disallowed_extension_rejected() -> None:
    with pytest.raises(UploadTypeNotAllowedError):
        validate_upload(filename="evil.exe", content=b"MZ\x90\x00")


def test_renamed_zip_rejected_by_magic() -> None:
    with pytest.raises(UploadMagicMismatchError):
        validate_upload(filename="replies.zip", content=ONLV_XML)


def test_fake_onlv_rejected_by_magic() -> None:
    with pytest.raises(UploadMagicMismatchError):
        validate_upload(filename="tender.onlv", content=b"PK\x03\x04" + b"\x00" * 12)


def test_path_traversal_forward_slash() -> None:
    with pytest.raises(UploadPathTraversalError):
        validate_upload(filename="../../etc/passwd.onlv", content=ONLV_XML)


def test_path_traversal_backslash() -> None:
    with pytest.raises(UploadPathTraversalError):
        validate_upload(filename="..\\..\\windows\\evil.onlv", content=ONLV_XML)


def test_absolute_path_rejected() -> None:
    with pytest.raises(UploadPathTraversalError):
        validate_upload(filename="/etc/cron.onlv", content=ONLV_XML)


def test_absolute_windows_path_rejected() -> None:
    with pytest.raises(UploadPathTraversalError):
        validate_upload(filename="C:\\temp\\evil.onlv", content=ONLV_XML)


def test_nul_byte_rejected() -> None:
    with pytest.raises(UploadPathTraversalError):
        validate_upload(filename="evil\x00.onlv", content=ONLV_XML)


def test_directory_component_stripped_to_basename() -> None:
    result = validate_upload(filename="uploads/2026/tender.onlv", content=ONLV_XML)
    assert result.safe_filename == "tender.onlv"


def test_empty_filename_rejected() -> None:
    with pytest.raises(UploadPathTraversalError):
        validate_upload(filename="", content=ONLV_XML)
