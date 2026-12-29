# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

from .fp_em_limit import ZONES, REFERENCE_STANDARDS, _is_qa_manager

FREQUENCIES = [
    ('daily', 'Daily'), ('weekly', 'Weekly'), ('biweekly', 'Every 2 Weeks'),
    ('monthly', 'Monthly'), ('quarterly', 'Quarterly'),
]
FREQUENCY_DAYS = {'daily': 1, 'weekly': 7, 'biweekly': 14, 'monthly': 30, 'quarterly': 90}
SAMPLE_TYPES = [
    ('swab', 'Surface Swab'),
    ('air', 'Air (settle plate / active sampler)'),
    ('water', 'Water (process, ingredient, ice)'),
    ('compressed_air', 'Compressed Air / Gas'),
    ('personnel', 'Personnel (hands, gloves, uniforms)'),
    ('equipment_rinse', 'Equipment Rinse (CIP final rinse)'),
    ('other', 'Other'),
]


class FpEmSite(models.Model):
    _name = 'fp.em.site'
    _description = 'Environmental Monitoring Site'
    _inherit = ['mail.thread']
    _order = 'code'
    _rec_name = 'code'
    _rec_names_search = ['code', 'line_id']
    _check_company_auto = True

    code = fields.Char('Code', default='New', readonly=True, copy=False, help="Generated automatically.")
    plant_id = fields.Many2one(
        'stock.warehouse', string='Plant', required=True, index=True, check_company=True,
        default=lambda self: self.env['stock.warehouse'].search([('company_id', '=', self.env.company.id)], limit=1))
    line_id = fields.Many2one(
        'fp.production.area', string='Production Area', required=True, index=True, check_company=True,
        domain="[('plant_id', '=', plant_id)]",
        help="Production area where the point is, for example Mixing or Filling. Only the areas of the plant are listed.")
    zone = fields.Selection(ZONES, required=True, default='3', tracking=True)
    sample_type = fields.Selection(SAMPLE_TYPES, required=True, default='swab')
    frequency = fields.Selection(FREQUENCIES, required=True, default='weekly', tracking=True)
    responsible_id = fields.Many2one('res.users', string='Sampler', default=lambda s: s.env.user)
    test_ids = fields.One2many('fp.em.site.test', 'site_id', string='Tests', copy=True)
    last_sample_date = fields.Date(compute='_compute_schedule')
    next_due_date = fields.Date(compute='_compute_schedule')
    is_due = fields.Boolean(compute='_compute_schedule')
    area_hold = fields.Boolean(
        'Area on Hold', readonly=True, copy=False, tracking=True,
        help="Set when a result goes over its action limit. New CCP readings on the lines of the area are "
             "blocked until a QA Manager releases it after the investigation and a passing re-test.")
    sample_ids = fields.One2many('fp.em.sample', 'site_id')
    sample_count = fields.Integer(compute='_compute_sample_count')
    active = fields.Boolean(default=True)
    note = fields.Text()
    company_id = fields.Many2one('res.company', default=lambda s: s.env.company)

    @api.onchange('plant_id')
    def _onchange_plant_id(self):
        """Forget the area when it does not belong to the chosen plant."""
        if self.line_id and self.line_id.plant_id != self.plant_id:
            self.line_id = False

    @api.constrains('plant_id', 'line_id')
    def _check_line_in_plant(self):
        """The area of a sampling point must be an area of its plant."""
        for site in self:
            if site.line_id and site.line_id.plant_id != site.plant_id:
                raise ValidationError(self.env._(
                    "Area %(area)s does not belong to plant %(plant)s.",
                    area=site.line_id.display_name, plant=site.plant_id.display_name))

    @api.model_create_multi
    def create(self, vals_list):
        """Give every new sampling point its code."""
        for vals in vals_list:
            if vals.get('code', 'New') in ('New', False, ''):
                vals['code'] = self.env['ir.sequence'].next_by_code('fp.em.site') or 'New'
        return super().create(vals_list)

    @api.depends('code', 'line_id.code')
    def _compute_display_name(self):
        """The code and the area, like '[SP/0001] WH/MIXING'."""
        for site in self:
            area = site.line_id.code
            site.display_name = f"[{site.code}] {area}" if site.code and area else site.code or area or ''

    @api.depends('sample_ids.planned_date', 'sample_ids.state', 'frequency')
    def _compute_schedule(self):
        """Compute the last sample date and the next due date from the frequency."""
        today = fields.Date.context_today(self)
        for site in self:
            dates = site.sample_ids.filtered(lambda s: s.state != 'cancel').mapped('planned_date')
            last = max(dates) if dates else False
            site.last_sample_date = last
            site.next_due_date = (
                last + timedelta(days=FREQUENCY_DAYS[site.frequency]) if last and site.frequency else today)
            site.is_due = bool(site.active and site.next_due_date <= today)

    def _compute_sample_count(self):
        """Count the samples of the sampling point."""
        data = self.env['fp.em.sample']._read_group(
            [('site_id', 'in', self.ids)], ['site_id'], ['__count'])
        counts = {site.id: count for site, count in data}
        for site in self:
            site.sample_count = counts.get(site.id, 0)

    def _prepare_sample_vals(self, planned_date=None):
        """Values of a new sample for this sampling point."""
        self.ensure_one()
        return {
            'site_id': self.id,
            'planned_date': planned_date or fields.Date.context_today(self),
            'responsible_id': self.responsible_id.id,
            'company_id': self.company_id.id or self.env.company.id,
        }

    def action_create_sample(self):
        """Create a sample for this sampling point and open it."""
        self.ensure_one()
        sample = self.env['fp.em.sample'].create(self._prepare_sample_vals())
        return {
            'type': 'ir.actions.act_window', 'res_model': sample._name,
            'res_id': sample.id, 'view_mode': 'form',
        }

    def action_view_samples(self):
        """Open the samples of this sampling point."""
        self.ensure_one()
        action = self.env['ir.actions.actions']._for_xml_id('fp_safety.action_fp_em_sample')
        action['domain'] = [('site_id', '=', self.id)]
        action['context'] = {'default_site_id': self.id}
        return action

    def action_release_hold(self):
        """Release the area from hold (QA Manager only)."""
        if not _is_qa_manager(self.env):
            raise UserError(self.env._("Only a QA Manager can release an area from hold."))
        for site in self.filtered('area_hold'):
            site.area_hold = False
            site.message_post(body=self.env._("Area released from hold by %s.", self.env.user.name))

    @api.model
    def _cron_generate_samples(self):
        """Plan a sample for every active site that is due and has none open, then warn about late ones.
        Water sampling points are planned here too (one daily cron for all sampling plans)."""
        today = fields.Date.context_today(self)
        for site in self.search([('active', '=', True)]):
            if not site.test_ids or site.next_due_date > today:
                continue
            if site.sample_ids.filtered(lambda s: s.state in ('planned', 'in_lab')):
                continue
            self.env['fp.em.sample'].create(site._prepare_sample_vals(today))
        self.env['fp.em.sample']._cron_overdue_alerts()
        self.env['fp.water.point']._cron_plan_tests()


