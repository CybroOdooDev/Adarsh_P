# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from odoo import api, fields, models

PERIODS = ('today', 'tomorrow', 'week', 'next_week')
ROW_LIMIT = 8
ROLE_LIMIT = 6
FACES = 5
CERT_DAYS = 30


class FpWorkforceDashboard(models.AbstractModel):
    """Data of the Planning dashboard: the shift roster of a day or week, the crews on the work centers and
    the certificates the plant roles ask for. Read with the user's own rights."""

    _name = 'fp.workforce.dashboard'
    _description = 'Workforce Planning Dashboard'

    # ------------------------------------------------------------------ helpers
    @api.model
    def _action(self, name, model, domain, views=('list', 'form'), res_id=False):
        action = {
            'type': 'ir.actions.act_window', 'name': name, 'res_model': model,
            'views': [[False, view] for view in views], 'domain': domain, 'context': {}, 'target': 'current',
        }
        if res_id:
            action['res_id'] = res_id
        return action

    @api.model
    def _open(self, name, records):
        return self._action(name, records._name, [('id', 'in', records.ids)])

    @api.model
    def _pct(self, part, total):
        return round(part / total * 100) if total else None

    @api.model
    def _range(self, period):
        """(first day, last day) of the period; a week starts on Monday."""
        today = fields.Date.context_today(self)
        if period in ('today', 'tomorrow'):
            day = today + timedelta(days=period == 'tomorrow')
            return day, day
        monday = today - timedelta(days=today.weekday()) + timedelta(days=7 * (period == 'next_week'))
        return monday, monday + timedelta(days=6)

    @api.model
    def _domain(self, start, end, shift):
        domain = [('company_id', 'in', self.env.companies.ids), ('date', '>=', start), ('date', '<=', end)]
        return domain + [('shift_id', '=', shift.id)] if shift else domain

    @api.model
    def _key(self, record):
        """What ties a roster entry to a place in a crew."""
        return record.employee_id.id, record.date, record.shift_id.id, record.company_id.id

    # ------------------------------------------------------------------ data
    @api.model
    def get_data(self, period='today', shift_id=False):
        """Everything the dashboard shows for the period and the shift (all shifts when not given)."""
        Roster = self.env['fp.shift.roster']
        # the roster of everybody is for the people who plan it, as in the Shift Planning menu
        if not Roster.has_access('write'):
            return {'no_access': True}
        period = period if period in PERIODS else 'today'
        start, end = self._range(period)
        shifts = self.env['fp.work.shift'].search([('company_id', 'in', self.env.companies.ids + [False])])
        shift = shifts.filtered(lambda s: s.id == int(shift_id or 0))

        rosters = Roster.search(self._domain(start, end, shift))
        planned = rosters.filtered(lambda r: r.state != 'leave')
        crews = self.env['fp.line.assignment'].search(self._domain(start, end, shift), order='date, shift_id, line_id')
        members = crews.crew_ids
        on_line = {self._key(member) for member in members}
        no_line = planned.filtered(lambda r: self._key(r) not in on_line)
        need_cert, bad_cert = self._certificates(planned)

        return {
            'period': period,
            'periods': [
                {'key': 'today', 'label': self.env._("Today")},
                {'key': 'tomorrow', 'label': self.env._("Tomorrow")},
                {'key': 'week', 'label': self.env._("This week")},
                {'key': 'next_week', 'label': self.env._("Next week")},
            ],
            'start': fields.Date.to_string(start),
            'end': fields.Date.to_string(end),
            'user_name': (self.env.user.name or '').split(' ')[0],
            'shifts': [{'id': s.id, 'name': s.name} for s in shifts],
            'shift_id': shift.id or False,
            'workers': len(planned.employee_id),
            'has_plan': bool(rosters or crews),
            'quick': [
                {'key': 'plan', 'label': self.env._("Shift planning"), 'action': 'fp_planning.fp_shift_roster_action'},
                {'key': 'stages', 'label': self.env._("Line crews"), 'action': 'fp_planning.fp_line_assignment_action'},
                {'key': 'new', 'label': self.env._("Add shifts"), 'action': 'fp_planning.fp_add_shift_wizard_action'},
            ],
            'parts': self._parts(rosters),
            'gauges': self._gauges(planned, no_line, crews, need_cert, bad_cert),
            'crews': self._crews(crews),
            'crews_total': len(crews),
            'crews_action': self._open(self.env._("Line crews"), crews),
            'roles': self._roles(planned),
            'attention': self._attention(rosters, planned, no_line, members, bad_cert),
            'coverage': self._coverage(start, end, shifts, shift),
            'now': self._now(),
        }

    # ------------------------------------------------------------------ blocks
    @api.model
    def _parts(self, rosters):
        """The donut: the shifts by status."""
        parts = []
        for state, label, tone in (
                ('published', self.env._("Published"), 'green'),
                ('draft', self.env._("Draft"), 'orange'),
                ('leave', self.env._("On leave"), 'muted')):
            part = rosters.filtered(lambda r: r.state == state)
            parts.append({'key': state, 'label': label, 'tone': tone, 'value': len(part),
                          'action': self._open(label, part)})
        return parts

    @api.model
    def _gauges(self, planned, no_line, crews, need_cert, bad_cert):
        published = planned.filtered(lambda r: r.state == 'published')
        confirmed = crews.filtered(lambda c: c.state != 'draft')
        return [
            {'key': key, 'label': label, 'pct': self._pct(done, len(whole)), 'done': done, 'total': len(whole),
             'unit': unit, 'action': self._open(label, whole)}
            for key, label, unit, done, whole in (
                ('published', self.env._("Published"), 'shifts', len(published), planned),
                ('on_line', self.env._("Placed on a line"), 'shifts', len(planned - no_line), planned),
                ('confirmed', self.env._("Crews confirmed"), 'crews', len(confirmed), crews),
                ('certified', self.env._("Certified for the role"), 'shifts', len(need_cert - bad_cert), need_cert),
            )
        ]

    @api.model
    def _certificates(self, planned):
        """(shifts whose role asks for certificates, those where the worker lacks a valid one that day).
        The rule of fp.plant.role._fp_check_employee_certs, with one query for all the shifts."""
        need = planned.filtered(lambda r: r.role_id.required_certification_ids)
        held = {}
        # sudo: like the check of the role, whatever the rights on the skills of other employees
        for skill in self.env['hr.employee.skill'].sudo().search([
                ('employee_id', 'in', need.employee_id.ids),
                ('skill_id', 'in', need.role_id.required_certification_ids.ids)]):
            held.setdefault((skill.employee_id.id, skill.skill_id.id), []).append((skill.valid_from, skill.valid_to))

        def valid(roster, cert):
            return any((not since or since <= roster.date) and (not until or until >= roster.date)
                       for since, until in held.get((roster.employee_id.id, cert.id), ()))
        bad = need.filtered(lambda r: not all(valid(r, cert) for cert in r.role_id.required_certification_ids))
        return need, bad

    @api.model
    def _crews(self, crews):
        states = dict(crews._fields['state']._description_selection(self.env))
        # the crews that still wait for a confirmation come first
        order = {'draft': 0, 'confirmed': 1, 'done': 2}
        return [{
            'id': crew.id, 'line': crew.line_id.display_name, 'date': fields.Date.to_string(crew.date),
            'shift': crew.shift_id.name, 'count': crew.assigned_count,
            'faces': self._faces(crew.crew_ids.employee_id),
            'state': crew.state, 'state_label': states[crew.state],
            'action': self._action(crew.name, 'fp.line.assignment', [], views=('form',), res_id=crew.id),
        } for crew in crews.sorted(lambda c: order[c.state])[:ROW_LIMIT]]

    @api.model
    def _roles(self, planned):
        """Planned hours per plant role, the largest first."""
        rows = []
        for role, rosters in planned.grouped('role_id').items():
            name = role.name or self.env._("No role")
            rows.append({'id': role.id or 0, 'name': name, 'hours': sum(rosters.mapped('hours')),
                         'count': len(rosters.employee_id), 'action': self._open(name, rosters)})
        rows.sort(key=lambda row: row['hours'], reverse=True)
        top = rows[0]['hours'] if rows else 0
        for row in rows:
            row['pct'] = round(row['hours'] / top * 100) if top else 0
        return rows[:ROLE_LIMIT]

    @api.model
    def _attention(self, rosters, planned, no_line, members, bad_cert):
        drafts = planned.filtered(lambda r: r.state == 'draft')
        scheduled = {self._key(roster) for roster in planned}
        leave = {self._key(roster) for roster in rosters - planned} - scheduled
        away = members.filtered(lambda m: self._key(m) in leave).assignment_id
        unplanned = members.filtered(lambda m: self._key(m) not in scheduled | leave).assignment_id
        today = fields.Date.context_today(self)
        expiring = self.env['hr.employee.skill'].search([
            ('employee_id.company_id', 'in', self.env.companies.ids),
            ('skill_type_id.is_certification', '=', True),
            ('valid_to', '>=', today), ('valid_to', '<=', today + timedelta(days=CERT_DAYS))])
        items = (
            ('hold', self.env._("Crews with someone on leave"),
             self.env._("Replace the worker, or take them out of the crew"), away),
            ('deviations', self.env._("Shifts without a valid certificate"),
             self.env._("The role asks for a certificate that is missing or expired on that day"), bad_cert),
            ('plan', self.env._("Shifts to publish"),
             self.env._("Workers see a shift in My Shifts once it is published"), drafts),
            ('stages', self.env._("Shifts without a line"),
             self.env._("The worker is planned, but is in no crew for that shift"), no_line),
            ('late', self.env._("Crews with unplanned workers"),
             self.env._("Someone in the crew has no shift in Shift Planning"), unplanned),
            ('overrun', self.env._("Certificates expiring in 30 days"),
             self.env._("Plan the renewal before the certificate runs out"), expiring),
        )
        return [{'key': key, 'label': label, 'hint': hint, 'value': len(records), 'action': self._open(label, records)}
                for key, label, hint, records in items]

    @api.model
    def _faces(self, employees):
        """The first workers of a group, for their pictures. sudo: names are on the public employee profile."""
        return [{'id': employee.id, 'name': employee.name} for employee in employees[:FACES].sudo()]

    @api.model
    def _coverage(self, start, end, shifts, shift):
        """People planned per shift and day, for the week (Monday to Sunday) of the period."""
        monday = start - timedelta(days=start.weekday())
        days = [monday + timedelta(days=offset) for offset in range(7)]
        counts, drafts = {}, {}
        for day, on_shift, state, count in self.env['fp.shift.roster']._read_group(
                self._domain(days[0], days[-1], shift) + [('state', '!=', 'leave')],
                ['date:day', 'shift_id', 'state'], ['__count']):
            key = on_shift.id, fields.Date.to_date(day)
            counts[key] = counts.get(key, 0) + count
            if state == 'draft':
                drafts[key] = count
        used = {shift_id for shift_id, _day in counts}
        today = fields.Date.context_today(self)
        rows = []
        for item in shift or shifts.filtered(lambda s: s.id in used) or shifts[:3]:
            cells = []
            for day in days:
                label = fields.Date.to_string(day)
                cells.append({
                    'date': label, 'value': counts.get((item.id, day), 0), 'draft': drafts.get((item.id, day), 0),
                    'action': self._action(self.env._("Planned shifts"), 'fp.shift.roster',
                                           self._domain(label, label, item) + [('state', '!=', 'leave')]),
                })
            rows.append({'id': item.id, 'name': item.name, 'start': item.start_time, 'end': item.end_time,
                         'cells': cells, 'total': sum(cell['value'] for cell in cells)})
        return {
            'days': [{'date': fields.Date.to_string(day), 'today': day == today, 'on': start <= day <= end}
                     for day in days],
            'totals': [sum(row['cells'][index]['value'] for row in rows) for index in range(7)],
            'rows': rows, 'max': max((cell['value'] for row in rows for cell in row['cells']), default=0),
        }

    @api.model
    def _now(self):
        """The shift that runs at this moment and the people planned on it, whatever the filters."""
        shift, day = self.env['fp.work.shift']._fp_current()
        if not shift:
            return False
        start, end = shift._fp_shift_window(day)
        now = fields.Datetime.now()
        length = (end - start).total_seconds()
        rosters = self.env['fp.shift.roster'].search(self._domain(day, day, shift) + [('state', '!=', 'leave')])
        members = self.env['fp.line.assignment'].search(self._domain(day, day, shift)).crew_ids
        placed = members.filtered(lambda m: m.employee_id in rosters.employee_id)
        return {
            'name': shift.name, 'start': shift.start_time, 'end': shift.end_time,
            'pct': min(max(round((now - start).total_seconds() / length * 100), 0), 100) if length else 0,
            'minutes_left': max(round((end - now).total_seconds() / 60), 0),
            'workers': len(rosters.employee_id), 'on_line': len(placed.employee_id), 'lines': len(placed.line_id),
            'faces': self._faces(rosters.employee_id),
            'action': self._open(self.env._("On shift now"), rosters),
        }
