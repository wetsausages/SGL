from __future__ import annotations

import discord
from discord import app_commands

from bot.core.context import AppContext
from bot.modules.guides.models import GuideTopic
from bot.modules.guides.service import GuidesService, GuideHubViewFactory

VOICE_ROOMS_GUIDE_CUSTOM_ID = "guides:voice_rooms"
CREATORS_GUIDE_CUSTOM_ID = "guides:creators"


class GuideHubView(discord.ui.View):
    def __init__(self, service: GuidesService) -> None:
        super().__init__(timeout=None)
        self.add_item(GuideTopicButton(service, "Private Voice Rooms", VOICE_ROOMS_GUIDE_CUSTOM_ID, "voice_rooms"))
        self.add_item(GuideTopicButton(service, "Creator Profiles", CREATORS_GUIDE_CUSTOM_ID, "creators"))


class GuideTopicButton(discord.ui.Button):
    def __init__(self, service: GuidesService, label: str, custom_id: str, topic: GuideTopic) -> None:
        super().__init__(label=label, style=discord.ButtonStyle.primary, custom_id=custom_id)
        self.service = service
        self.topic = topic

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None or interaction.guild.id != self.service.config.guild_id:
            await interaction.response.send_message("Bot guides are not configured for this server.", ephemeral=True)
            return

        await interaction.response.send_message(embeds=self.service.build_topic_embeds(self.topic), ephemeral=True)


def create_guide_hub_view(service: GuidesService) -> GuideHubView:
    return GuideHubView(service)


def register_commands(context: AppContext, service: GuidesService) -> None:
    GuideHubViewFactory.bind(create_guide_hub_view)
    group = app_commands.Group(name="guide", description="View or manage bot guides.")

    @group.command(name="setup", description="Post or repair the bot guide hub.")
    @app_commands.default_permissions(administrator=True)
    @app_commands.guild_only()
    async def setup(interaction: discord.Interaction) -> None:
        if not isinstance(interaction.user, discord.Member) or not interaction.user.guild_permissions.administrator:
            await interaction.response.send_message("Only administrators can set up the guide hub.", ephemeral=True)
            return
        if interaction.guild is None:
            await interaction.response.send_message("Guide setup can only be used inside a server.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)
        result = await service.setup_hub(interaction.guild)
        await interaction.followup.send(result.message, ephemeral=True)

    context.register_command(group, scope="main")
