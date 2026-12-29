from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import AccessDenied, UserError


class ArrivalNcr(models.Model):
    _name = 'arrival.ncr'
    _description = 'Arrival Non-Conformance Note'
    _order = 'id desc'

    name = fields.Char(
        string='Reference',
        required=True,
        copy=False,
        readonly=True,
        default=lambda self: _('New'),
    )
    gate_entry_id = fields.Many2one(
        comodel_name='gate.entry',
        string='Gate Entry',
        ondelete='cascade',
    )
    ticket_id = fields.Many2one(
        comodel_name='weighbridge.ticket',
        string='Weighbridge Ticket',
        ondelete='cascade',
    )
    reason = fields.Text(string='Reason', required=True)
    state = fields.Selection(
        selection=[('open', 'Open'), ('closed', 'Closed')],
        string='Status',
        default='open',
        required=True,
    )

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', _('New')) == _('New'):
                vals['name'] = self.env['ir.sequence'].next_by_code('arrival.ncr') or _('New')
        return super().create(vals_list)

    def action_close(self):
        self.write({'state': 'closed'})


class ArrivalHooks(models.AbstractModel):
    _name = 'arrival.hooks'
    _description = 'Arrival Hooks (fp_base Integration Layer)'

    @api.model
    def format_event_body(self, title, lines=None, reason=None):
        """Build the chatter body of a controlled event.

        Every value is escaped by ``Markup``, so the message is rendered as formatted text
        (title, bullet list, reason) and never shows raw HTML tags.
        """
        body = Markup('<p><b>%s</b></p>') % title
        if lines:
            items = Markup('').join(Markup('<li>%s</li>') % line for line in lines)
            body += Markup('<ul>%s</ul>') % items
        if reason:
            body += Markup('<p><b>%s</b> %s</p>') % (_('Reason:'), reason)
        return body

    @api.model
    def post_event(self, record, title, lines=None, reason=None):
        """Post one formatted note on the chatter of ``record``."""
        if record and hasattr(record, 'message_post'):
            record.message_post(
                body=self.format_event_body(title, lines, reason),
                subtype_xmlid='mail.mt_note',
            )

    @api.model
    def log_change(self, record, field, old, new, reason):
        """Log a change in the fp_base audit log and post a readable note on the chatter."""
        label = str(field).replace('_', ' ').title()
        if record and field in record._fields:
            label = record._fields[field].string or label
        if record:
            self.post_event(
                record,
                _('%s changed') % label,
                lines=[_('%(old)s \u2192 %(new)s') % {'old': old, 'new': new}],
                reason=reason,
            )
        company = self.env.company
        if record and 'company_id' in record._fields and record.company_id:
            company = record.company_id
        return self.env['fp.audit.log'].sudo().create({
            'kind': 'change',
            'res_model': record._name if record else 'unknown',
            'res_id': record.id if record else 0,
            'record_name': record.display_name if record else False,
            'field_name': str(field),
            'old_value': str(old),
            'new_value': str(new),
            'reason': reason or False,
            'user_id': self.env.user.id,
            'company_id': company.id,
        })

    @api.model
    def require_signature(self, record, meaning, password=None):
        """Verify user password re-entry and log signature in chatter and audit log.
        Replaceable later by fp_base e-signature.
        """
        if not password:
            return {
                'name': _('Electronic Signature Required'),
                'type': 'ir.actions.act_window',
                'res_model': 'arrival.signature.wizard',
                'view_mode': 'form',
                'target': 'new',
                'context': {
                    'default_res_model': record._name,
                    'default_res_id': record.id,
                    'default_meaning': meaning,
                },
            }
        try:
            self.env.user._check_credentials({'password': password, 'type': 'password'}, {'interactive': True})
        except AccessDenied:
            raise UserError(_('Invalid password. Signature verification failed.'))
        now = fields.Datetime.now()
        self.log_change(
            record,
            field='e_signature',
            old='unsigned',
            new=f'signed by {self.env.user.name} at {now}',
            reason=meaning,
        )
        return True

    @api.model
    def raise_hold(self, record, reason):
        """Set on_hold=True on the record and create an arrival.ncr note.
        Replaceable later by fp_base hold and NCR.
        """
        if record and 'on_hold' in record._fields:
            record.sudo().write({'on_hold': True})
        ncr_vals = {
            'reason': reason or _('Hold raised'),
        }
        if record and record._name == 'gate.entry':
            ncr_vals['gate_entry_id'] = record.id
        elif record and record._name == 'weighbridge.ticket':
            ncr_vals['ticket_id'] = record.id
            if record.gate_entry_id:
                ncr_vals['gate_entry_id'] = record.gate_entry_id.id
        return self.env['arrival.ncr'].sudo().create(ncr_vals)

    @api.model
    def check_receipt_rules(self, picking):
        """Return a list of blocking messages for a stock.picking linked to gate entries.
        # NOTE: An fp_base 'receipt' gate event would replace this hook check.
        """
        messages = []
        if not picking or 'gate_entry_ids' not in picking._fields:
            return messages
        if picking.partner_id and picking.picking_type_code == 'incoming':
            messages += self.check_supplier_certificates(picking.partner_id)
        if picking.picking_type_code == 'incoming':
            for order in picking.move_ids.purchase_line_id.order_id:
                messages += order._fp_receipt_blockers(picking)
        # without gate entries (setting), an old one linked to the receipt stops nothing
        # sudo: the store may not read gate entries, and would otherwise not be stopped by them. A refused or
        # cancelled vehicle brought nothing: the entry that came after it counts.
        entries = picking.sudo().gate_entry_ids.filtered(lambda e: e.state not in ('refused', 'cancelled'))
        for entry in entries if picking.company_id.sudo().fp_gate_entry_enabled else ():
            if entry.on_hold:
                messages.append(
                    _('Gate Entry %s is currently ON HOLD and cannot be validated.') % entry.name
                )
            if not any(t.state == 'done' for t in entry.ticket_ids):
                messages.append(
                    _('Gate Entry %s requires at least one validated (Done) weighbridge ticket before receipt validation.')
                    % entry.name
                )
        rate_chart_model = self.env['intake.rate.chart'].sudo()
        for move in picking.move_ids:
            chart = rate_chart_model._find_chart(move.product_id, picking.partner_id)
            if chart:
                approved = picking.intake_grading_ids.filtered(
                    lambda g: g.product_id == move.product_id and g.state == 'approved'
                )
                if not approved:
                    messages.append(
                        _('Product %s requires an approved Intake Grading before receipt validation.')
                        % move.product_id.display_name
                    )
        return messages

    @api.model
    def check_supplier_certificates(self, partner):
        """Return a list of messages for mandatory certificates that are missing or expired."""
        return self.env['supplier.certificate'].get_blocking_problems(partner)

    @api.model
    def check_supplier_approved(self, partner):
        """True when the supplier has an active, non-expired vendor.approval and every
        mandatory certificate is valid (expiry control)."""
        if not partner:
            return True
        today = fields.Date.today()
        approved = bool(self.env['vendor.approval'].sudo().search_count([
            ('partner_id', '=', partner.id),
            ('state', '=', 'approved'),
            ('valid_until', '>=', today),
        ]))
        return approved and not self.check_supplier_certificates(partner)
