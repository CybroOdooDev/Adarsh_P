from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_compare
from odoo.tools.sql import column_exists, create_column, table_exists


class CarcassRejectionReason(models.Model):
    _name = 'carcass.rejection.reason'
    _description = 'Carcass Rejection Reason'
    _order = 'sequence, name'

    name = fields.Char(required=True, translate=True)
    applies_to = fields.Selection(
        [('both', 'Animals and carcasses'), ('animal', 'Animal health check'), ('carcass', 'Carcass inspection')],
        string='Used For', default='both', required=True,
        help='Where the reason can be chosen: at the health check of live animals, at the carcass inspection, or both.')
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)


class CarcassDisposal(models.Model):
    _name = 'carcass.disposal'
    _description = 'Carcass Disposal Record'
    _order = 'disposed_datetime desc, id desc'

    carcass_id = fields.Many2one('carcass.intake', string='Carcass', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='carcass_id.company_id', store=True, index=True)
    method = fields.Selection(
        [('rendering', 'Rendering (inedible use)'), ('destruction', 'Destroyed / denatured'), ('other', 'Other')],
        string='Method', required=True, default='rendering')
    weight = fields.Float(string='Weight (kg)', required=True, digits=(10, 3))
    disposed_datetime = fields.Datetime(string='Disposed On', required=True, default=fields.Datetime.now)
    disposed_by = fields.Many2one('res.users', string='Done By', default=lambda self: self.env.user)
    note = fields.Char(string='Note')

    @api.constrains('weight')
    def _check_weight(self):
        if any(rec.weight <= 0 for rec in self):
            raise ValidationError(_('The disposed weight must be more than zero.'))

    @api.constrains('weight', 'carcass_id')
    def _check_not_more_than_rejected(self):
        """The weight disposed of, all lines together, cannot exceed the rejected weight of the carcass."""
        for carcass in self.carcass_id:
            disposed = sum(self.search([('carcass_id', '=', carcass.id)]).mapped('weight'))
            if float_compare(disposed, carcass.rejected_weight, precision_digits=3) > 0:
                raise ValidationError(_(
                    'The disposed weight (%(done).3f kg) is more than the rejected weight (%(rejected).3f kg) '
                    'of carcass %(carcass)s.',
                    done=disposed, rejected=carcass.rejected_weight, carcass=carcass.carcass_number))

    @api.model_create_multi
    def create(self, vals_list):
        carcasses = self.env['carcass.intake'].browse([v['carcass_id'] for v in vals_list if v.get('carcass_id')])
        if carcasses.filtered(lambda c: c.state != 'disposal'):
            raise UserError(_('Disposal can only be recorded while the carcass is waiting for disposal.'))
        return super().create(vals_list)

    def unlink(self):
        if self.carcass_id.filtered(lambda c: c.state != 'disposal'):
            raise UserError(_('A disposal record cannot be removed once the carcass is finished.'))
        return super().unlink()


