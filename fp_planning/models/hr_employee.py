# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models


class HrEmployee(models.Model):
    _inherit = 'hr.employee'

    fp_plant_role_id = fields.Many2one(
        'fp.plant.role',
        string='Primary Plant Role',
        index=True,
        groups='hr.group_hr_user,fp_base.group_fp_user',
        help="Main shop-floor role this employee performs in the plant.",
    )
    fp_floor_eligible = fields.Boolean(
        string='Eligible for Floor Work',
        default=True,
        groups='hr.group_hr_user,fp_base.group_fp_user',
        help="Uncheck if the employee is temporarily restricted from food-handling floor work.",
    )
    fp_hourly_rate = fields.Float(
        string='Hourly Rate',
        digits=(16, 2),
        default=0.0,
        groups='hr.group_hr_user',
        help="Optional hourly wage override for Batch Labour Cost. If 0, uses the Primary Plant Role's rate.",
    )
    fp_agency_id = fields.Many2one(
        'res.partner',
        string='Staffing Agency / Contractor',
        groups='hr.group_hr_user,fp_base.group_fp_user',
        help="External staffing agency or contractor vendor for temporary/contract workers.",
    )
    fp_is_temporary = fields.Boolean(
        string='Temporary / Contract Staff',
        compute='_compute_fp_is_temporary',
        groups='hr.group_hr_user,fp_base.group_fp_user',
    )
    # Exact same field definitions as fp_safety/fp_base so fp_planning works on a
    # fresh DB without fp_safety, and merges cleanly if fp_safety is also installed.
    fp_shift_id = fields.Many2one(
        'fp.work.shift',
        string='Usual Shift',
        groups='hr.group_hr_user,fp_base.group_fp_user',
    )
    fp_plant_id = fields.Many2one(
        'stock.warehouse',
        string='Plant',
        groups='hr.group_hr_user,fp_base.group_fp_user',
    )
    fp_production_area_id = fields.Many2one(
        'fp.production.area',
        string='Production Area',
        groups='hr.group_hr_user,fp_base.group_fp_user',
        domain="[('plant_id', '=', fp_plant_id)] if fp_plant_id else []",
        help="Where the worker usually works. Choosing an area fills its plant.",
    )
    fp_production_line_id = fields.Many2one(
        'mrp.workcenter',
        string='Production Line',
        groups='hr.group_hr_user,fp_base.group_fp_user',
        domain="[('area_id', '=', fp_production_area_id)] if fp_production_area_id else "
               "([('plant_id', '=', fp_plant_id)] if fp_plant_id else [])",
        help="Choosing a line fills its area and plant.",
    )
    fp_safety_installed = fields.Boolean(
        compute='_compute_fp_safety_installed',
        groups='hr.group_hr_user,fp_base.group_fp_user',
    )

    @api.onchange('fp_plant_id')
    def _onchange_fp_planning_plant_id(self):
        if self.fp_production_area_id and self.fp_production_area_id.plant_id != self.fp_plant_id:
            self.fp_production_area_id = False

    @api.onchange('fp_production_area_id')
    def _onchange_fp_planning_area_id(self):
        if self.fp_production_area_id:
            self.fp_plant_id = self.fp_production_area_id.plant_id
        if self.fp_production_line_id and self.fp_production_line_id.area_id != self.fp_production_area_id:
            self.fp_production_line_id = False

    @api.onchange('fp_production_line_id')
    def _onchange_fp_planning_line_id(self):
        if self.fp_production_line_id:
            self.fp_production_area_id = self.fp_production_line_id.area_id
            self.fp_plant_id = self.fp_production_line_id.plant_id

    def _compute_fp_safety_installed(self):
        installed = bool(self.env['ir.module.module'].sudo().search_count([
            ('name', '=', 'fp_safety'),
            ('state', '=', 'installed'),
        ]))
        for emp in self:
            emp.fp_safety_installed = installed

    def _compute_fp_is_temporary(self):
        for emp in self:
            emp.fp_is_temporary = bool(emp.sudo().contract_type_id.fp_is_temporary)

    def _fp_check_contract(self, check_date):
        """Return a warning string if the employee's contract is not active on check_date."""
        self.ensure_one()
        if not check_date:
            return False
        emp_sudo = self.sudo()
        if emp_sudo.contract_date_end and check_date > emp_sudo.contract_date_end:
            return self.env._(
                "Contract expired on %(end_date)s for %(employee)s.",
                end_date=emp_sudo.contract_date_end,
                employee=self.display_name,
            )
        if emp_sudo.contract_date_start and check_date < emp_sudo.contract_date_start:
            return self.env._(
                "Contract starts on %(start_date)s for %(employee)s.",
                start_date=emp_sudo.contract_date_start,
                employee=self.display_name,
            )
        return False


class HrEmployeePublic(models.Model):
    """Mirror non-sensitive plant role and workplace fields for users without HR rights."""
    _inherit = 'hr.employee.public'

    fp_plant_role_id = fields.Many2one('fp.plant.role', string='Primary Plant Role', readonly=True)
    fp_floor_eligible = fields.Boolean(string='Eligible for Floor Work', readonly=True)
    fp_agency_id = fields.Many2one('res.partner', string='Staffing Agency / Contractor', readonly=True)
    fp_is_temporary = fields.Boolean(
        string='Temporary / Contract Staff',
        compute='_compute_fp_is_temporary_public',
    )
    fp_shift_id = fields.Many2one('fp.work.shift', string='Usual Shift', readonly=True)
    fp_plant_id = fields.Many2one('stock.warehouse', string='Plant', readonly=True)
    fp_production_area_id = fields.Many2one('fp.production.area', string='Production Area', readonly=True)
    fp_production_line_id = fields.Many2one('mrp.workcenter', string='Production Line', readonly=True)

    def _compute_fp_is_temporary_public(self):
        for emp in self:
            emp.fp_is_temporary = bool(emp.employee_id.sudo().contract_type_id.fp_is_temporary)


class HrContractType(models.Model):
    _inherit = 'hr.contract.type'

    fp_is_temporary = fields.Boolean(
        string='Temporary / Contract Staff',
        default=False,
        help="Enable if employees of this type are temporary, seasonal, or contract staff.",
    )
