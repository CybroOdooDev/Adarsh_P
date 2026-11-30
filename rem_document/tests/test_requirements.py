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
from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import tagged
from odoo.tests.common import TransactionCase


@tagged('post_install', '-at_install')
class TestDocumentRequirements(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.doc_type_req = cls.env['rem.document.type'].create({
            'name': 'Mandatory Certificate',
            'code': 'MAND_CERT',
            'category': 'other',
            'expiry_required': True,
        })

        partner_model = cls.env['ir.model'].search([('model', '=', 'res.partner')], limit=1)

        cls.requirement_blocking = cls.env['rem.document.requirement'].create({
            'name': 'Partner Activation Requirement',
            'model_id': partner_model.id,
            'context_key': 'partner.verify',
            'type_ids': [(4, cls.doc_type_req.id)],
            'blocking': True,
        })

        cls.partner = cls.env['res.partner'].create({
            'name': 'Compliance Candidate',
        })

    def test_blocking_requirement_raises_user_error(self):
        """When required document is missing, blocking requirement raises UserError."""
        with self.assertRaises(UserError):
            self.partner._check_required_documents('partner.verify')

    def test_blocking_requirement_passes_when_document_valid(self):
        """When required document is provided and valid, checking succeeds."""
        today = fields.Date.context_today(self)
        self.env['rem.document'].create({
            'name': 'Certificate Upload',
            'type_id': self.doc_type_req.id,
            'res_model': 'res.partner',
            'res_id': self.partner.id,
            'expiry_date': today + timedelta(days=120),
        })

        missing = self.partner._check_required_documents('partner.verify')
        self.assertFalse(missing, "Should return empty list of missing types when satisfied")

    def test_non_blocking_requirement_logs_warning(self):
        """Non-blocking requirement should not raise UserError, but return missing list."""
        self.requirement_blocking.write({'blocking': False})
        partner_no_doc = self.env['res.partner'].create({'name': 'Candidate 2'})
        missing = partner_no_doc._check_required_documents('partner.verify')
        self.assertEqual(len(missing), 1)
        self.assertEqual(missing[0], self.doc_type_req)
