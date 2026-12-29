"""Bounded synchronous client for the real Stocktake orchestration WebSocket API."""

from __future__ import annotations

from collections import deque
from collections.abc import Callable
from http.client import HTTPConnection
import json
from time import monotonic
from typing import Any
from urllib.parse import urlparse

from websocket import WebSocket, WebSocketConnectionClosedException, WebSocketTimeoutException
from websocket import create_connection


Message = dict[str, Any]
MessagePredicate = Callable[[Message], bool]


class WebSocketUiTimeout(TimeoutError):
    """Raised when a bounded wait cannot observe its required protocol message."""


class WebSocketUiClient:
    """Test client for the real orchestration endpoint, not a mocked server."""

    def __init__(self, url: str, timeout_seconds: float = 10.0) -> None:
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        parsed = urlparse(url)
        if parsed.scheme != "ws" or not parsed.hostname or not parsed.port:
            raise ValueError("url must be a ws:// URL with an explicit host and port")
        if parsed.path != "/ws":
            raise ValueError("the orchestration WebSocket endpoint must use path /ws")

        self._url = url
        self._parsed_url = parsed
        self._timeout_seconds = timeout_seconds
        self._socket: WebSocket | None = None
        self._messages: deque[Message] = deque()

    def connect(self) -> Message:
        """Connect and return the server's initial state update."""
        if self._socket is not None:
            raise RuntimeError("WebSocket client is already connected")
        self._socket = create_connection(self._url, timeout=self._timeout_seconds)
        return self.wait_for(lambda message: message.get("type") == "state_update")

    def close(self) -> None:
        if self._socket is None:
            return
        try:
            self._socket.close()
        finally:
            self._socket = None

    def get_health(self) -> Message:
        """Perform the server's HTTP `GET /` health check."""
        connection = HTTPConnection(
            self._parsed_url.hostname, self._parsed_url.port, timeout=self._timeout_seconds
        )
        try:
            connection.request("GET", "/")
            response = connection.getresponse()
            body = response.read().decode("utf-8")
        finally:
            connection.close()

        if response.status != 200:
            raise AssertionError(f"health endpoint returned HTTP {response.status}: {body}")
        message = self._decode_message(body)
        if message.get("status") != "ok":
            raise AssertionError(f"health endpoint did not report status=ok: {message}")
        return message

    def send_command(self, command: str, **fields: str) -> None:
        if self._socket is None:
            raise RuntimeError("WebSocket client is not connected")
        self._socket.send(json.dumps({"type": "command", "command": command, **fields}))

    def command_ack(self, command: str, **fields: str) -> Message:
        self.send_command(command, **fields)
        return self.wait_for(
            lambda message: (
                message.get("type") == "command_ack" and message.get("command") == command
            )
        )

    def list_maps(self) -> Message:
        """Return the response to the public ``list_maps`` command."""
        self.send_command("list_maps")
        return self.wait_for(lambda message: message.get("type") == "maps_list")

    def wait_for_state(
        self, state: str, paused: bool | None = None, timeout_seconds: float | None = None
    ) -> Message:
        return self.wait_for(
            lambda message: (
                message.get("type") == "state_update"
                and message.get("state") == state
                and (paused is None or message.get("paused") is paused)
            ),
            timeout_seconds,
        )

    def wait_for_action_result(
        self, action: str, timeout_seconds: float | None = None
    ) -> Message:
        """Wait for the terminal result of a workflow action."""
        return self.wait_for(
            lambda message: (
                message.get("type") == "action_result" and message.get("action") == action
            ),
            timeout_seconds,
        )

    def wait_for_mapping_completion(self, timeout_seconds: float) -> Message:
        """Wait for mapping to hand off to route construction.

        Mapping succeeds only when orchestration transitions from MAPPING to
        CONSTRUCTING_ROUTE. A return to IDLE is the terminal failure path for
        an exploration action that could not complete successfully.
        """
        deadline = monotonic() + timeout_seconds
        while True:
            for index, message in enumerate(self._messages):
                if message.get("type") != "state_update":
                    continue
                state = message.get("state")
                if state == "CONSTRUCTING_ROUTE":
                    del self._messages[index]
                    return message
                if state == "IDLE":
                    del self._messages[index]
                    raise AssertionError(
                        "mapping returned to IDLE before reaching CONSTRUCTING_ROUTE"
                    )

            remaining = deadline - monotonic()
            if remaining <= 0:
                raise WebSocketUiTimeout(
                    "timed out waiting for mapping to reach CONSTRUCTING_ROUTE; "
                    f"buffered messages: {list(self._messages)!r}"
                )

            if self._socket is None:
                raise RuntimeError("WebSocket client is not connected")
            self._socket.settimeout(remaining)
            try:
                payload = self._socket.recv()
            except WebSocketTimeoutException as error:
                raise WebSocketUiTimeout(
                    "timed out waiting for mapping to reach CONSTRUCTING_ROUTE; "
                    f"buffered messages: {list(self._messages)!r}"
                ) from error
            except WebSocketConnectionClosedException as error:
                raise AssertionError("orchestration WebSocket closed unexpectedly") from error
            self._messages.append(self._decode_message(payload))

    def wait_for(
        self, predicate: MessagePredicate, timeout_seconds: float | None = None
    ) -> Message:
        timeout = self._timeout_seconds if timeout_seconds is None else timeout_seconds
        if timeout <= 0:
            raise ValueError("timeout_seconds must be positive")
        if self._socket is None:
            raise RuntimeError("WebSocket client is not connected")

        deadline = monotonic() + timeout
        while True:
            for index, message in enumerate(self._messages):
                if predicate(message):
                    del self._messages[index]
                    return message

            remaining = deadline - monotonic()
            if remaining <= 0:
                raise WebSocketUiTimeout(
                    f"timed out after {timeout:.1f}s; buffered messages: {list(self._messages)!r}"
                )

            self._socket.settimeout(remaining)
            try:
                payload = self._socket.recv()
            except WebSocketTimeoutException as error:
                raise WebSocketUiTimeout(
                    f"timed out after {timeout:.1f}s; buffered messages: {list(self._messages)!r}"
                ) from error
            except WebSocketConnectionClosedException as error:
                raise AssertionError("orchestration WebSocket closed unexpectedly") from error
            self._messages.append(self._decode_message(payload))

    @staticmethod
    def _decode_message(payload: str | bytes) -> Message:
        if isinstance(payload, bytes):
            payload = payload.decode("utf-8")
        try:
            message = json.loads(payload)
        except json.JSONDecodeError as error:
            raise AssertionError(f"received invalid JSON WebSocket payload: {payload!r}") from error
        if not isinstance(message, dict):
            raise AssertionError(f"received non-object WebSocket payload: {message!r}")
        return message
