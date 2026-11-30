from __future__ import annotations

import json
import logging
from typing import Any

from aiohttp import web

from bot.modules.creators.repository import CreatorRepository
from bot.modules.creators.service import CreatorService
from bot.modules.creators.twitch import TwitchSettings, verify_eventsub_signature

MESSAGE_ID_HEADER = "Twitch-Eventsub-Message-Id"
MESSAGE_TYPE_HEADER = "Twitch-Eventsub-Message-Type"
MESSAGE_SIGNATURE_HEADER = "Twitch-Eventsub-Message-Signature"
MESSAGE_TIMESTAMP_HEADER = "Twitch-Eventsub-Message-Timestamp"
SUBSCRIPTION_TYPE_HEADER = "Twitch-Eventsub-Subscription-Type"


class CreatorWebhookServer:
    def __init__(
        self,
        *,
        service: CreatorService,
        repository: CreatorRepository,
        twitch_settings: TwitchSettings,
        bot,
        host: str,
        port: int,
        oauth_callback_path: str,
        eventsub_callback_path: str,
        logger: logging.Logger,
    ) -> None:
        self.service = service
        self.repository = repository
        self.twitch_settings = twitch_settings
        self.bot = bot
        self.host = host
        self.port = port
        self.oauth_callback_path = oauth_callback_path
        self.eventsub_callback_path = eventsub_callback_path
        self.logger = logger
        self._runner: web.AppRunner | None = None

    async def start(self) -> None:
        if self._runner is not None:
            return
        app = web.Application()
        app.router.add_get(self.oauth_callback_path, self.handle_oauth_callback)
        app.router.add_post(self.eventsub_callback_path, self.handle_eventsub_callback)
        self._runner = web.AppRunner(app)
        await self._runner.setup()
        site = web.TCPSite(self._runner, self.host, self.port)
        await site.start()
        self.logger.info("Started creator webhook server on %s:%s", self.host, self.port)

    async def stop(self) -> None:
        if self._runner is None:
            return
        await self._runner.cleanup()
        self._runner = None

    async def handle_oauth_callback(self, request: web.Request) -> web.Response:
        error = request.query.get("error")
        if error:
            return web.Response(text=f"Twitch authorization failed: {error}", status=400)

        code = request.query.get("code")
        state = request.query.get("state")
        if not code or not state:
            return web.Response(text="Missing Twitch OAuth code or state.", status=400)

        try:
            message = await self.service.complete_twitch_link(state=state, code=code, bot=self.bot)
        except Exception:
            self.logger.exception("Unhandled error completing Twitch OAuth callback.")
            return web.Response(text="Could not complete Twitch link.", status=500)
        return web.Response(text=message, content_type="text/plain")

    async def handle_eventsub_callback(self, request: web.Request) -> web.Response:
        raw_body = await request.read()
        headers = request.headers
        message_id = headers.get(MESSAGE_ID_HEADER, "")
        timestamp = headers.get(MESSAGE_TIMESTAMP_HEADER, "")
        signature = headers.get(MESSAGE_SIGNATURE_HEADER, "")
        if not message_id or not timestamp or not signature:
            return web.Response(status=400, text="Missing Twitch EventSub signature headers.")

        if not verify_eventsub_signature(
            secret=self.twitch_settings.eventsub_secret,
            message_id=message_id,
            timestamp=timestamp,
            raw_body=raw_body,
            signature=signature,
        ):
            return web.Response(status=403, text="Invalid Twitch EventSub signature.")

        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except json.JSONDecodeError:
            return web.Response(status=400, text="Invalid JSON.")

        message_type = headers.get(MESSAGE_TYPE_HEADER, "")
        if message_type == "webhook_callback_verification":
            challenge = payload.get("challenge")
            if not isinstance(challenge, str):
                return web.Response(status=400, text="Missing challenge.")
            return web.Response(text=challenge, content_type="text/plain")

        if message_type == "revocation":
            self.logger.warning("Twitch EventSub subscription revoked: %s", payload)
            return web.Response(status=204)

        if message_type != "notification":
            return web.Response(status=204)

        if not await self.repository.add_processed_eventsub_message(message_id):
            return web.Response(status=204)

        try:
            await self._handle_notification(headers.get(SUBSCRIPTION_TYPE_HEADER, ""), payload)
        except Exception:
            # Release the claim so Twitch's retry can actually process the event.
            await self.repository.database.execute(
                "DELETE FROM creator_processed_eventsub_messages WHERE message_id = ?",
                (message_id,),
            )
            self.logger.exception("Failed Twitch EventSub notification %s", message_id)
            return web.Response(status=500, text="Could not process notification.")
        return web.Response(status=204)

    async def _handle_notification(self, subscription_type: str, payload: dict[str, Any]) -> None:
        event = payload.get("event", {})
        if not isinstance(event, dict):
            return

        broadcaster_user_id = event.get("broadcaster_user_id")
        if not isinstance(broadcaster_user_id, str):
            return

        if subscription_type == "stream.online":
            live_session_id = str(event.get("id") or broadcaster_user_id)
            await self.service.handle_stream_online(
                broadcaster_user_id=broadcaster_user_id,
                title=_optional_str(event.get("title")),
                thumbnail_url=_optional_str(event.get("thumbnail_url")),
                live_session_id=live_session_id,
                bot=self.bot,
            )
        elif subscription_type == "stream.offline":
            await self.service.handle_stream_offline(broadcaster_user_id=broadcaster_user_id, bot=self.bot)
        elif subscription_type == "channel.update":
            await self.service.handle_channel_update(
                broadcaster_user_id=broadcaster_user_id,
                title=_optional_str(event.get("title")),
                bot=self.bot,
            )


def _optional_str(value: object) -> str | None:
    return str(value) if value is not None and str(value).strip() else None
