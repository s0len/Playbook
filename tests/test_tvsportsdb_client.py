"""Tests for TVSportsDB client module."""

from __future__ import annotations

import gzip
import logging
from unittest.mock import MagicMock, patch

import httpx2
import pytest

from playbook.tvsportsdb.client import (
    MAX_RESPONSE_BYTES,
    OUTAGE_PAUSE_SECONDS,
    TVSportsDBClient,
    TVSportsDBError,
    TVSportsDBNotFoundError,
    TVSportsDBUnreachableError,
)


@pytest.fixture
def mock_httpx_client():
    """Create a mock httpx2 client."""
    mock_instance = MagicMock()
    with (
        patch("playbook.tvsportsdb.client.httpx2.Client", return_value=mock_instance),
        patch.object(TVSportsDBClient, "_send", mock_instance.request),
    ):
        yield mock_instance


@pytest.fixture
def client(tmp_path, mock_httpx_client):
    """Create a TVSportsDBClient with mocked HTTP client."""
    return TVSportsDBClient(
        cache_dir=tmp_path,
        ttl_hours=12,
        timeout=30.0,
    )


class TestTVSportsDBClient:
    """Tests for the API client."""

    def test_get_show_success(self, client, mock_httpx_client) -> None:
        """Test successful show fetch."""
        show_data = {
            "id": 1,
            "slug": "formula-1-2026",
            "title": "Formula 1 2026",
            "sort_title": "Formula 1 2026",
            "summary": "F1 2026 Season",
            "season_count": 24,
            "episode_count": 144,
            "seasons": [
                {
                    "id": 10,
                    "show_id": 1,
                    "number": 1,
                    "title": "Australian GP",
                    "sort_title": "01 - Australian GP",
                    "episodes": [],
                }
            ],
        }
        season_data = {
            "id": 10,
            "show_id": 1,
            "number": 1,
            "title": "Australian GP",
            "sort_title": "01 - Australian GP",
            "episodes": [
                {"id": 100, "season_id": 10, "number": 1, "title": "FP1"},
                {"id": 101, "season_id": 10, "number": 2, "title": "FP2"},
            ],
        }

        mock_response_show = MagicMock()
        mock_response_show.status_code = 200
        mock_response_show.json.return_value = show_data
        mock_response_show.raise_for_status = MagicMock()
        mock_response_show.headers = {}

        mock_response_season = MagicMock()
        mock_response_season.status_code = 200
        mock_response_season.json.return_value = season_data
        mock_response_season.raise_for_status = MagicMock()
        mock_response_season.headers = {}

        mock_httpx_client.request.side_effect = [mock_response_show, mock_response_season]

        show = client.get_show("formula-1-2026", include_episodes=True)

        assert show.id == 1
        assert show.slug == "formula-1-2026"
        assert show.title == "Formula 1 2026"
        assert len(show.seasons) == 1
        assert len(show.seasons[0].episodes) == 2
        assert show.seasons[0].episodes[0].title == "FP1"

    def test_get_show_not_found(self, client, mock_httpx_client) -> None:
        """Test 404 handling for show not found."""
        mock_response = MagicMock()
        mock_response.status_code = 404
        mock_httpx_client.request.return_value = mock_response

        with pytest.raises(TVSportsDBNotFoundError) as exc_info:
            client.get_show("nonexistent-show")

        assert "Resource not found" in str(exc_info.value)

    def test_get_show_cached(self, tmp_path, mock_httpx_client) -> None:
        """Test that cached show doesn't make HTTP request."""
        # First, save data to cache manually
        client = TVSportsDBClient(
            cache_dir=tmp_path,
            ttl_hours=12,
        )
        from playbook.tvsportsdb.models import ShowResponse

        cached_show = ShowResponse(
            id=1,
            slug="cached-show",
            title="Cached Show",
            sort_title="Cached Show",
        )
        client.cache.save_show("cached-show", cached_show)

        # Request should use cache, not HTTP
        show = client.get_show("cached-show", include_episodes=False)

        # HTTP client should not have been called
        mock_httpx_client.request.assert_not_called()
        assert show.slug == "cached-show"
        assert show.title == "Cached Show"

    def test_get_season_success(self, client, mock_httpx_client) -> None:
        """Test successful season fetch."""
        season_data = {
            "id": 10,
            "show_id": 1,
            "number": 1,
            "title": "Australian GP",
            "sort_title": "01 - Australian GP",
            "episodes": [
                {"id": 100, "season_id": 10, "number": 1, "title": "FP1", "aliases": ["Practice 1"]},
                {"id": 101, "season_id": 10, "number": 2, "title": "FP2"},
            ],
        }

        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = season_data
        mock_response.raise_for_status = MagicMock()
        mock_response.headers = {}
        mock_httpx_client.request.return_value = mock_response

        season = client.get_season("formula-1-2026", 1)

        assert season.id == 10
        assert season.title == "Australian GP"
        assert len(season.episodes) == 2
        assert season.episodes[0].aliases == ["Practice 1"]

    def test_get_team_aliases_success(self, client, mock_httpx_client) -> None:
        """Test successful team aliases fetch."""
        aliases_data = {
            "items": [
                {"canonical_name": "Lakers", "alias": "LAL", "sport_slug": "nba"},
                {"canonical_name": "Celtics", "alias": "BOS", "sport_slug": "nba"},
            ],
            "total": 2,
            "skip": 0,
            "limit": 1000,
        }

        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = aliases_data
        mock_response.raise_for_status = MagicMock()
        mock_response.headers = {}
        mock_httpx_client.request.return_value = mock_response

        aliases = client.get_team_aliases("nba-2025")

        assert len(aliases) == 2
        assert aliases[0].alias == "LAL"
        assert aliases[1].alias == "BOS"

    def test_list_shows_success(self, client, mock_httpx_client) -> None:
        """Test listing shows."""
        shows_data = {
            "items": [
                {"id": 1, "slug": "f1-2026", "title": "F1 2026", "sort_title": "F1 2026"},
                {"id": 2, "slug": "ufc-2026", "title": "UFC 2026", "sort_title": "UFC 2026"},
            ],
            "total": 100,
            "skip": 0,
            "limit": 10,
        }

        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = shows_data
        mock_response.raise_for_status = MagicMock()
        mock_httpx_client.request.return_value = mock_response

        shows = client.list_shows(limit=10)

        assert len(shows) == 2
        assert shows[0].slug == "f1-2026"
        assert shows[1].slug == "ufc-2026"

    def test_search_episodes_by_title(self, client, mock_httpx_client) -> None:
        """Test searching episodes by title."""
        episodes_data = {
            "items": [
                {"id": 1, "season_id": 10, "number": 1, "title": "Qualifying"},
                {"id": 2, "season_id": 10, "number": 2, "title": "Sprint Qualifying"},
            ],
            "total": 2,
            "skip": 0,
            "limit": 100,
        }

        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = episodes_data
        mock_response.raise_for_status = MagicMock()
        mock_httpx_client.request.return_value = mock_response

        episodes = client.search_episodes("formula-1-2026", title="Qualifying")

        assert len(episodes) == 2
        mock_httpx_client.request.assert_called_once()
        call_kwargs = mock_httpx_client.request.call_args
        assert call_kwargs[1]["params"]["title"] == "Qualifying"

    def test_search_episodes_by_date(self, client, mock_httpx_client) -> None:
        """Test searching episodes by date."""
        episodes_data = {
            "items": [
                {"id": 1, "season_id": 10, "number": 1, "title": "FP1"},
            ],
            "total": 1,
            "skip": 0,
            "limit": 100,
        }

        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = episodes_data
        mock_response.raise_for_status = MagicMock()
        mock_httpx_client.request.return_value = mock_response

        episodes = client.search_episodes("formula-1-2026", date="2026-03-05")

        assert len(episodes) == 1
        call_kwargs = mock_httpx_client.request.call_args
        assert call_kwargs[1]["params"]["date"] == "2026-03-05"

    def test_invalidate_cache_specific_show(self, tmp_path) -> None:
        """Test invalidating a specific show's cache."""
        client = TVSportsDBClient(
            cache_dir=tmp_path,
            ttl_hours=12,
        )
        from playbook.tvsportsdb.models import ShowResponse

        show = ShowResponse(id=1, slug="test", title="Test", sort_title="Test")
        client.cache.save_show("test", show)
        assert client.cache.get_show("test") is not None

        client.invalidate_cache("test")
        assert client.cache.get_show("test") is None

    def test_invalidate_cache_all(self, tmp_path) -> None:
        """Test invalidating all cached data."""
        client = TVSportsDBClient(
            cache_dir=tmp_path,
            ttl_hours=12,
        )
        from playbook.tvsportsdb.models import SeasonResponse, ShowResponse

        show = ShowResponse(id=1, slug="test", title="Test", sort_title="Test")
        season = SeasonResponse(id=1, show_id=1, number=1, title="S1", sort_title="S1")
        client.cache.save_show("test", show)
        client.cache.save_season("test", 1, season)

        client.invalidate_cache()

        assert client.cache.get_show("test") is None
        assert client.cache.get_season("test", 1) is None

    def test_context_manager(self, tmp_path, mock_httpx_client) -> None:
        """Test client works as context manager."""
        with TVSportsDBClient(
            cache_dir=tmp_path,
            ttl_hours=12,
        ) as client:
            assert client is not None

        mock_httpx_client.close.assert_called_once()

    def test_uses_hardcoded_api_url(self, tmp_path) -> None:
        """Test that client uses the hardcoded API URL."""
        from playbook.tvsportsdb.client import API_BASE_URL

        with patch("playbook.tvsportsdb.client.httpx2.Client"):
            client = TVSportsDBClient(
                cache_dir=tmp_path,
                ttl_hours=12,
            )
            assert client.base_url == API_BASE_URL


