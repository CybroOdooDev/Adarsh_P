from odoo import _, api, fields, models
from odoo.exceptions import AccessDenied, UserError


class ArrivalAuditLog(models.Model):
    _name = 'arrival.audit.log'
    _description = 'Arrival Audit Log'
    _order = 'id desc'

    res_model = fields.Char(string='Model', required=True, readonly=True)
    res_id = fields.Integer(string='Record ID', required=True, readonly=True)
    field_name = fields.Char(string='Field', required=True, readonly=True)
    old_value = fields.Text(string='Old Value', readonly=True)
    new_value = fields.Text(string='New Value', readonly=True)
    reason = fields.Text(string='Reason', readonly=True)
    user_id = fields.Many2one(
        comodel_name='res.users',
        string='User',
        default=lambda self: self.env.user,
        required=True,
        readonly=True,
    )

    def write(self, vals):
        raise UserError(_('Audit log records are immutable and cannot be modified.'))

    def unlink(self):
        raise UserError(_('Audit log records are immutable and cannot be deleted.'))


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
    def log_change(self, record, field, old, new, reason):
        """Log a change to chatter and create an immutable arrival.audit.log row.
        Replaceable later by fp_base audit logging.
        """
        if record and hasattr(record, 'message_post'):
            record.message_post(
                body=_(
                    'Audit Change on <b>%(field)s</b>: %(old)s &rarr; %(new)s<br/>Reason: %(reason)s'
                ) % {
                    'field': field,
                    'old': old,
                    'new': new,
                    'reason': reason or '',
                }
            )
        return self.env['arrival.audit.log'].sudo().create({
            'res_model': record._name if record else 'unknown',
            'res_id': record.id if record else 0,
            'field_name': str(field),
            'old_value': str(old),
            'new_value': str(new),
            'reason': reason or '',
            'user_id': self.env.user.id,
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
        for entry in picking.gate_entry_ids:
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
    def check_supplier_approved(self, partner):
        """Check whether the supplier has an active, non-expired vendor.approval record.
        Replaceable later by fp_base supplier-approval data.
        """
        if not partner:
            return True
        today = fields.Date.today()
        return bool(self.env['vendor.approval'].sudo().search_count([
            ('partner_id', '=', partner.id),
            ('state', '=', 'approved'),
            ('valid_until', '>=', today),
        ]))
