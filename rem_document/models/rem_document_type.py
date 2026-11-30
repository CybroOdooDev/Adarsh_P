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

from odoo import fields, models


class RemDocumentType(models.Model):
    _name = 'rem.document.type'
    _description = 'Real Estate Document Type'
    _order = 'name asc'

    name = fields.Char(string='Document Type', required=True, translate=True)
    code = fields.Char(string='Code', required=True)
    category = fields.Selection([
        ('title_deed', 'Title Deed'),
        ('permit', 'Permit / License'),
        ('noc', 'No Objection Certificate (NOC)'),
        ('identity', 'Identity Document'),
        ('contract', 'Contract / Agreement'),
        ('insurance', 'Insurance Policy'),
        ('completion', 'Completion Certificate'),
        ('other', 'Other Document'),
    ], string='Category', default='other', required=True)
    model_ids = fields.Many2many('ir.model', string='Applicable Models')
    expiry_required = fields.Boolean(string='Expiry Date Required', default=False)
    reminder_days = fields.Integer(string='Reminder Period (Days)', default=30)
    active = fields.Boolean(string='Active', default=True)

    _sql_constraints = [
        ('code_unique', 'unique (code)', 'The document type code must be unique!'),
    ]
