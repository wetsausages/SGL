from __future__ import annotations

import discord

from events_service.models import effective, ready

RECURRENCE_LABELS = {
    'none': 'One-off',
    'weekly': 'Weekly',
    'biweekly': 'Biweekly',
    'monthly': 'Monthly',
    'bimonthly': 'Bimonthly',
}

STATUS_LABELS = {
    'waiting': 'Scheduled',
    'running': 'Running',
    'cancelled': 'Cancelled',
    'completed': 'Completed',
    'elapsed_unobserved': 'Missed',
}


def status_label(state: str) -> str:
    return STATUS_LABELS.get(state, state.replace('_', ' ').title())


def resolve_image_url(origin: str, image: str | None) -> str | None:
    if not image:
        return None
    if image.startswith('https://'):
        return image
    if image.startswith('uploads/'):
        base = origin.rstrip('/')
        return f"{base}/{image}" if base.endswith('/events') else f"{base}/events/{image}"
    return None


def is_visible(event, surface: str) -> bool:
    occ = event['current']
    return (
        not occ['archived']
        and occ['state'] != 'staged'
        and occ.get('start') is not None
        and (surface == 'staff' or bool(event['published']))
    )


def visible_events(events, surface: str):
    return sorted(
        [e for e in events if is_visible(e, surface)],
        key=lambda e: e['current']['start'],
    )


def build_event_embed(occ, origin: str = '', *, join_url: str = '') -> discord.Embed:
    cfg = occ['config']
    title = f"{cfg['name']} (CANCELLED)" if occ.get('state') == 'cancelled' else cfg['name']
    embed = discord.Embed(title=title, description=cfg.get('description', '')[:3000], url=join_url or None)
    meta = []
    if occ.get('start') and occ.get('end'):
        meta.append(f"**When:** <t:{int(occ['start'])}:f>")
    rec = cfg.get('recurrence', 'none')
    mins = max(1, round(cfg.get('duration', 3600) / 60))
    sched = f"{mins} min ({rec})" if rec != 'none' else f"{mins} min"
    meta.append(f"**Schedule:** {sched}")
    meta.append(f"**Voice:** <#{cfg['voice_channel']}>" if cfg.get('voice_channel') else '**Voice:** —')
    embed.add_field(name='Information', value='\n'.join(meta), inline=False)
    if occ.get('reason'):
        embed.add_field(name='Details', value=occ['reason'][:1000], inline=False)
    image_url = resolve_image_url(origin, cfg.get('image'))
    if image_url:
        embed.set_image(url=image_url)
    return embed


def build_detail_embed(event, surface: str, origin: str = '') -> discord.Embed:
    occ = event['current']
    embed = build_event_embed(occ, origin)
    if surface == 'staff':
        flags = []
        if not event['published']:
            flags.append('🔒 Staff Only')
        if occ['state'] == 'waiting' and not ready(event):
            flags.append('⚠️ Needs Staff')
        if flags:
            embed.add_field(name='Staff Notice', value=' · '.join(flags), inline=False)
    roster = occ['roster'] or effective(event)
    audience = 'public' if surface == 'main' else 'staff'
    for item in occ['config']['lists']:
        if item['audience'] != audience:
            continue
        users = roster.get(item['id'], [])
        count = f"{len(users)}/{item['minimum']}" if item.get('minimum') else str(len(users))
        prefix = f"{item['emoji']} " if item.get('emoji') and not item['emoji'].startswith('<') else ''
        embed.add_field(
            name=f"{prefix}{item['name']} ({count})",
            value=('\n'.join('<@' + u + '>' for u in users) or '—')[:1000],
            inline=True,
        )
        if len(embed.fields) >= 25 or len(embed) > 4800:
            break
    return embed