class LivestockDisposal(models.Model):
    """How a dead or condemned live animal was disposed of: the same record the carcass side keeps for the
    rejected part of a carcass. Regulators expect the date, identification, weight and method.

    The health check creates a draft record for every dead or condemned animal, filled in with its live weight.
    A draft is only a proposal: the animal counts as disposed of once someone confirms the record, which stamps
    the date and the person who did it."""

    _name = 'livestock.disposal'
    _description = 'Animal Disposal Record'
    _order = 'disposed_datetime desc, id desc'

    intake_id = fields.Many2one('livestock.intake', string='Animal Intake', required=True, ondelete='cascade', index=True)
    line_id = fields.Many2one('livestock.intake.line', string='Animal / Batch', required=True, ondelete='cascade',
                              index=True, help='The dead or condemned animal (tag or batch number) that was disposed of.')
    company_id = fields.Many2one(related='intake_id.company_id', store=True, index=True)
    state = fields.Selection(
        [('draft', 'To Confirm'), ('done', 'Confirmed')], string='Status', default='draft', required=True,
        readonly=True, copy=False,
        help='To Confirm: proposed, the animal is not disposed of yet. Confirmed: the disposal took place; '
             'only confirmed records count towards finishing the intake.')
    method = fields.Selection(
        [('rendering', 'Rendering (inedible use)'), ('destruction', 'Destroyed / denatured'), ('other', 'Other')],
        string='Method', required=True, default='rendering')
    weight = fields.Float(string='Weight (kg)', required=True, digits=(10, 3))
    disposed_datetime = fields.Datetime(string='Disposed On',
                                        help='When the animal was disposed of. Set to the confirmation time if left empty.')
    disposed_by = fields.Many2one('res.users', string='Done By',
                                  help='Who disposed of the animal. Set to the confirming user if left empty.')
    note = fields.Char(string='Note')

    _EDITABLE_WHEN_CONFIRMED = {'state', 'note'}

    def _auto_init(self):
        # Records made before the confirm step existed were real disposals: mark them confirmed, not draft.
        cr = self.env.cr
        if table_exists(cr, self._table) and not column_exists(cr, self._table, 'state'):
            create_column(cr, self._table, 'state', 'varchar')
            cr.execute(f"UPDATE {self._table} SET state = 'done'")
        return super()._auto_init()

    @api.constrains('weight', 'state')
    def _check_weight(self):
        if any(rec.weight < 0 for rec in self):
            raise ValidationError(_('The disposed weight cannot be negative.'))
        if any(rec.state == 'done' and rec.weight <= 0 for rec in self):
            raise ValidationError(_('The disposed weight must be more than zero.'))

    @api.constrains('line_id', 'intake_id')
    def _check_line(self):
        for rec in self:
            if rec.line_id.intake_id != rec.intake_id:
                raise ValidationError(_('Animal %s does not belong to this intake.', rec.line_id.tag_number))
            if not rec.line_id.needs_disposal:
                raise ValidationError(_(
                    'Animal %s is neither dead on arrival nor condemned, so it has no disposal record.',
                    rec.line_id.tag_number))

    @api.constrains('weight', 'line_id')
    def _check_not_more_than_live_weight(self):
        """The weight disposed of, all records of the animal together (draft or confirmed), cannot exceed its
        live weight."""
        for line in self.line_id:
            if not line.live_weight:
                continue
            disposed = sum(self.search([('line_id', '=', line.id)]).mapped('weight'))
            if float_compare(disposed, line.live_weight, precision_digits=3) > 0:
                raise ValidationError(_(
                    'The disposed weight (%(done).3f kg) is more than the live weight (%(live).3f kg) of %(tag)s.',
                    done=disposed, live=line.live_weight, tag=line.tag_number))

    @api.model_create_multi
    def create(self, vals_list):
        intakes = self.env['livestock.intake'].browse([v['intake_id'] for v in vals_list if v.get('intake_id')])
        if intakes.filtered(lambda i: i.state != 'inspected'):
            raise UserError(_('Disposal can only be recorded after the health check, before the intake is finished.'))
        records = super().create(vals_list)
        records.intake_id._finish_if_ready()
        return records

    def write(self, vals):
        if vals.keys() - self._EDITABLE_WHEN_CONFIRMED and self.filtered(lambda r: r.state == 'done'):
            raise UserError(_('A confirmed disposal record cannot be changed. Set it back to draft first.'))
        result = super().write(vals)
        self.intake_id._finish_if_ready()
        return result

    def unlink(self):
        if self.intake_id.filtered(lambda i: i.state != 'inspected'):
            raise UserError(_('A disposal record cannot be removed once the intake is finished.'))
        return super().unlink()

    def action_confirm(self):
        """Record that the disposal took place. The date and the person default to now and the current user."""
        drafts = self.filtered(lambda r: r.state == 'draft')
        if drafts.intake_id.filtered(lambda i: i.state != 'inspected'):
            raise UserError(_('Disposal can only be confirmed after the health check, before the intake is finished.'))
        now = fields.Datetime.now()
        for rec in drafts:
            if float_compare(rec.weight, 0.0, precision_digits=3) <= 0:
                raise UserError(_('Enter the disposed weight of %s before confirming.', rec.line_id.tag_number))
            rec.write({
                'state': 'done',
                'disposed_datetime': rec.disposed_datetime or now,
                'disposed_by': rec.disposed_by.id or self.env.user.id,
            })
        return True

    def action_reset_to_draft(self):
        if self.intake_id.filtered(lambda i: i.state != 'inspected'):
            raise UserError(_('A disposal record cannot be changed once the intake is finished.'))
        self.filtered(lambda r: r.state == 'done').write({'state': 'draft'})
        return True
