# -*- coding: utf-8 -*-
#############################################################################
#
#    Cybrosys Technologies Pvt. Ltd.
#
#    Copyright (C) 2026-TODAY Cybrosys Technologies(<https://www.cybrosys.com>)
#    Author: Cybrosys Techno Solutions(<https://www.cybrosys.com>)
#
#    You can modify it under the terms of the GNU LESSER
#    GENERAL PUBLIC LICENSE (LGPL v3), Version 3.
#
#    This program is distributed in the hope that it will be useful,
#    but WITHOUT ANY WARRANTY; without even the implied warranty of
#    MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#    GNU LESSER GENERAL PUBLIC LICENSE (LGPL v3) for more details.
#
#############################################################################

from datetime import timedelta
from odoo import api, fields, models, tools, _
from odoo.exceptions import ValidationError, UserError


class RemDocument(models.Model):
    _name = 'rem.document'
    _description = 'Real Estate Document'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'expiry_date asc, id desc'

    name = fields.Char(string='Document Name', required=True, tracking=True)
    type_id = fields.Many2one('rem.document.type', string='Document Type', required=True, tracking=True)
    category = fields.Selection(related='type_id.category', string='Category', store=True, readonly=True)
    res_model = fields.Char(string='Related Model', index=True)
    res_id = fields.Many2oneReference(string='Related Record ID', model_field='res_model', index=True)
    partner_id = fields.Many2one('res.partner', string='Contact / Partner')
    unit_id = fields.Many2one('rem.unit', string='Property Unit')
    number = fields.Char(string='Document / Reference Number')
    issuing_authority = fields.Char(string='Issuing Authority')
    issue_date = fields.Date(string='Issue Date')
    expiry_date = fields.Date(string='Expiry Date', tracking=True)
    state = fields.Selection([
        ('valid', 'Valid'),
        ('expiring', 'Expiring Soon'),
        ('expired', 'Expired'),
        ('no_expiry', 'No Expiry'),
    ], string='Status', compute='_compute_state', store=True, index=True, tracking=True)
    attachment_ids = fields.Many2many(
        'ir.attachment',
        'rem_document_ir_attachment_rel',
        'document_id',
        'attachment_id',
        string='Attachments',
    )
    responsible_id = fields.Many2one('res.users', string='Responsible User', default=lambda self: self.env.user)
    company_id = fields.Many2one('res.company', string='Company', default=lambda self: self.env.company)
    notes = fields.Text(string='Notes & Remarks')

    @api.depends('expiry_date', 'type_id.reminder_days')
    def _compute_state(self):
        today = fields.Date.context_today(self)
        for doc in self:
            if not doc.expiry_date:
                doc.state = 'no_expiry'
            elif doc.expiry_date < today:
                doc.state = 'expired'
            else:
                reminder_days = doc.type_id.reminder_days if doc.type_id else 30
                reminder_threshold = today + timedelta(days=reminder_days)
                if doc.expiry_date <= reminder_threshold:
                    doc.state = 'expiring'
                else:
                    doc.state = 'valid'

    @api.constrains('type_id', 'expiry_date')
    def _check_expiry_required(self):
        for doc in self:
            if doc.type_id.expiry_required and not doc.expiry_date:
                raise ValidationError(_("Expiry date is required for document type '%s'.", doc.type_id.name))

    def action_open_attachment(self):
        self.ensure_one()
        if not self.attachment_ids:
            raise UserError(_("No attachment files found for this document."))
        attachment = self.attachment_ids[0]
        return {
            'type': 'ir.actions.act_url',
            'url': f'/web/content/{attachment.id}?download=true',
            'target': 'self',
        }

    @api.model
    def _cron_update_expiry(self):
        """Daily cron checking expiring and expired documents and scheduling reminder activities."""
        today = fields.Date.context_today(self)
        threshold_date = today + timedelta(days=60)
        docs_to_check = self.search([
            ('expiry_date', '!=', False),
            ('expiry_date', '<=', threshold_date),
            ('state', 'in', ['valid', 'expiring']),
        ])

        batch_size = 500
        activity_type = self.env.ref('rem_document.mail_activity_type_document_expiry', raise_if_not_found=False)
        if not activity_type:
            activity_type = self.env.ref('mail.mail_activity_data_todo')

        for i in range(0, len(docs_to_check), batch_size):
            batch = docs_to_check[i:i + batch_size]
            batch._compute_state()
            for doc in batch.filtered(lambda d: d.state in ('expiring', 'expired')):
                # Check if activity already exists
                existing_activity = self.env['mail.activity'].search([
                    ('res_model', '=', 'rem.document'),
                    ('res_id', '=', doc.id),
                    ('activity_type_id', '=', activity_type.id),
                    ('user_id', '=', doc.responsible_id.id),
                ], limit=1)
                if not existing_activity and doc.responsible_id:
                    doc.activity_schedule(
                        activity_type_id=activity_type.id,
                        user_id=doc.responsible_id.id,
                        summary=_("Document '%s' is %s", doc.name, doc.state.replace('_', ' ')),
                        date_deadline=doc.expiry_date or today,
                    )
            if not tools.config['test_enable']:
                self.env.cr.commit()
