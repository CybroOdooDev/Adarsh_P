# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import UserError


class FpQualityCoa(models.Model):
    _name = 'fp.quality.coa'
    _description = 'Certificate of Analysis'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'fp.audit.mixin']
    _order = 'id desc'
    _fp_audit_state_field = 'state'

    name = fields.Char('Reference', default='New', readonly=True, copy=False)
    state = fields.Selection([
        ('draft', 'Draft'), ('issued', 'Issued'), ('cancel', 'Cancelled'),
    ], default='draft', tracking=True, copy=False)
    product_id = fields.Many2one('product.product', required=True, tracking=True)
    lot_id = fields.Many2one(
        'stock.lot', required=True, tracking=True,
        domain="[('product_id', '=', product_id)] if not picking_id else [('id', 'in', picking_lot_ids)]")
    picking_lot_ids = fields.Many2many(
        'stock.lot', compute='_compute_picking_lot_ids', string='Lots of the Transfer')
    partner_id = fields.Many2one('res.partner', string='Customer')
    picking_id = fields.Many2one('stock.picking', string='Delivery')
    issue_date = fields.Date(readonly=True, copy=False)
    issued_by_id = fields.Many2one('res.users', readonly=True, copy=False)
    check_ids = fields.Many2many('fp.quality.check', string='Source Checks')
    line_ids = fields.One2many('fp.quality.coa.line', 'coa_id', string='Results', copy=True)
    has_failed_value = fields.Boolean(compute='_compute_has_failed_value', store=True)
    company_id = fields.Many2one('res.company', default=lambda s: s.env.company)
    note = fields.Text('Remarks')

    @api.depends('line_ids.status')
    def _compute_has_failed_value(self):
        """Flag the certificate when any of its lines failed."""
        for coa in self:
            coa.has_failed_value = any(l.status == 'fail' for l in coa.line_ids)

    @api.depends('picking_id', 'product_id')
    def _compute_picking_lot_ids(self):
        """List the lots of the chosen transfer for the product, to restrict the Lot field."""
        for coa in self:
            lots = coa.picking_id.sudo().move_line_ids.lot_id
            coa.picking_lot_ids = lots.filtered(lambda l: l.product_id == coa.product_id) if coa.product_id else lots

    @api.onchange('picking_id')
    def _onchange_picking_id(self):
        """Take the customer from the transfer and replace a lot that is not on it."""
        if self.picking_id:
            self.partner_id = self.picking_id.partner_id
            lots = self.picking_id.move_line_ids.lot_id
            if self.lot_id not in lots:
                # offer the lot of the transfer instead of keeping one from another transfer
                self.lot_id = lots[:1] if len(lots) == 1 else False
                self.product_id = self.lot_id.product_id or self.product_id

    @api.model_create_multi
    def create(self, vals_list):
        """Give each new certificate its next reference number."""
        for vals in vals_list:
            if vals.get('name', 'New') == 'New':
                vals['name'] = self.env['ir.sequence'].next_by_code('fp.quality.coa') or 'New'
        return super().create(vals_list)

    def action_generate(self):
        """Capture the results of the latest validated check per parameter for the lot."""
        for coa in self:
            if coa.state != 'draft':
                raise UserError(self.env._("Only draft certificates can be regenerated."))
            if coa.picking_id and coa.lot_id not in coa.picking_id.move_line_ids.lot_id:
                lots = coa.picking_id.move_line_ids.lot_id.filtered(lambda l: l.product_id == coa.product_id)
                if len(lots) == 1:
                    coa.lot_id = lots  # take the lot of the chosen transfer
            if coa.picking_id and coa.lot_id not in coa.picking_id.move_line_ids.lot_id:
                raise UserError(self.env._(
                    "Lot %(lot)s is not on transfer %(picking)s. Choose a lot of that transfer.",
                    lot=coa.lot_id.name, picking=coa.picking_id.name))
            checks = self.env['fp.quality.check'].search([
                ('lot_id', '=', coa.lot_id.id), ('state', 'in', ('pass', 'fail'))],
                order='date_done desc, id desc')
            # the checks of the chosen transfer come first; other checks only fill parameters it lacks
            if coa.picking_id:
                own = checks.filtered(lambda c: c.picking_id == coa.picking_id)
                if own:
                    checks = own
            if not checks:
                raise UserError(self.env._(
                    "Lot %s has no validated QC check to certify.", coa.lot_id.name))
            seen = set()
            lines = []
            for check in checks:
                for line in check.line_ids.sorted('sequence'):
                    if line.name in seen:
                        continue
                    seen.add(line.name)
                    lines.append((0, 0, {
                        'sequence': len(lines) * 10 + 10,
                        'name': line.name,
                        'method': line.method,
                        'specification': line.limit_display or '',
                        'result': self._format_result(line),
                        'unit': line.unit,
                        'status': line.state,
                    }))
            coa.write({'line_ids': [(5, 0, 0)] + lines, 'check_ids': [(6, 0, checks.ids)]})

    @staticmethod
    def _format_result(line):
        """Format a check line's result for the certificate."""
        if line.test_type == 'numeric':
            return f"{line.measured_value:g}"
        if line.test_type == 'pass_fail':
            return dict(line._fields['result_select'].selection).get(line.result_select, '')
        return line.result_text or ''

    def action_issue(self):
        """Issue the certificate; it needs results, no failed value and a released lot."""
        for coa in self:
            if not coa.line_ids:
                raise UserError(self.env._("Generate the results before issuing the certificate."))
            if coa.has_failed_value:
                raise UserError(self.env._(
                    "Certificate %s contains a failed value and cannot be issued.", coa.name))
            if coa.lot_id.fp_status != 'released':
                raise UserError(self.env._(
                    "Lot %s is not released; a certificate cannot be issued.", coa.lot_id.name))
            coa.write({
                'state': 'issued', 'issue_date': fields.Date.context_today(self),
                'issued_by_id': self.env.user.id,
            })

    def action_cancel(self):
        """Cancel the certificate."""
        self.write({'state': 'cancel'})

    def action_draft(self):
        """Set the certificate back to draft."""
        self.write({'state': 'draft'})

    def action_print(self):
        """Print the certificate (only once it is issued)."""
        self.ensure_one()
        if self.state != 'issued':
            raise UserError(self.env._("Issue the certificate before printing."))
        return self.env.ref('fp_base.action_report_fp_quality_coa').report_action(self)


class FpQualityCoaLine(models.Model):
    _name = 'fp.quality.coa.line'
    _description = 'CoA Line'
    _order = 'sequence, id'

    coa_id = fields.Many2one('fp.quality.coa', required=True, ondelete='cascade')
    sequence = fields.Integer(default=10)
    name = fields.Char('Parameter', required=True, copy=True)
    method = fields.Char()
    specification = fields.Char()
    result = fields.Char()
    unit = fields.Char()
    status = fields.Selection([
        ('pending', 'Pending'), ('pass', 'Pass'), ('fail', 'Fail'),
    ], default='pass')
