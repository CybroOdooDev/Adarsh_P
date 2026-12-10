from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError


class VendorApproval(models.Model):
    _name = 'vendor.approval'
    _description = 'Vendor Approval'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'id desc'

    name = fields.Char(
        string='Reference',
        required=True,
        copy=False,
        readonly=True,
        default=lambda self: _('New'),
    )
    partner_id = fields.Many2one(
        comodel_name='res.partner',
        string='Vendor',
        required=True,
        tracking=True,
    )
    certificate_no = fields.Char(
        string='Certificate No.',
        tracking=True,
        help='External or internal supplier qualification certificate number.',
    )
    valid_from = fields.Date(
        string='Valid From',
        default=fields.Date.context_today,
        required=True,
    )
    valid_until = fields.Date(
        string='Valid Until',
        required=True,
        tracking=True,
    )
    state = fields.Selection(
        selection=[
            ('draft', 'Draft'),
            ('submitted', 'Under Review'),
            ('approved', 'Approved'),
            ('suspended', 'Suspended'),
        ],
        string='Status',
        default='draft',
        required=True,
        tracking=True,
        copy=False,
    )
    approved_by_id = fields.Many2one(
        comodel_name='res.users',
        string='Approved By',
        readonly=True,
        copy=False,
    )
    approved_date = fields.Datetime(
        string='Approved Date',
        readonly=True,
        copy=False,
    )
    company_id = fields.Many2one(
        comodel_name='res.company',
        string='Company',
        required=True,
        default=lambda self: self.env.company,
    )
    line_ids = fields.One2many(
        comodel_name='vendor.approval.line',
        inverse_name='approval_id',
        string='Evaluation Criteria',
    )

    @api.constrains('valid_from', 'valid_until')
    def _check_validity_dates(self):
        for rec in self:
            if rec.valid_from and rec.valid_until and rec.valid_until < rec.valid_from:
                raise ValidationError(_('Valid Until date must be on or after Valid From date.'))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', _('New')) == _('New'):
                vals['name'] = self.env['ir.sequence'].next_by_code('vendor.approval') or _('New')
        return super().create(vals_list)

    def action_submit(self):
        for rec in self:
            if rec.state != 'draft':
                raise UserError(_('Only Draft approvals can be submitted for review.'))
            rec.write({'state': 'submitted'})

    def action_approve(self):
        if not self.env.user.has_group('fp_procurement.group_gate_manager'):
            raise AccessError(_('Only a Gate Manager can approve a vendor.'))
        for rec in self:
            if rec.state not in ('draft', 'submitted'):
                raise UserError(_('Only Draft or Under Review records can be approved.'))
            failed_critical = rec.line_ids.filtered(lambda l: l.is_critical and not l.passed)
            if failed_critical:
                names = ', '.join(failed_critical.mapped('criteria_id.name'))
                raise UserError(
                    _('Cannot approve vendor: the following critical criteria did not pass: %s') % names
                )
            now = fields.Datetime.now()
            rec.write({
                'state': 'approved',
                'approved_by_id': self.env.user.id,
                'approved_date': now,
            })
            self.env['arrival.hooks'].log_change(
                rec, 'state', 'submitted', 'approved', _('Vendor approved until %s') % rec.valid_until
            )

    def action_suspend(self):
        if not self.env.user.has_group('fp_procurement.group_gate_manager'):
            raise AccessError(_('Only a Gate Manager can suspend a vendor approval.'))
        for rec in self:
            rec.write({'state': 'suspended'})
            self.env['arrival.hooks'].log_change(
                rec, 'state', rec.state, 'suspended', _('Vendor approval suspended')
            )

    def action_reset_draft(self):
        self.write({'state': 'draft'})


class VendorApprovalCriteria(models.Model):
    _name = 'vendor.approval.criteria'
    _description = 'Vendor Approval Test Criteria'
    _order = 'name'

    name = fields.Char(string='Criteria', required=True)
    is_critical = fields.Boolean(string='Critical', default=False)
    description = fields.Text(string='Description')
    active = fields.Boolean(default=True)


class VendorApprovalLine(models.Model):
    _name = 'vendor.approval.line'
    _description = 'Vendor Approval Criteria Line'

    approval_id = fields.Many2one(
        comodel_name='vendor.approval',
        string='Vendor Approval',
        required=True,
        ondelete='cascade',
    )
    criteria_id = fields.Many2one(
        comodel_name='vendor.approval.criteria',
        string='Test Criteria',
        required=True,
    )
    is_critical = fields.Boolean(
        string='Critical',
        related='criteria_id.is_critical',
        readonly=True,
    )
    passed = fields.Boolean(string='Passed', default=False)
    notes = fields.Char(string='Notes')
