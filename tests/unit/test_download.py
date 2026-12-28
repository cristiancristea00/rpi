# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
from email.message import Message
from http.client import IncompleteRead
from pathlib import Path
from typing import Final
from urllib.error import HTTPError

import io
import time
import urllib.request

import pytest

from rpi.download import DownloadError, fetch_file, fetch_text


_URL: Final[str] = 'https://example.com/file'


class _Response(io.BytesIO):
    def __init__(self, content: bytes, *, size: int | None = None, url: str = _URL) -> None:
        super().__init__(content)
        self.url = url
        self.headers = {'Content-Length': str(len(content) if size is None else size)}


@pytest.fixture(name='answers')
def fixture_answers(monkeypatch: pytest.MonkeyPatch) -> list[bytes | Exception | _Response]:
    answers: list[bytes | Exception | _Response] = []

    def urlopen(_url: str, *, timeout: float) -> _Response:
        assert timeout > 0
        answer = answers.pop(0)

        if isinstance(answer, Exception):
            raise answer

        return answer if isinstance(answer, _Response) else _Response(answer)

    monkeypatch.setattr(urllib.request, 'urlopen', urlopen)
    monkeypatch.setattr(time, 'sleep', lambda _seconds: None)

    return answers


def _http_error(code: int) -> HTTPError:
    return HTTPError(_URL, code, 'an error', Message(), None)


def test_a_temporary_failure_is_tried_again(answers: list[bytes | Exception | _Response], tmp_path: Path) -> None:
    answers += [TimeoutError('timed out'), _http_error(503), b'content']

    fetch_file(_URL, tmp_path / 'file')

    assert (tmp_path / 'file').read_bytes() == b'content'


def test_the_attempts_are_limited(answers: list[bytes | Exception | _Response]) -> None:
    answers += [TimeoutError('timed out')] * 4

    with pytest.raises(DownloadError, match='timed out'):
        fetch_text(_URL)

    assert len(answers) == 1


def test_a_missing_file_is_not_tried_again(answers: list[bytes | Exception | _Response]) -> None:
    answers += [_http_error(404), b'content']

    with pytest.raises(DownloadError, match='404'):
        fetch_text(_URL)

    assert len(answers) == 1


def test_an_unencrypted_address_is_refused(answers: list[bytes | Exception | _Response]) -> None:
    with pytest.raises(DownloadError, match='not an https address'):
        fetch_text('http://example.com/')

    assert not answers


def test_a_download_that_ends_early_is_tried_again(
    answers: list[bytes | Exception | _Response], tmp_path: Path
) -> None:
    answers += [_Response(b'con', size=7), IncompleteRead(b'con', 4), b'content']

    fetch_file(_URL, tmp_path / 'file')

    assert (tmp_path / 'file').read_bytes() == b'content'


def test_a_detour_over_an_unencrypted_address_is_refused(answers: list[bytes | Exception | _Response]) -> None:
    answers += [_Response(b'content', url='http://example.com/file'), b'content']

    with pytest.raises(DownloadError, match='not an https address'):
        fetch_text(_URL)
