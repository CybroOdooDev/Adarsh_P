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

from odoo import fields, models, _
from odoo.exceptions import UserError


class RemDocumentMixin(models.AbstractModel):
    _name = 'rem.document.mixin'
    _description = 'Document & Compliance Mixin'

    rem_document_ids = fields.One2many(
        'rem.document',
        compute='_compute_rem_documents',
        string='Documents',
    )
    rem_document_count = fields.Integer(
        string='Document Count',
        compute='_compute_rem_documents',
    )
    rem_missing_document_type_ids = fields.Many2many(
        'rem.document.type',
        string='Missing Required Documents',
        compute='_compute_missing_document_types',
    )

    def _compute_rem_documents(self):
        for rec in self:
            docs = self.env['rem.document'].search([
                ('res_model', '=', rec._name),
                ('res_id', '=', rec.id),
            ])
            rec.rem_document_ids = docs
            rec.rem_document_count = len(docs)

    def _compute_missing_document_types(self):
        for rec in self:
            # Context-free check across all requirements for this model
            requirements = self.env['rem.document.requirement'].search([
                ('model_name', '=', rec._name),
            ])
            required_types = requirements.mapped('type_ids')
            existing_valid_types = self.env['rem.document'].search([
                ('res_model', '=', rec._name),
                ('res_id', '=', rec.id),
                ('state', 'in', ['valid', 'no_expiry']),
            ]).mapped('type_id')
            missing = required_types - existing_valid_types
            rec.rem_missing_document_type_ids = missing

    def action_view_documents(self):
        self.ensure_one()
        partner_id = getattr(self, 'partner_id', False) or (self.id if self._name == 'res.partner' else False)
        unit_id = getattr(self, 'unit_id', False) or (self.id if self._name == 'rem.unit' else False)
        if isinstance(partner_id, models.Model):
            partner_id = partner_id.id
        if isinstance(unit_id, models.Model):
            unit_id = unit_id.id

        return {
            'type': 'ir.actions.act_window',
            'name': _('Documents - %s', self.display_name),
            'res_model': 'rem.document',
            'view_mode': 'list,kanban,form',
            'domain': [('res_model', '=', self._name), ('res_id', '=', self.id)],
            'context': {
                'default_res_model': self._name,
                'default_res_id': self.id,
                'default_partner_id': partner_id,
                'default_unit_id': unit_id,
                'default_company_id': getattr(self, 'company_id', self.env.company).id,
            },
        }

    def _check_required_documents(self, context_key):
        """Validates that all documents configured for this model and context_key are present and valid."""
        self.ensure_one()
        requirements = self.env['rem.document.requirement'].search([
            ('model_name', '=', self._name),
            ('context_key', '=', context_key),
        ])
        if not requirements:
            return []

        required_types = requirements.mapped('type_ids')
        valid_docs = self.env['rem.document'].search([
            ('res_model', '=', self._name),
            ('res_id', '=', self.id),
            ('state', 'in', ['valid', 'no_expiry']),
        ])
        present_types = valid_docs.mapped('type_id')
        missing_types = required_types - present_types

        if missing_types:
            missing_names = ", ".join(missing_types.mapped('name'))
            is_blocking = any(req.blocking for req in requirements)
            if is_blocking:
                raise UserError(
                    _("Action blocked! The following required document(s) are missing or expired for %s:\n%s",
                      self.display_name, missing_names)
                )
            else:
                if hasattr(self, 'message_post'):
                    self.message_post(
                        body=_("Compliance Warning: The following document(s) are missing or expired: %s", missing_names)
                    )
        return missing_types
