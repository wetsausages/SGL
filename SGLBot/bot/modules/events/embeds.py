from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo
import discord

from events_service.models import effective, ready

RECURRENCE_LABELS = {
    'none': 'One-off',
    'weekly': 'Weekly',
    'biweekly': 'Biweekly',
    'monthly': 'Monthly',
    'bimonthly': 'Bimonthly',
}


def resolve_image_url(origin: str, image: str | None) -> str | None:
    if not image:
        return None
    if image.startswith('https://'):
        return image
    if image.startswith('uploads/'):
        base = origin.rstrip('/')
        return f"{base}/{image}" if base.endswith('/events') else f"{base}/events/{image}"
    return None


def visible_events(events, surface: str):
    return sorted(
        [
            e for e in events
            if not e['current']['archived']
            and e['current']['state'] != 'staged'
            and e['current'].get('start') is not None
            and (surface == 'staff' or e['published'])
        ],
        key=lambda e: e['current']['start'],
    )


def build_event_embed(occ, origin: str = '') -> discord.Embed:
    cfg = occ['config']
    embed = discord.Embed(title=cfg['name'], description=cfg.get('description', '')[:3000])
    if occ.get('start') and occ.get('end'):
        embed.add_field(name='When', value=f"<t:{int(occ['start'])}:F> – <t:{int(occ['end'])}:t>")
    embed.add_field(name='Schedule', value=RECURRENCE_LABELS.get(cfg.get('recurrence', 'none'), 'One-off'))
    embed.add_field(name='Status', value=occ['state'].replace('_', ' ').title())
    if cfg.get('voice_channel'):
        embed.add_field(name='Voice', value=f"<#{cfg['voice_channel']}>")
    if occ.get('reason'):
        embed.add_field(name='Details', value=occ['reason'][:1000])
    image_url = resolve_image_url(origin, cfg.get('image'))
    if image_url:
        embed.set_image(url=image_url)
    return embed


def build_detail_embed(event, surface: str, origin: str = '') -> discord.Embed:
    occ = event['current']
    embed = build_event_embed(occ, origin)
    roster = occ['roster'] or effective(event)
    for item in occ['config']['lists']:
        if surface == 'main' and item['audience'] != 'public':
            continue
        users = roster.get(item['id'], [])
        count = f"{len(users)}/{item['minimum']}" if item.get('minimum') else str(len(users))
        prefix = f"{item['emoji']} " if item.get('emoji') and not item['emoji'].startswith('<') else ''
        embed.add_field(
            name=f"{prefix}{item['name']} ({count})",
            value=(', '.join('<@' + u + '>' for u in users) or '—')[:1000],
            inline=False,
        )
        if len(embed.fields) >= 25 or len(embed) > 4800:
            break
    return embed


def build_board_embed(visible, surface: str) -> discord.Embed:
    if not visible:
        return discord.Embed(title='SGL Events', description='No scheduled events.')
    blocks = []
    current_day = None
    for idx, event in enumerate(visible, 1):
        occ = event['current']
        cfg = occ['config']
        start = int(occ['start'])
        day = datetime.fromtimestamp(start, ZoneInfo(cfg.get('zone', 'UTC'))).date()
        if day != current_day:
            current_day = day
            prefix = '\n' if blocks else ''
            blocks.append(f"{prefix}**__<t:{start}:D>__**")
        flags = []
        if occ['state'] == 'running':
            flags.append('🟢 Running')
        if surface == 'staff' and not event['published']:
            flags.append('🔒 Staff Only')
        if surface == 'staff' and occ['state'] == 'waiting' and not ready(event):
            flags.append('⚠️ Needs Staff')
        flag_txt = (' · ' + ' · '.join(flags)) if flags else ''
        vc_txt = f"<#{cfg['voice_channel']}>" if cfg.get('voice_channel') else 'No VC'
        rec_txt = RECURRENCE_LABELS.get(cfg.get('recurrence', 'none'), 'One-off')
        roster = occ['roster'] or effective(event)
        if surface == 'main':
            pub = sum(len(roster.get(x['id'], [])) for x in cfg['lists'] if x['audience'] == 'public')
            count_txt = f"👥 {pub} interested"
        else:
            staff_lists = [x for x in cfg['lists'] if x['audience'] == 'staff']
            if any(x.get('minimum') for x in staff_lists):
                count_txt = '🛡️ ' + ', '.join(
                    f"{x['name']} {len(roster.get(x['id'], []))}/{x.get('minimum', 0)}"
                    for x in staff_lists if x.get('minimum')
                )
            else:
                staff_total = sum(len(roster.get(x['id'], [])) for x in staff_lists)
                count_txt = f"🛡️ {staff_total} staff"
        blocks.append(f"**{idx}. {cfg['name']}** · <t:{start}:t>{flag_txt}\n{vc_txt} · {rec_txt} · {count_txt}")
    description = '\n'.join(blocks)
    if len(description) > 3800:
        description = description[:3700].rsplit('\n', 1)[0] + '\n…More events: use the selector or Browse button below.'
    return discord.Embed(title='SGL Events', description=description)