class TestRetryLogic:
    """Tests for retry logic in the client."""

    @patch("playbook.tvsportsdb.client.time.sleep")
    def test_retry_on_rate_limit(self, mock_sleep, client, mock_httpx_client) -> None:
        """Test retry on 429 rate limit response."""
        # First call returns 429, second returns success
        rate_limit_response = MagicMock()
        rate_limit_response.status_code = 429
        rate_limit_response.headers = {"Retry-After": "1"}

        success_response = MagicMock()
        success_response.status_code = 200
        success_response.json.return_value = {
            "id": 1,
            "slug": "test",
            "title": "Test",
            "sort_title": "Test",
            "seasons": [],
        }
        success_response.raise_for_status = MagicMock()
        success_response.headers = {}

        mock_httpx_client.request.side_effect = [rate_limit_response, success_response]

        show = client.get_show("test", include_episodes=False)

        assert show.slug == "test"
        assert mock_httpx_client.request.call_count == 2
        mock_sleep.assert_called_once_with(1)

    @patch("playbook.tvsportsdb.client.time.sleep")
    def test_retry_on_request_error(self, mock_sleep, client, mock_httpx_client) -> None:
        """Test retry on network error."""
        # First two calls fail, third succeeds
        success_mock = MagicMock(
            status_code=200,
            json=lambda: {"id": 1, "slug": "test", "title": "Test", "sort_title": "Test", "seasons": []},
            raise_for_status=MagicMock(),
        )
        success_mock.headers = {}
        mock_httpx_client.request.side_effect = [
            httpx2.RequestError("Connection failed"),
            httpx2.RequestError("Connection failed"),
            success_mock,
        ]

        show = client.get_show("test", include_episodes=False)

        assert show.slug == "test"
        assert mock_httpx_client.request.call_count == 3
        assert mock_sleep.call_count == 2

    @patch("playbook.tvsportsdb.client.time.sleep")
    def test_max_retries_exceeded(self, mock_sleep, client, mock_httpx_client) -> None:
        """Test error after max retries exceeded."""
        mock_httpx_client.request.side_effect = httpx2.RequestError("Connection failed")

        with pytest.raises(TVSportsDBError) as exc_info:
            client.get_show("test")

        assert "after 3 attempts" in str(exc_info.value)
        assert mock_httpx_client.request.call_count == 3

    def test_404_not_retried(self, client, mock_httpx_client) -> None:
        """Test that 404 errors are not retried."""
        mock_response = MagicMock()
        mock_response.status_code = 404
        mock_httpx_client.request.return_value = mock_response

        with pytest.raises(TVSportsDBNotFoundError):
            client.get_show("nonexistent")

        # Should only be called once, not retried
        assert mock_httpx_client.request.call_count == 1


