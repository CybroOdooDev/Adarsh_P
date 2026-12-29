# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import ValidationError


class FpProductionArea(models.Model):
    """A production area of a plant (mixing, cooling, filling...). HACCP plans, sanitation plans,
    CCP readings, foreign-body records and sampling points point at it instead of typing a name."""

    _name = 'fp.production.area'
    _inherit = ['fp.audit.mixin']
    _description = 'Production Area'
    _order = 'plant_id, name'
    _check_company_auto = True
    _fp_audit_fields = ('name', 'plant_id', 'active')

    name = fields.Char('Area', required=True, help="For example Mixing, Cooling or Filling.")
    code = fields.Char(
        compute='_compute_code', store=True, readonly=True, index=True,
        help="Made when the area is saved: plant code and area name in capitals, for example WH/MIXING. "
             "It follows the plant and the name.")
    plant_id = fields.Many2one(
        'stock.warehouse', string='Plant', required=True, index=True, check_company=True,
        default=lambda self: self.env['stock.warehouse'].search([('company_id', '=', self.env.company.id)], limit=1))
    active = fields.Boolean(default=True)
    note = fields.Text()
    company_id = fields.Many2one('res.company', required=True, index=True, default=lambda self: self.env.company)

    _name_plant_uniq = models.Constraint(
        'unique(plant_id, name)', "This plant already has an area with this name.")

    @api.depends('name', 'plant_id.code')
    def _compute_code(self):
        """Plant code / area name, in capitals. A new record shows 'New' until it is saved."""
        for area in self:
            if not area.id:
                area.code = 'New'
                continue
            name = (area.name or '').strip()
            code = "%s/%s" % (area.plant_id.code, name) if area.plant_id.code and name else name
            area.code = code.upper()

    @api.depends('code', 'name')
    def _compute_display_name(self):
        for area in self:
            area.display_name = area.code or area.name or ''

    @api.constrains('name', 'plant_id')
    def _check_name_unique_in_plant(self):
        """An area name can be used only once in a plant, whatever its capitals or spaces."""
        for area in self:
            name = (area.name or '').strip().lower()
            same = self.with_context(active_test=False).search([
                ('plant_id', '=', area.plant_id.id), ('id', '!=', area.id)]).filtered(
                lambda other: (other.name or '').strip().lower() == name)
            if same:
                raise ValidationError(self.env._(
                    "Plant %(plant)s already has an area called %(area)s.",
                    plant=area.plant_id.display_name, area=same[0].name))

    @api.constrains('plant_id', 'active')
    def _check_not_used_elsewhere(self):
        """An area cannot move to another plant while its lines are in the old plant."""
        for area in self:
            if self.env['mrp.workcenter'].sudo().with_context(active_test=False).search_count(
                    [('area_id', '=', area.id), ('plant_id', '!=', area.plant_id.id)], limit=1):
                raise ValidationError(self.env._(
                    "Area %(area)s has production lines in another plant. Move or delete those production lines first.",
                    area=area.display_name))
