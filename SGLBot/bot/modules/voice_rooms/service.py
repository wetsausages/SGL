from __future__ import annotations

import logging
import re
import sqlite3

import discord

from bot.modules.voice_rooms.ids import InvalidJoinCode, generate_join_code, normalize_join_code
from bot.modules.voice_rooms.models import RoomStatus, VoiceRoomConfig, VoiceRoomRecord, VoiceRoomResult
from bot.modules.voice_rooms.repository import VoiceRoomRepository


class VoiceRoomService:
    def __init__(
        self,
        *,
        config: VoiceRoomConfig,
        repository: VoiceRoomRepository,
        logger: logging.Logger,
    ) -> None:
        self.config = config
        self.repository = repository
        self.logger = logger

    async def create_room(
        self,
        guild: discord.Guild,
        owner: discord.Member,
        name: str,
        join_code: str | None = None,
    ) -> VoiceRoomResult:
        existing = await self.repository.get_active_room_by_owner(guild.id, owner.id)
        if existing is not None:
            return VoiceRoomResult(
                ok=False,
                message=f"You already own an active voice room with join code `{existing.join_code}`.",
                room=existing,
            )

        normalized_join_code = await self._resolve_new_join_code(guild.id, join_code)
        if isinstance(normalized_join_code, VoiceRoomResult):
            return normalized_join_code

        category_result = await self._resolve_category(guild)
        if isinstance(category_result, str):
            return VoiceRoomResult(ok=False, message=category_result)

        room_name = _normalize_room_name(name)
        voice_overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False, connect=False),
            owner: discord.PermissionOverwrite(view_channel=True, connect=True),
        }
        text_overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False, send_messages=False),
            owner: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True),
        }

        try:
            channel = await guild.create_voice_channel(
                room_name,
                category=category_result,
                overwrites=voice_overwrites,
                reason=f"Ephemeral voice room created by {owner} ({owner.id})",
            )
        except discord.Forbidden:
            return VoiceRoomResult(ok=False, message="The bot cannot create voice channels in the configured category.")

        text_channel: discord.TextChannel | None = None
        if self.config.create_text_channel:
            try:
                text_channel = await guild.create_text_channel(
                    _normalize_text_channel_name(room_name, self.config.text_channel_name_suffix),
                    category=category_result,
                    overwrites=text_overwrites,
                    reason=f"Ephemeral voice room text channel created by {owner} ({owner.id})",
                )
                await self._post_temporary_channel_notice(text_channel)
            except discord.Forbidden:
                await self._delete_created_channels(
                    channel,
                    text_channel,
                    reason="Cleaning up voice room after paired text channel setup failure",
                )
                return VoiceRoomResult(
                    ok=False,
                    message="The bot cannot create and write to text channels in the configured category.",
                )

        try:
            room_pk = await self.repository.create_room(
                guild_id=guild.id,
                channel_id=channel.id,
                text_channel_id=text_channel.id if text_channel is not None else None,
                owner_user_id=owner.id,
                join_code=normalized_join_code,
                name=room_name,
                max_lifetime_minutes=self.config.max_room_lifetime_minutes,
            )
            await self.repository.add_whitelist_user(room_pk, owner.id, owner.id)
        except sqlite3.IntegrityError:
            await self._delete_created_channels(channel, text_channel, reason="Cleaning up voice room after duplicate persistence failure")
            return VoiceRoomResult(ok=False, message="That join code or owner already has an active room.")
        except Exception:
            await self._delete_created_channels(channel, text_channel, reason="Cleaning up voice room after persistence failure")
            raise

        room = await self.repository.get_active_room_by_id(room_pk)
        return VoiceRoomResult(
            ok=True,
            message=_format_create_message(channel, text_channel, normalized_join_code),
            room=room,
            channel=channel,
            text_channel=text_channel,
        )

    async def join_room(self, guild: discord.Guild, user: discord.Member, join_code: str) -> VoiceRoomResult:
        room = await self._get_active_room_from_join_code(guild, join_code)
        if room is None:
            return VoiceRoomResult(ok=False, message="No active voice room exists for that join code.")

        if await self.repository.is_blacklisted(room.id, user.id):
            return VoiceRoomResult(ok=False, message="You are blocked from joining that voice room.", room=room)

        channel = await self._resolve_voice_channel(guild, room)
        if channel is None:
            await self.repository.mark_room_status(room.id, "deleted")
            return VoiceRoomResult(ok=False, message="That voice room channel no longer exists.", room=room)

        text_channel = await self._resolve_text_channel(guild, room)
        await self.repository.add_whitelist_user(room.id, user.id, user.id)
        await self._grant_user_access(channel, user)
        if text_channel is not None:
            await self._grant_user_text_access(text_channel, user)

        return VoiceRoomResult(
            ok=True,
            message=_format_access_granted_message(channel, text_channel),
            room=room,
            channel=channel,
            text_channel=text_channel,
        )

    async def get_owned_room(self, guild: discord.Guild, owner: discord.Member) -> VoiceRoomResult:
        room = await self.repository.get_active_room_by_owner(guild.id, owner.id)
        if room is None:
            return VoiceRoomResult(ok=False, message="You do not own an active voice room.")

        channel = await self._resolve_voice_channel(guild, room)
        text_channel = await self._resolve_text_channel(guild, room)
        return VoiceRoomResult(
            ok=True,
            message=_format_room_summary(room, channel, text_channel),
            room=room,
            channel=channel,
            text_channel=text_channel,
        )

    async def change_join_code(
        self,
        guild: discord.Guild,
        owner: discord.Member,
        join_code: str,
    ) -> VoiceRoomResult:
        room = await self.repository.get_active_room_by_owner(guild.id, owner.id)
        if room is None:
            return VoiceRoomResult(ok=False, message="You do not own an active voice room.")

        normalized_join_code = await self._resolve_new_join_code(guild.id, join_code, exclude_room_id=room.id)
        if isinstance(normalized_join_code, VoiceRoomResult):
            return normalized_join_code

        try:
            await self.repository.update_join_code(room.id, normalized_join_code)
        except sqlite3.IntegrityError:
            return VoiceRoomResult(ok=False, message="That join code is already in use by another active room.", room=room)

        updated_room = await self.repository.get_active_room_by_id(room.id)
        return VoiceRoomResult(
            ok=True,
            message=f"Updated this room's join code to `{normalized_join_code}`.",
            room=updated_room or room,
        )

    async def invite_user(self, guild: discord.Guild, owner: discord.Member, target: discord.Member) -> VoiceRoomResult:
        room_result = await self._get_owned_room_for_management(guild, owner)
        if not room_result.ok or room_result.room is None:
            return room_result

        room = room_result.room
        channel = await self._require_channel(guild, room)
        if isinstance(channel, VoiceRoomResult):
            return channel

        if await self.repository.is_blacklisted(room.id, target.id):
            return VoiceRoomResult(ok=False, message=f"{target.mention} is blacklisted from this room.", room=room)

        text_channel = await self._resolve_text_channel(guild, room)
        await self.repository.add_whitelist_user(room.id, target.id, owner.id)
        await self._grant_user_access(channel, target)
        if text_channel is not None:
            await self._grant_user_text_access(text_channel, target)
        return VoiceRoomResult(ok=True, message=f"Invited {target.mention} to {channel.mention}.", room=room, channel=channel, text_channel=text_channel)

    async def remove_user(self, guild: discord.Guild, owner: discord.Member, target: discord.Member) -> VoiceRoomResult:
        room_result = await self._get_owned_room_for_management(guild, owner)
        if not room_result.ok or room_result.room is None:
            return room_result

        room = room_result.room
        if target.id == room.owner_user_id:
            return VoiceRoomResult(ok=False, message="The room owner cannot be removed from their own room.", room=room)

        channel = await self._require_channel(guild, room)
        if isinstance(channel, VoiceRoomResult):
            return channel

        text_channel = await self._resolve_text_channel(guild, room)
        await self.repository.remove_whitelist_user(room.id, target.id)
        await self._remove_user_access(channel, target)
        if text_channel is not None:
            await self._remove_user_text_access(text_channel, target)
        return VoiceRoomResult(ok=True, message=f"Removed {target.mention} from {channel.mention}.", room=room, channel=channel, text_channel=text_channel)

    async def ban_user(self, guild: discord.Guild, owner: discord.Member, target: discord.Member) -> VoiceRoomResult:
        room_result = await self._get_owned_room_for_management(guild, owner)
        if not room_result.ok or room_result.room is None:
            return room_result

        room = room_result.room
        if target.id == room.owner_user_id:
            return VoiceRoomResult(ok=False, message="The room owner cannot be banned from their own room.", room=room)

        channel = await self._require_channel(guild, room)
        if isinstance(channel, VoiceRoomResult):
            return channel

        text_channel = await self._resolve_text_channel(guild, room)
        await self.repository.add_blacklist_user(room.id, target.id, owner.id)
        await self.repository.remove_whitelist_user(room.id, target.id)
        await self._remove_user_access(channel, target)
        if text_channel is not None:
            await self._remove_user_text_access(text_channel, target)
        return VoiceRoomResult(ok=True, message=f"Blacklisted {target.mention} from {channel.mention}.", room=room, channel=channel, text_channel=text_channel)

    async def unban_user(self, guild: discord.Guild, owner: discord.Member, target: discord.Member) -> VoiceRoomResult:
        room_result = await self._get_owned_room_for_management(guild, owner)
        if not room_result.ok or room_result.room is None:
            return room_result

        room = room_result.room
        await self.repository.remove_blacklist_user(room.id, target.id)
        return VoiceRoomResult(ok=True, message=f"Removed {target.mention} from the room blacklist.", room=room)

    async def close_room(self, guild: discord.Guild, owner: discord.Member, *, status: RoomStatus = "closed") -> VoiceRoomResult:
        room_result = await self._get_owned_room_for_management(guild, owner)
        if not room_result.ok or room_result.room is None:
            return room_result

        return await self.close_room_record(guild, room_result.room, status=status)

    async def close_room_record(
        self,
        guild: discord.Guild,
        room: VoiceRoomRecord,
        *,
        status: RoomStatus,
    ) -> VoiceRoomResult:
        text_channel = await self._resolve_text_channel(guild, room)
        channel = await self._resolve_voice_channel(guild, room)

        if text_channel is not None:
            try:
                await text_channel.delete(reason=f"Ephemeral voice room {status}")
            except discord.Forbidden:
                return VoiceRoomResult(ok=False, message="The bot cannot delete that voice room text channel.", room=room)

        if channel is not None:
            try:
                await channel.delete(reason=f"Ephemeral voice room {status}")
            except discord.Forbidden:
                return VoiceRoomResult(ok=False, message="The bot cannot delete that voice room channel.", room=room)

        await self.repository.mark_room_status(room.id, status)
        return VoiceRoomResult(ok=True, message=f"Closed voice room `{room.join_code}`.", room=room)

    async def handle_voice_state_update(
        self,
        member: discord.Member,
        before: discord.VoiceState,
        after: discord.VoiceState,
    ) -> None:
        channels: dict[int, object] = {}
        for channel in (before.channel, after.channel):
            if _looks_like_voice_state_channel(channel):
                channels[channel.id] = channel

        for channel in channels.values():
            room = await self.repository.get_active_room_by_channel(channel.guild.id, channel.id)
            if room is None:
                continue

            if channel.members:
                await self.repository.clear_empty_since(room.id)
            else:
                await self.repository.set_empty_since_now(room.id)

    async def handle_guild_channel_delete(self, channel: discord.abc.GuildChannel) -> None:
        if not _looks_like_guild_channel(channel):
            return

        room = await self.repository.get_active_room_by_channel(channel.guild.id, channel.id)
        if room is not None:
            await self.repository.mark_room_status(room.id, "deleted")
            return

        text_room = await self.repository.get_active_room_by_text_channel(channel.guild.id, channel.id)
        if text_room is not None:
            await self.repository.clear_text_channel(text_room.id)

    async def run_cleanup_once(self, bot: discord.Client) -> None:
        closed_room_ids = await self._mark_missing_channels_deleted(bot)

        for room in await self.repository.find_expired_rooms():
            result = await self._close_room_for_cleanup(bot, room, status="expired")
            if result.ok:
                closed_room_ids.add(room.id)

        for room in await self.repository.find_rooms_empty_past_grace(self.config.empty_grace_seconds):
            if room.id in closed_room_ids:
                continue
            await self._close_room_for_cleanup(bot, room, status="closed")

        await self.repository.delete_historical_closed_rooms(self.config.closed_room_retention_days)

    async def _mark_missing_channels_deleted(self, bot: discord.Client) -> set[int]:
        deleted_room_ids: set[int] = set()
        for room in await self.repository.find_active_rooms():
            guild = bot.get_guild(room.guild_id)
            if guild is None:
                await self.repository.mark_room_status(room.id, "deleted")
                deleted_room_ids.add(room.id)
                continue

            if await self._resolve_voice_channel(guild, room) is None:
                await self.repository.mark_room_status(room.id, "deleted")
                deleted_room_ids.add(room.id)
                continue

            if room.text_channel_id is not None and await self._resolve_text_channel(guild, room) is None:
                await self.repository.clear_text_channel(room.id)

        return deleted_room_ids

    async def _close_room_for_cleanup(
        self,
        bot: discord.Client,
        room: VoiceRoomRecord,
        *,
        status: RoomStatus,
    ) -> VoiceRoomResult:
        guild = bot.get_guild(room.guild_id)
        if guild is None:
            await self.repository.mark_room_status(room.id, status)
            return VoiceRoomResult(ok=True, message=f"Marked voice room `{room.join_code}` as {status}.", room=room)

        result = await self.close_room_record(guild, room, status=status)
        if not result.ok:
            self.logger.warning("Could not close voice room %s during cleanup: %s", room.id, result.message)
        return result

    async def _get_owned_room_for_management(self, guild: discord.Guild, owner: discord.Member) -> VoiceRoomResult:
        room = await self.repository.get_active_room_by_owner(guild.id, owner.id)
        if room is None:
            return VoiceRoomResult(ok=False, message="You do not own an active voice room.")
        return VoiceRoomResult(ok=True, message="Room found.", room=room)

    async def _get_active_room_from_join_code(self, guild: discord.Guild, join_code: str) -> VoiceRoomRecord | None:
        try:
            normalized_join_code = normalize_join_code(join_code)
        except InvalidJoinCode:
            return None
        return await self.repository.get_active_room_by_join_code(guild.id, normalized_join_code)

    async def _resolve_new_join_code(
        self,
        guild_id: int,
        join_code: str | None,
        *,
        exclude_room_id: int | None = None,
    ) -> str | VoiceRoomResult:
        if join_code is not None and join_code.strip():
            try:
                normalized_join_code = normalize_join_code(join_code)
            except InvalidJoinCode as exc:
                return VoiceRoomResult(ok=False, message=str(exc))

            existing = await self.repository.get_active_room_by_join_code(guild_id, normalized_join_code)
            if existing is not None and existing.id != exclude_room_id:
                return VoiceRoomResult(ok=False, message="That join code is already in use by another active room.")
            return normalized_join_code

        for _ in range(20):
            generated = generate_join_code()
            if await self.repository.get_active_room_by_join_code(guild_id, generated) is None:
                return generated
        raise RuntimeError("Could not generate a unique voice room join code after 20 attempts.")

    async def _resolve_category(self, guild: discord.Guild) -> discord.CategoryChannel | str:
        channel = guild.get_channel(self.config.category_id)
        if channel is None:
            try:
                channel = await guild.fetch_channel(self.config.category_id)
            except (discord.Forbidden, discord.NotFound):
                channel = None

        if not isinstance(channel, discord.CategoryChannel):
            return "Configured voice room category does not exist or is not a category."
        return channel

    async def _resolve_voice_channel(self, guild: discord.Guild, room: VoiceRoomRecord) -> discord.VoiceChannel | None:
        channel = guild.get_channel(room.channel_id)
        if channel is None:
            try:
                channel = await guild.fetch_channel(room.channel_id)
            except (discord.Forbidden, discord.NotFound):
                channel = None

        if isinstance(channel, discord.VoiceChannel):
            return channel
        return None

    async def _resolve_text_channel(self, guild: discord.Guild, room: VoiceRoomRecord) -> discord.TextChannel | None:
        if room.text_channel_id is None:
            return None

        channel = guild.get_channel(room.text_channel_id)
        if channel is None:
            try:
                channel = await guild.fetch_channel(room.text_channel_id)
            except (discord.Forbidden, discord.NotFound):
                channel = None

        if isinstance(channel, discord.TextChannel):
            return channel
        return None

    async def _require_channel(self, guild: discord.Guild, room: VoiceRoomRecord) -> discord.VoiceChannel | VoiceRoomResult:
        channel = await self._resolve_voice_channel(guild, room)
        if channel is None:
            await self.repository.mark_room_status(room.id, "deleted")
            return VoiceRoomResult(ok=False, message="That voice room channel no longer exists.", room=room)
        return channel

    async def _grant_user_access(self, channel: discord.VoiceChannel, user: discord.Member) -> None:
        await channel.set_permissions(
            user,
            view_channel=True,
            connect=True,
            reason="Ephemeral voice room access granted",
        )

    async def _grant_user_text_access(self, channel: discord.TextChannel, user: discord.Member) -> None:
        await channel.set_permissions(
            user,
            view_channel=True,
            send_messages=True,
            read_message_history=True,
            reason="Ephemeral voice room text access granted",
        )

    async def _remove_user_access(self, channel: discord.VoiceChannel, user: discord.Member) -> None:
        await channel.set_permissions(
            user,
            overwrite=None,
            reason="Ephemeral voice room access removed",
        )

    async def _remove_user_text_access(self, channel: discord.TextChannel, user: discord.Member) -> None:
        await channel.set_permissions(
            user,
            overwrite=None,
            reason="Ephemeral voice room text access removed",
        )

    async def _post_temporary_channel_notice(self, channel: discord.TextChannel) -> None:
        await channel.send(embed=_build_temporary_channel_notice_embed())

    async def _delete_created_channels(
        self,
        voice_channel: discord.VoiceChannel,
        text_channel: discord.TextChannel | None,
        *,
        reason: str,
    ) -> None:
        if text_channel is not None:
            await text_channel.delete(reason=reason)
        await voice_channel.delete(reason=reason)


