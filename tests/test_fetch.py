import io
import urllib.error

import pytest

from tools import fetch


def test_read_url_tries_a_host_again_after_a_timeout(monkeypatch):
    answers = [urllib.error.URLError(TimeoutError("timed out")), io.BytesIO(b"zip")]
    calls = []

    def urlopen(request, timeout):
        calls.append(request.full_url)
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(fetch.urllib.request, "urlopen", urlopen)
    assert fetch.read_url("https://example.test/a.zip", wait_s=0) == b"zip"
    assert calls == ["https://example.test/a.zip"] * 2


def test_read_url_gives_up_on_a_missing_file_at_once(monkeypatch):
    calls = []

    def urlopen(request, timeout):
        calls.append(1)
        raise urllib.error.HTTPError(request.full_url, 404, "Not Found", None, None)

    monkeypatch.setattr(fetch.urllib.request, "urlopen", urlopen)
    with pytest.raises(urllib.error.HTTPError):
        fetch.read_url("https://example.test/gone.zip", wait_s=0)
    assert calls == [1]


def test_read_url_stops_after_the_last_try(monkeypatch):
    calls = []

    def urlopen(request, timeout):
        calls.append(1)
        raise urllib.error.URLError(TimeoutError("timed out"))

    monkeypatch.setattr(fetch.urllib.request, "urlopen", urlopen)
    with pytest.raises(urllib.error.URLError):
        fetch.read_url("https://example.test/a.zip", tries=3, wait_s=0)
    assert len(calls) == 3
