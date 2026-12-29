# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import UserError


class MaintenanceEquipment(models.Model):
    _inherit = 'maintenance.equipment'

    fp_food_contact = fields.Boolean(
        string='Food-contact equipment', tracking=True,
        help="Touches product or food-contact surfaces. Maintenance on it needs a hygiene sign-off "
             "before it is used for a CCP reading again.")

    def _fp_hygiene_pending_requests(self):
        """Finished maintenance on food-contact equipment that no one has signed off yet."""
        Request = self.env['maintenance.request'].sudo()
        return Request.search([
            ('equipment_id', 'in', self.filtered('fp_food_contact').ids),
            ('stage_id.done', '=', True), ('fp_hygiene_required', '=', True), ('fp_signoff_state', '!=', 'signed')])


class MaintenanceRequest(models.Model):
    _inherit = 'maintenance.request'

    fp_hygiene_required = fields.Boolean(
        string='Hygiene sign-off needed', compute='_compute_fp_hygiene_required', store=True)
    fp_signoff_ids = fields.One2many('fp.hygiene.signoff', 'request_id', string='Hygiene sign-offs')
    fp_signoff_state = fields.Selection(
        [('not_required', 'Not required'), ('pending', 'Pending'), ('signed', 'Signed off')],
        string='Hygiene sign-off', compute='_compute_fp_signoff_state', store=True)

    @api.depends('equipment_id.fp_food_contact')
    def _compute_fp_hygiene_required(self):
        for request in self:
            request.fp_hygiene_required = request.equipment_id.fp_food_contact

    @api.depends('fp_hygiene_required', 'fp_signoff_ids.state')
    def _compute_fp_signoff_state(self):
        for request in self:
            if not request.fp_hygiene_required:
                request.fp_signoff_state = 'not_required'
            elif request.fp_signoff_ids.filtered(lambda so: so.state == 'verified'):
                request.fp_signoff_state = 'signed'
            else:
                request.fp_signoff_state = 'pending'

    def action_fp_new_signoff(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'name': self.env._("Hygiene sign-off"),
            'res_model': 'fp.hygiene.signoff', 'view_mode': 'form', 'target': 'current',
            'context': {'default_request_id': self.id},
        }


class FpHygieneSignoff(models.Model):
    """What was checked before food-contact equipment went back to work after maintenance,
    verified by a second person."""

    _name = 'fp.hygiene.signoff'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'fp.audit.mixin']
    _description = 'Hygiene Sign-off'
    _order = 'id desc'
    _check_company_auto = True
    _fp_audit_state_field = 'state'
    _fp_audit_fields = ('request_id', 'food_grade_lubricant', 'tools_counted', 'area_cleaned', 'no_loose_parts')

    name = fields.Char(copy=False, readonly=True, default='New')
    request_id = fields.Many2one(
        'maintenance.request', string='Maintenance request', required=True, index=True, ondelete='restrict',
        domain="[('fp_hygiene_required', '=', True)]")
    equipment_id = fields.Many2one(related='request_id.equipment_id', store=True, index=True)
    plant_id = fields.Many2one(related='equipment_id.fp_plant_id', store=True, index='btree_not_null')
    company_id = fields.Many2one(related='request_id.company_id', store=True, index=True)
    food_grade_lubricant = fields.Boolean(string='Only food-grade lubricants and materials used')
    tools_counted = fields.Boolean(string='Tools and parts counted, none left behind')
    area_cleaned = fields.Boolean(string='Area and equipment cleaned')
    no_loose_parts = fields.Boolean(string='No loose or missing parts, guards refitted')
    note = fields.Text()
    performed_by = fields.Many2one('res.users', string='Checked by', required=True, default=lambda self: self.env.user)
    state = fields.Selection(
        [('draft', 'Checking'), ('verified', 'Verified')], default='draft', required=True,
        readonly=True, copy=False, tracking=True, index=True)
    verified_by = fields.Many2one('res.users', readonly=True, copy=False)
    verified_date = fields.Datetime(readonly=True, copy=False)

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', 'New') in ('New', False):
                vals['name'] = self.env['ir.sequence'].next_by_code('fp.hygiene.signoff') or 'New'
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.context.get('fp_prp_internal') and set(vals) - {'note'}:
            if self.filtered(lambda rec: rec.state == 'verified'):
                raise UserError(self.env._("A verified sign-off is a record and cannot be changed."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_verified(self):
        if self.filtered(lambda rec: rec.state == 'verified'):
            raise UserError(self.env._("A verified sign-off cannot be deleted."))

    def action_verify(self):
        for rec in self.filtered(lambda so: so.state == 'draft'):
            missing = [
                rec._fields[name].string for name in
                ('food_grade_lubricant', 'tools_counted', 'area_cleaned', 'no_loose_parts') if not rec[name]]
            if missing:
                raise UserError(self.env._("Tick every check before verifying. Missing: %s.", ", ".join(missing)))
            if rec.performed_by == self.env.user:
                raise UserError(self.env._("A second person must verify the sign-off."))
            rec.with_context(fp_prp_internal=True).write({
                'state': 'verified', 'verified_by': self.env.user.id, 'verified_date': fields.Datetime.now()})
            rec.request_id.sudo().message_post(body=self.env._(
                "Hygiene sign-off %(name)s verified by %(user)s.", name=rec.name, user=self.env.user.name))
        return True
