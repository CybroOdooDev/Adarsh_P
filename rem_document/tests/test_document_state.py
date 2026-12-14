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
from odoo.exceptions import ValidationError
from odoo.tests import tagged
from odoo.tests.common import TransactionCase


@tagged('post_install', '-at_install')
class TestDocumentState(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.doc_type_id = cls.env['rem.document.type'].create({
            'name': 'ID Card Test',
            'code': 'ID_TEST',
            'category': 'identity',
            'expiry_required': True,
            'reminder_days': 30,
        })

        cls.doc_type_no_exp = cls.env['rem.document.type'].create({
            'name': 'NOC Test',
            'code': 'NOC_TEST',
            'category': 'noc',
            'expiry_required': False,
        })

        cls.partner = cls.env['res.partner'].create({
            'name': 'Test Document Holder',
        })

    def test_state_boundaries(self):
        """Verify valid, expiring, expired, and no_expiry states."""
        today = fields.Date.context_today(self)

        # 1. No expiry
        doc_no_exp = self.env['rem.document'].create({
            'name': 'NOC Doc',
            'type_id': self.doc_type_no_exp.id,
            'res_model': 'res.partner',
            'res_id': self.partner.id,
        })
        self.assertEqual(doc_no_exp.state, 'no_expiry')

        # 2. Expired
        doc_expired = self.env['rem.document'].create({
            'name': 'Expired ID',
            'type_id': self.doc_type_id.id,
            'res_model': 'res.partner',
            'res_id': self.partner.id,
            'expiry_date': today - timedelta(days=5),
        })
        self.assertEqual(doc_expired.state, 'expired')

        # 3. Expiring soon (within 30 days)
        doc_expiring = self.env['rem.document'].create({
            'name': 'Expiring ID',
            'type_id': self.doc_type_id.id,
            'res_model': 'res.partner',
            'res_id': self.partner.id,
            'expiry_date': today + timedelta(days=15),
        })
        self.assertEqual(doc_expiring.state, 'expiring')

        # 4. Valid (more than 30 days out)
        doc_valid = self.env['rem.document'].create({
            'name': 'Valid ID',
            'type_id': self.doc_type_id.id,
            'res_model': 'res.partner',
            'res_id': self.partner.id,
            'expiry_date': today + timedelta(days=90),
        })
        self.assertEqual(doc_valid.state, 'valid')

    def test_expiry_required_constraint(self):
        """Creating a document without expiry when type requires it must raise ValidationError."""
        with self.assertRaises(ValidationError):
            self.env['rem.document'].create({
                'name': 'Missing Expiry Date',
                'type_id': self.doc_type_id.id,
                'res_model': 'res.partner',
                'res_id': self.partner.id,
            })
