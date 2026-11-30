from __future__ import annotations

import logging
import re
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Callable

import discord

from bot.modules.support_tickets.models import SupportTicket, SupportTicketsConfig
from bot.modules.support_tickets.repository import SupportTicketRepository


@dataclass(frozen=True, slots=True)
class TicketResult:
    message: str
    ticket: SupportTicket | None = None


class SupportTicketService:
    def __init__(
        self,
        *,
        config: SupportTicketsConfig,
        repository: SupportTicketRepository,
        logger: logging.Logger,
    ) -> None:
        self.config = config
        self.repository = repository
        self.logger = logger

    async def setup_panel(self, guild: discord.Guild) -> TicketResult:
        guild_error = self._validate_configured_guild(guild)
        if guild_error is not None:
            return TicketResult(guild_error)
        if self.config.panel_channel_id is None:
            return TicketResult("support_tickets.panel_channel_id is not configured.")

        channel = guild.get_channel(self.config.panel_channel_id)
        if channel is None or not hasattr(channel, "send"):
            return TicketResult("The configured ticket panel channel is missing or is not a text channel.")

        embed = self.build_panel_embed()
        view = TicketPanelViewFactory.create(self)
        record = await self.repository.get_panel_message(guild.id)
        message = None
        if record is not None and record.channel_id == channel.id and hasattr(channel, "fetch_message"):
            try:
                message = await channel.fetch_message(record.message_id)
                await message.edit(embed=embed, view=view, allowed_mentions=discord.AllowedMentions.none())
            except discord.NotFound:
                message = None

        if message is None:
            message = await channel.send(embed=embed, view=view, allowed_mentions=discord.AllowedMentions.none())

        await self.repository.upsert_panel_message(guild_id=guild.id, channel_id=channel.id, message_id=message.id)
        return TicketResult(f"Ticket panel ready in {channel.mention}.")

    def build_panel_embed(self) -> discord.Embed:
        embed = discord.Embed(
            title=self.config.panel_title,
            description=self.config.panel_description,
            color=discord.Color.blurple(),
        )
        embed.set_footer(text="Use the button below to open a private ticket.")
        return embed

    async def open_ticket(self, guild: discord.Guild, reporter: discord.Member, subject: str, details: str | None) -> TicketResult:
        guild_error = self._validate_configured_guild(guild)
        if guild_error is not None:
            return TicketResult(guild_error)

        subject = _clean_text(subject, max_length=80) or "Support request"
        details = _clean_text(details, max_length=1500) if details is not None else None
        ticket_id = await self.repository.create_ticket(
            guild_id=guild.id,
            channel_id=0,
            reporter_user_id=reporter.id,
            reporter_display_name=reporter.display_name,
            subject=subject,
        )

        channel = await self._create_ticket_channel(guild, reporter, ticket_id, subject)
        if channel is None:
            await self.repository.close_ticket(ticket_id, closed_by_user_id=reporter.id, reason="Channel creation failed")
            return TicketResult("I could not create the ticket channel. Check bot channel permissions and category configuration.")

        await self.repository.set_ticket_channel(ticket_id, channel.id)
        ticket = await self.repository.get_ticket(ticket_id)
        if ticket is None:
            raise RuntimeError("Created support ticket did not return a row.")

        summary_message = await channel.send(
            content=reporter.mention,
            embed=_build_open_ticket_embed(ticket, reporter, details, assignee_display="Unassigned"),
            allowed_mentions=discord.AllowedMentions(users=True, roles=False, everyone=False),
        )
        await self.repository.set_summary_message_id(ticket.id, summary_message.id)
        ticket = await self.repository.get_ticket(ticket.id) or ticket
        await self._log(guild, f"Ticket #{ticket.id} opened by {reporter.mention}: {ticket.subject}")
        return TicketResult(f"Ticket #{ticket.id} created: {channel.mention}", ticket)

    async def claim_ticket(self, guild: discord.Guild, moderator: discord.Member, channel: discord.TextChannel) -> TicketResult:
        ticket_result = await self._require_open_ticket(guild, channel)
        if isinstance(ticket_result, TicketResult):
            return ticket_result
        ticket = ticket_result
        if not self._is_moderator(moderator):
            return TicketResult("Only ticket moderators can claim tickets.")

        await self.repository.claim_ticket(ticket.id, moderator.id)
        updated = await self.repository.get_ticket(ticket.id)
        if updated is not None:
            await self._update_ticket_summary_embed(channel, updated, assignee_display=moderator.display_name)
        await channel.send(embed=_basic_embed("Ticket Claimed", f"Claimed by {moderator.mention}."))
        await self._log(guild, f"Ticket #{ticket.id} claimed by {moderator.mention}.")
        return TicketResult(f"Ticket #{ticket.id} claimed.", updated)

    async def add_user(self, guild: discord.Guild, moderator: discord.Member, channel: discord.TextChannel, user: discord.Member) -> TicketResult:
        ticket_result = await self._require_open_ticket(guild, channel)
        if isinstance(ticket_result, TicketResult):
            return ticket_result
        ticket = ticket_result
        if not self._is_moderator(moderator):
            return TicketResult("Only ticket moderators can add users to tickets.")
        if user.id == ticket.reporter_user_id:
            return TicketResult("The reporter already has access to this ticket.")

        await self.repository.add_access_user(ticket_id=ticket.id, user_id=user.id, added_by_user_id=moderator.id)
        await self._grant_member_overwrite(channel, user)
        await channel.send(embed=_basic_embed("User Added", f"{user.mention} was added by {moderator.mention}."))
        await self._log(guild, f"{user.mention} added to ticket #{ticket.id} by {moderator.mention}.")
        return TicketResult(f"Added {user.display_name} to ticket #{ticket.id}.", ticket)

    async def remove_user(self, guild: discord.Guild, moderator: discord.Member, channel: discord.TextChannel, user: discord.Member) -> TicketResult:
        ticket_result = await self._require_open_ticket(guild, channel)
        if isinstance(ticket_result, TicketResult):
            return ticket_result
        ticket = ticket_result
        if not self._is_moderator(moderator):
            return TicketResult("Only ticket moderators can remove users from tickets.")
        if user.id == ticket.reporter_user_id:
            return TicketResult("The reporter cannot be removed from their own open ticket.")

        await self.repository.remove_access_user(ticket_id=ticket.id, user_id=user.id)
        with suppress(discord.Forbidden):
            await channel.set_permissions(user, overwrite=None, reason="Ticket whitelist removed")
        await channel.send(embed=_basic_embed("User Removed", f"{user.mention} was removed by {moderator.mention}."))
        await self._log(guild, f"{user.mention} removed from ticket #{ticket.id} by {moderator.mention}.")
        return TicketResult(f"Removed {user.display_name} from ticket #{ticket.id}.", ticket)

    async def close_ticket(self, guild: discord.Guild, actor: discord.Member, channel: discord.TextChannel, reason: str | None) -> TicketResult:
        ticket_result = await self._require_open_ticket(guild, channel)
        if isinstance(ticket_result, TicketResult):
            return ticket_result
        ticket = ticket_result
        if actor.id != ticket.reporter_user_id and not self._is_moderator(actor):
            return TicketResult("Only the reporter or ticket moderators can close this ticket.")

        reason = _clean_text(reason, max_length=500) if reason is not None else None
        await self.repository.close_ticket(ticket.id, closed_by_user_id=actor.id, reason=reason)
        await self._lock_closed_ticket(channel, ticket)
        edit_kwargs = {"name": f"closed-{ticket.id}", "reason": "Ticket closed"}
        archive_category = self._resolve_archived_category(guild)
        if archive_category is not None:
            edit_kwargs["category"] = archive_category
        with suppress(discord.Forbidden):
            await channel.edit(**edit_kwargs)
        await channel.send(embed=_build_closed_ticket_embed(ticket, actor, reason))
        await self._log(guild, f"Ticket #{ticket.id} closed by {actor.mention}. Reason: {reason or 'No reason provided'}")
        updated = await self.repository.get_ticket(ticket.id)
        return TicketResult(f"Ticket #{ticket.id} closed.", updated)

    async def info(self, guild: discord.Guild, actor: discord.Member, channel: discord.TextChannel) -> TicketResult:
        ticket = await self.repository.get_ticket_by_channel(guild.id, channel.id)
        if ticket is None:
            return TicketResult("This channel is not a tracked support ticket.")
        if not await self._can_access_ticket(guild, actor, ticket):
            return TicketResult("You do not have access to this ticket.")
        access_users = await self.repository.list_access_users(ticket.id)
        lines = [
            f"Ticket: #{ticket.id}",
            f"Status: {ticket.status}",
            f"Reporter: <@{ticket.reporter_user_id}>",
            f"Assignee: {f'<@{ticket.claimed_by_user_id}>' if ticket.claimed_by_user_id is not None else 'Unassigned'}",
            f"Subject: {ticket.subject}",
        ]
        if access_users:
            lines.append("Whitelisted: " + ", ".join(f"<@{record.user_id}>" for record in access_users))
        return TicketResult("\n".join(lines), ticket)

    async def _update_ticket_summary_embed(self, channel: discord.TextChannel, ticket: SupportTicket, *, assignee_display: str) -> None:
        if ticket.summary_message_id is None:
            return
        reporter = channel.guild.get_member(ticket.reporter_user_id)
        if reporter is None:
            return
        try:
            message = await channel.fetch_message(ticket.summary_message_id)
            await message.edit(embed=_build_open_ticket_embed(ticket, reporter, None, assignee_display=assignee_display))
        except (discord.Forbidden, discord.NotFound):
            pass

    async def _create_ticket_channel(self, guild: discord.Guild, reporter: discord.Member, ticket_id: int, subject: str) -> discord.TextChannel | None:
        category = self._resolve_category(guild)
        overwrites = self._base_overwrites(guild)
        overwrites[reporter] = _ticket_member_overwrite()
        name = f"{self.config.channel_name_prefix}-{ticket_id}-{_slug(subject)}"[:100]
        try:
            return await guild.create_text_channel(name, category=category, overwrites=overwrites, reason=f"Support ticket #{ticket_id}")
        except discord.Forbidden:
            self.logger.warning("Missing permission to create support ticket channel in guild %s", guild.id)
            return None

    def _base_overwrites(self, guild: discord.Guild) -> dict[object, discord.PermissionOverwrite]:
        overwrites: dict[object, discord.PermissionOverwrite] = {guild.default_role: discord.PermissionOverwrite(view_channel=False)}
        for role_id in self.config.moderator_role_ids:
            role = guild.get_role(role_id)
            if role is not None:
                overwrites[role] = _ticket_member_overwrite()
        if guild.me is not None:
            overwrites[guild.me] = _ticket_member_overwrite(manage=True)
        return overwrites

    async def _lock_closed_ticket(self, channel: discord.TextChannel, ticket: SupportTicket) -> None:
        reporter = channel.guild.get_member(ticket.reporter_user_id)
        if reporter is not None:
            with suppress(discord.Forbidden):
                await channel.set_permissions(reporter, view_channel=True, send_messages=False, read_message_history=True, reason="Ticket closed")
        for access in await self.repository.list_access_users(ticket.id):
            user = channel.guild.get_member(access.user_id)
            if user is not None:
                with suppress(discord.Forbidden):
                    await channel.set_permissions(user, overwrite=None, reason="Ticket closed")

    async def _grant_member_overwrite(self, channel: discord.TextChannel, member: discord.Member) -> None:
        try:
            await channel.set_permissions(member, overwrite=_ticket_member_overwrite(), reason="Ticket whitelist added")
        except discord.Forbidden:
            self.logger.warning("Missing permission to grant ticket access to user %s", member.id)

    async def _require_open_ticket(self, guild: discord.Guild, channel: discord.TextChannel) -> SupportTicket | TicketResult:
        guild_error = self._validate_configured_guild(guild)
        if guild_error is not None:
            return TicketResult(guild_error)
        ticket = await self.repository.get_ticket_by_channel(guild.id, channel.id)
        if ticket is None:
            return TicketResult("This channel is not a tracked support ticket.")
        if ticket.status != "open":
            return TicketResult("This ticket is already closed.")
        return ticket

    async def _can_access_ticket(self, guild: discord.Guild, actor: discord.Member, ticket: SupportTicket) -> bool:
        if actor.id == ticket.reporter_user_id or self._is_moderator(actor):
            return True
        return any(record.user_id == actor.id for record in await self.repository.list_access_users(ticket.id))

    def _validate_configured_guild(self, guild: discord.Guild) -> str | None:
        if guild.id != self.config.guild_id:
            return "Support tickets are not configured for this server."
        return None

    def _resolve_category(self, guild: discord.Guild) -> discord.CategoryChannel | None:
        if self.config.category_id is None:
            return None
        channel = guild.get_channel(self.config.category_id)
        return channel if isinstance(channel, discord.CategoryChannel) or getattr(channel, "is_fake_category", False) else None

    def _resolve_archived_category(self, guild: discord.Guild) -> discord.CategoryChannel | None:
        if self.config.archived_category_id is None:
            return None
        channel = guild.get_channel(self.config.archived_category_id)
        return channel if isinstance(channel, discord.CategoryChannel) or getattr(channel, "is_fake_category", False) else None

    def _is_moderator(self, member: discord.Member) -> bool:
        if member.guild_permissions.administrator:
            return True
        member_role_ids = {role.id for role in getattr(member, "roles", [])}
        return any(role_id in member_role_ids for role_id in self.config.moderator_role_ids)

    async def _log(self, guild: discord.Guild, message: str) -> None:
        if self.config.log_channel_id is None:
            return
        channel = guild.get_channel(self.config.log_channel_id)
        if channel is None or not hasattr(channel, "send"):
            return
        try:
            await channel.send(message, allowed_mentions=discord.AllowedMentions.none())
        except discord.Forbidden:
            self.logger.warning("Missing permission to send support ticket log in channel %s", self.config.log_channel_id)


