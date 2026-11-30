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


class RemDocumentRequirement(models.Model):
    _name = 'rem.document.requirement'
    _description = 'Document Requirement Rule'
    _order = 'model_id, context_key asc'

    name = fields.Char(string='Rule Name', required=True)
    model_id = fields.Many2one('ir.model', string='Model', required=True, ondelete='cascade')
    model_name = fields.Char(related='model_id.model', string='Model Name', readonly=True, store=True)
    context_key = fields.Char(
        string='Workflow Step / Context Key',
        required=True,
        help='Key identifying the workflow stage, e.g. lease.activate, sale.spa_sign',
    )
    type_ids = fields.Many2many('rem.document.type', string='Required Document Types', required=True)
    blocking = fields.Boolean(
        string='Blocking',
        default=True,
        help='If checked, missing documents will raise a user error. If unchecked, a warning will be logged to the record chatter.',
    )
    company_id = fields.Many2one('res.company', string='Company', default=lambda self: self.env.company)
    active = fields.Boolean(string='Active', default=True)
