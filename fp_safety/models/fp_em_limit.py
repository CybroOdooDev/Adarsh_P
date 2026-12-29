# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import UserError

ZONES = [
    ('1', 'Zone 1 - Food contact surface'),
    ('2', 'Zone 2 - Adjacent to food contact'),
    ('3', 'Zone 3 - Production area, further away'),
    ('4', 'Zone 4 - Outside production (corridors, toilets...)'),
]
REFERENCE_STANDARDS = [
    ('fssai', 'FSSAI'), ('customer', 'Customer Specification'), ('internal', 'Internal'), ('other', 'Other'),
]


def _is_qa_manager(env):
    """QA Manager, or the Food Safety Admin of this module."""
    return env.su or any(env.user.has_group(x) for x in ('fp_base.group_fp_qa_manager', 'fp_safety.group_fp_food_safety'))


def _is_qc_analyst(env):
    """QC Analyst, or someone who may act as QA Manager."""
    return env.user.has_group('fp_base.group_fp_qc') or _is_qa_manager(env)


class FpEmLimit(models.Model):
    _name = 'fp.em.limit'
    _description = 'Environmental Monitoring Limit by Zone'
    _order = 'zone, organism_id'

    zone = fields.Selection(ZONES, required=True)
    organism_id = fields.Many2one('fp.em.organism', string='Organism / Test', required=True)
    unit = fields.Char(related='organism_id.unit')
    target_limit = fields.Float(digits=(16, 2), help="Expected level.")
    alert_limit = fields.Float(digits=(16, 2), help="Above this level a warning is raised and the trend is watched.")
    action_limit = fields.Float(digits=(16, 2), help="Above this level the result fails: NCR, CAPA and re-test.")
    reference_standard = fields.Selection(REFERENCE_STANDARDS, default='internal')

    @api.depends('zone', 'organism_id')
    def _compute_display_name(self):
        """Name like 'Zone 1 - Food contact surface / Listeria'."""
        zones = dict(self._fields['zone']._description_selection(self.env))
        for limit in self:
            parts = [zones.get(limit.zone), limit.organism_id.display_name]
            limit.display_name = ' / '.join(p for p in parts if p) or self.env._("New")

    _zone_organism_uniq = models.Constraint(
        'unique(zone, organism_id)', "A limit already exists for this zone and organism.")

    @api.constrains('target_limit', 'alert_limit', 'action_limit')
    def _check_limits(self):
        """Limits must go from target to alert to action."""
        for limit in self:
            if not limit.target_limit <= limit.alert_limit <= limit.action_limit:
                raise UserError(self.env._(
                    "Limits of %s must go from target to alert to action.", limit.organism_id.display_name))
