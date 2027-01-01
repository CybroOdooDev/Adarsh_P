from odoo import api, fields, models
from odoo.exceptions import UserError


class WmDisposalOrder(models.Model):
    _name = 'wm.disposal.order'
    _description = 'Waste Treatment & Disposal Order'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'create_date desc, id desc'

    name = fields.Char(
        string='Reference',
        required=True,
        copy=False,
        readonly=True,
        default='New',
    )
    waste_batch_id = fields.Many2one(
        'waste.batch',
        string='Waste Batch',
        required=True,
        tracking=True,
    )
    waste_category_id = fields.Many2one(
        'wm.waste.category',
        string='Waste Category',
        related='waste_batch_id.category_id',
        readonly=True,
    )
    waste_line_ids = fields.One2many(
        related='waste_batch_id.line_ids',
        string='Waste Composition',
        readonly=True,
    )
    treatment_method = fields.Selection([
        ('incineration', 'Incineration (Energy Recovery)'),
        ('landfill', 'Landfill Disposal'),
        ('composting', 'Composting'),
        ('anaerobic_digestion', 'Anaerobic Digestion'),
        ('chemical_treatment', 'Chemical / Thermal Treatment'),
        ('final_destruction', 'Final Destruction'),
    ], string='Treatment / Disposal Method', required=True, tracking=True)
    is_external_disposal = fields.Boolean(
        string='Disposed by External Facility',
        default=True,
        tracking=True,
        help='Check if waste is disposed of by an external third-party facility.',
    )
    disposal_facility_id = fields.Many2one(
        'wm.disposal.facility',
        string='Treatment / Disposal Facility',
        tracking=True,
    )
    input_qty = fields.Float(
        string='Batch Input Weight (kg)',
        compute='_compute_input_qty',
    )

    @api.depends('waste_batch_id', 'waste_batch_id.line_ids.quantity', 'waste_batch_id.line_ids.remaining_qty')
    def _compute_input_qty(self):
        for rec in self:
            if not rec.waste_batch_id:
                rec.input_qty = 0.0
                continue
            lines = rec.waste_batch_id.line_ids
            rec.input_qty = sum(
                ln.remaining_qty if rec.waste_batch_id.sorted_batch_ids else ln.quantity
                for ln in lines
            )

    @api.constrains('waste_batch_id')
    def _check_waste_batch_disposal(self):
        for rec in self:
            batch = rec.waste_batch_id
            if not batch:
                continue
            other = self.search([
                ('waste_batch_id', '=', batch.id),
                ('id', '!=', rec.id),
                ('state', '!=', 'cancelled'),
            ], limit=1)
            if other:
                raise UserError(self.env._(
                    "Waste Batch '%(batch)s' already has an active Disposal Order (%(order)s).",
                    batch=batch.name, order=other.name,
                ))
            if batch.status in ('recycled', 'sold'):
                raise UserError(self.env._(
                    "Cannot create a Disposal Order for Waste Batch '%(batch)s' because it is already %(status)s.",
                    batch=batch.name, status=batch.status,
                ))
            active_lines = batch.line_ids.filtered(lambda ln: ln.quantity > 0)
            if batch.sorted_batch_ids and active_lines and all(ln.remaining_qty <= 0 for ln in active_lines):
                raise UserError(self.env._(
                    "Cannot create a Disposal Order for Waste Batch '%(batch)s': it has been fully sorted into child batches.",
                    batch=batch.name,
                ))
    destroyed_weight = fields.Float(
        string='Treated / Destroyed Weight (kg)',
        tracking=True,
    )
    weight_variance_warning = fields.Char(
        string='Weight Variance Warning',
        compute='_compute_weight_variance_warning',
    )

    @api.depends('input_qty', 'destroyed_weight')
    def _compute_weight_variance_warning(self):
        for rec in self:
            if rec.input_qty > 0 and rec.destroyed_weight > 0:
                variance_pct = abs(rec.destroyed_weight - rec.input_qty) / rec.input_qty * 100.0
                if variance_pct > 10.0:
                    rec.weight_variance_warning = self.env._(
                        "Weight Discrepancy Warning: Treated/Destroyed weight (%(destroyed).2f kg) differs from "
                        "Batch Input weight (%(inp).2f kg) by %(pct).1f%% (exceeds 10%% threshold).",
                        destroyed=rec.destroyed_weight,
                        inp=rec.input_qty,
                        pct=variance_pct,
                    )
                    continue
            rec.weight_variance_warning = False

    @api.onchange('destroyed_weight')
    def _onchange_destroyed_weight_warning(self):
        if self.input_qty > 0 and self.destroyed_weight > 0:
            variance_pct = abs(self.destroyed_weight - self.input_qty) / self.input_qty * 100.0
            if variance_pct > 10.0:
                return {
                    'warning': {
                        'title': self.env._("Weight Discrepancy (>10%)"),
                        'message': self.env._(
                            "Treated/Destroyed weight (%.2f kg) differs from Batch Input weight (%.2f kg) by %.1f%%.",
                            self.destroyed_weight, self.input_qty, variance_pct,
                        ),
                    }
                }
    destruction_date = fields.Datetime(
        string='Treatment / Destruction Date',
        tracking=True,
    )
    witness_name = fields.Char(
        string='Supervisor / Witness',
        tracking=True,
    )
    destruction_certificate_ref = fields.Char(
        string='Certificate of Destruction Ref.',
        tracking=True,
    )
    destruction_certificate_file = fields.Binary(
        string='Certificate Document',
        attachment=True,
    )
    destruction_certificate_filename = fields.Char(string='Certificate Filename')
    treatment_notes = fields.Text(string='Treatment / Destruction Notes')
    state = fields.Selection([
        ('draft', 'Draft'),
        ('in_progress', 'In Progress'),
        ('done', 'Done'),
        ('cancelled', 'Cancelled'),
    ], string='Status', default='draft', required=True, tracking=True, copy=False)
    company_id = fields.Many2one(
        'res.company',
        string='Company',
        default=lambda self: self.env.company,
        required=True,
    )

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', 'New') == 'New':
                vals['name'] = self.env['ir.sequence'].next_by_code('wm.disposal.order') or 'DO/NEW'
        return super().create(vals_list)

    def action_start(self):
        for rec in self:
            if rec.state != 'draft':
                raise UserError(self.env._("Only draft disposal orders can be started."))
            rec.state = 'in_progress'

    def action_done(self):
        now = fields.Datetime.now()
        for rec in self:
            if rec.state not in ('draft', 'in_progress'):
                raise UserError(self.env._("Only draft or in-progress disposal orders can be completed."))
            vals = {'state': 'done'}
            if not rec.destruction_date:
                vals['destruction_date'] = now
            if not rec.destroyed_weight and rec.input_qty:
                vals['destroyed_weight'] = rec.input_qty
            rec.write(vals)
            if rec.waste_batch_id and rec.waste_batch_id.status != 'disposed':
                rec.waste_batch_id.action_dispose_batch()
            method_label = dict(rec._fields['treatment_method'].selection).get(rec.treatment_method, '')
            rec.message_post(
                body=self.env._(
                    "Treatment / Disposal completed: %(method)s (Weight: %(weight).2f kg).",
                    method=method_label,
                    weight=rec.destroyed_weight or rec.input_qty,
                )
            )

    def action_cancel(self):
        for rec in self:
            if rec.state == 'done':
                raise UserError(self.env._("Completed disposal orders cannot be cancelled."))
            rec.state = 'cancelled'
