# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools.sql import column_exists

READING_RESULTS = [('ok', 'In limits'), ('deviation', 'Deviation'), ('no_limit', 'No limits')]


class FpProcessReading(models.Model):
    """One recorded value of a stage parameter. A new reading is a draft: its value can be corrected or the
    reading deleted. Confirming it locks it for good; a confirmed value outside the limits is a deviation and
    puts the batch on hold (fp_base hold)."""

    _name = 'fp.process.reading'
    _description = 'Process Parameter Reading'
    _order = 'date desc, id desc'
    _check_company_auto = True

    stage_id = fields.Many2one('fp.process.stage', string='Stage', required=True, ondelete='cascade', index=True,
                               domain="[('state', '=', 'in_progress')]")
    stage_parameter_id = fields.Many2one(
        'fp.process.stage.parameter', string='Parameter', required=True, ondelete='cascade', index=True,
        domain="[('stage_id', '=', stage_id)]")
    parameter_id = fields.Many2one(related='stage_parameter_id.parameter_id', store=True, string='QC parameter')
    order_id = fields.Many2one(related='stage_id.order_id', store=True, index=True, string='Manufacturing order')
    lot_id = fields.Many2one('stock.lot', string='Batch', readonly=True, copy=False)
    value = fields.Float(string='Value', digits=(16, 4), required=True, aggregator=None,
                         help="In the company unit (for example \N{DEGREE SIGN}C or \N{DEGREE SIGN}F, kg or lb).")
    value_base = fields.Float(string='Value (base unit)', digits=(16, 4), readonly=True, aggregator=None)
    unit_label = fields.Char(related='stage_parameter_id.unit_label', string='Unit')
    limits_display = fields.Char(related='stage_parameter_id.limits_display', string='Limits')
    result = fields.Selection(READING_RESULTS, readonly=True, index=True)
    state = fields.Selection([('draft', 'Draft'), ('confirmed', 'Confirmed')], default='draft',
                             required=True, readonly=True, index=True, copy=False)
    confirmed_by = fields.Many2one('res.users', string='Confirmed by', readonly=True, copy=False)
    confirmed_date = fields.Datetime(string='Confirmed on', readonly=True, copy=False)
    hold_id = fields.Many2one('fp.hold', string='Hold', readonly=True, ondelete='set null', copy=False)
    user_id = fields.Many2one('res.users', string='Recorded by', default=lambda self: self.env.user, readonly=True)
    date = fields.Datetime(default=fields.Datetime.now, required=True, readonly=True)
    note = fields.Char()
    company_id = fields.Many2one(related='stage_id.company_id', store=True, index=True)

    def _auto_init(self):
        """Readings recorded before drafts existed were final: they are confirmed when the column is added."""
        cr = self.env.cr
        new_column = not column_exists(cr, self._table, 'state')
        result = super()._auto_init()
        if new_column:
            cr.execute(f"UPDATE {self._table} SET state = 'confirmed'")
        return result

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            for key in ('result', 'hold_id', 'confirmed_by', 'confirmed_date'):
                vals.pop(key, None)
            vals['state'] = 'draft'
            vals['user_id'] = self.env.user.id
            vals['date'] = fields.Datetime.now()
            stage = self.env['fp.process.stage'].browse(vals.get('stage_id'))
            param = self.env['fp.process.stage.parameter'].browse(vals.get('stage_parameter_id'))
            if stage.state != 'in_progress':
                raise UserError(self.env._("Readings are recorded while the stage is in progress."))
            if param.stage_id != stage:
                raise UserError(self.env._("Parameter %s does not belong to this stage.", param.parameter_id.name))
            vals.update(self._fp_judged_values(param, stage, vals.get('value') or 0.0))
            vals['lot_id'] = stage.order_id.fp_lot_id.id
        return super().create(vals_list)

    @api.model
    def _fp_judged_values(self, param, stage, value):
        base = self.env['fp.unit'].from_display(param.quantity_kind, value, stage.company_id)
        return {'value_base': base, 'result': param._fp_judge(base)}

    def write(self, vals):
        if self.env.context.get('fp_reading_internal'):
            return super().write(vals)
        if self.filtered(lambda r: r.state == 'confirmed'):
            raise UserError(self.env._("A confirmed reading cannot be changed: record a new reading to correct it."))
        if self.filtered(lambda r: r.stage_id.state != 'in_progress'):
            raise UserError(self.env._("Readings can only be changed while the stage is in progress."))
        allowed = {'value', 'stage_parameter_id', 'note'}
        if set(vals) - allowed:
            raise UserError(self.env._("Only the parameter, the value and the note of a draft reading can be changed."))
        result = super().write(vals)
        if {'value', 'stage_parameter_id'} & set(vals):
            for reading in self:
                if reading.stage_parameter_id.stage_id != reading.stage_id:
                    raise UserError(self.env._("Parameter %s does not belong to this stage.",
                                               reading.parameter_id.name))
                super(FpProcessReading, reading).write(
                    self._fp_judged_values(reading.stage_parameter_id, reading.stage_id, reading.value))
        return result

    @api.ondelete(at_uninstall=False)
    def _unlink_only_drafts(self):
        if not self.env.su and self.filtered(lambda r: r.state == 'confirmed'):
            raise UserError(self.env._("A confirmed reading cannot be deleted: record a new reading to correct it."))

    def action_confirm(self):
        """Lock the readings. A confirmed value outside the limits holds the batch."""
        drafts = self.filtered(lambda r: r.state == 'draft')
        if drafts.filtered(lambda r: r.stage_id.state != 'in_progress'):
            raise UserError(self.env._("Readings are confirmed while the stage is in progress."))
        drafts.with_context(fp_reading_internal=True).write({
            'state': 'confirmed', 'confirmed_by': self.env.user.id, 'confirmed_date': fields.Datetime.now()})
        drafts.filtered(lambda r: r.result == 'deviation')._fp_hold_batch()
        drafts.stage_id._fp_readings_confirmed()
        return True

    def _fp_hold_batch(self):
        """A deviation holds the batch lot through the shared fp_base hold (an NCR is opened with it)."""
        for reading in self:
            order = reading.order_id
            note = self.env._(
                "Process deviation on %(order)s, stage %(stage)s: %(param)s = %(value)g %(unit)s (limits %(limits)s).",
                order=order.name, stage=reading.stage_id.name, param=reading.parameter_id.name,
                value=reading.value, unit=reading.unit_label or '', limits=reading.limits_display)
            hold = self.env['fp.hold'].create_hold(
                lot=order.fp_lot_id, reason_code='process_deviation', source_module='fp_production', note=note,
                plant=order.fp_plant_id or None)
            reading.sudo().with_context(fp_reading_internal=True).write({'hold_id': hold.id})
            order.sudo().message_post(body=note)
            if order.user_id:
                order.sudo().activity_schedule('mail.mail_activity_data_todo', user_id=order.user_id.id,
                                        summary=self.env._("Batch on hold: process deviation"), note=note)
            self.env['fp.alert'].notify('process_deviation', order, plant=order.fp_plant_id or None, body=note)

    @api.depends('parameter_id', 'value', 'unit_label')
    def _compute_display_name(self):
        for reading in self:
            reading.display_name = f"{reading.parameter_id.name or ''} {reading.value:g} {reading.unit_label or ''}"
