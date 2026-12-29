# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import AccessError, ValidationError


class FpProductionWorkplaceMixin(models.AbstractModel):
    """Employees working in a production area or line (their Workplace on the employee form)."""

    _name = 'fp.production.workplace.mixin'
    _description = 'Employees of a production area or line'
    _fp_employee_field = None

    fp_employee_count = fields.Integer(string='Employees', compute='_compute_fp_employee_count')

    def _fp_employee_domain(self):
        return [(self._fp_employee_field, 'in', self.ids)]

    def _compute_fp_employee_count(self):
        counts = dict(self.env['hr.employee'].sudo()._read_group(
            self._fp_employee_domain(), [self._fp_employee_field], ['__count']))
        for record in self:
            record.fp_employee_count = counts.get(record, 0)

    def _fp_employee_defaults(self):
        return {}

    def action_fp_view_employees(self):
        """The employees of this area or line; a new employee made here starts in it."""
        self.ensure_one()
        context = {'default_%s' % key: value for key, value in self._fp_employee_defaults().items()}
        context.update(fp_workplace_model=self._name, fp_workplace_id=self.id)
        list_view = self.env.ref('fp_safety.hr_employee_view_list_fp_workplace')
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._('Employees of %s', self.display_name),
            'res_model': 'hr.employee',
            'view_mode': 'list,kanban,form',
            'views': [(list_view.id, 'list'), (False, 'kanban'), (False, 'form')],
            'domain': [(self._fp_employee_field, '=', self.id)],
            'context': context,
        }

    def _fp_assign_employees(self, employees):
        """Move the employees into this area or line (plant, area and line follow)."""
        self.ensure_one()
        self._fp_check_can_assign()
        employees.sudo().write(self._fp_employee_defaults())

    def _fp_unassign_employees(self, employees):
        self.ensure_one()
        self._fp_check_can_assign()
        values = {'fp_production_line_id': False}
        if self._name == 'fp.production.area':
            values['fp_production_area_id'] = False
        employees.sudo().filtered(lambda e: e[self._fp_employee_field] == self).write(values)

    def _fp_check_can_assign(self):
        user = self.env.user
        if not (self.env.su or user.has_group('hr.group_hr_user') or user.has_group('fp_base.group_fp_manager')):
            raise AccessError(self.env._("Only HR officers and Food Processing Managers can change "
                                         "the workplace of employees."))


class FpProductionArea(models.Model):
    _name = 'fp.production.area'
    _inherit = ['fp.production.area', 'fp.production.workplace.mixin']
    _fp_employee_field = 'fp_production_area_id'

    def _fp_employee_defaults(self):
        return {'fp_production_area_id': self.id, 'fp_plant_id': self.plant_id.id}

    on_hold = fields.Boolean(
        compute='_compute_on_hold', help="An environmental sampling point or the water of this area is on hold.")
    hold_site_ids = fields.Many2many('fp.em.site', compute='_compute_on_hold')

    def _fp_hold_water_tests(self):
        """Water tests of these areas with an open hold, for water that touches product."""
        return self.env['fp.water.test'].sudo().search([
            ('area_id', 'in', self.ids), ('hold_state', '=', 'open'), ('product_contact', '=', True)])

    def _fp_hold_sites(self):
        """The sampling points of these areas that are on hold, read fresh from the database."""
        return self.env['fp.em.site'].sudo().search([('line_id', 'in', self.ids), ('area_hold', '=', True)])

    @api.depends('name')
    def _compute_on_hold(self):
        sites = self._fp_hold_sites()
        tests = self._fp_hold_water_tests()
        for area in self:
            area.hold_site_ids = sites.filtered(lambda site: site.line_id == area)
            area.on_hold = bool(area.hold_site_ids) or bool(tests.filtered(lambda test: test.area_id == area))

    def _fp_hold_message(self):
        """Text that says the area is restricted, or False when it is free."""
        sites = self._fp_hold_sites()
        tests = self._fp_hold_water_tests()
        if not sites and not tests:
            return False
        reasons = []
        if sites:
            reasons.append(self.env._(
                "environmental monitoring failure (%s)", ', '.join(sites.mapped('display_name'))))
        if tests:
            reasons.append(self.env._(
                "water out of limit (%s)", ', '.join(tests.mapped('name'))))
        return self.env._(
            "Area %(area)s is on hold after %(reasons)s. It stays restricted until the hold is released.",
            area=', '.join((sites.line_id | tests.area_id).mapped('display_name')), reasons=' and '.join(reasons))


