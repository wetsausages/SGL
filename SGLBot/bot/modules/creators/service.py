from __future__ import annotations

import logging
from urllib.parse import urlparse

import discord

from bot.modules.creators.dashboard import CreatorDashboardRenderer
from bot.modules.creators.models import CreatorPlatformAccount, CreatorsConfig
from bot.modules.creators.repository import CreatorRepository
from bot.modules.creators.twitch import TwitchClient, generate_oauth_state

OAUTH_STATE_TTL_SECONDS = 900


class CreatorService:
    def __init__(
        self,
        *,
        config: CreatorsConfig,
        repository: CreatorRepository,
        dashboard: CreatorDashboardRenderer,
        twitch_client: TwitchClient,
        logger: logging.Logger,
    ) -> None:
        self.config = config
        self.repository = repository
        self.dashboard = dashboard
        self.twitch_client = twitch_client
        self.logger = logger

    async def create_twitch_link_url(self, guild: discord.Guild, member: discord.Member) -> str:
        state = generate_oauth_state()
        await self.repository.create_oauth_state(
            state=state,
            guild_id=guild.id,
            discord_user_id=member.id,
            display_name=member.display_name,
            avatar_url=str(member.display_avatar.url) if member.display_avatar else None,
            ttl_seconds=OAUTH_STATE_TTL_SECONDS,
        )
        return self.twitch_client.build_authorization_url(state=state)

    async def complete_twitch_link(self, *, state: str, code: str, bot: discord.Client) -> str:
        oauth_state = await self.repository.consume_oauth_state(state)
        if oauth_state is None:
            return "This Twitch link request is invalid or expired. Run /creator link again."

        token = await self.twitch_client.exchange_code(code)
        twitch_user = await self.twitch_client.get_user_from_token(token.access_token)
        profile = await self.repository.upsert_profile(
            guild_id=oauth_state.guild_id,
            discord_user_id=oauth_state.discord_user_id,
            display_name=oauth_state.display_name,
            avatar_url=oauth_state.avatar_url or twitch_user.profile_image_url,
        )
        account = await self.repository.upsert_platform_account(
            creator_profile_id=profile.id,
            platform="twitch",
            platform_user_id=twitch_user.id,
            platform_username=twitch_user.display_name,
            channel_url=twitch_user.channel_url,
        )
        await self._ensure_twitch_subscriptions(account)
        await self._sync_twitch_live_status(account)
        await self._refresh_guild_dashboard(bot, oauth_state.guild_id)
        return "Twitch account linked. You can close this tab and return to Discord."

    async def link_youtube(
        self,
        guild: discord.Guild,
        member: discord.Member,
        channel_url: str,
        channel_name: str | None,
    ) -> str:
        normalized_url = _normalize_youtube_url(channel_url)
        if normalized_url is None:
            return "That does not look like a supported YouTube channel URL."

        profile = await self.repository.upsert_profile(
            guild_id=guild.id,
            discord_user_id=member.id,
            display_name=member.display_name,
            avatar_url=str(member.display_avatar.url) if member.display_avatar else None,
        )
        await self.repository.upsert_platform_account(
            creator_profile_id=profile.id,
            platform="youtube",
            platform_user_id=normalized_url.lower(),
            platform_username=_clean_platform_link_name(channel_name),
            channel_url=normalized_url,
        )
        await self.dashboard.refresh_dashboard(guild)
        return "Linked your YouTube channel to the creator dashboard."

    async def unlink_twitch(self, guild: discord.Guild, member: discord.Member) -> str:
        profile = await self.repository.get_profile(guild.id, member.id)
        if profile is None:
            return "You do not have a creator profile yet."

        await self.repository.deactivate_platform_account(profile.id, "twitch")
        await self.dashboard.refresh_dashboard(guild)
        return "Unlinked your Twitch account from the creator dashboard."

    async def unlink_youtube(self, guild: discord.Guild, member: discord.Member) -> str:
        profile = await self.repository.get_profile(guild.id, member.id)
        if profile is None:
            return "You do not have a creator profile yet."

        await self.repository.deactivate_platform_account(profile.id, "youtube")
        await self.dashboard.refresh_dashboard(guild)
        return "Unlinked your YouTube channel from the creator dashboard."

    async def get_profile_summary(self, guild: discord.Guild, member: discord.Member) -> str:
        profile = await self.repository.get_profile(guild.id, member.id)
        if profile is None:
            return "You do not have a creator profile yet. Link Twitch or YouTube with `/creator link`."

        twitch_account = await self.repository.get_platform_account_by_profile(profile.id, "twitch")
        youtube_account = await self.repository.get_platform_account_by_profile(profile.id, "youtube")
        lines = [f"Creator profile: {profile.display_name}"]
        if twitch_account is not None and twitch_account.is_active:
            status = await self.repository.get_live_status(twitch_account.id)
            live_text = "LIVE" if status is not None and status.is_live else "OFFLINE"
            lines.append(f"Twitch: {twitch_account.channel_url}")
            lines.append(f"Status: {live_text}")
        else:
            lines.append("Twitch: not linked")
        if youtube_account is not None and youtube_account.is_active:
            lines.append(f"YouTube: {youtube_account.channel_url}")
        else:
            lines.append("YouTube: not linked")
        return "\n".join(lines)

    async def update_profile(
        self,
        guild: discord.Guild,
        member: discord.Member,
        display_name: str | None,
        avatar_url: str | None,
        youtube_name: str | None = None,
    ) -> str:
        profile = await self.repository.get_profile(guild.id, member.id)
        if profile is None:
            return "You do not have a creator profile yet. Link Twitch or YouTube with `/creator link`."

        updated = await self.repository.update_profile(
            guild_id=guild.id,
            discord_user_id=member.id,
            display_name=_clean_display_name(display_name) if display_name else profile.display_name,
            avatar_url=avatar_url.strip() if avatar_url and avatar_url.strip() else profile.avatar_url,
        )
        if updated is None:
            return "Could not update your creator profile."

        if youtube_name is not None:
            await self.repository.update_platform_username(
                creator_profile_id=profile.id,
                platform="youtube",
                platform_username=_clean_platform_link_name(youtube_name),
            )

        await self.dashboard.refresh_dashboard(guild)
        return "Updated your creator profile."

    async def refresh_dashboard(self, guild: discord.Guild) -> str:
        await self.dashboard.refresh_dashboard(guild)
        return "Creator dashboard refreshed."

    async def repair_twitch_subscriptions(self) -> None:
        if not self.config.twitch.enabled:
            return
        for account in await self.repository.list_active_platform_accounts("twitch"):
            await self._ensure_twitch_subscriptions(account)

    async def reconcile_twitch_statuses(self, bot: discord.Client) -> None:
        """Recover missed events and stale startup state without requiring a relink."""
        if not self.config.twitch.enabled:
            return
        guild_ids: set[int] = set()
        for account in await self.repository.list_active_platform_accounts("twitch"):
            try:
                await self._sync_twitch_live_status(account)
                row = await self.repository.database.fetch_one(
                    "SELECT guild_id FROM creator_profiles WHERE id = ?",
                    (account.creator_profile_id,),
                )
                if row is not None:
                    guild_ids.add(int(row["guild_id"]))
            except Exception:
                self.logger.exception("Could not sync Twitch status for broadcaster %s", account.platform_user_id)
        # Refresh once per guild, including unchanged statuses: a previous Discord
        # edit may have failed after the database was successfully updated.
        for guild_id in guild_ids:
            try:
                await self._refresh_guild_dashboard(bot, guild_id)
            except Exception:
                self.logger.exception("Could not refresh creator dashboard for guild %s", guild_id)

    async def handle_stream_online(
        self,
        *,
        broadcaster_user_id: str,
        title: str | None,
        thumbnail_url: str | None,
        live_session_id: str,
        bot: discord.Client,
    ) -> None:
        account = await self.repository.get_active_platform_account("twitch", broadcaster_user_id)
        if account is None:
            return

        previous = await self.repository.get_live_status(account.id)
        current_stream = await self.twitch_client.get_stream_by_user_id(broadcaster_user_id)
        if current_stream is not None:
            title = current_stream.title
            thumbnail_url = current_stream.thumbnail_url
            live_session_id = current_stream.id

        status = await self.repository.mark_live(
            platform_account_id=account.id,
            title=title,
            thumbnail_url=thumbnail_url,
        )
        await self._refresh_dashboards_for_account(bot, account)

        should_alert = (
            self.config.enable_live_alerts
            and self.config.alert_channel_id is not None
            and (previous is None or not previous.is_live or previous.last_alerted_live_session_id != live_session_id)
        )
        if should_alert:
            await self._send_basic_live_alert(bot, account)
            await self.repository.mark_live_alerted(platform_account_id=status.platform_account_id, live_session_id=live_session_id)

    async def handle_stream_offline(self, *, broadcaster_user_id: str, bot: discord.Client) -> None:
        account = await self.repository.get_active_platform_account("twitch", broadcaster_user_id)
        if account is None:
            return

        current_stream = await self.twitch_client.get_stream_by_user_id(broadcaster_user_id)
        if current_stream is not None:
            await self.repository.mark_live(
                platform_account_id=account.id,
                title=current_stream.title,
                thumbnail_url=current_stream.thumbnail_url,
            )
        else:
            await self.repository.mark_offline(account.id)
        await self._refresh_dashboards_for_account(bot, account)

    async def handle_channel_update(self, *, broadcaster_user_id: str, title: str | None, bot: discord.Client) -> None:
        account = await self.repository.get_active_platform_account("twitch", broadcaster_user_id)
        if account is None:
            return
        status = await self.repository.get_live_status(account.id)
        if status is None or not status.is_live:
            return
        await self.repository.mark_live(platform_account_id=account.id, title=title, thumbnail_url=status.thumbnail_url)
        await self._refresh_dashboards_for_account(bot, account)

    async def _ensure_twitch_subscriptions(self, account: CreatorPlatformAccount) -> None:
        try:
            await self.twitch_client.ensure_eventsub_subscriptions(account.platform_user_id)
        except Exception:
            self.logger.exception("Could not ensure Twitch EventSub subscriptions for broadcaster %s", account.platform_user_id)

    async def _sync_twitch_live_status(self, account: CreatorPlatformAccount) -> None:
        current_stream = await self.twitch_client.get_stream_by_user_id(account.platform_user_id)
        if current_stream is None:
            await self.repository.mark_offline(account.id)
            return

        await self.repository.mark_live(
            platform_account_id=account.id,
            title=current_stream.title,
            thumbnail_url=current_stream.thumbnail_url,
        )

    async def _refresh_dashboards_for_account(self, bot: discord.Client, account: CreatorPlatformAccount) -> None:
        row = await self.repository.database.fetch_one("SELECT guild_id FROM creator_profiles WHERE id = ?", (account.creator_profile_id,))
        if row is None:
            return
        await self._refresh_guild_dashboard(bot, int(row["guild_id"]))

    async def _refresh_guild_dashboard(self, bot: discord.Client, guild_id: int) -> None:
        guild = bot.get_guild(guild_id)
        if guild is None:
            self.logger.warning("Cannot refresh creator dashboard; guild %s is not cached", guild_id)
            return
        await self.dashboard.refresh_dashboard(guild)

    async def _send_basic_live_alert(self, bot: discord.Client, account: CreatorPlatformAccount) -> None:
        if self.config.alert_channel_id is None:
            return
        channel = bot.get_channel(self.config.alert_channel_id)
        if channel is None:
            try:
                channel = await bot.fetch_channel(self.config.alert_channel_id)
            except (discord.Forbidden, discord.NotFound):
                return
        if not isinstance(channel, discord.TextChannel):
            return

        row = await self.repository.database.fetch_one("SELECT discord_user_id FROM creator_profiles WHERE id = ?", (account.creator_profile_id,))
        mention = f"<@{int(row['discord_user_id'])}>" if row is not None else account.platform_username
        await channel.send(f"{mention} is live on Twitch: {account.channel_url}")


def _clean_display_name(value: str) -> str:
    normalized = " ".join(value.strip().split())
    return normalized[:100] if normalized else "Creator"


def _normalize_youtube_url(value: str) -> str | None:
    candidate = value.strip()
    if not candidate:
        return None
    if "://" not in candidate:
        candidate = "https://" + candidate

    parsed = urlparse(candidate)
    host = parsed.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    if host not in {"youtube.com", "m.youtube.com"}:
        return None

    path = parsed.path.rstrip("/")
    if not path:
        return None
    if not path.startswith(("/@", "/channel/", "/c/", "/user/")):
        return None

    return parsed._replace(scheme="https", netloc="www.youtube.com", path=path).geturl()


def _clean_platform_link_name(value: str | None) -> str:
    if value is None:
        return "Link"
    normalized = " ".join(value.strip().split())
    return normalized[:100] if normalized else "Link"
