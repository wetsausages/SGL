from __future__ import annotations

import calendar
import copy
import re
import unicodedata
import uuid
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

RECURRENCE_OPTIONS = ('none', 'weekly', 'biweekly', 'monthly', 'bimonthly')
CUSTOM_EMOJI_RE = re.compile(r'^<a?:[A-Za-z0-9_]{2,32}:[0-9]{15,22}>$')


def validate_button_emoji(value: str | None) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise EventError('List emoji must be a string')
    text = value.strip()
    if not text:
        return None
    if CUSTOM_EMOJI_RE.match(text):
        return text
    if any(ch.isspace() for ch in text) or len(text) > 32:
        raise EventError('Emoji must be a single Unicode emoji or Discord custom emoji (<:name:id>)')
    if '\u20e3' in text:
        base = text.replace('\ufe0f', '').replace('\u20e3', '')
        if len(base) == 1 and base in '0123456789#*':
            return text
        raise EventError('Emoji must be a single Unicode emoji or Discord custom emoji (<:name:id>)')
    # Split ZWJ sequences; each segment must be a single emoji base (plus optional variation/skin-tone modifiers).
    segments = text.split('\u200d')
    if any(not seg for seg in segments):
        raise EventError('Emoji must be a single Unicode emoji or Discord custom emoji (<:name:id>)')
    for seg in segments:
        bases = []
        for ch in seg:
            cp = ord(ch)
            if ch in ('\ufe0e', '\ufe0f') or 0x1F3FB <= cp <= 0x1F3FF:
                continue
            bases.append(ch)
        is_flag = len(bases) == 2 and all(0x1F1E6 <= ord(c) <= 0x1F1FF for c in bases)
        is_single_emoji = len(bases) == 1 and (unicodedata.category(bases[0]) == 'So' or ord(bases[0]) >= 0x1F000)
        if not (is_flag or is_single_emoji):
            raise EventError('Emoji must be a single Unicode emoji or Discord custom emoji (<:name:id>)')
    return text


class EventError(ValueError):
    status = 400


class Conflict(EventError):
    status = 409


class Forbidden(EventError):
    status = 403


def uid():
    return uuid.uuid4().hex


def local_instant(value: str, zone: str, fold: int | None = None) -> float:
    local = datetime.fromisoformat(value)
    if local.tzinfo is not None:
        raise EventError('Use a local time and an explicit IANA zone')
    tz = ZoneInfo(zone)
    candidates = []
    for f in (0, 1):
        aware = local.replace(tzinfo=tz, fold=f)
        if datetime.fromtimestamp(aware.timestamp(), tz).replace(tzinfo=None) == local:
            candidates.append((f, aware.timestamp()))
    if not candidates:
        raise EventError('That local time does not exist because of daylight saving')
    if len({x[1] for x in candidates}) > 1 and fold is None:
        raise EventError('Ambiguous local time: select fold 0 or 1 explicitly')
    return next(t for f, t in candidates if f == (fold or 0))