class HrEmployee(models.Model):
    _inherit = 'hr.employee'

    def _fp_workplace_from_context(self):
        model, res_id = self.env.context.get('fp_workplace_model'), self.env.context.get('fp_workplace_id')
        if model not in ('fp.production.area', 'mrp.workcenter') or not res_id:
            return None
        return self.env[model].browse(res_id).exists()

    def action_fp_add_existing_employees(self):
        """Pick employees who already exist and move them into the area or line the list belongs to."""
        workplace = self._fp_workplace_from_context()
        if not workplace:
            return False
        workplace._fp_check_can_assign()
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._('Add Employees to %s', workplace.display_name),
            'res_model': 'fp.workplace.assign',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_%s' % ('area_id' if workplace._name == 'fp.production.area' else 'line_id'):
                        workplace.id},
        }

    def action_fp_remove_from_workplace(self):
        workplace = self._fp_workplace_from_context()
        if workplace:
            workplace._fp_unassign_employees(self)
        return {'type': 'ir.actions.client', 'tag': 'soft_reload'}


class FpWorkplaceAssign(models.TransientModel):
    _name = 'fp.workplace.assign'
    _description = 'Add employees to a production area or line'

    area_id = fields.Many2one('fp.production.area', string='Production Area', readonly=True)
    line_id = fields.Many2one('mrp.workcenter', string='Production Line', readonly=True)
    employee_ids = fields.Many2many(
        'hr.employee', string='Employees', required=True,
        domain="[('fp_production_line_id', '!=', line_id)] if line_id else [('fp_production_area_id', '!=', area_id)]")

    @api.model
    def default_get(self, fields_list):
        values = super().default_get(fields_list)
        if values.get('line_id') and 'area_id' in fields_list:
            values['area_id'] = self.env['mrp.workcenter'].browse(values['line_id']).area_id.id
        return values

    def action_confirm(self):
        self.ensure_one()
        (self.line_id or self.area_id)._fp_assign_employees(self.employee_ids)
        return {'type': 'ir.actions.act_window_close', 'infos': {'reload': True}}


class FpProductionPlaceMixin(models.AbstractModel):
    """Production area and line of a record that already has a plant (incidents, inspections)."""

    _name = 'fp.production.place.mixin'
    _description = 'Production area and line'

    production_area_id = fields.Many2one(
        'fp.production.area', string='Production Area', index='btree_not_null',
        domain="[('plant_id', '=', plant_id)] if plant_id else []",
        help="Choosing an area fills its plant.")
    production_line_id = fields.Many2one(
        'mrp.workcenter', string='Production Line', index='btree_not_null',
        domain="[('area_id', '=', production_area_id)] if production_area_id else "
               "([('plant_id', '=', plant_id)] if plant_id else [])",
        help="Choosing a line fills its area and plant.")

    @api.onchange('plant_id')
    def _onchange_plant_production_place(self):
        if self.production_area_id and self.production_area_id.plant_id != self.plant_id:
            self.production_area_id = False
            self.production_line_id = False

    @api.onchange('production_area_id')
    def _onchange_production_area_id(self):
        if self.production_area_id:
            self.plant_id = self.production_area_id.plant_id
        if self.production_line_id and self.production_line_id.area_id != self.production_area_id:
            self.production_line_id = False

    @api.onchange('production_line_id')
    def _onchange_production_line_id(self):
        if self.production_line_id:
            self.production_area_id = self.production_line_id.area_id
            self.plant_id = self.production_line_id.plant_id

    @api.constrains('plant_id', 'production_area_id', 'production_line_id')
    def _check_production_place(self):
        for record in self:
            area, line = record.production_area_id, record.production_line_id
            if area and record.plant_id and area.plant_id != record.plant_id:
                raise ValidationError(self.env._("Production area %(area)s is not in plant %(plant)s.",
                                                 area=area.display_name, plant=record.plant_id.display_name))
            if line and area and line.area_id != area:
                raise ValidationError(self.env._("Production line %(line)s is not in area %(area)s.",
                                                 line=line.display_name, area=area.display_name))

    @api.model
    def _fp_place_values(self, area=None, line=None):
        """Values for a record placed in this area / line (the line brings its area and plant)."""
        if line:
            return {'production_line_id': line.id, 'production_area_id': line.area_id.id,
                    'plant_id': line.plant_id.id}
        if area:
            return {'production_area_id': area.id, 'plant_id': area.plant_id.id}
        return {}
