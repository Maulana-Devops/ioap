"""Deterministic httpx mock transport helpers for adapter tests."""

from __future__ import annotations

from collections.abc import Callable, Iterable

import httpx

ResponseFactory = Callable[[httpx.Request], httpx.Response]


class RecordingTransport:
    """A scripted ``httpx`` transport that records every request.

    Items in ``responses`` may be a prepared response, an exception instance
    (raised on that attempt), or a callable receiving the request.
    """

    def __init__(
        self,
        responses: Iterable[httpx.Response | BaseException | ResponseFactory],
    ) -> None:
        self._responses = list(responses)
        self.requests: list[httpx.Request] = []
        self._index = 0

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if not self._responses:
            raise AssertionError("no mock response configured")
        index = min(self._index, len(self._responses) - 1)
        self._index += 1
        item = self._responses[index]
        if isinstance(item, BaseException):
            raise item
        if callable(item):
            return item(request)
        return item

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self.handler))