def configuration(raw: dict, defaults, *, copy_ids=False):
    allowed = {'name', 'description', 'image', 'voice_channel', 'zone', 'local_start', 'fold',
               'duration', 'recurrence', 'lists', 'multiple_public', 'multiple_staff',
               'warning_seconds', 'cutoff_seconds', 'native_list', 'late_cutoff_confirmed', 'reminders',
               'staged'}
    if set(raw) - allowed:
        raise EventError('Unknown configuration fields')
    data = copy.deepcopy(raw)
    if not isinstance(data.get('name'), str) or not 1 <= len(data['name']) <= 100:
        raise EventError('Name must be between 1 and 100 characters')
    data.setdefault('description', '')
    if len(data['description']) > 3000:
        raise EventError('Description must be at most 3000 characters')
    if data.get('image'):
        img = data['image']
        is_upload = isinstance(img, str) and img.startswith('uploads/') and '/' not in img[8:] and '..' not in img and img.rsplit('.', 1)[-1] in ('png', 'jpg', 'webp', 'gif')
        if not (isinstance(img, str) and (img.startswith('https://') or is_upload)):
            raise EventError('Image must be an HTTPS URL or uploaded image')
    if data.get('voice_channel') and (not str(data['voice_channel']).isdigit() or int(data['voice_channel']) <= 0):
        raise EventError('Voice channel must be a positive Discord ID')
    data.setdefault('reminders', [3600])
    if not isinstance(data['reminders'], list) or len(data['reminders']) > 10 or any(type(x) is not int or x <= 0 for x in data['reminders']):
        raise EventError('Reminders must contain up to 10 positive second offsets')
    for flag in ('multiple_public', 'multiple_staff', 'staged'):
        if flag in data and type(data[flag]) is not bool:
            raise EventError('Selection and staging flags must be booleans')
    data.setdefault('duration', 7200)
    data.setdefault('recurrence', 'none')
    if data['recurrence'] not in RECURRENCE_OPTIONS:
        raise EventError('Unsupported recurrence schedule')
    data.setdefault('multiple_public', False)
    data.setdefault('multiple_staff', False)
    data.setdefault('warning_seconds', defaults.warning_seconds)
    data.setdefault('cutoff_seconds', defaults.cutoff_seconds)
    if not isinstance(data['duration'], int) or data['duration'] <= 0:
        raise EventError('Duration must be positive seconds')
    for key in ('warning_seconds', 'cutoff_seconds'):
        if not isinstance(data[key], int) or data[key] < 0:
            raise EventError('Offsets must be nonnegative seconds')
    data.setdefault('lists', [{'id': uid(), 'name': 'Interested', 'audience': 'public'}])
    remap = {}
    for item in data['lists']:
        if set(item) - {'id', 'name', 'audience', 'minimum', 'occurrence_only', 'emoji'}:
            raise EventError('Unknown list fields')
        old = item.get('id', uid())
        item['id'] = uid() if copy_ids else old
        remap[old] = item['id']
        if item.get('audience') not in ('staff', 'public') or not 1 <= len(item.get('name', '')) <= 80:
            raise EventError('Each list needs a name and staff/public audience')
        minimum = item.get('minimum', 0)
        if not isinstance(minimum, int) or minimum < 0 or (minimum and item['audience'] != 'staff'):
            raise EventError('Only staff lists can have nonnegative minimums')
        emoji = validate_button_emoji(item.get('emoji'))
        if emoji is None:
            item.pop('emoji', None)
        else:
            item['emoji'] = emoji
    ids = [x['id'] for x in data['lists']]
    if len(ids) != len(set(ids)) or len(ids) > 25:
        raise EventError('List identities must be unique; maximum 25 lists')
    if data.get('native_list'):
        data['native_list'] = remap.get(data['native_list'], data['native_list'])
        if not any(x['id'] == data['native_list'] and x['audience'] == 'public' for x in data['lists']):
            raise EventError('Native Interested must map to a public list')
    return data


def effective(event, occurrence=None):
    occ = occurrence or event['current']
    ids = {x['id'] for x in occ['config']['lists']}
    result = {key: set() for key in ids}
    for member in event['members']:
        if not member['active'] or member['list'] not in ids:
            continue
        if member['scope'] not in ('series', occ['id']):
            continue
        if [member['user'], member['list'], occ['id']] in event['skips']:
            continue
        result[member['list']].add(member['user'])
    return {key: sorted(value) for key, value in result.items()}


def ready(event):
    roster = effective(event)
    return all(len(roster[x['id']]) >= x.get('minimum', 0)
               for x in event['current']['config']['lists'] if x['audience'] == 'staff')


def occurrence(config, ordinal, start, state='waiting'):
    end = None if start is None else start + config['duration']
    return {'id': uid(), 'ordinal': ordinal, 'start': start, 'end': end,
            'config': copy.deepcopy(config), 'state': state, 'actual_start': None,
            'actual_end': None, 'cutoff_checked': False, 'warned': False, 'roster': None,
            'reason': None, 'archived': False}


def is_recurring(config):
    return config.get('recurrence', 'none') != 'none'


def next_start(event):
    config = event['config']
    zone = config['zone']
    rec = config.get('recurrence', 'none')
    local = datetime.fromtimestamp(event['current']['start'], ZoneInfo(zone)).replace(tzinfo=None)
    if rec == 'weekly':
        target = local + timedelta(days=7)
    elif rec == 'biweekly':
        target = local + timedelta(days=14)
    elif rec in ('monthly', 'bimonthly'):
        anchor = datetime.fromisoformat(config['local_start'])
        nth = (anchor.day - 1) // 7 + 1
        step = 1 if rec == 'monthly' else 2
        year, month = local.year, local.month + step
        while month > 12:
            year += 1
            month -= 12
        first_weekday = datetime(year, month, 1).weekday()
        first_match = 1 + (anchor.weekday() - first_weekday) % 7
        days_in_month = calendar.monthrange(year, month)[1]
        matches = list(range(first_match, days_in_month + 1, 7))
        day = matches[min(nth - 1, len(matches) - 1)]
        target = datetime(year, month, day, anchor.hour, anchor.minute, anchor.second, anchor.microsecond)
    else:
        raise EventError('Event does not recur')
    # Explicit fold preference is retained, but nonexistent local times require intervention.
    return local_instant(target.isoformat(), zone, config.get('fold'))