def _looks_like_voice_state_channel(channel: object) -> bool:
    return (
        channel is not None
        and hasattr(channel, "id")
        and hasattr(channel, "guild")
        and hasattr(channel, "members")
    )


def _looks_like_guild_channel(channel: object) -> bool:
    return channel is not None and hasattr(channel, "id") and hasattr(channel, "guild")


def _normalize_room_name(name: str) -> str:
    normalized = " ".join(name.strip().split())
    if not normalized:
        return "Voice Room"
    return normalized[:100]


def _normalize_text_channel_name(room_name: str, suffix: str) -> str:
    base = room_name.strip().lower()
    base = re.sub(r"[^a-z0-9-]+", "-", base)
    base = re.sub(r"-+", "-", base).strip("-") or "voice-room"
    suffix = re.sub(r"[^a-z0-9-]+", "-", suffix.strip().lower()).strip("-") or "chat"
    return f"{base}-{suffix}"[:100].strip("-")


def _build_temporary_channel_notice_embed() -> discord.Embed:
    embed = discord.Embed(
        title="Temporary Private Room",
        description=(
            "This text channel is tied to the private voice room. "
            "It will be deleted when the room closes, expires, or is cleaned up."
        ),
        color=discord.Color.orange(),
    )
    embed.add_field(
        name="Do not store anything important here",
        value="Messages, links, and files in this channel should be treated as temporary.",
        inline=False,
    )
    return embed

def _format_create_message(
    channel: discord.VoiceChannel,
    text_channel: discord.TextChannel | None,
    join_code: str,
) -> str:
    if text_channel is None:
        return f"Created voice room {channel.mention}. Join code: `{join_code}`"
    return f"Created voice room {channel.mention} with text channel {text_channel.mention}. Join code: `{join_code}`"


def _format_access_granted_message(
    channel: discord.VoiceChannel,
    text_channel: discord.TextChannel | None,
) -> str:
    if text_channel is None:
        return f"Access granted. Join {channel.mention}."
    return f"Access granted. Join {channel.mention}. Text channel: {text_channel.mention}."


def _format_room_summary(
    room: VoiceRoomRecord,
    channel: discord.VoiceChannel | None,
    text_channel: discord.TextChannel | None,
) -> str:
    channel_text = channel.mention if channel is not None else "channel missing"
    text_channel_text = text_channel.mention if text_channel is not None else "none"
    return (
        f"Join code: `{room.join_code}`\n"
        f"Name: {room.name}\n"
        f"Channel: {channel_text}\n"
        f"Text channel: {text_channel_text}\n"
        f"Created: {room.created_at}\n"
        f"Expires: {room.expires_at}"
    )