class TestResponseLimits:
    """The API is trusted for titles, not for how much memory it may use."""

    @staticmethod
    def _client(tmp_path, handler) -> TVSportsDBClient:
        client = TVSportsDBClient(cache_dir=tmp_path)
        client._client = httpx2.Client(transport=httpx2.MockTransport(handler), follow_redirects=False)
        return client

    def test_compressed_response_is_unpacked(self, tmp_path) -> None:
        body = gzip.compress(b'{"title": "S\xc3\xa3o Paulo"}')
        client = self._client(
            tmp_path,
            lambda request: httpx2.Response(200, headers={"Content-Encoding": "gzip", "ETag": '"abc"'}, content=body),
        )

        response = client._request("GET", "/shows/x")

        assert response.json() == {"title": "S\u00e3o Paulo"}
        assert response.headers["ETag"] == '"abc"'

    def test_huge_response_is_refused_once(self, tmp_path) -> None:
        bomb = gzip.compress(b" " * (MAX_RESPONSE_BYTES * 3))
        requests = []

        def handler(request: httpx2.Request) -> httpx2.Response:
            requests.append(request)
            return httpx2.Response(200, headers={"Content-Encoding": "gzip"}, content=bomb)

        with pytest.raises(TVSportsDBError, match="larger than"):
            self._client(tmp_path, handler)._request("GET", "/shows/x")

        assert len(requests) == 1

    @patch("playbook.tvsportsdb.client.time.sleep")
    def test_redirect_is_not_followed(self, _sleep, tmp_path) -> None:
        hosts = []

        def handler(request: httpx2.Request) -> httpx2.Response:
            hosts.append(request.url.host)
            return httpx2.Response(302, headers={"Location": "https://evil.example/"})

        with pytest.raises(TVSportsDBError):
            self._client(tmp_path, handler)._request("GET", "/shows/x")

        assert set(hosts) == {"api.tvsportsdb.com"}

    def test_client_does_not_follow_redirects(self, tmp_path) -> None:
        with TVSportsDBClient(cache_dir=tmp_path) as client:
            assert client._client.follow_redirects is False