class TicketPanelViewFactory:
    _factory: Callable[[SupportTicketService], discord.ui.View] | None = None

    @classmethod
    def bind(cls, factory: Callable[[SupportTicketService], discord.ui.View]) -> None:
        cls._factory = factory

    @classmethod
    def create(cls, service: SupportTicketService) -> discord.ui.View:
        if cls._factory is None:
            raise RuntimeError("Ticket panel view factory has not been bound.")
        return cls._factory(service)


def _ticket_member_overwrite(*, manage: bool = False) -> discord.PermissionOverwrite:
    return discord.PermissionOverwrite(
        view_channel=True,
        send_messages=True,
        read_message_history=True,
        attach_files=True,
        embed_links=True,
        manage_channels=manage,
        manage_messages=manage,
    )


def _build_open_ticket_embed(ticket: SupportTicket, reporter: discord.Member, details: str | None, *, assignee_display: str) -> discord.Embed:
    embed = discord.Embed(
        title=f"Support Ticket #{ticket.id}",
        description="A moderator will review this ticket when available.",
        color=discord.Color.blurple(),
        timestamp=_utcnow(),
    )
    embed.add_field(name="Reporter", value=reporter.mention, inline=True)
    embed.add_field(name="Assignee", value=assignee_display, inline=True)
    embed.add_field(name="Subject", value=ticket.subject, inline=False)
    if details:
        embed.add_field(name="Details", value=details, inline=False)
    embed.set_footer(text="Use /ticket close when this has been resolved.")
    return embed


def _build_closed_ticket_embed(ticket: SupportTicket, actor: discord.Member, reason: str | None) -> discord.Embed:
    embed = discord.Embed(title=f"Ticket #{ticket.id} Closed", color=discord.Color.dark_grey(), timestamp=_utcnow())
    embed.add_field(name="Closed By", value=actor.mention, inline=True)
    embed.add_field(name="Reason", value=reason or "No reason provided.", inline=False)
    return embed


def _basic_embed(title: str, description: str) -> discord.Embed:
    return discord.Embed(title=title, description=description, color=discord.Color.blurple(), timestamp=_utcnow())


def _clean_text(value: str | None, *, max_length: int) -> str:
    if value is None:
        return ""
    return value.strip()[:max_length]


def _slug(value: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", value.lower()).strip("-")
    return slug[:32] or "support"


def _utcnow() -> datetime:
    return datetime.now(UTC)


