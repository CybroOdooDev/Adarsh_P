# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, models
from odoo.exceptions import ValidationError


class MrpWorkcenter(models.Model):
    """Work centers (the production lines, placed in fp_base): their employees, and food safety plans add their
    own check."""

    _name = 'mrp.workcenter'
    _inherit = ['mrp.workcenter', 'fp.production.workplace.mixin']
    _fp_employee_field = 'fp_production_line_id'

    def _fp_employee_defaults(self):
        return {'fp_production_line_id': self.id, 'fp_production_area_id': self.area_id.id,
                'fp_plant_id': self.plant_id.id}

    @api.constrains('plant_id', 'active')
    def _check_not_used_elsewhere(self):
        """A work center cannot move to another plant while plans of the old plant use it."""
        for line in self:
            for model in ('fp.haccp.plan', 'fp.sanitation.plan'):
                if self.env[model].sudo().with_context(active_test=False).search_count(
                        [('line_id', '=', line.id), ('plant_id', '!=', line.plant_id.id)], limit=1):
                    raise ValidationError(self.env._(
                        "Production line %(line)s is used by plans of another plant. Change those plans first.",
                        line=line.display_name))
