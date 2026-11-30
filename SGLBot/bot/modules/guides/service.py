from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Callable

import discord

from bot.modules.guides.models import GuideTopic, GuidesConfig
from bot.modules.guides.repository import GuidesRepository


@dataclass(frozen=True, slots=True)
class GuideResult:
    message: str


class GuidesService:
    def __init__(
        self,
        *,
        config: GuidesConfig,
        repository: GuidesRepository,
        logger: logging.Logger,
    ) -> None:
        self.config = config
        self.repository = repository
        self.logger = logger

    async def setup_hub(self, guild: discord.Guild) -> GuideResult:
        guild_error = self._validate_configured_guild(guild)
        if guild_error is not None:
            return GuideResult(guild_error)

        channel = guild.get_channel(self.config.channel_id)
        if channel is None or not hasattr(channel, "send"):
            return GuideResult("The configured guide hub channel is missing or is not a text channel.")

        embed = self.build_hub_embed()
        view = GuideHubViewFactory.create(self)
        record = await self.repository.get_hub_message(guild.id)
        message = None
        if record is not None and record.channel_id == channel.id and hasattr(channel, "fetch_message"):
            try:
                message = await channel.fetch_message(record.message_id)
                await message.edit(embed=embed, view=view, allowed_mentions=discord.AllowedMentions.none())
            except discord.NotFound:
                message = None

        if message is None:
            message = await channel.send(embed=embed, view=view, allowed_mentions=discord.AllowedMentions.none())

        await self.repository.upsert_hub_message(guild_id=guild.id, channel_id=channel.id, message_id=message.id)
        return GuideResult(f"Guide hub ready in {channel.mention}.")

    def build_hub_embed(self) -> discord.Embed:
        embed = discord.Embed(
            title=self.config.hub_title,
            description=self.config.hub_description,
            color=discord.Color.blurple(),
        )
        embed.set_footer(text="Guide responses are private and visible only to you.")
        return embed

    def build_topic_embeds(self, topic: GuideTopic) -> list[discord.Embed]:
        if topic == "creators":
            return _creator_guide_embeds()
        if topic == "voice_rooms":
            return _voice_room_guide_embeds()
        raise ValueError(f"Unknown guide topic: {topic}")

    def _validate_configured_guild(self, guild: discord.Guild) -> str | None:
        if guild.id != self.config.guild_id:
            return "Bot guides are not configured for this server."
        return None


class GuideHubViewFactory:
    _factory: Callable[[GuidesService], discord.ui.View] | None = None

    @classmethod
    def bind(cls, factory: Callable[[GuidesService], discord.ui.View]) -> None:
        cls._factory = factory

    @classmethod
    def create(cls, service: GuidesService) -> discord.ui.View:
        if cls._factory is None:
            raise RuntimeError("Guide hub view factory has not been bound.")
        return cls._factory(service)


def _base_embed(title: str, description: str) -> discord.Embed:
    return discord.Embed(title=title, description=description, color=discord.Color.blurple())



def _creator_guide_embeds() -> list[discord.Embed]:
    overview = _base_embed(
        "Creator Profiles",
        "Use this if you stream or post videos and want people in the server to find your channels.",
    )
    overview.add_field(
        name="What people will see",
        value=(
            "Your creator card appears on the creator board. If your Twitch is linked, the board shows whether you are LIVE or OFFLINE. "
            "Live Twitch creators are shown first."
        ),
        inline=False,
    )
    overview.add_field(
        name="Twitch and YouTube",
        value="Twitch controls live status. YouTube is just a link on your card for now.",
        inline=False,
    )

    commands = _base_embed("Creator Commands", "Use these to add, update, or remove your creator links.")
    commands.add_field(
        name="Add Twitch",
        value="`/creator link platform:twitch`\nConnects your Twitch and adds you to the creator board.",
        inline=False,
    )
    commands.add_field(
        name="Add YouTube",
        value="`/creator link platform:youtube youtube_url:<url> youtube_name:<optional>`\nAdds a YouTube link to your creator card.",
        inline=False,
    )
    commands.add_field(
        name="Remove a link",
        value="`/creator unlink platform:<twitch|youtube>`\nRemoves that link. If you remove every link, your card disappears.",
        inline=False,
    )
    commands.add_field(
        name="Check or edit your profile",
        value="`/creator profile show`\n`/creator profile edit-youtube youtube_url:<url> youtube_name:<optional>`",
        inline=False,
    )
    return [overview, commands]


def _voice_room_guide_embeds() -> list[discord.Embed]:
    overview = _base_embed(
        "Private Voice Rooms",
        "Use this when your group needs a temporary private voice room and chat without asking staff to make one.",
    )
    overview.add_field(
        name="Joining a room",
        value="Rooms use join codes. If someone gives you the code, use it to get access to that room's voice and text channels.",
        inline=False,
    )
    overview.add_field(
        name="Room owner controls",
        value="The person who creates the room can invite people, remove people, ban troublemakers, change the code, or close the room.",
        inline=False,
    )
    overview.add_field(
        name="Temporary rooms",
        value="These rooms are not permanent. When a room closes, its text chat is deleted too.",
        inline=False,
    )

    commands = _base_embed("Voice Room Commands", "Use these to create, join, and manage temporary private rooms.")
    commands.add_field(
        name="Create or join",
        value="`/vc create name:<name> join_code:<optional>`\n`/vc join join_code:<code>`",
        inline=False,
    )
    commands.add_field(
        name="Check your room",
        value="`/vc mine`\nShows your room and join code if you own one.",
        inline=False,
    )
    commands.add_field(
        name="Let people in or remove them",
        value="`/vc invite user:<member>`\n`/vc remove user:<member>`",
        inline=False,
    )
    commands.add_field(
        name="Block or unblock someone",
        value="`/vc ban user:<member>`\n`/vc unban user:<member>`",
        inline=False,
    )
    commands.add_field(
        name="Change code or close room",
        value="`/vc code join_code:<new_code>`\n`/vc close`",
        inline=False,
    )
    return [overview, commands]