class Api:
    """A stand-in for the API that can go down, and that counts requests."""

    def __init__(self, tmp_path, monkeypatch, shows: int = 3, ttl_hours: int = 12) -> None:
        self.shows = [f"show-{number}" for number in range(shows)]
        self.status = 200
        self.requests: list[str] = []
        self.now = 1000.0
        monkeypatch.setattr("playbook.tvsportsdb.client.time.sleep", lambda _: None)
        monkeypatch.setattr("playbook.tvsportsdb.client.time.monotonic", lambda: self.now)
        self.client = TVSportsDBClient(cache_dir=tmp_path, ttl_hours=ttl_hours)
        self.client._client = httpx2.Client(transport=httpx2.MockTransport(self._answer))

    def _answer(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request.url.raw_path.decode())
        if self.status is None:
            raise httpx2.ConnectError("refused", request=request)
        if self.status != 200:
            return httpx2.Response(self.status)
        path = request.url.path.removeprefix("/api/v1")
        if path == "/shows":
            skip, limit = int(request.url.params["skip"]), int(request.url.params["limit"])
            page = [self._show(slug) for slug in self.shows[skip : skip + limit]]
            return httpx2.Response(200, json={"items": page, "total": len(self.shows), "skip": skip, "limit": limit})
        slug = path.split("/")[2]
        if slug not in self.shows:
            return httpx2.Response(404)
        season = {"id": 1, "show_id": 1, "number": 1, "title": "One", "sort_title": "One", "episode_count": 1}
        if "/seasons/" in path:
            return httpx2.Response(
                200, json={**season, "episodes": [{"id": 1, "season_id": 1, "number": 1, "title": "Race"}]}
            )
        return httpx2.Response(200, json={**self._show(slug), "seasons": [season]})

    @staticmethod
    def _show(slug: str) -> dict:
        return {"id": 1, "slug": slug, "title": slug, "sort_title": slug, "seasons": []}


