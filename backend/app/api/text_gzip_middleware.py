from __future__ import annotations

import gzip
import io
from typing import Iterable

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send


DEFAULT_COMPRESSIBLE_TYPES = (
    "application/json",
    "application/javascript",
    "application/xml",
    "text/",
)
DEFAULT_EXCLUDED_TYPES = (
    "text/event-stream",
)


class TextGZipMiddleware:
    """GZip JSON/text responses without touching already-compressed media."""

    def __init__(
        self,
        app: ASGIApp,
        minimum_size: int = 1024,
        compresslevel: int = 5,
        compressible_types: Iterable[str] = DEFAULT_COMPRESSIBLE_TYPES,
        excluded_types: Iterable[str] = DEFAULT_EXCLUDED_TYPES,
    ) -> None:
        self.app = app
        self.minimum_size = minimum_size
        self.compresslevel = compresslevel
        self.compressible_types = tuple(compressible_types)
        self.excluded_types = tuple(excluded_types)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_headers = Headers(scope=scope)
        if "gzip" not in request_headers.get("accept-encoding", ""):
            await self.app(scope, receive, send)
            return
        if "range" in request_headers:
            await self.app(scope, receive, send)
            return

        responder = _TextGZipResponder(
            self.app,
            send,
            minimum_size=self.minimum_size,
            compresslevel=self.compresslevel,
            compressible_types=self.compressible_types,
            excluded_types=self.excluded_types,
        )
        await responder(scope, receive)


class _TextGZipResponder:
    def __init__(
        self,
        app: ASGIApp,
        send: Send,
        *,
        minimum_size: int,
        compresslevel: int,
        compressible_types: tuple[str, ...],
        excluded_types: tuple[str, ...],
    ) -> None:
        self.app = app
        self.send = send
        self.minimum_size = minimum_size
        self.compresslevel = compresslevel
        self.compressible_types = compressible_types
        self.excluded_types = excluded_types
        self.initial_message: Message | None = None
        self.started = False
        self.should_compress = False
        self.gzip_buffer = io.BytesIO()
        self.gzip_file = gzip.GzipFile(mode="wb", fileobj=self.gzip_buffer, compresslevel=compresslevel)

    async def __call__(self, scope: Scope, receive: Receive) -> None:
        with self.gzip_buffer, self.gzip_file:
            await self.app(scope, receive, self._send_with_gzip)

    def _is_compressible(self, headers: Headers) -> bool:
        if "content-encoding" in headers:
            return False
        content_type = headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if not content_type:
            return False
        if content_type.startswith(self.excluded_types):
            return False
        return content_type.startswith(self.compressible_types)

    def _compress(self, body: bytes, *, more_body: bool) -> bytes:
        self.gzip_file.write(body)
        if not more_body:
            self.gzip_file.close()
        compressed = self.gzip_buffer.getvalue()
        self.gzip_buffer.seek(0)
        self.gzip_buffer.truncate()
        return compressed

    async def _send_initial(self) -> None:
        if self.initial_message is not None:
            await self.send(self.initial_message)

    async def _send_with_gzip(self, message: Message) -> None:
        message_type = message["type"]

        if message_type == "http.response.start":
            self.initial_message = message
            self.should_compress = self._is_compressible(Headers(raw=message["headers"]))
            if not self.should_compress:
                self.started = True
                await self.send(message)
            return

        if message_type == "http.response.pathsend":
            if not self.started:
                self.started = True
                await self._send_initial()
            await self.send(message)
            return

        if message_type != "http.response.body" or not self.should_compress:
            await self.send(message)
            return

        body = message.get("body", b"")
        more_body = message.get("more_body", False)

        if not self.started:
            self.started = True
            if len(body) < self.minimum_size and not more_body:
                await self._send_initial()
                await self.send(message)
                return

            compressed_body = self._compress(body, more_body=more_body)
            if self.initial_message is not None:
                headers = MutableHeaders(raw=self.initial_message["headers"])
                headers.add_vary_header("Accept-Encoding")
                headers["Content-Encoding"] = "gzip"
                if more_body:
                    if "Content-Length" in headers:
                        del headers["Content-Length"]
                else:
                    headers["Content-Length"] = str(len(compressed_body))
                await self.send(self.initial_message)
            message["body"] = compressed_body
            await self.send(message)
            return

        message["body"] = self._compress(body, more_body=more_body)
        await self.send(message)
