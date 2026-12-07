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


def event_url(origin: str, event_id: str) -> str | None:
    if not origin or not event_id:
        return None
    base = origin.rstrip('/')
    root = base if base.endswith('/events') else f"{base}/events"
    return f"{root}/#event/{event_id}"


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


def format_duration(seconds: int | float) -> str:
    if seconds < 3600:
        return f"{max(1, round(seconds / 60))} min"
    hours = round(seconds / 3600, 1)
    value = str(int(hours)) if hours.is_integer() else f"{hours:.1f}"
    return f"{value} {'hr' if value == '1' else 'hrs'}"


def build_event_embed(occ, origin: str = '', *, join_url: str = '') -> discord.Embed:
    cfg = occ['config']
    title = f"{cfg['name']} (CANCELLED)" if occ.get('state') == 'cancelled' else cfg['name']
    embed = discord.Embed(title=title, description=cfg.get('description', '')[:3000], url=join_url or None)
    meta = []
    if occ.get('start') and occ.get('end'):
        meta.append(f"**When:** <t:{int(occ['start'])}:f>")
    meta.append(f"**Duration:** {format_duration(cfg.get('duration', 3600))}")
    rec = cfg.get('recurrence', 'none')
    if rec != 'none':
        meta.append(f"**Repeats:** {RECURRENCE_LABELS.get(rec, rec.title())}")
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
    link = (event_url(origin, event['id']) or '') if surface == 'staff' else ''
    embed = build_event_embed(occ, origin, join_url=link)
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


NOTICE_META = {
    'starting': ('📣', 'Starting Now!', discord.Color.green()),
    'reminder': ('⏰', 'Starting Soon', discord.Color.blurple()),
    'cancelled': ('❌', 'Cancelled', discord.Color.red()),
    'shortage': ('⚠️', 'Staff Needed', discord.Color.gold()),
}


def build_notice_embed(event, occ, kind: str, marker: str = '', *, url: str = '') -> discord.Embed:
    cfg = occ['config']
    icon, label, color = NOTICE_META.get(kind, ('📢', kind.replace('_', ' ').title(), discord.Color.blurple()))
    lines = []
    if occ.get('start'):
        ts = int(occ['start'])
        lines.append(f"**When:** <t:{ts}:f> (<t:{ts}:R>)")
    roster = occ.get('roster') or effective(event)
    staff_lines = []
    short_lines = []
    for item in cfg.get('lists', []):
        if item.get('audience') != 'staff':
            continue
        users = roster.get(item['id'], [])
        if users:
            staff_lines.append(f"**{item['name']}:** {', '.join(f'<@{u}>' for u in users)}")
        minimum = item.get('minimum') or 0
        if minimum and len(users) < minimum:
            short_lines.append(f"{item['name']} ({len(users)}/{minimum})")
    if kind == 'shortage' and short_lines:
        lines.append(f"**Needs:** {', '.join(short_lines)}")
    lines.extend(staff_lines)
    if cfg.get('voice_channel'):
        lines.append(f"**Voice:** <#{cfg['voice_channel']}>")
    if kind == 'cancelled' and occ.get('reason'):
        lines.append(f"**Reason:** {occ['reason'][:500]}")
    embed = discord.Embed(
        title=f"{icon} {cfg['name']} — {label}",
        description='\n'.join(lines)[:4000],
        color=color,
        url=url or None,
    )
    if marker:
        embed.set_footer(text=marker)
    return embed
