from __future__ import annotations

import hmac
import hashlib
import secrets
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

import aiohttp

EVENTSUB_HMAC_PREFIX = "sha256="


@dataclass(frozen=True, slots=True)
class TwitchSettings:
    client_id: str
    client_secret: str
    redirect_uri: str
    eventsub_secret: str
    public_eventsub_callback_url: str


@dataclass(frozen=True, slots=True)
class TwitchUser:
    id: str
    login: str
    display_name: str
    profile_image_url: str | None

    @property
    def channel_url(self) -> str:
        return f"https://www.twitch.tv/{self.login}"


@dataclass(frozen=True, slots=True)
class TwitchToken:
    access_token: str
    token_type: str


@dataclass(frozen=True, slots=True)
class TwitchStream:
    id: str
    user_id: str
    title: str | None
    thumbnail_url: str | None


class TwitchApiError(RuntimeError):
    pass


class TwitchClient:
    def __init__(self, *, settings: TwitchSettings, session: aiohttp.ClientSession) -> None:
        self.settings = settings
        self.session = session

    def build_authorization_url(self, *, state: str) -> str:
        query = urlencode(
            {
                "client_id": self.settings.client_id,
                "redirect_uri": self.settings.redirect_uri,
                "response_type": "code",
                "scope": "",
                "state": state,
            }
        )
        return f"https://id.twitch.tv/oauth2/authorize?{query}"

    async def exchange_code(self, code: str) -> TwitchToken:
        async with self.session.post(
            "https://id.twitch.tv/oauth2/token",
            data={
                "client_id": self.settings.client_id,
                "client_secret": self.settings.client_secret,
                "code": code,
                "grant_type": "authorization_code",
                "redirect_uri": self.settings.redirect_uri,
            },
        ) as response:
            data = await response.json(content_type=None)
            if response.status >= 400:
                raise TwitchApiError(f"Twitch OAuth token exchange failed: {response.status} {data}")
            return TwitchToken(access_token=str(data["access_token"]), token_type=str(data.get("token_type", "bearer")))

    async def get_user_from_token(self, access_token: str) -> TwitchUser:
        data = await self._helix_get_user(access_token=access_token)
        users = data.get("data", [])
        if not users:
            raise TwitchApiError("Twitch OAuth token did not resolve to a user.")
        return _parse_user(users[0])

    async def get_user_by_login(self, login: str) -> TwitchUser | None:
        token = await self.get_app_access_token()
        data = await self._helix_get_user(access_token=token.access_token, login=login)
        users = data.get("data", [])
        if not users:
            return None
        return _parse_user(users[0])

    async def get_stream_by_user_id(self, user_id: str) -> TwitchStream | None:
        token = await self.get_app_access_token()
        async with self.session.get(
            "https://api.twitch.tv/helix/streams",
            headers={
                "Authorization": f"Bearer {token.access_token}",
                "Client-Id": self.settings.client_id,
            },
            params={"user_id": user_id},
        ) as response:
            data = await response.json(content_type=None)
            if response.status >= 400:
                raise TwitchApiError(f"Twitch stream request failed: {response.status} {data}")
            streams = data.get("data", [])
            if not streams:
                return None
            return _parse_stream(streams[0])

    async def get_app_access_token(self) -> TwitchToken:
        async with self.session.post(
            "https://id.twitch.tv/oauth2/token",
            data={
                "client_id": self.settings.client_id,
                "client_secret": self.settings.client_secret,
                "grant_type": "client_credentials",
            },
        ) as response:
            data = await response.json(content_type=None)
            if response.status >= 400:
                raise TwitchApiError(f"Twitch app token request failed: {response.status} {data}")
            return TwitchToken(access_token=str(data["access_token"]), token_type=str(data.get("token_type", "bearer")))

    async def ensure_eventsub_subscriptions(self, broadcaster_user_id: str) -> None:
        token = await self.get_app_access_token()
        for subscription_type in ("stream.online", "stream.offline", "channel.update"):
            await self._create_eventsub_subscription(
                access_token=token.access_token,
                subscription_type=subscription_type,
                broadcaster_user_id=broadcaster_user_id,
            )

    async def _helix_get_user(self, *, access_token: str, login: str | None = None) -> dict[str, Any]:
        params = {"login": login} if login is not None else None
        async with self.session.get(
            "https://api.twitch.tv/helix/users",
            headers={
                "Authorization": f"Bearer {access_token}",
                "Client-Id": self.settings.client_id,
            },
            params=params,
        ) as response:
            data = await response.json(content_type=None)
            if response.status >= 400:
                raise TwitchApiError(f"Twitch user request failed: {response.status} {data}")
            return data

    async def _create_eventsub_subscription(
        self,
        *,
        access_token: str,
        subscription_type: str,
        broadcaster_user_id: str,
    ) -> None:
        payload = build_eventsub_subscription_payload(
            subscription_type=subscription_type,
            broadcaster_user_id=broadcaster_user_id,
            callback_url=self.settings.public_eventsub_callback_url,
            secret=self.settings.eventsub_secret,
        )
        async with self.session.post(
            "https://api.twitch.tv/helix/eventsub/subscriptions",
            headers={
                "Authorization": f"Bearer {access_token}",
                "Client-Id": self.settings.client_id,
                "Content-Type": "application/json",
            },
            json=payload,
        ) as response:
            data = await response.json(content_type=None)
            if response.status in {202, 409}:
                return
            raise TwitchApiError(f"Twitch EventSub subscription failed: {response.status} {data}")


def generate_oauth_state() -> str:
    return secrets.token_urlsafe(32)


def build_eventsub_subscription_payload(
    *,
    subscription_type: str,
    broadcaster_user_id: str,
    callback_url: str,
    secret: str,
) -> dict[str, Any]:
    return {
        "type": subscription_type,
        "version": "2" if subscription_type == "channel.update" else "1",
        "condition": {"broadcaster_user_id": broadcaster_user_id},
        "transport": {
            "method": "webhook",
            "callback": callback_url,
            "secret": secret,
        },
    }


def verify_eventsub_signature(
    *,
    secret: str,
    message_id: str,
    timestamp: str,
    raw_body: bytes,
    signature: str,
) -> bool:
    message = message_id.encode("utf-8") + timestamp.encode("utf-8") + raw_body
    digest = hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()
    expected = EVENTSUB_HMAC_PREFIX + digest
    return hmac.compare_digest(expected, signature)


def _parse_stream(data: dict[str, Any]) -> TwitchStream:
    return TwitchStream(
        id=str(data["id"]),
        user_id=str(data["user_id"]),
        title=str(data["title"]) if data.get("title") else None,
        thumbnail_url=str(data["thumbnail_url"]) if data.get("thumbnail_url") else None,
    )

def _parse_user(data: dict[str, Any]) -> TwitchUser:
    return TwitchUser(
        id=str(data["id"]),
        login=str(data["login"]),
        display_name=str(data.get("display_name") or data["login"]),
        profile_image_url=(
            str(data["profile_image_url"])
            if data.get("profile_image_url")
            else None
        ),
    )
