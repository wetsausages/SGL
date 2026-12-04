from __future__ import annotations

import copy
from dataclasses import replace
import json
import time
from dataclasses import dataclass
from events_service.models import (CUSTOM_EMOJI_RE, EventError, Conflict, Forbidden, uid, configuration,
                                        is_recurring, local_instant, occurrence, effective, ready, next_start)
from events_service.repository import EventRepository


from events_service.contracts import Actor


class EventService:
    def __init__(self, repository, config, authority, clock=time.time, *, config_path=None):
        self.repo = repository
        self.config = config
        self.authority = authority
        self.clock = clock
        self.config_path = config_path

    async def authorize(self, actor, level='event_staff'):
        if actor.surface not in ('main', 'staff', 'web'):
            raise Forbidden('Invalid action surface')
        roles = set(actor.scopes) if actor.surface == 'web' and actor.scopes is not None else await self.authority(actor.user, actor.surface)
        if level == 'access':
            allowed = bool(set(roles) & {'event_staff', 'event_lead', 'admin'})
        elif level == 'admin':
            allowed = 'admin' in roles
        elif level == 'event_lead':
            allowed = 'event_lead' in roles
        elif level == 'event_staff':
            allowed = bool(set(roles) & {'event_staff', 'event_lead'})
        else:
            allowed = level in roles
        if not allowed:
            raise Forbidden(f'{level} eligibility required')

    async def _validate_custom_emojis(self, lists):
        custom = [item['emoji'] for item in lists or () if isinstance(item, dict) and item.get('emoji') and CUSTOM_EMOJI_RE.match(str(item['emoji']).strip())]
        if not custom:
            return
        directory = getattr(self, 'directory', None)
        if directory is None or not hasattr(directory, 'emojis'):
            return
        allowed_ids = {str(e['id']) for e in await directory.emojis()}
        for tag in custom:
            eid = tag.rsplit(':', 1)[1][:-1]
            if eid not in allowed_ids:
                raise EventError('Custom emojis must belong to a connected SGL server')

    def _validate_schedule(self, cfg, now):
        start = local_instant(cfg['local_start'], cfg['zone'], cfg.get('fold'))
        if start <= now:
            raise EventError('New events must start in the future')
        rec = cfg['recurrence']
        if rec != 'none':
            max_days = {'weekly': 6, 'biweekly': 13, 'monthly': 27, 'bimonthly': 27}[rec]
            if cfg['duration'] >= max_days * 86400:
                raise EventError('Duration must leave room for the next recurring occurrence')
            probes = {'weekly': 54, 'biweekly': 27, 'monthly': 12, 'bimonthly': 6}[rec]
            probe = {'config': cfg, 'current': occurrence(cfg, 1, start)}
            for _ in range(probes):
                following = next_start(probe)
                if following <= probe['current']['end']:
                    raise EventError('Recurring occurrences cannot overlap')
                probe['current'] = occurrence(cfg, 1, following)
        if start - cfg['cutoff_seconds'] <= now and not cfg.get('late_cutoff_confirmed'):
            raise Conflict('Cutoff has passed; confirm immediate readiness evaluation or change cutoff')
        return start

    async def create(self, actor, raw, key):
        await self.authorize(actor, 'event_lead')
        fingerprint = json.dumps([actor.user, actor.surface, 'create', raw], sort_keys=True)
        async with self.repo.db.transaction() as db:
            cached = self._cached(db, key, fingerprint)
            if cached is not None:
                return cached
        cfg = configuration(raw, self.config, copy_ids=True)
        await self._validate_custom_emojis(cfg['lists'])
        staged = bool(cfg.pop('staged', False))
        now = self.clock()
        start = None if staged else self._validate_schedule(cfg, now)
        async with self.repo.db.transaction() as db:
            cached = self._cached(db, key, fingerprint)
            if cached is not None:
                return cached
            occ = occurrence(cfg, 1, start, state='staged' if staged else 'waiting')
            event = {'id': uid(), 'revision': 0, 'config': cfg, 'current': occ,
                     'members': [], 'skips': [], 'history': [], 'published': False, 'series_active': True,
                     'native': {}}
            self.repo.save(db, event, actor, 'create', now)
            if not staged:
                self.repo.enqueue(db, event, 'staff_thread', now, unique=f"{occ['id']}:staff_thread")
                self._publish(db, event, now)
                self._advance(db, event, now)
                event['observed_at'] = now
                self.repo.save(db, event, actor, 'creation_evaluated', now)
                self.repo.enqueue(db, event, 'refresh', now)
            else:
                event['observed_at'] = now
            self._cache(db, key, fingerprint, event)
            return event

    @staticmethod
    def _cached(db, key, fingerprint):
        if not isinstance(key, str) or not 1 <= len(key) <= 200:
            raise EventError('A bounded idempotency key is required')
        row = db.execute('SELECT * FROM events_requests WHERE key=?', (key,)).fetchone()
        if row:
            if row['fingerprint'] != fingerprint:
                raise Conflict('Idempotency key reused for another request')
            return json.loads(row['result'])

    @staticmethod
    def _cache(db, key, fingerprint, result):
        db.execute('INSERT INTO events_requests VALUES (?,?,?)', (key, fingerprint, json.dumps(result)))

    async def command(self, actor, event_id, action, payload, revision, key):
        own = action in ('join', 'withdraw', 'skip')
        audience = payload.get('audience', 'public')
        if own:
            # Eligibility is independent of the management action surface.
            if audience == 'staff' and actor.surface == 'web' and actor.scopes is not None:
                await self.authorize(actor, 'event_staff')
            else:
                await self.authorize(Actor(actor.user, 'staff' if audience == 'staff' else 'main'),
                                     'event_staff' if audience == 'staff' else 'member')
        else:
            await self.authorize(actor, 'event_lead' if action in ('publish', 'cancel', 'end_series') else 'event_staff')
        if action == 'start':
            await self.refresh_staff_eligibility(await self.repo.get(event_id))
        now = self.clock()
        fingerprint = json.dumps([actor.user, actor.surface, event_id, action, payload, revision], sort_keys=True)
        if not own and action in ('edit', 'schedule'):
            changes = payload.get('changes') if isinstance(payload.get('changes'), dict) else payload
            if 'lists' in changes:
                await self._validate_custom_emojis(changes['lists'])
        async with self.repo.db.transaction() as db:
            cached = self._cached(db, key, fingerprint)
            if cached is not None:
                return cached
            row = db.execute('SELECT data FROM events_records WHERE id=?', (event_id,)).fetchone()
            if not row:
                raise Conflict('Unknown event')
            event = json.loads(row['data'])
            if event['revision'] != revision:
                raise Conflict('Event changed; refresh and confirm again')
            occ = event['current']
            was_staged = occ['state'] == 'staged'
            if payload.get('occurrence', occ['id']) != occ['id']:
                raise Conflict('This occurrence has closed')
            if own:
                self._signup(event, str(actor.user), action, payload)
            elif action == 'edit':
                self._edit(event, payload)
            elif action == 'schedule':
                if occ['state'] != 'staged' or occ['archived']:
                    raise Conflict('Only staged events can be scheduled')
                self._schedule(db, event, payload, now)
            elif action == 'publish':
                if occ['state'] != 'waiting' or occ['archived']:
                    raise Conflict('Only waiting events can be published')
                self._publish(db, event, now, force=True)
            elif action == 'start':
                if occ['state'] != 'waiting' or occ['archived'] or now >= occ['end']:
                    raise Conflict('Occurrence is not available to start')
                if not ready(event):
                    raise Conflict('Staffing requirements are unmet')
                self._start(db, event, now)
            elif action == 'extend':
                if occ['state'] != 'running':
                    raise Conflict('Only running events can be extended')
                end = payload.get('end', 0)
                if end <= occ['end'] or (is_recurring(event['config']) and end >= next_start(event)):
                    raise Conflict('Extension must be later and cannot overlap next occurrence')
                occ['end'] = end
            elif action == 'end':
                if occ['state'] != 'running':
                    raise Conflict('Only running events can end early')
                occ['state'], occ['actual_end'] = 'completed', now
                self._close(db, event, now)
            elif action == 'cancel':
                if occ['state'] not in ('waiting', 'staged') or occ['archived']:
                    raise Conflict('Only waiting or staged occurrences can be cancelled')
                if was_staged:
                    occ['state'], occ['reason'], occ['actual_end'] = 'cancelled', payload.get('reason', 'Discarded by Event Lead'), now
                    event['series_active'] = False
                    self._close(db, event, now, discord=False)
                else:
                    self._cancel(db, event, now, payload.get('reason', 'Cancelled by Event Lead'))
            elif action == 'end_series':
                event['series_active'] = False
                if occ['state'] == 'waiting':
                    self._cancel(db, event, now, 'Series ended')
            else:
                raise EventError('Unknown action')
            if action in ('edit', 'schedule') and occ['state'] != 'staged' and not occ['cutoff_checked']:
                self._advance(db, event, now)
            if occ['state'] != 'staged' and not (was_staged and action == 'cancel'):
                self._publish(db, event, now)
            event['observed_at'] = now
            self.repo.save(db, event, actor, action, now)
            if occ['state'] != 'staged' and not (was_staged and action == 'cancel'):
                if occ['state'] == 'waiting' and event['published'] and not ready(event):
                    self.repo.enqueue(db, event, 'shortage', now)
                self.repo.enqueue(db, event, 'refresh', now)
            self._cache(db, key, fingerprint, event)
            return event

    def _signup(self, event, user, action, payload):
        occ = event['current']
        persistent = payload.get('persistent', False)
        if occ['archived'] or not event['series_active']:
            raise Conflict('Event is closed')
        if occ['state'] == 'staged':
            raise Conflict('Staged events cannot accept signups until scheduled')
        definition = next((x for x in occ['config']['lists'] if x['id'] == payload.get('list')), None)
        if definition is None or definition['audience'] != payload.get('audience', 'public'):
            raise Conflict('List changed or audience mismatch')
        audience = definition['audience']
        if audience == 'public' and not event['published']:
            raise Forbidden('Event is not public')
        if audience == 'public':
            persistent = is_recurring(event['config'])
        if persistent and (not is_recurring(event['config']) or definition.get('occurrence_only')):
            raise Conflict('This list does not support persistent commitments')
        if occ['state'] != 'waiting' and not persistent:
            raise Conflict('Occurrence signups are closed')
        if occ['state'] != 'waiting' and persistent:
            if not any(x['id'] == definition['id'] for x in event['config']['lists']):
                raise Conflict('Duty is unavailable for future occurrences')
        scope = 'series' if persistent else occ['id']
        selected = definition['id']
        marker = [user, selected, occ['id']]
        if action == 'skip':
            if occ['state'] != 'waiting' or not any(m['active'] and m['scope'] == 'series' and m['user'] == user and m['list'] == selected for m in event['members']):
                raise Conflict('Only an upcoming persistent commitment can be skipped')
            if marker not in event['skips']:
                event['skips'].append(marker)
            return
        if action == 'withdraw':
            for m in event['members']:
                if m['user'] == user and m['list'] == selected and m['scope'] == scope:
                    m['active'] = False
            return
        choices = {x['id'] for x in occ['config']['lists'] if x['audience'] == audience}
        conflicts = [m for m in event['members'] if m['active'] and m['user'] == user and m['list'] in choices and m['list'] != selected and m['scope'] in ('series', occ['id']) and [user, m['list'], occ['id']] not in event['skips']]
        if conflicts and not occ['config'].get('multiple_' + audience):
            if not payload.get('confirm_switch'):
                raise Conflict('Confirm switching your existing commitments')
            for m in conflicts:
                if m['scope'] == 'series' and not persistent:
                    event['skips'].append([user, m['list'], occ['id']])
                else:
                    m['active'] = False
        if marker in event['skips']:
            event['skips'].remove(marker)
        existing = next((m for m in event['members'] if m['user'] == user and m['list'] == selected and m['scope'] == scope), None)
        if existing:
            existing['active'] = True
        else:
            event['members'].append({'user': user, 'list': selected, 'scope': scope, 'active': True})

    def _edit(self, event, payload):
        occ = event['current']
        if occ['archived'] or occ['state'] in ('cancelled', 'completed', 'elapsed_unobserved'):
            raise Conflict('Closed occurrences cannot be edited')
        changes = payload.get('changes', {})
        allowed = {'name', 'description', 'image', 'voice_channel'}
        if occ['state'] in ('waiting', 'staged'):
            allowed |= {'lists', 'multiple_public', 'multiple_staff', 'native_list', 'warning_seconds', 'cutoff_seconds', 'reminders'}
        if occ['state'] == 'staged':
            allowed |= {'duration', 'recurrence', 'zone', 'fold'}
        if set(changes) - allowed:
            raise EventError('Unsupported edit; schedule changes require cancel and recreate')
        scope = payload.get('scope', 'occurrence')
        if scope not in ('occurrence', 'future'):
            raise EventError('Unknown edit scope')
        merged = {**occ['config'], **changes}
        if 'lists' in changes and 'native_list' not in changes and merged.get('native_list') not in {x.get('id') for x in changes['lists']}:
            merged['native_list'] = None
        updated = configuration(merged, self.config)
        old = {x['id']: x for x in occ['config']['lists']}
        new = {x['id']: x for x in updated['lists']}
        for key in old.keys() & new.keys():
            if old[key]['audience'] != new[key]['audience']:
                raise EventError('Changing audience requires delete and add')
        if is_recurring(event['config']) and scope == 'occurrence':
            if any((old.get(k) or new[k])['audience'] == 'public' for k in old.keys() ^ new.keys()):
                raise EventError('Public list add/delete requires this-and-future scope')
            for key in new.keys() - old.keys():
                new[key]['occurrence_only'] = True
        for audience in ('public', 'staff'):
            if not updated.get('multiple_' + audience):
                users = []
                roster = effective(event)
                for item in updated['lists']:
                    if item['audience'] == audience:
                        users.extend(roster.get(item['id'], []))
                if len(users) != len(set(users)):
                    raise Conflict('Participants must resolve multiple selections first')
        if occ['config'].get('native_list') not in new and 'native_list' not in changes:
            updated['native_list'] = None
        if occ['config'].get('native_list') != updated.get('native_list'):
            for association in event['native'].values():
                association['list'] = None
        occ['config'] = updated
        if scope == 'future' or not is_recurring(event['config']):
            event['config'] = copy.deepcopy(updated)
            for m in event['members']:
                if m['list'] not in new:
                    m['active'] = False

    def _schedule(self, db, event, payload, now):
        occ = event['current']
        changes = payload.get('changes') if isinstance(payload.get('changes'), dict) else payload
        merged = {**occ['config'], **changes}
        merged.pop('staged', None)
        if 'lists' in merged and 'native_list' not in changes and merged.get('native_list') not in {x.get('id') for x in merged['lists']}:
            merged['native_list'] = None
        updated = configuration(merged, self.config)
        updated.pop('staged', None)
        start = self._validate_schedule(updated, now)
        occ['config'] = updated
        occ['start'] = start
        occ['end'] = start + updated['duration']
        occ['state'] = 'waiting'
        event['config'] = copy.deepcopy(updated)
        self.repo.enqueue(db, event, 'staff_thread', now, unique=f"{occ['id']}:staff_thread")

    def _publish(self, db, event, now, force=False):
        occ = event['current']
        if occ['state'] != 'waiting' or occ['archived']:
            return
        if not event['published'] and not (force or ready(event)):
            return
        event['published'] = True
        for kind in ('announcement', 'main_thread', 'native'):
            self.repo.enqueue(db, event, kind, now, unique=f"{occ['id']}:{kind}")

    def _start(self, db, event, now):
        occ = event['current']
        occ['state'], occ['actual_start'], occ['roster'] = 'running', now, effective(event)
        self.repo.enqueue(db, event, 'starting', now, unique=f"{occ['id']}:starting")

    def _cancel(self, db, event, now, reason):
        occ = event['current']
        occ['state'], occ['reason'], occ['actual_end'] = 'cancelled', reason, now
        occ['roster'] = effective(event)
        self.repo.enqueue(db, event, 'cancelled', now, unique=f"{occ['id']}:cancelled")

    def _close(self, db, event, now, *, discord=True):
        occ = event['current']
        if occ['archived']:
            return
        occ['archived'] = True
        if occ['roster'] is None:
            occ['roster'] = effective(event)
        event['history'].append(copy.deepcopy(occ))
        if not discord:
            return
        self.repo.enqueue(db, event, 'archive', now, unique=f"{occ['id']}:archive")
        self.repo.enqueue(db, event, 'cleanup', now, unique=f"{occ['id']}:cleanup")
        if is_recurring(event['config']) and event['series_active']:
            start = next_start(event)
            event['current'] = occurrence(event['config'], occ['ordinal'] + 1, start)
            self.repo.enqueue(db, event, 'staff_thread', now, unique=f"{event['current']['id']}:staff_thread")
            if start + event['config']['duration'] > now:
                self._publish(db, event, now)
        else:
            event['series_active'] = False

    def _advance(self, db, event, now):
        # Bound each transaction; a very old series continues on the next tick.
        for _ in range(52):
            occ = event['current']
            if occ['state'] == 'staged' or occ['archived']:
                break
            cutoff = occ['start'] - occ['config']['cutoff_seconds']
            if occ['state'] == 'waiting' and not occ['cutoff_checked'] and now >= cutoff:
                # Reconstruct the backend roster/config at the missed decision time.
                historical = db.execute('SELECT snapshot FROM events_audit WHERE event_id=? AND at<=? ORDER BY at DESC,id DESC LIMIT 1', (event['id'], cutoff)).fetchone()
                if historical and cutoff < now - self.config.interval:
                    past = json.loads(historical['snapshot'])
                    past['current'] = copy.deepcopy(occ)
                    # Latest configuration for this occurrence at the historical time.
                    snapshot = json.loads(historical['snapshot'])
                    if snapshot['current']['id'] == occ['id']:
                        past['current']['config'] = snapshot['current']['config']
                    if not ready(past):
                        self._cancel(db, event, now, 'Not enough staff at the recorded cutoff')
                        occ['recovered_cutoff'] = cutoff
                    occ['cutoff_checked'] = True
            if now >= occ['end']:
                if occ['state'] == 'waiting':
                    occ['state'] = 'elapsed_unobserved'
                    occ['reason'] = 'Window elapsed without an observed start; staffing at missed cutoff is unverified'
                elif occ['state'] == 'running':
                    occ['state'], occ['actual_end'] = 'completed', now
                self._close(db, event, now)
                continue
            if occ['state'] != 'waiting':
                break
            for offset in occ['config'].get('reminders', []):
                due = occ['start'] - offset
                if due <= now < occ['start'] and now - due <= self.config.freshness:
                    self.repo.enqueue(db, event, 'reminder', now, unique=f"{occ['id']}:reminder:{offset}")
            if not occ['warned'] and now >= occ['start'] - occ['config']['warning_seconds']:
                occ['warned'] = True
                if not ready(event):
                    self.repo.enqueue(db, event, 'shortage', now)
            if not occ['cutoff_checked'] and now >= occ['start'] - occ['config']['cutoff_seconds']:
                occ['cutoff_checked'] = True
                if not ready(event):
                    self._cancel(db, event, now, 'Not enough staff')
            if occ['state'] == 'waiting' and now >= occ['start']:
                if ready(event):
                    self._start(db, event, now)
                else:
                    self._cancel(db, event, now, 'Not enough staff')
            break

    async def refresh_staff_eligibility(self, event):
        ids = {x['id'] for x in event['current']['config']['lists'] if x['audience'] == 'staff'}
        users = set().union(*(set(value) for key, value in effective(event).items() if key in ids))
        for user in users:
            roles = await self.authority(user, 'staff')
            if getattr(self, 'directory', None) is not None:
                if 'member' not in roles:
                    await self.lose_eligibility(user, 'staff')
            elif 'event_staff' not in roles and 'event_lead' not in roles:
                await self.lose_eligibility(user, 'staff')

    async def tick(self):
        now = self.clock()
        unknown = set()
        for candidate in await self.repo.all():
            occ = candidate['current']
            if occ['state'] == 'waiting' and not occ['archived'] and now < occ['end'] and now >= occ['start'] - occ['config']['cutoff_seconds']:
                try:
                    await self.refresh_staff_eligibility(candidate)
                except Forbidden:
                    unknown.add(candidate['id'])
        async with self.repo.db.transaction() as db:
            for row in db.execute('SELECT data FROM events_records').fetchall():
                event = json.loads(row['data'])
                if event['id'] in unknown:
                    continue
                before = json.dumps(event)
                self._advance(db, event, now)
                self._publish(db, event, now)
                if json.dumps(event) != before:
                    self.repo.save(db, event, Actor('system', 'scheduler'), 'tick', now)
                    self.repo.enqueue(db, event, 'refresh', now)

    async def lose_eligibility(self, user, audience):
        async with self.repo.db.transaction() as db:
            for row in db.execute('SELECT data FROM events_records').fetchall():
                event = json.loads(row['data'])
                ids = {x['id'] for x in event['current']['config']['lists'] if x['audience'] == audience}
                changed = False
                for m in event['members']:
                    if m['user'] == str(user) and m['list'] in ids and m['active']:
                        m['active'], changed = False, True
                if changed:
                    self.repo.save(db, event, Actor(str(user), 'eligibility'), 'eligibility_lost', self.clock())
                    self.repo.enqueue(db, event, 'refresh', self.clock())
                    if event['current']['state'] == 'waiting' and not ready(event):
                        self.repo.enqueue(db, event, 'shortage', self.clock())

    async def native_input(self, event_id, occurrence_id, user, added):
        if added:
            await self.authorize(Actor(str(user), 'main'), 'member')
        async with self.repo.db.transaction() as db:
            row = db.execute('SELECT data FROM events_records WHERE id=?', (event_id,)).fetchone()
            if not row:
                return
            event = json.loads(row['data'])
            occ = event['current']
            if occ['id'] != occurrence_id or occ['state'] != 'waiting' or occ['archived']:
                return
            mapping = occ['config'].get('native_list')
            token = f'{occurrence_id}:{user}'
            previous = event['native'].get(token)
            if added:
                if previous and previous['present']:
                    return
                event['native'][token] = {'present': True, 'list': mapping}
                if mapping:
                    try:
                        self._signup(event, str(user), 'join', {'list': mapping, 'audience': 'public'})
                    except Conflict:
                        event['native'][token]['list'] = None  # Do not remove an unrelated choice later.
            else:
                event['native'][token] = {'present': False, 'list': None}
                if previous and previous['present'] and previous['list'] == mapping and mapping:
                    self._signup(event, str(user), 'withdraw', {'list': mapping, 'audience': 'public'})
            self.repo.save(db, event, Actor(str(user), 'native'), 'native_add' if added else 'native_remove', self.clock())
            self.repo.enqueue(db, event, 'refresh', self.clock())

    async def templates(self, actor, action='list', data=None, template_id=None, revision=None):
        await self.authorize(actor, 'event_staff' if action == 'list' else 'event_lead')
        if action in ('create', 'update'):
            await self._validate_custom_emojis(data['config'].get('lists'))
        async with self.repo.db.transaction() as db:
            if action == 'list':
                return [dict(r) | {'data': json.loads(r['data'])} for r in db.execute('SELECT * FROM events_templates')]
            existing = db.execute('SELECT * FROM events_templates WHERE id=?', (template_id,)).fetchone()
            if action in ('update', 'delete') and (existing is None or existing['revision'] != revision):
                raise Conflict('Template changed')
            if action == 'delete':
                db.execute('DELETE FROM events_templates WHERE id=?', (template_id,))
                result = {'id': template_id, 'deleted': True}
            elif action in ('create', 'update'):
                cfg = configuration(data['config'], self.config, copy_ids=True)
                for field in ('local_start', 'fold', 'late_cutoff_confirmed'):
                    cfg.pop(field, None)
                result = {'name': data['name'], 'description': data.get('description', ''), 'config': cfg}
                template_id = template_id if existing else uid()
                rev = existing['revision'] + 1 if existing else 1
                db.execute('INSERT INTO events_templates VALUES (?,?,?) ON CONFLICT(id) DO UPDATE SET revision=excluded.revision,data=excluded.data', (template_id, rev, json.dumps(result)))
                result = {'id': template_id, 'revision': rev, 'data': result}
            else:
                raise EventError('Unknown template action')
            db.execute('INSERT INTO events_audit(event_id,at,actor,source,action,snapshot) VALUES (?,?,?,?,?,?)', (template_id, self.clock(), actor.user, actor.surface, 'template_' + action, json.dumps(result)))
            return result

    async def get_settings(self, actor):
        await self.authorize(actor, 'event_lead')
        return {
            'channels': dict(self.config.channels),
            'join_url': self.config.join_url,
            'warning_seconds': self.config.warning_seconds,
            'cutoff_seconds': self.config.cutoff_seconds,
        }

    async def update_settings(self, actor, payload):
        await self.authorize(actor, 'event_lead')
        if not isinstance(payload, dict):
            raise EventError('Invalid settings payload')
        raw_channels = payload.get('channels')
        required_keys = ('main_board', 'staff_board', 'announcements', 'archive')
        if not isinstance(raw_channels, dict) or set(raw_channels) != set(required_keys):
            raise EventError('All four event channels (main_board, staff_board, announcements, archive) are required')
        channels = {}
        for k in required_keys:
            val = str(raw_channels.get(k, '')).strip()
            if not val.isdigit() or int(val) <= 0:
                raise EventError(f'Channel {k} must be a valid Discord channel ID')
            channels[k] = int(val)
        join_url = str(payload.get('join_url', '')).strip()
        if not join_url.startswith('https://') or len(join_url) > 300:
            raise EventError('Join URL must be an HTTPS URL (at most 300 characters)')
        warning_seconds = payload.get('warning_seconds')
        cutoff_seconds = payload.get('cutoff_seconds')
        if type(warning_seconds) is not int or warning_seconds < 0 or type(cutoff_seconds) is not int or cutoff_seconds < 0:
            raise EventError('Warning and cutoff offsets must be nonnegative integer seconds')
        directory = getattr(self, 'directory', None)
        if directory is not None and hasattr(directory, 'text_channels'):
            by_guild = await directory.text_channels()
            for key, guild_alias in (('main_board', 'main'), ('announcements', 'main'), ('staff_board', 'staff'), ('archive', 'staff')):
                known = {str(c['id']) for c in by_guild.get(guild_alias, ())}
                if known and str(channels[key]) not in known:
                    raise EventError(f'{key} must be a text channel in the {guild_alias} server')
        if self.config_path is not None:
            updated = self.config.save_settings(self.config_path, channels=channels, join_url=join_url, warning_seconds=warning_seconds, cutoff_seconds=cutoff_seconds)
        else:
            updated = replace(self.config, channels=channels, join_url=join_url, warning_seconds=warning_seconds, cutoff_seconds=cutoff_seconds)
        self.config = updated
        result = {
            'channels': dict(updated.channels),
            'join_url': updated.join_url,
            'warning_seconds': updated.warning_seconds,
            'cutoff_seconds': updated.cutoff_seconds,
        }
        async with self.repo.db.transaction() as db:
            db.execute('INSERT INTO events_audit(event_id,at,actor,source,action,snapshot) VALUES (?,?,?,?,?,?)', ('settings', self.clock(), actor.user, actor.surface, 'settings_update', json.dumps(result)))
        return result
