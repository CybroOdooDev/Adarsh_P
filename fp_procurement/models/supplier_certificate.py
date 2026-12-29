from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError


class SupplierCertificateType(models.Model):
    _name = 'supplier.certificate.type'
    _description = 'Supplier Certificate Type'
    _order = 'sequence, name'

    name = fields.Char(string='Certificate Type', required=True, translate=True)
    sequence = fields.Integer(default=10)
    mandatory = fields.Boolean(
        string='Mandatory',
        help='A supplier without a valid certificate of this type is blocked at the gate and at receipt.',
    )
    reminder_days = fields.Integer(
        string='Reminder (days)',
        default=30,
        help='Number of days before expiry when the certificate turns to "Expiring Soon" and an alert is sent.',
    )
    description = fields.Text(string='Description')
    active = fields.Boolean(default=True)

    @api.constrains('reminder_days')
    def _check_reminder_days(self):
        for rec in self:
            if rec.reminder_days < 0:
                raise ValidationError(_('Reminder days cannot be negative.'))


class SupplierCertificate(models.Model):
    _name = 'supplier.certificate'
    _description = 'Supplier Certificate'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'fp.audit.mixin']
    _order = 'expiry_date, id desc'
    _fp_audit_fields = ('expiry_date', 'certificate_no', 'review_state')

    name = fields.Char(
        string='Reference',
        required=True,
        copy=False,
        readonly=True,
        default=lambda self: _('New'),
    )
    partner_id = fields.Many2one(
        comodel_name='res.partner',
        string='Supplier',
        required=True,
        tracking=True,
        index=True,
    )
    type_id = fields.Many2one(
        comodel_name='supplier.certificate.type',
        string='Certificate Type',
        required=True,
        tracking=True,
    )
    certificate_no = fields.Char(string='Certificate No.', tracking=True)
    issuing_body = fields.Char(string='Issuing Body')
    issue_date = fields.Date(string='Issue Date')
    expiry_date = fields.Date(string='Expiry Date', required=True, tracking=True)
    document = fields.Binary(string='Document', attachment=True)
    document_filename = fields.Char(string='File Name')
    days_to_expiry = fields.Integer(string='Days to Expiry', compute='_compute_days_to_expiry')
    state = fields.Selection(
        selection=[
            ('pending', 'No Expiry Date'),
            ('valid', 'Valid'),
            ('expiring', 'Expiring Soon'),
            ('expired', 'Expired'),
        ],
        string='Validity',
        compute='_compute_state',
        store=True,
        index=True,
        help='Refreshed whenever the dates change and once a day by the expiry scheduler.',
    )
    review_state = fields.Selection(
        selection=[
            ('pending', 'Pending Review'),
            ('approved', 'Approved'),
            ('rejected', 'Rejected'),
        ],
        string='Review',
        default='pending',
        required=True,
        copy=False,
        tracking=True,
        index=True,
        help='Certificates uploaded by a supplier from the portal wait here until a Gate Manager approves them. '
             'Only approved certificates count towards the expiry control.',
    )
    source = fields.Selection(
        selection=[('internal', 'Internal'), ('portal', 'Supplier Portal')],
        string='Source',
        default='internal',
        readonly=True,
        copy=False,
    )
    review_note = fields.Text(string='Review Note', copy=False)
    reviewed_by_id = fields.Many2one('res.users', string='Reviewed By', readonly=True, copy=False)
    last_alert_state = fields.Char(copy=False, readonly=True)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one(
        comodel_name='res.company',
        string='Company',
        required=True,
        default=lambda self: self.env.company,
    )

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', _('New')) == _('New'):
                vals['name'] = self.env['ir.sequence'].next_by_code('supplier.certificate') or _('New')
        return super().create(vals_list)

    @api.constrains('issue_date', 'expiry_date')
    def _check_dates(self):
        for rec in self:
            if rec.issue_date and rec.expiry_date and rec.expiry_date < rec.issue_date:
                raise ValidationError(_('The expiry date must be on or after the issue date.'))

    @api.depends('expiry_date', 'type_id.reminder_days')
    def _compute_state(self):
        today = fields.Date.context_today(self)
        for rec in self:
            if not rec.expiry_date:
                rec.state = 'pending'
            elif rec.expiry_date < today:
                rec.state = 'expired'
            elif rec.expiry_date <= today + timedelta(days=rec.type_id.reminder_days or 0):
                rec.state = 'expiring'
            else:
                rec.state = 'valid'

    @api.depends('expiry_date')
    def _compute_days_to_expiry(self):
        today = fields.Date.context_today(self)
        for rec in self:
            rec.days_to_expiry = (rec.expiry_date - today).days if rec.expiry_date else 0

    # ------------------------------------------------------------------
    # Review of portal submissions
    # ------------------------------------------------------------------
    def _check_reviewer(self):
        if not self.env.user.has_group('fp_procurement.group_gate_manager'):
            raise AccessError(_('Only a Gate Manager can review supplier certificates.'))

    def action_approve_review(self):
        self._check_reviewer()
        self.write({'review_state': 'approved', 'reviewed_by_id': self.env.user.id})

    def action_reject_review(self):
        self._check_reviewer()
        for rec in self:
            if not rec.review_note:
                raise UserError(_('Write a review note explaining the rejection first.'))
        self.write({'review_state': 'rejected', 'reviewed_by_id': self.env.user.id})

    # ------------------------------------------------------------------
    # Expiry scheduler
    # ------------------------------------------------------------------
    @api.model
    def _cron_check_expiry(self):
        """Daily: refresh validity, then alert on certificates that are expiring or expired."""
        certificates = self.search([('review_state', '=', 'approved')])
        certificates._compute_state()
        certificates.flush_recordset(['state'])
        alerts = self.env['fp.alert']
        for cert in certificates:
            if cert.state == 'valid':
                if cert.last_alert_state:
                    cert.last_alert_state = False
                continue
            if cert.last_alert_state == cert.state:
                continue
            if cert.state == 'expired':
                subject = _('Certificate expired: %s') % cert.display_name
                body = _('%(type)s of %(supplier)s expired on %(date)s. Receipts from this supplier are '
                         'blocked until a valid certificate is recorded.') % {
                    'type': cert.type_id.name,
                    'supplier': cert.partner_id.display_name,
                    'date': cert.expiry_date,
                }
            else:
                subject = _('Certificate expiring: %s') % cert.display_name
                body = _('%(type)s of %(supplier)s expires on %(date)s (%(days)s days left).') % {
                    'type': cert.type_id.name,
                    'supplier': cert.partner_id.display_name,
                    'date': cert.expiry_date,
                    'days': cert.days_to_expiry,
                }
            alerts.notify('certificate_expiry', cert, subject=subject, body=body)
            cert.last_alert_state = cert.state
        return True

    # ------------------------------------------------------------------
    # Control used by the gate entry and the receipt
    # ------------------------------------------------------------------
    @api.model
    def get_blocking_problems(self, partner):
        """Messages for every mandatory certificate type the supplier cannot show as valid."""
        if not partner:
            return []
        partner = partner.commercial_partner_id
        today = fields.Date.context_today(self)
        messages = []
        for ctype in self.env['supplier.certificate.type'].sudo().search([('mandatory', '=', True)]):
            certs = self.sudo().search([
                ('partner_id', 'child_of', partner.id),
                ('type_id', '=', ctype.id),
                ('review_state', '=', 'approved'),
            ])
            if any(c.expiry_date >= today for c in certs):
                continue
            if certs:
                last = max(certs.mapped('expiry_date'))
                messages.append(
                    _('Certificate "%(type)s" of supplier %(supplier)s expired on %(date)s.') % {
                        'type': ctype.name, 'supplier': partner.display_name, 'date': last,
                    }
                )
            else:
                messages.append(
                    _('Supplier %(supplier)s has no approved "%(type)s" certificate.') % {
                        'type': ctype.name, 'supplier': partner.display_name,
                    }
                )
        return messages
