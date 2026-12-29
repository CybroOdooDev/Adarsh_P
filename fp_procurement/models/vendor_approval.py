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
    scorecard_id = fields.Many2one(
        comodel_name='supplier.scorecard',
        string='Scorecard',
        domain="[('partner_id', '=', partner_id), ('state', '=', 'confirmed')]",
        tracking=True,
        copy=False,
        help='Confirmed scorecard this approval is based on. It must meet the minimum score.',
    )
    scorecard_score = fields.Float(related='scorecard_id.total_score', string='Scorecard Score', digits=(5, 1))
    scorecard_grade = fields.Selection(related='scorecard_id.grade', string='Scorecard Grade')
    risk_level = fields.Selection(related='partner_id.supplier_risk_level', string='Supplier Risk')

    @api.onchange('partner_id')
    def _onchange_partner_scorecard(self):
        if self.partner_id:
            self.scorecard_id = self._latest_scorecard(self.partner_id)
        else:
            self.scorecard_id = False

    @api.model
    def _latest_scorecard(self, partner):
        return self.env['supplier.scorecard'].search([
            ('partner_id', '=', partner.id),
            ('state', '=', 'confirmed'),
        ], order='date_to desc, id desc', limit=1)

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
        records = super().create(vals_list)
        records.partner_id._fp_sync_vendor_approved()
        return records

    def write(self, vals):
        partners = self.partner_id
        res = super().write(vals)
        if {'state', 'partner_id', 'valid_until'} & set(vals):
            (partners | self.partner_id)._fp_sync_vendor_approved()
        return res

    def unlink(self):
        partners = self.partner_id
        res = super().unlink()
        partners._fp_sync_vendor_approved()
        return res

    @api.model
    def _cron_sync_vendor_approved(self):
        """Daily (and on upgrade): refresh the Approved Vendor flag, so expired approvals stop counting."""
        Partner = self.env['res.partner'].sudo()
        approved = self.sudo().search([('state', '=', 'approved'),
                                       ('valid_until', '>=', fields.Date.today())]).partner_id
        (Partner.search([('vendor_approved', '=', True)]) | approved)._fp_sync_vendor_approved()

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
            card = rec.scorecard_id or self._latest_scorecard(rec.partner_id)
            if not card:
                raise UserError(_('Confirm a supplier scorecard for %s before approving the vendor.') % rec.partner_id.display_name)
            if not card.passed:
                raise UserError(
                    _('Scorecard %(card)s scored %(score).1f, below the minimum of %(min).1f required for approval.')
                    % {'card': card.name, 'score': card.total_score, 'min': card._minimum_score()}
                )
            problems = self.env['arrival.hooks'].check_supplier_certificates(rec.partner_id)
            if problems:
                raise UserError(_('Cannot approve vendor:\n%s') % '\n'.join(problems))
            rec.scorecard_id = card
            now = fields.Datetime.now()
            rec.write({
                'state': 'approved',
                'approved_by_id': self.env.user.id,
                'approved_date': now,
            })
            # the write above sets the vendor's Approved Vendor flag (see write / _fp_sync_vendor_approved)
            self.env['arrival.hooks'].log_change(
                rec, 'state', 'submitted', 'approved', _('Vendor approved until %s') % rec.valid_until
            )

    def action_suspend(self):
        if not self.env.user.has_group('fp_procurement.group_gate_manager'):
            raise AccessError(_('Only a Gate Manager can suspend a vendor approval.'))
        for rec in self:
            old_state = rec.state
            rec.write({'state': 'suspended'})
            self.env['arrival.hooks'].log_change(
                rec, 'state', old_state, 'suspended', _('Vendor approval suspended')
            )

    def action_reset_draft(self):
        self.write({'state': 'draft'})
