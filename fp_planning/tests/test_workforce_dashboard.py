# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from odoo import Command, fields
from odoo.tests import HttpCase, freeze_time, tagged
from odoo.tests.common import TransactionCase


class WorkforceDashboardCommon(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        env.user.tz = 'UTC'
        cls.today = fields.Date.today()
        # shifts of their own: the roster of the database does not mix in
        cls.morning, cls.night = env['fp.work.shift'].create([
            {'name': 'Dash Morning', 'start_time': 6, 'end_time': 14},
            {'name': 'Dash Night', 'start_time': 22, 'end_time': 6},
        ])
        cls.line = env['mrp.workcenter'].create({'name': 'Dash Oven'})
        cert_type = env['hr.skill.type'].create({
            'name': 'Dash Certificates', 'is_certification': True,
            'skill_ids': [Command.create({'name': 'Dash Hygiene'})],
            'skill_level_ids': [Command.create({'name': 'Passed', 'level_progress': 100, 'default_level': True})]})
        cls.cert = cert_type.skill_ids
        cls.oven, cls.packer = env['fp.plant.role'].create([
            {'name': 'Dash Oven Operator', 'required_certification_ids': [Command.set(cls.cert.ids)]},
            {'name': 'Dash Packer'},
        ])
        cls.ann, cls.bob, cls.cid, cls.dee = env['hr.employee'].create([
            {'name': f'Dash {name}', 'fp_plant_role_id': cls.packer.id, 'fp_shift_id': cls.morning.id}
            for name in ('Ann', 'Bob', 'Cid', 'Dee')])
        cls.supervisor = cls._user('supervisor', 'fp_planning.group_fp_planning_supervisor')
        cls.Dashboard = env['fp.workforce.dashboard'].with_user(cls.supervisor)

    @classmethod
    def _user(cls, login, group):
        return cls.env['res.users'].create({
            'name': login.title(), 'login': f'fp_dash_{login}', 'tz': 'UTC',
            'group_ids': [Command.set(cls.env.ref(group).ids)]})

    def _data(self, period='today', shift=None):
        return self.Dashboard.get_data(period, (shift or self.morning).id)

    def _certify(self, employee, since, until):
        return self.env['hr.employee.skill'].create({
            'employee_id': employee.id, 'skill_id': self.cert.id, 'skill_type_id': self.cert.skill_type_id.id,
            'skill_level_id': self.cert.skill_type_id.skill_level_ids.id,
            'valid_from': self.today + timedelta(days=since), 'valid_to': self.today + timedelta(days=until)})

    def _shift(self, employee, role=None, state='published', days=0, shift=None):
        return self.env['fp.shift.roster'].create({
            'employee_id': employee.id, 'role_id': (role or self.packer).id, 'state': state,
            'date': self.today + timedelta(days=days), 'shift_id': (shift or self.morning).id})

    def _crew(self, employees, days=0, shift=None):
        return self.env['fp.line.assignment'].create({
            'line_id': self.line.id, 'date': self.today + timedelta(days=days), 'shift_id': (shift or self.morning).id,
            'crew_ids': [Command.create({'employee_id': employee.id}) for employee in employees]})

    def _day(self):
        """Ann bakes with a certificate that expires soon, Bob bakes without one and his shift is a draft,
        Cid went on leave after he was put in the crew, Dee is in the crew without a shift."""
        self._certify(self.ann, -300, 10)
        rosters = [self._shift(self.ann, self.oven), self._shift(self.bob, self.oven, 'draft'), self._shift(self.cid)]
        crew = self._crew([self.ann, self.cid, self.dee])
        rosters[2].write({'state': 'leave', 'leave_reason': 'Sick'})
        return rosters, crew

    def _records(self, action):
        return self.env[action['res_model']].search(action['domain'])


@tagged('post_install', '-at_install')
class TestWorkforceDashboard(WorkforceDashboardCommon):

    def test_day(self):
        (ann, bob, cid), crew = self._day()
        data = self._data()
        self.assertEqual((data['workers'], data['has_plan']), (2, True))
        parts = {part['key']: part for part in data['parts']}
        self.assertEqual({key: part['value'] for key, part in parts.items()}, {'published': 1, 'draft': 1, 'leave': 1})
        self.assertEqual(self._records(parts['leave']['action']), cid)
        gauges = {g['key']: (g['done'], g['total'], g['pct']) for g in data['gauges']}
        self.assertEqual(gauges, {'published': (1, 2, 50), 'on_line': (1, 2, 50), 'confirmed': (0, 1, 0),
                                  'certified': (1, 2, 50)})
        todo = {item['key']: item for item in data['attention']}
        for key, records in (('hold', crew), ('deviations', bob), ('plan', bob), ('stages', bob), ('late', crew)):
            self.assertEqual(self._records(todo[key]['action']), records, key)
            self.assertEqual(todo[key]['value'], 1, key)
        self.assertIn(self.ann, self._records(todo['overrun']['action']).employee_id)
        self.assertEqual([(r['name'], r['hours'], r['count'], r['pct']) for r in data['roles']],
                         [('Dash Oven Operator', ann.hours + bob.hours, 2, 100)])
        self.assertEqual([(c['id'], c['count'], c['state']) for c in data['crews']], [(crew.id, 3, 'draft')])

        crew.action_confirm()
        bob.action_publish()
        data = self._data()
        self.assertEqual([g['pct'] for g in data['gauges'][:3]], [100, 50, 100])
        self.assertEqual(data['crews'][0]['state'], 'confirmed')

    def test_certificates_follow_the_role_check(self):
        self._certify(self.ann, -300, 1)
        self._certify(self.bob, -300, -1)
        self._certify(self.cid, 1, 300)
        rosters = self.env['fp.shift.roster']
        for employee in (self.ann, self.bob, self.cid, self.dee):
            for day in (0, 1, 2):
                rosters |= self._shift(employee, self.oven, days=day)
        rosters |= self._shift(self.dee, shift=self.night, days=5)
        need, bad = self.env['fp.workforce.dashboard']._certificates(rosters)
        self.assertEqual(len(need), 12, "the packer needs no certificate")
        self.assertEqual(bad, rosters.filtered('cert_warning'))
        self.assertEqual(len(bad), 8)

    def test_periods_and_chart(self):
        with freeze_time('2027-03-03'):  # a Wednesday
            for day, count in (('2027-03-01', 1), ('2027-03-03', 2), ('2027-03-04', 3), ('2027-03-08', 1)):
                for employee in (self.ann, self.bob, self.cid)[:count]:
                    self._shift(employee).date = day
            self._shift(self.dee, state='leave').date = '2027-03-04'
            self._shift(self.dee, shift=self.night).date = '2027-03-03'
            data = {period: self._data(period) for period in ('today', 'tomorrow', 'week', 'next_week')}
            self.assertEqual([data[p]['parts'][0]['value'] for p in data], [2, 3, 6, 1])
            self.assertEqual((data['next_week']['start'], data['next_week']['end']), ('2027-03-08', '2027-03-14'))
            coverage = data['tomorrow']['coverage']
            self.assertEqual([row['name'] for row in coverage['rows']], ['Dash Morning'])
            cells = coverage['rows'][0]['cells']
            self.assertEqual([cell['value'] for cell in cells], [1, 0, 2, 3, 0, 0, 0], "leave and other shifts are out")
            self.assertEqual((coverage['max'], coverage['totals']), (3, [1, 0, 2, 3, 0, 0, 0]))
            self.assertEqual([day['date'] for day in coverage['days'] if day['today']], ['2027-03-03'])
            self.assertEqual([day['date'] for day in coverage['days'] if day['on']], ['2027-03-04'])
            self.assertEqual(len(self._records(cells[3]['action'])), 3)
            self.assertEqual([cell['draft'] for cell in cells], [0] * 7)
            self._shift(self.dee, state='draft').date = '2027-03-03'
            cells = self._data('today')['coverage']['rows'][0]['cells']
            self.assertEqual((cells[2]['value'], cells[2]['draft']), (3, 1))
            self.assertEqual(self._data('today', self.night)['workers'], 1)

    def test_the_running_shift(self):
        (self.env['fp.work.shift'].search([]) - self.morning - self.night).active = False
        with freeze_time('2027-03-03 08:00:00'):
            self._shift(self.ann, self.oven).date = '2027-03-03'
            self._shift(self.bob).date = '2027-03-03'
            self._shift(self.cid, state='leave').date = '2027-03-03'
            crew = self._crew([self.ann])
            crew.date = '2027-03-03'
            # the filters do not change it
            now = self._data('next_week', self.night)['now']
            self.assertEqual((now['name'], now['pct'], now['minutes_left']), ('Dash Morning', 25, 360))
            self.assertEqual((now['workers'], now['on_line'], now['lines']), (2, 1, 1))
            self.assertEqual({face['name'] for face in now['faces']}, {'Dash Ann', 'Dash Bob'})
        with freeze_time('2027-03-03 16:00:00'):
            self.assertFalse(self._data()['now'])
        self._shift(self.dee, shift=self.night).date = '2027-03-03'
        with freeze_time('2027-03-04 02:00:00'):
            now = self._data()['now']
            self.assertEqual((now['name'], now['workers'], now['pct']), ('Dash Night', 1, 50), "started yesterday")

    def test_empty_and_other_company(self):
        data = self._data()
        self.assertFalse(data['has_plan'])
        self.assertEqual([g['pct'] for g in data['gauges']], [None] * 4)
        company = self.env['res.company'].create({'name': 'Dash Other'})
        shift = self.env['fp.work.shift'].create(
            {'name': 'Dash Shared', 'start_time': 6, 'end_time': 14, 'company_id': False})
        employee = self.env['hr.employee'].create({'name': 'Dash Eve', 'company_id': company.id})
        self.env['fp.shift.roster'].create({
            'employee_id': employee.id, 'date': self.today, 'shift_id': shift.id, 'company_id': company.id})
        self.assertFalse(self._data(shift=shift)['has_plan'])

    def test_access(self):
        self.assertEqual(self.Dashboard.get_data('nonsense', 987654321)['period'], 'today')
        menu = self.env.ref('fp_planning.menu_fp_workforce_dashboard').id
        manager = self._user('manager', 'fp_base.group_fp_manager')
        worker = self._user('worker', 'fp_base.group_fp_user')
        for user, allowed in ((self.supervisor, True), (manager, True), (worker, False)):
            self.assertEqual(menu in self.env['ir.ui.menu'].with_user(user)._visible_menu_ids(), allowed, user.name)
            data = self.env['fp.workforce.dashboard'].with_user(user).get_data()
            self.assertEqual('no_access' not in data, allowed, user.name)


@tagged('post_install', '-at_install')
class TestWorkforceDashboardTour(WorkforceDashboardCommon, HttpCase):

    def test_dashboard_tour(self):
        self._day()
        self.env.ref('base.user_admin').write({
            'tz': 'UTC', 'group_ids': [Command.link(self.env.ref('fp_planning.group_fp_planning_manager').id)]})
        self.start_tour('/odoo/action-fp_planning.fp_workforce_dashboard_action',
                        'fp_workforce_dashboard_tour', login='admin', timeout=120)
        self.assertEqual(self.env['fp.line.assignment'].search([('shift_id', '=', self.morning.id)]).state, 'confirmed')