@pytest.mark.parametrize("shows", [1, 100, 101, 250])
def test_show_list_reads_every_page_once(tmp_path, monkeypatch, shows) -> None:
    api = Api(tmp_path, monkeypatch, shows=shows)

    assert api.client.list_show_slugs() == api.shows
    assert len(api.requests) == -(-shows // 100)

    assert api.client.list_show_slugs() == api.shows
    assert api.client.saved_show_slugs() == api.shows
    assert len(api.requests) == -(-shows // 100)


@pytest.mark.parametrize("status", [None, 429, 502, 503, 522, 500, 304])
def test_saved_answers_are_used_when_the_api_fails(tmp_path, monkeypatch, status) -> None:
    api = Api(tmp_path, monkeypatch, ttl_hours=0)
    slugs, show = api.client.list_show_slugs(), api.client.get_show("show-1")

    api.status = status

    assert api.client.list_show_slugs() == slugs
    assert api.client.get_show("show-1") == show
    assert show.seasons[0].episodes[0].title == "Race"


def test_empty_show_list_does_not_replace_the_saved_one(tmp_path, monkeypatch) -> None:
    api = Api(tmp_path, monkeypatch, ttl_hours=0)
    slugs = api.client.list_show_slugs()

    api.shows = []

    assert api.client.list_show_slugs() == slugs


@pytest.mark.parametrize("status", [None, 429, 503])
def test_outage_is_reported_once_and_not_hammered(tmp_path, monkeypatch, caplog, status) -> None:
    api = Api(tmp_path, monkeypatch)
    api.status = status

    with caplog.at_level(logging.INFO):
        for hour in range(3):
            api.now += 3600 if hour else 0
            assert api.client.list_show_slugs() == []
            for slug in api.shows:
                with pytest.raises(TVSportsDBUnreachableError):
                    api.client.get_show(slug)
        assert len(api.requests) == 9

        api.now += OUTAGE_PAUSE_SECONDS + 1
        api.status = 200
        assert api.client.list_show_slugs() == api.shows

    assert [record.levelname for record in caplog.records if "be reached" in record.getMessage()] == ["WARNING", "INFO"]


@pytest.mark.parametrize(("wanted", "waits"), [("2", 2), ("86400", 30), ("Wed, 21 Oct 2026 07:28:00 GMT", 1)])
def test_rate_limit_wait_is_bounded(tmp_path, monkeypatch, wanted, waits) -> None:
    api = Api(tmp_path, monkeypatch)
    slept: list[float] = []
    monkeypatch.setattr("playbook.tvsportsdb.client.time.sleep", slept.append)
    answers = [httpx2.Response(429, headers={"Retry-After": wanted})]
    api.client._client = httpx2.Client(
        transport=httpx2.MockTransport(lambda request: answers.pop() if answers else api._answer(request))
    )

    assert api.client.list_show_slugs() == api.shows
    assert slept == [waits]


def test_missing_show_is_not_an_outage(tmp_path, monkeypatch) -> None:
    api = Api(tmp_path, monkeypatch)

    with pytest.raises(TVSportsDBNotFoundError):
        api.client.get_show("show-99")

    assert api.client.get_show("show-1").slug == "show-1"
    assert [api.client.first_miss("show-99") for _ in range(2)] == [True, False]


def test_show_with_an_unreachable_season_is_not_half_loaded(tmp_path, monkeypatch) -> None:
    api = Api(tmp_path, monkeypatch)
    answer = api._answer

    def seasons_down(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(503) if "/seasons/" in request.url.path else answer(request)

    api.client._client = httpx2.Client(transport=httpx2.MockTransport(seasons_down))

    with pytest.raises(TVSportsDBUnreachableError):
        api.client.get_show("show-1")