class FpEmSiteTest(models.Model):
    _name = 'fp.em.site.test'
    _description = 'Environmental Monitoring Site Test'
    _order = 'site_id, id'

    site_id = fields.Many2one('fp.em.site', required=True, ondelete='cascade')
    zone = fields.Selection(related='site_id.zone')
    organism_id = fields.Many2one('fp.em.organism', string='Organism / Test', required=True)
    unit = fields.Char(related='organism_id.unit')
    target_limit = fields.Float(digits=(16, 2), compute='_compute_limits', store=True, readonly=False)
    alert_limit = fields.Float(digits=(16, 2), compute='_compute_limits', store=True, readonly=False)
    action_limit = fields.Float(digits=(16, 2), compute='_compute_limits', store=True, readonly=False)
    reference_standard = fields.Selection(
        REFERENCE_STANDARDS, compute='_compute_limits', store=True, readonly=False)

    _site_organism_uniq = models.Constraint(
        'unique(site_id, organism_id)', "An organism can only be listed once per sampling point.")

    @api.depends('organism_id', 'site_id.zone')
    def _compute_limits(self):
        """Limits come from the zone table, else from the defaults of the organism."""
        for test in self:
            if not test.organism_id:
                continue
            limit = self.env['fp.em.limit'].search([
                ('zone', '=', test.site_id.zone), ('organism_id', '=', test.organism_id.id)], limit=1)
            if limit:
                test.target_limit = limit.target_limit
                test.alert_limit = limit.alert_limit
                test.action_limit = limit.action_limit
                test.reference_standard = limit.reference_standard
            else:
                test.target_limit = 0.0
                test.alert_limit = test.organism_id.default_alert_limit
                test.action_limit = test.organism_id.default_action_limit
                test.reference_standard = 'internal'

    @api.constrains('alert_limit', 'action_limit')
    def _check_limits(self):
        """The alert limit cannot be higher than the action limit."""
        for test in self:
            if test.alert_limit > test.action_limit:
                raise UserError(self.env._(
                    "The alert limit of %s cannot be higher than its action limit.",
                    test.organism_id.display_name))
