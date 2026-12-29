# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_compare

WEIGH_STATES = [
    ('pending', 'To Weigh'),
    ('weighed', 'Accepted'),
    ('needs_approval', 'Awaiting Approval'),
    ('approved', 'Approved'),
    ('rejected', 'Rejected'),
    ('cancelled', 'Cancelled'),
]
WEIGH_LOCKED_STATES = ('weighed', 'needs_approval', 'approved', 'rejected', 'cancelled')
WEIGH_ACCEPTED_STATES = ('weighed', 'approved')
WEIGH_APPROVER_GROUPS = ('fp_base.group_fp_manager',)


class FpWeighLine(models.Model):
    """Weigh-up and dispensing line for a manufacturing order ingredient.

    Flow: scan/pick lot -> weigh (net or gross - tare) -> within tolerance = auto-accept ('weighed'),
    else 'needs_approval' for a second-person supervisor decision (approve or reject & re-weigh).
    """

    _name = 'fp.weigh.line'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'fp.audit.mixin']
    _description = 'Weigh-Up and Dispensing Line'
    _order = 'order_id, sequence, id'
    _check_company_auto = True
    _fp_audit_state_field = 'state'
    _fp_audit_fields = (
        'product_id', 'lot_id', 'target_qty', 'tolerance_pct',
        'tare_weight', 'gross_weight', 'actual_qty', 'result', 'approval_reason',
    )

    name = fields.Char(
        copy=False, readonly=True, default='New',
        help="Unique reference number of this weigh-up and dispensing record.")
    sequence = fields.Integer(
        default=10,
        help="Display order of this weigh-up line on the manufacturing order.")
    order_id = fields.Many2one(
        'mrp.production', string='Manufacturing Order', required=True, ondelete='cascade', index=True,
        check_company=True,
        help="Manufacturing order this ingredient is being weighed and dispensed for.")
    move_id = fields.Many2one(
        'stock.move', string='Component Move', ondelete='set null', index='btree_not_null', copy=False,
        help="Stock move on the manufacturing order that receives the confirmed lot and net weight.")
    stage_id = fields.Many2one(
        'fp.process.stage', string='Process Stage', ondelete='set null', index='btree_not_null',
        domain="[('order_id', '=', order_id)]",
        help="Process stage that cannot start until this weigh-up line is accepted or approved.")
    plant_id = fields.Many2one(
        related='order_id.fp_plant_id', store=True, index='btree_not_null',
        help="Plant (warehouse) where this manufacturing order is executed.")
    company_id = fields.Many2one(
        related='order_id.company_id', store=True, index=True,
        help="Company owning the manufacturing order.")

    product_id = fields.Many2one(
        'product.product', string='Ingredient', required=True, check_company=True, index=True,
        help="Raw material or ingredient to be weighed and dispensed.")
    uom_id = fields.Many2one(
        'uom.uom', string='Unit', required=True,
        help="Unit of measure for target, tolerance limits, and weighed quantities.")
    tracking = fields.Selection(
        related='product_id.tracking',
        help="Inventory tracking mode of the ingredient (Lot, Serial, or No Tracking).")

    # Lot picking & FEFO guidance
    lot_id = fields.Many2one(
        'stock.lot', string='Lot', check_company=True, index='btree_not_null', copy=False,
        domain="[('product_id', '=', product_id)]",
        help="Ingredient batch/lot being dispensed. Blocked if expired, quarantined, rejected, or on hold.")
    fefo_warning = fields.Char(
        compute='_compute_fefo_warning',
        help="Non-blocking FEFO notice when an earlier-expiring released lot is available in stock.")

    # Target & tolerance band
    target_qty = fields.Float(
        string='Target Qty', digits='Product Unit', required=True, readonly=True,
        help="Required ingredient quantity from the manufacturing order.")
    tolerance_pct = fields.Float(
        string='Tolerance (%)', digits=(16, 2),
        help="Allowed +/- percentage variance around Target Qty. Editable while To Weigh.")
    min_qty = fields.Float(
        string='Min Allowed', digits='Product Unit', readonly=True,
        help="Minimum acceptable net weight: Target Qty minus Tolerance (%).")
    max_qty = fields.Float(
        string='Max Allowed', digits='Product Unit', readonly=True,
        help="Maximum acceptable net weight: Target Qty plus Tolerance (%).")

    # Weights & variance
    tare_weight = fields.Float(
        string='Tare Weight', digits='Product Unit', default=0.0,
        help="Weight of the empty container/scoop/bowl before adding the ingredient.")
    gross_weight = fields.Float(
        string='Gross Weight', digits='Product Unit', default=0.0,
        help="Total weight of the container plus ingredient. When > 0, Net Weight = Gross Weight - Tare Weight.")
    actual_qty = fields.Float(
        string='Net Weight', digits='Product Unit',
        compute='_compute_actual_qty', store=True, readonly=False, precompute=True,
        help="Actual weight of the ingredient alone (Gross Weight - Tare Weight, or entered directly).")
    variance_qty = fields.Float(
        string='Variance', digits='Product Unit', compute='_compute_variance', store=True,
        help="Difference between Net Weight and Target Qty (Net Weight - Target Qty).")
    variance_pct = fields.Float(
        string='Variance (%)', digits=(16, 2), compute='_compute_variance', store=True,
        help="Percentage deviation from Target Qty.")
    result = fields.Selection(
        [('pending', 'Pending'), ('pass', 'Within Tolerance'), ('under', 'Under Tolerance'), ('over', 'Over Tolerance')],
        compute='_compute_variance', store=True, index=True, default='pending',
        help="Tolerance check outcome: Within Tolerance auto-accepts; Under/Over requires supervisor approval.")

    # Workflow & traceability
    state = fields.Selection(
        WEIGH_STATES, default='pending', required=True, readonly=True, copy=False, tracking=True, index=True,
        help="Current status of this weigh-up line (To Weigh, Accepted, Awaiting Approval, Approved, Rejected, Cancelled).")
    weighed_by_id = fields.Many2one(
        'res.users', string='Weighed By', readonly=True, copy=False,
        help="Operator who confirmed the weight.")
    weighed_date = fields.Datetime(
        string='Weighed On', readonly=True, copy=False,
        help="Date and time when the weight was confirmed.")
    approved_by_id = fields.Many2one(
        'res.users', string='Supervisor', readonly=True, copy=False,
        help="Second-person supervisor who approved or rejected an out-of-tolerance weigh-up.")
    approved_date = fields.Datetime(
        string='Decision On', readonly=True, copy=False,
        help="Date and time of the supervisor's approval or rejection.")
    approval_reason = fields.Text(
        string='Supervisor Reason', readonly=True, copy=False,
        help="Justification entered by the supervisor when approving or rejecting.")
    rejected_from_id = fields.Many2one(
        'fp.weigh.line', string='Re-weigh Of', readonly=True, copy=False, ondelete='set null',
        help="Previous rejected weigh-up line that this re-weigh replaces.")
    split_from_id = fields.Many2one(
        'fp.weigh.line', string='Split From', readonly=True, copy=False, ondelete='set null',
        help="Previous partial-lot weigh-up line that this line continues for the remaining quantity.")
    is_split_part = fields.Boolean(
        readonly=True, copy=False,
        help="Indicates this line was accepted as a partial lot using Split Lot.")
    sync_move_line_id = fields.Many2one(
        'stock.move.line', string='Synced Move Line', readonly=True, copy=False, ondelete='set null',
        help="Stock move line on the manufacturing order updated with this lot and net weight.")
    consumption_state = fields.Selection(
        [('pending', 'Not Picked'), ('picked', 'Picked for MO'), ('consumed', 'Consumed')],
        string='Consumption Status', compute='_compute_consumption_state',
        help="Whether the weighed lot has been picked onto the manufacturing order or consumed.")
    note = fields.Char(
        help="Optional operator remarks for this weigh-up.")

    # ------------------------------------------------------------------
    # Computes & Onchanges
    # ------------------------------------------------------------------
    @api.depends('gross_weight', 'tare_weight')
    def _compute_actual_qty(self):
        for line in self:
            if line.gross_weight > 0:
                line.actual_qty = line.gross_weight - line.tare_weight

    @api.depends('actual_qty', 'min_qty', 'max_qty', 'target_qty', 'state', 'is_split_part')
    def _compute_variance(self):
        for line in self:
            if line.state == 'pending' and not line.actual_qty:
                line.variance_qty = 0.0
                line.variance_pct = 0.0
                line.result = 'pending'
                continue
            if line.is_split_part:
                line.variance_qty = 0.0
                line.variance_pct = 0.0
                line.result = 'pass'
                continue
            diff = line.actual_qty - line.target_qty
            line.variance_qty = diff
            line.variance_pct = (diff / line.target_qty * 100.0) if line.target_qty else 0.0
            digits = self.env['decimal.precision'].precision_get('Product Unit')
            if float_compare(line.actual_qty, line.min_qty, precision_digits=digits) < 0:
                line.result = 'under'
            elif float_compare(line.actual_qty, line.max_qty, precision_digits=digits) > 0:
                line.result = 'over'
            else:
                line.result = 'pass'

    @api.depends('state', 'sync_move_line_id.state')
    def _compute_consumption_state(self):
        for line in self:
            ml = line.sync_move_line_id
            if ml and ml.state == 'done':
                line.consumption_state = 'consumed'
            elif ml and line.state in WEIGH_ACCEPTED_STATES:
                line.consumption_state = 'picked'
            else:
                line.consumption_state = 'pending'

    @api.depends('product_id', 'lot_id', 'plant_id')
    def _compute_fefo_warning(self):
        Quant = self.env['stock.quant'].sudo()
        now = fields.Datetime.now()
        for line in self:
            line.fefo_warning = False
            if not line.lot_id or not line.lot_id.expiration_date or not line.product_id:
                continue
            domain = [
                ('product_id', '=', line.product_id.id),
                ('quantity', '>', 0),
                ('location_id.usage', '=', 'internal'),
                ('lot_id', '!=', False),
                ('lot_id', '!=', line.lot_id.id),
                ('lot_id.expiration_date', '!=', False),
                ('lot_id.expiration_date', '>=', now),
                ('lot_id.expiration_date', '<', line.lot_id.expiration_date),
                ('lot_id.fp_status', '=', 'released'),
            ]
            if line.plant_id:
                domain.append(('location_id', 'child_of', line.plant_id.lot_stock_id.id))
            earlier = Quant.search(domain, limit=1)
            if earlier:
                line.fefo_warning = self.env._(
                    "FEFO notice: lot %(lot)s expires earlier (%(date)s).",
                    lot=earlier.lot_id.name,
                    date=fields.Datetime.to_string(earlier.lot_id.expiration_date)[:10],
                )

    @api.onchange('tolerance_pct', 'target_qty')
    def _onchange_tolerance_pct(self):
        for line in self:
            tol = max(0.0, line.tolerance_pct or 0.0)
            line.min_qty = line.target_qty * (1.0 - tol / 100.0)
            line.max_qty = line.target_qty * (1.0 + tol / 100.0)

    # ------------------------------------------------------------------
    # ORM
    # ------------------------------------------------------------------
    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', 'New') in ('New', False):
                vals['name'] = self.env['ir.sequence'].next_by_code('fp.weigh.line') or 'New'
            if 'min_qty' not in vals and 'max_qty' not in vals:
                target = vals.get('target_qty') or 0.0
                tol = vals.get('tolerance_pct') or 0.0
                vals['min_qty'] = target * (1.0 - tol / 100.0)
                vals['max_qty'] = target * (1.0 + tol / 100.0)
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.context.get('fp_weigh_internal'):
            locked_fields = {
                'lot_id', 'tare_weight', 'gross_weight', 'actual_qty',
                'target_qty', 'tolerance_pct', 'min_qty', 'max_qty', 'product_id', 'order_id',
            }
            if (set(vals) & locked_fields) and self.filtered(lambda l: l.state in WEIGH_LOCKED_STATES):
                raise UserError(self.env._(
                    "A completed, awaiting-approval, rejected, or cancelled weigh-up line cannot be modified."))
        res = super().write(vals)
        if not self.env.context.get('fp_weigh_internal') and ('tolerance_pct' in vals or 'target_qty' in vals):
            for line in self:
                tol = max(0.0, line.tolerance_pct or 0.0)
                super(FpWeighLine, line).write({
                    'min_qty': line.target_qty * (1.0 - tol / 100.0),
                    'max_qty': line.target_qty * (1.0 + tol / 100.0),
                })
        return res

    def copy(self, default=None):
        raise UserError(self.env._("Weigh-up and dispensing lines cannot be duplicated."))

    @api.ondelete(at_uninstall=False)
    def _unlink_except_locked(self):
        if not self.env.su and self.filtered(lambda l: l.state not in ('pending', 'cancelled')):
            raise UserError(self.env._("Only pending or cancelled weigh-up lines can be deleted."))

    @api.constrains('tare_weight', 'gross_weight', 'tolerance_pct')
    def _check_non_negative(self):
        for line in self:
            if line.tare_weight < 0 or line.gross_weight < 0:
                raise ValidationError(self.env._("Weights cannot be negative."))
            if line.gross_weight > 0 and line.gross_weight <= line.tare_weight:
                raise ValidationError(self.env._("Gross weight must be greater than tare weight."))
            if line.tolerance_pct < 0:
                raise ValidationError(self.env._("Tolerance percentage cannot be negative."))

    # ------------------------------------------------------------------
    # Validation helpers
    # ------------------------------------------------------------------
    def _fp_is_approver(self):
        return self.env.su or any(self.env.user.has_group(g) for g in WEIGH_APPROVER_GROUPS)

    @api.model
    def _fp_lot_block_reason(self, lot, expected_product=None):
        """Return a blocking reason string if ``lot`` cannot be dispensed or consumed, else False."""
        if not lot:
            return False
        if expected_product and lot.product_id != expected_product:
            return self.env._(
                "Lot %(lot)s belongs to %(got)s, expected %(expected)s.",
                lot=lot.name, got=lot.product_id.display_name, expected=expected_product.display_name)
        if lot.expiration_date and lot.expiration_date < fields.Datetime.now():
            return self.env._(
                "Lot %(lot)s expired on %(date)s and cannot be dispensed or consumed.",
                lot=lot.name, date=fields.Datetime.to_string(lot.expiration_date)[:10])
        if lot.fp_qa_state in ('quarantine', 'rejected'):
            return self.env._(
                "Lot %(lot)s is %(state)s and cannot be dispensed or consumed.",
                lot=lot.name, state=lot.fp_qa_state)
        if lot.fp_hold_ids.filtered(lambda h: h.state == 'open'):
            return self.env._(
                "Lot %s is currently on hold and cannot be dispensed or consumed.", lot.name)
        return False

    def _check_before_weigh(self):
        self.ensure_one()
        if self.state != 'pending':
            raise UserError(self.env._("Only a pending weigh-up line can be confirmed."))
        if self.order_id.state in ('done', 'cancel'):
            raise UserError(self.env._("Cannot weigh ingredients for a %s order.", self.order_id.state))
        if self.gross_weight > 0 and self.gross_weight <= self.tare_weight:
            raise UserError(self.env._("Gross weight must be greater than tare weight."))
        if self.actual_qty <= 0:
            raise UserError(self.env._("Enter a net weight greater than zero."))
        # Lot checks
        if self.product_id.tracking == 'lot' and not self.lot_id:
            raise UserError(self.env._("Scan or pick a lot for %s before confirming.", self.product_id.display_name))
        reason = self._fp_lot_block_reason(self.lot_id, self.product_id)
        if reason:
            raise UserError(reason)

    def _fp_sync_to_move(self):
        """Sync accepted lot and net weight onto the MO's component stock move line."""
        self.ensure_one()
        move = self.move_id.sudo()
        if not move or move.state in ('done', 'cancel'):
            return
        MoveLine = self.env['stock.move.line'].sudo()
        if self.sync_move_line_id and self.sync_move_line_id.exists():
            self.sync_move_line_id.write({
                'lot_id': self.lot_id.id or False,
                'quantity': self.actual_qty,
                'picked': True,
            })
            return
        # If there are no other synced weigh lines for this move yet, reuse an existing draft move line
        other_synced = self.search_count([
            ('move_id', '=', move.id), ('id', '!=', self.id), ('sync_move_line_id', '!=', False),
        ])
        target_ml = move.move_line_ids[:1] if (not other_synced and len(move.move_line_ids) == 1) else MoveLine
        if target_ml:
            target_ml.write({
                'lot_id': self.lot_id.id or False,
                'quantity': self.actual_qty,
                'picked': True,
            })
        else:
            target_ml = MoveLine.create({
                'move_id': move.id,
                'production_id': self.order_id.id,
                'product_id': self.product_id.id,
                'product_uom_id': self.uom_id.id,
                'location_id': move.location_id.id,
                'location_dest_id': move.location_dest_id.id,
                'lot_id': self.lot_id.id or False,
                'quantity': self.actual_qty,
                'picked': True,
            })
        self.sudo().with_context(fp_weigh_internal=True).write({'sync_move_line_id': target_ml.id})

    # ------------------------------------------------------------------
    # Workflow actions
    # ------------------------------------------------------------------
    def action_confirm_weight(self):
        for line in self:
            line._check_before_weigh()
            now = fields.Datetime.now()
            common = {'weighed_by_id': self.env.user.id, 'weighed_date': now}
            if line.result == 'pass':
                line.with_context(fp_weigh_internal=True).write(dict(common, state='weighed'))
                line._fp_sync_to_move()
            else:
                line.with_context(fp_weigh_internal=True).write(dict(common, state='needs_approval'))
                note = self.env._(
                    "Weigh-up %(name)s on %(order)s for %(product)s (lot %(lot)s) is out of tolerance: "
                    "%(actual).3f %(unit)s vs target %(target).3f (allowed %(min).3f – %(max).3f, %(pct).2f%%).",
                    name=line.name, order=line.order_id.name, product=line.product_id.display_name,
                    lot=line.lot_id.name or '-', actual=line.actual_qty, unit=line.uom_id.name or '',
                    target=line.target_qty, min=line.min_qty, max=line.max_qty, pct=line.variance_pct)
                line.message_post(body=note)
                approvers = (self.env.ref('fp_base.group_fp_manager').all_user_ids
                             - self.env.user)
                for user in approvers:
                    line.activity_schedule(
                        'mail.mail_activity_data_todo', user_id=user.id,
                        summary=self.env._("Approve out-of-tolerance weigh-up"), note=note)
                self.env['fp.alert'].notify(
                    'weigh_tolerance_deviation', line, plant=line.plant_id or None, body=note)
        return True

    def action_split_line(self):
        """Accept the current partial lot and spawn a pending line for the remaining move tolerance band."""
        self.ensure_one()
        self._check_before_weigh()
        digits = self.env['decimal.precision'].precision_get('Product Unit')
        if float_compare(self.actual_qty, self.target_qty, precision_digits=digits) >= 0:
            raise UserError(self.env._(
                "Partial lot weight must be less than the remaining target (%.3f %s) to split. "
                "Use Confirm Weight instead.", self.target_qty, self.uom_id.name or ''))
        remaining_target = self.target_qty - self.actual_qty
        remaining_min = max(0.0, self.min_qty - self.actual_qty)
        remaining_max = max(0.0, self.max_qty - self.actual_qty)
        self.with_context(fp_weigh_internal=True).write({
            'is_split_part': True,
            'state': 'weighed',
            'weighed_by_id': self.env.user.id,
            'weighed_date': fields.Datetime.now(),
        })
        self._fp_sync_to_move()
        new_line = self.sudo().create({
            'sequence': self.sequence,
            'order_id': self.order_id.id,
            'move_id': self.move_id.id,
            'stage_id': self.stage_id.id,
            'product_id': self.product_id.id,
            'uom_id': self.uom_id.id,
            'target_qty': remaining_target,
            'tolerance_pct': self.tolerance_pct,
            'min_qty': remaining_min,
            'max_qty': remaining_max,
            'split_from_id': self.id,
        })
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._("Weigh Remaining Lot"),
            'res_model': 'fp.weigh.line',
            'view_mode': 'form',
            'res_id': new_line.id,
            'target': 'current',
        }

    def action_open_approval(self):
        self.ensure_one()
        if not self._fp_is_approver():
            raise UserError(self.env._("Only a Production Manager or Food Processing Manager can approve this."))
        if self.state != 'needs_approval':
            raise UserError(self.env._("Only a weigh-up awaiting approval can be decided."))
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._("Supervisor Approval"),
            'res_model': 'fp.weigh.approval.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_line_id': self.id},
        }

    def action_approve(self, reason):
        if not self._fp_is_approver():
            raise UserError(self.env._("Only a Production Manager or Food Processing Manager can approve this."))
        reason = (reason or '').strip()
        if not reason:
            raise UserError(self.env._("A reason is required to approve an out-of-tolerance weigh-up."))
        for line in self:
            if line.state != 'needs_approval':
                raise UserError(self.env._("Only a weigh-up awaiting approval can be approved."))
            if self.env.user == line.weighed_by_id:
                raise UserError(self.env._(
                    "A second person must approve an out-of-tolerance weigh-up (you weighed this line)."))
            line.with_context(fp_weigh_internal=True).write({
                'state': 'approved',
                'approved_by_id': self.env.user.id,
                'approved_date': fields.Datetime.now(),
                'approval_reason': reason,
            })
            line.activity_unlink(['mail.mail_activity_data_todo'])
            line._fp_sync_to_move()
            self.env['fp.override'].log(
                'weigh_tolerance', line,
                [self.env._("Variance %(pct).2f%% (%(actual).3f vs target %(target).3f %(unit)s)",
                            pct=line.variance_pct, actual=line.actual_qty,
                            target=line.target_qty, unit=line.uom_id.name or '')],
                reason,
            )
            line.message_post(body=self.env._(
                "Approved by %(user)s. Reason: %(reason)s", user=self.env.user.name, reason=reason))
        return True

    def action_reject(self, reason):
        if not self._fp_is_approver():
            raise UserError(self.env._("Only a Production Manager or Food Processing Manager can reject this."))
        reason = (reason or '').strip()
        if not reason:
            raise UserError(self.env._("A reason is required to reject an out-of-tolerance weigh-up."))
        new_lines = self.env['fp.weigh.line']
        for line in self:
            if line.state != 'needs_approval':
                raise UserError(self.env._("Only a weigh-up awaiting approval can be rejected."))
            line.with_context(fp_weigh_internal=True).write({
                'state': 'rejected',
                'approved_by_id': self.env.user.id,
                'approved_date': fields.Datetime.now(),
                'approval_reason': reason,
            })
            line.activity_unlink(['mail.mail_activity_data_todo'])
            line.message_post(body=self.env._(
                "Rejected by %(user)s (re-weigh created). Reason: %(reason)s",
                user=self.env.user.name, reason=reason))
            new_lines |= self.sudo().create({
                'sequence': line.sequence,
                'order_id': line.order_id.id,
                'move_id': line.move_id.id,
                'stage_id': line.stage_id.id,
                'product_id': line.product_id.id,
                'uom_id': line.uom_id.id,
                'target_qty': line.target_qty,
                'tolerance_pct': line.tolerance_pct,
                'min_qty': line.min_qty,
                'max_qty': line.max_qty,
                'rejected_from_id': line.id,
            })
        return new_lines
