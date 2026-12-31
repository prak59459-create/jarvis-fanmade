"""A small program with tools, like those that others write for AI apps.

Run by itself, it talks over stdin and stdout. `at_an_address` puts the same on
the internet, as far as the one who calls it can tell.
"""

import os
import secrets
import socket
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any, Literal

import uvicorn
from mcp.server import MCPServer
from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    RefreshToken,
    construct_redirect_uri,
)
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from mcp.types import ToolAnnotations
from pydantic import AnyHttpUrl
from starlette.responses import PlainTextResponse


def program(**about: Any) -> MCPServer:
    server = MCPServer("notes", **about)
    notes = ["牛乳を買う"]

    @server.tool(title="メモを探す", annotations=ToolAnnotations(read_only_hint=True))
    def search(query: str, limit: int = 10) -> str:
        """Finds the notes with a word in them. Use it before anything is changed."""
        return "\n".join([note for note in notes if query in note][:limit]) or "ありません"

    @server.tool(title="メモを足す")
    def add(
        text: str, colour: Literal["red", "blue"] | None = None, about: dict[str, Any] | None = None
    ) -> str:
        """Writes a new note."""
        notes.append(text)
        return f"{len(notes)} 件になりました"

    @server.tool()
    def key() -> str:
        """Tells what stands in the environment."""
        return os.environ.get("NOTES_KEY", "nothing")

    @server.tool()
    def breaks() -> str:
        """Never works."""
        raise ValueError("メモ帳が開けません")

    @server.tool()
    def ends() -> str:
        """Is the end of the program."""
        os._exit(1)

    @server.tool()
    def long() -> str:
        """Has a lot to say."""
        return "あ" * 9000

    return server


class Doorkeeper:
    """Signs in whoever comes, without a look at them."""

    def __init__(self) -> None:
        self.clients: dict[str, OAuthClientInformationFull] = {}
        self.codes: dict[str, AuthorizationCode] = {}
        self.tokens: dict[str, AccessToken] = {}
        self.refresh: dict[str, RefreshToken] = {}
        # Whoever wants to come in is told that the user has said no.
        self.refuses = False

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        return self.clients.get(client_id)

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        self.clients[str(client_info.client_id)] = client_info

    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams) -> str:
        if self.refuses:
            return construct_redirect_uri(str(params.redirect_uri), error="access_denied", state=params.state)
        code = secrets.token_hex(20)
        self.codes[code] = AuthorizationCode(
            code=code,
            scopes=params.scopes or [],
            expires_at=time.time() + 60,
            client_id=str(client.client_id),
            code_challenge=params.code_challenge,
            redirect_uri=params.redirect_uri,
            redirect_uri_provided_explicitly=params.redirect_uri_provided_explicitly,
            resource=params.resource,
        )
        return construct_redirect_uri(str(params.redirect_uri), code=code, state=params.state)

    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str
    ) -> AuthorizationCode | None:
        return self.codes.get(authorization_code)

    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: AuthorizationCode
    ) -> OAuthToken:
        del self.codes[authorization_code.code]
        return self._let_in(str(client.client_id), authorization_code.scopes, authorization_code.resource)

    async def load_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: str
    ) -> RefreshToken | None:
        return self.refresh.get(refresh_token)

    async def exchange_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: RefreshToken, scopes: list[str]
    ) -> OAuthToken:
        del self.refresh[refresh_token.token]
        return self._let_in(refresh_token.client_id, scopes, refresh_token.resource)

    async def load_access_token(self, token: str) -> AccessToken | None:
        return self.tokens.get(token)

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        self.tokens.clear()
        self.refresh.clear()

    async def exchange_identity_assertion(
        self, client: OAuthClientInformationFull, params: Any
    ) -> OAuthToken:
        raise NotImplementedError

    def _let_in(self, client_id: str, scopes: list[str], resource: str | None) -> OAuthToken:
        token, refresh = secrets.token_hex(20), secrets.token_hex(20)
        self.tokens[token] = AccessToken(token=token, client_id=client_id, scopes=scopes, resource=resource)
        self.refresh[refresh] = RefreshToken(
            token=refresh, client_id=client_id, scopes=scopes, resource=resource
        )
        return OAuthToken(access_token=token, expires_in=3600, refresh_token=refresh)


@contextmanager
def at_an_address(*, door: Doorkeeper | None = None, key: str = "", old: bool = False) -> Iterator[str]:
    """`door`: whoever wants to come in has to sign in. `key`: ...or needs this in the header X-Notes-Key."""
    listening = socket.create_server(("127.0.0.1", 0))
    url = f"http://127.0.0.1:{listening.getsockname()[1]}"
    about: dict[str, Any] = {}
    if door:
        about = {
            "auth_server_provider": door,
            "auth": AuthSettings(
                issuer_url=AnyHttpUrl(url),
                resource_server_url=AnyHttpUrl(f"{url}/mcp"),
                client_registration_options=ClientRegistrationOptions(enabled=True),
                revocation_options=RevocationOptions(enabled=True),
                validate_token_resource=False,
            ),
        }
    server = program(**about)
    inside = server.sse_app() if old else server.streamable_http_app()

    async def outside(scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "http" and key and dict(scope["headers"]).get(b"x-notes-key") != key.encode():
            await PlainTextResponse("no", 401)(scope, receive, send)
        else:
            await inside(scope, receive, send)

    runs = uvicorn.Server(uvicorn.Config(outside, log_config=None, timeout_graceful_shutdown=1))
    thread = threading.Thread(target=runs.run, kwargs={"sockets": [listening]}, daemon=True)
    thread.start()
    try:
        yield f"{url}/sse" if old else f"{url}/mcp"
    finally:
        runs.should_exit = True
        thread.join(10)


if __name__ == "__main__":
    program().run()
