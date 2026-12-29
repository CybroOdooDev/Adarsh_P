from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

GRADES = [('a', 'A - Preferred'), ('b', 'B - Approved'), ('c', 'C - Conditional'), ('d', 'D - Unsatisfactory')]
DEFAULT_MIN_SCORE = 60.0

# Built-in calculated inputs. A scorecard criterion may be calculated from one of these codes.
SCORE_PROVIDER_CODES = [
    ('on_time_delivery', 'On-time delivery'),
    ('quality_acceptance', 'Quality acceptance'),
    ('weight_accuracy', 'Weighbridge accuracy'),
    ('vehicle_inspection', 'Vehicle inspection'),
    ('audit_result', 'Latest audit'),
    ('certificate_compliance', 'Certificate compliance'),
]


def grade_for(score):
    if score >= 85:
        return 'a'
    if score >= 70:
        return 'b'
    if score >= 55:
        return 'c'
    return 'd'


class SupplierScorecard(models.Model):
    """Weighted performance score of a supplier over a period.

    The score lines come from the active scorecard criteria (Configuration > Scorecard Criteria).
    A criterion calculated from a provider code is filled from the suite data; a manual criterion
    is scored by the evaluator. Archive a criterion to stop scoring on it.
    """

    _name = 'supplier.scorecard'
    _description = 'Supplier Scorecard'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'fp.audit.mixin']
    _order = 'date_to desc, id desc'
    _fp_audit_fields = ('total_score', 'grade')
    _fp_audit_state_field = 'state'

    name = fields.Char(
        string='Reference',
        required=True,
        copy=False,
        readonly=True,
        default=lambda self: _('New'),
    )
    partner_id = fields.Many2one(
        comodel_name='res.partner',
        string='Supplier',
        required=True,
        tracking=True,
        index=True,
    )
    date_from = fields.Date(
        string='Period From',
        required=True,
        default=lambda self: fields.Date.context_today(self) - timedelta(days=365),
    )
    date_to = fields.Date(string='Period To', required=True, default=fields.Date.context_today)
    state = fields.Selection(
        selection=[('draft', 'Draft'), ('confirmed', 'Confirmed'), ('cancelled', 'Cancelled')],
        string='Status',
        default='draft',
        required=True,
        tracking=True,
        copy=False,
        index=True,
    )
    line_ids = fields.One2many(
        comodel_name='supplier.scorecard.line',
        inverse_name='scorecard_id',
        string='Score Lines',
        copy=True,
    )
    total_score = fields.Float(
        string='Total Score',
        compute='_compute_total_score',
        store=True,
        digits=(5, 1),
        help='Weighted average of the line scores (0-100).',
    )
    grade = fields.Selection(selection=GRADES, string='Grade', compute='_compute_total_score', store=True)
    passed = fields.Boolean(string='Meets Minimum', compute='_compute_passed', store=True)
    portal_visible = fields.Boolean(
        string='Share with Supplier',
        tracking=True,
        help='When ticked and the scorecard is confirmed, the supplier sees it in the supplier portal.',
    )
    notes = fields.Text(string='Evaluator Notes')
    confirmed_by_id = fields.Many2one('res.users', string='Confirmed By', readonly=True, copy=False)
    confirmed_date = fields.Datetime(string='Confirmed On', readonly=True, copy=False)
    company_id = fields.Many2one(
        comodel_name='res.company',
        string='Company',
        required=True,
        default=lambda self: self.env.company,
    )

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', _('New')) == _('New'):
                vals['name'] = self.env['ir.sequence'].next_by_code('supplier.scorecard') or _('New')
        cards = super().create(vals_list)
        for card, vals in zip(cards, vals_list):
            if not vals.get('line_ids') and card.state == 'draft':
                card.with_context(fp_scorecard_auto=True).action_compute_scores()
        return cards

    def write(self, vals):
        res = super().write(vals)
        if {'partner_id', 'date_from', 'date_to'} & set(vals) and not self.env.context.get('fp_scorecard_auto'):
            for card in self.filtered(lambda c: c.state == 'draft'):
                card.with_context(fp_scorecard_auto=True).action_compute_scores()
        return res

    @api.constrains('date_from', 'date_to')
    def _check_period(self):
        for rec in self:
            if rec.date_to < rec.date_from:
                raise ValidationError(_('The period end must be on or after the period start.'))

    @api.depends('line_ids.score', 'line_ids.weight')
    def _compute_total_score(self):
        for rec in self:
            weight = sum(rec.line_ids.mapped('weight'))
            if weight:
                rec.total_score = sum(line.score * line.weight for line in rec.line_ids) / weight
            else:
                rec.total_score = 0.0
            rec.grade = grade_for(rec.total_score)

    @api.depends('total_score')
    def _compute_passed(self):
        minimum = self._minimum_score()
        for rec in self:
            rec.passed = rec.total_score >= minimum

    @api.model
    def _minimum_score(self):
        value = self.env['ir.config_parameter'].sudo().get_param('fp_procurement.min_scorecard_score')
        try:
            return float(value) if value else DEFAULT_MIN_SCORE
        except ValueError:
            return DEFAULT_MIN_SCORE

    # ------------------------------------------------------------------
    # Workflow
    # ------------------------------------------------------------------
    def action_compute_scores(self):
        """Apply the active criteria: refresh the calculated lines and add any missing manual lines."""
        provider = self.env['fp.score.provider']
        criteria = self.env['supplier.scorecard.criterion'].search([])
        by_provider = {c.provider_code: c for c in criteria if c.provider_code}
        manual_criteria = criteria.filtered(lambda c: not c.provider_code)
        for rec in self:
            if rec.state != 'draft':
                raise UserError(_('Scores can only be recalculated on a Draft scorecard.'))
            inputs = [
                item for item in provider.get_scores(rec.partner_id, rec.date_from, rec.date_to)
                if item['code'] in by_provider
            ]
            commands = [(2, line.id) for line in rec.line_ids.filtered(lambda l: l.source == 'auto')]
            commands += [(0, 0, {
                'code': item['code'],
                'criterion_id': by_provider[item['code']].id,
                'name': item['label'],
                'score': max(0.0, min(100.0, item['value'])),
                'weight': by_provider[item['code']].weight,
                'source': 'auto',
            }) for item in inputs]
            on_card = rec.line_ids.filtered(lambda l: l.source == 'manual').mapped('criterion_id')
            commands += [(0, 0, {
                'code': c.code,
                'criterion_id': c.id,
                'name': c.name,
                'score': 0.0,
                'weight': c.weight,
                'source': 'manual',
            }) for c in manual_criteria if c not in on_card]
            rec.write({'line_ids': commands})
            if by_provider and not inputs and not self.env.context.get('fp_scorecard_auto'):
                rec.message_post(body=_('No activity found in the period: enter the calculated criteria by hand.'))
        return True

    def action_confirm(self):
        if not self.env.user.has_group('fp_procurement.group_gate_manager'):
            raise AccessError(_('Only a Gate Manager can confirm a scorecard.'))
        for rec in self:
            if rec.state != 'draft':
                raise UserError(_('Only Draft scorecards can be confirmed.'))
            if not rec.line_ids:
                raise UserError(_('Add at least one score line (or compute the scores) before confirming.'))
            rec.write({
                'state': 'confirmed',
                'confirmed_by_id': self.env.user.id,
                'confirmed_date': fields.Datetime.now(),
            })
            rec.partner_id.sudo()._refresh_supplier_control()
            if not rec.passed:
                self.env['fp.alert'].notify(
                    'supplier_low_score', rec,
                    subject=_('Low supplier score: %s') % rec.partner_id.display_name,
                    body=_('%(supplier)s scored %(score).1f, below the minimum of %(min).1f.') % {
                        'supplier': rec.partner_id.display_name,
                        'score': rec.total_score,
                        'min': self._minimum_score(),
                    },
                )

    def action_reset_draft(self):
        if not self.env.user.has_group('fp_procurement.group_gate_manager'):
            raise AccessError(_('Only a Gate Manager can reset a scorecard.'))
        for rec in self:
            was_confirmed = rec.state == 'confirmed'
            rec.write({'state': 'draft', 'portal_visible': False})
            if was_confirmed:
                rec.partner_id.sudo()._refresh_supplier_control()

    def action_cancel(self):
        for rec in self:
            if rec.state == 'confirmed':
                raise UserError(_('Reset a confirmed scorecard to Draft before cancelling it.'))
            rec.state = 'cancelled'


class SupplierScorecardLine(models.Model):
    _name = 'supplier.scorecard.line'
    _description = 'Supplier Scorecard Line'
    _order = 'source, id'

    scorecard_id = fields.Many2one(
        comodel_name='supplier.scorecard',
        string='Scorecard',
        required=True,
        ondelete='cascade',
        index=True,
    )
    code = fields.Char(string='Code')
    criterion_id = fields.Many2one(
        comodel_name='supplier.scorecard.criterion',
        string='Criterion',
        ondelete='set null',
        index=True,
    )
    name = fields.Char(
        string='Score Line',
        compute='_compute_name',
        store=True,
        readonly=False,
        help='Taken from the criterion. Type a name only for a line without a criterion.',
    )
    source = fields.Selection(
        selection=[('auto', 'Calculated'), ('manual', 'Manual')],
        string='Source',
        default='manual',
        compute='_compute_source',
        store=True,
        readonly=True,
        required=True,
        help='A line whose criterion is calculated from data is always Calculated.',
    )
    score = fields.Float(string='Score (0-100)', digits=(5, 1))
    weight = fields.Float(string='Weight', default=10.0, digits=(5, 1))
    weighted_score = fields.Float(string='Weighted', compute='_compute_weighted', digits=(5, 1))
    notes = fields.Char(string='Notes')

    @api.depends('criterion_id.name')
    def _compute_name(self):
        for line in self:
            if line.criterion_id:
                line.name = line.criterion_id.name
            else:
                line.name = line.name

    @api.depends('criterion_id.provider_code')
    def _compute_source(self):
        for line in self:
            if line.criterion_id.provider_code:
                line.source = 'auto'
            else:
                line.source = line.source or 'manual'

    @api.depends('score', 'weight', 'scorecard_id.line_ids.weight')
    def _compute_weighted(self):
        for line in self:
            total = sum(line.scorecard_id.line_ids.mapped('weight'))
            line.weighted_score = (line.score * line.weight / total) if total else 0.0

    @api.constrains('score', 'weight')
    def _check_values(self):
        for line in self:
            if not 0.0 <= line.score <= 100.0:
                raise ValidationError(_('A score must be between 0 and 100.'))
            if line.weight <= 0:
                raise ValidationError(_('A weight must be greater than 0.'))


class SupplierScorecardCriterion(models.Model):
    """A criterion every supplier scorecard is measured on.

    Calculated criteria are fed by a suite provider code; manual criteria are scored by the
    evaluator. Archive a criterion to stop scoring on it in new cards.
    """

    _name = 'supplier.scorecard.criterion'
    _description = 'Supplier Scorecard Criterion'
    _order = 'sequence, id'

    name = fields.Char(string='Criterion', required=True, translate=True)
    code = fields.Char(string='Code', required=True, copy=False, index=True)
    sequence = fields.Integer(string='Sequence', default=10)
    provider_code = fields.Selection(
        selection=SCORE_PROVIDER_CODES,
        string='Calculated From',
        help='Leave empty for a manual criterion: the evaluator enters its score on each scorecard.',
    )
    weight = fields.Float(string='Default Weight', default=10.0, digits=(5, 1))
    active = fields.Boolean(string='Active', default=True)
    notes = fields.Text(string='Notes')

    _code_uniq = models.Constraint('unique(code)', 'Each scorecard criterion needs a unique code.')

    @api.constrains('weight')
    def _check_weight(self):
        for rec in self:
            if rec.weight <= 0:
                raise ValidationError(_('A criterion weight must be greater than 0.'))

    @api.constrains('provider_code', 'active')
    def _check_provider_once(self):
        for rec in self.filtered(lambda c: c.active and c.provider_code):
            twins = self.search([
                ('id', '!=', rec.id), ('active', '=', True), ('provider_code', '=', rec.provider_code),
            ])
            if twins:
                raise ValidationError(_('Only one active criterion can be calculated from "%s".')
                                      % dict(SCORE_PROVIDER_CODES)[rec.provider_code])


class FpScoreProvider(models.AbstractModel):
    """Procurement inputs of the supplier score (registry defined in fp_base)."""

    _inherit = 'fp.score.provider'

    @api.model
    def _fp_scores(self, partner, date_from=None, date_to=None):
        scores = super()._fp_scores(partner, date_from, date_to)
        if not partner:
            return scores
        partner = partner.commercial_partner_id
        for method in (
            self._score_on_time_delivery,
            self._score_acceptance,
            self._score_weight_accuracy,
            self._score_vehicle_inspection,
            self._score_audit,
            self._score_certificates,
        ):
            item = method(partner, date_from, date_to)
            if item:
                scores.append(item)
        return scores

    @api.model
    def _score_on_time_delivery(self, partner, date_from, date_to):
        domain = [
            ('partner_id', 'child_of', partner.id),
            ('picking_type_code', '=', 'incoming'),
            ('state', '=', 'done'),
        ]
        if date_from:
            domain.append(('date_done', '>=', date_from))
        if date_to:
            domain.append(('date_done', '<', date_to + timedelta(days=1)))
        pickings = self.env['stock.picking'].sudo().search(domain)
        pickings = pickings.filtered(lambda p: p.scheduled_date and p.date_done)
        if not pickings:
            return None
        on_time = pickings.filtered(lambda p: p.date_done.date() <= p.scheduled_date.date())
        return {
            'code': 'on_time_delivery',
            'label': _('On-time delivery (%s receipts)') % len(pickings),
            'value': len(on_time) / len(pickings) * 100.0,
            'weight': 30.0,
        }

    @api.model
    def _score_acceptance(self, partner, date_from, date_to):
        domain = [
            ('picking_id.partner_id', 'child_of', partner.id),
            ('picking_id.picking_type_code', '=', 'incoming'),
            ('picking_id.state', '=', 'done'),
        ]
        if date_from:
            domain.append(('picking_id.date_done', '>=', date_from))
        if date_to:
            domain.append(('picking_id.date_done', '<', date_to + timedelta(days=1)))
        moves = self.env['stock.move'].sudo().search(domain)
        received = sum(moves.mapped('product_uom_qty'))
        if not received:
            return None
        rejected = sum(moves.mapped('rejected_qty'))
        return {
            'code': 'quality_acceptance',
            'label': _('Accepted quantity (rejected %(rej).2f of %(rec).2f)') % {'rej': rejected, 'rec': received},
            'value': max(0.0, 100.0 - rejected / received * 100.0),
            'weight': 35.0,
        }

    @api.model
    def _score_weight_accuracy(self, partner, date_from, date_to):
        domain = [
            ('gate_entry_id.partner_id', 'child_of', partner.id),
            ('state', '=', 'done'),
            ('gate_entry_id.declared_qty', '>', 0),
        ]
        if date_from:
            domain.append(('tare_weight_datetime', '>=', date_from))
        if date_to:
            domain.append(('tare_weight_datetime', '<', date_to + timedelta(days=1)))
        tickets = self.env['weighbridge.ticket'].sudo().search(domain)
        if not tickets:
            return None
        values = []
        for ticket in tickets:
            declared = ticket.gate_entry_id.declared_qty
            values.append(max(0.0, 100.0 - abs(ticket.net_weight - declared) / declared * 100.0))
        return {
            'code': 'weight_accuracy',
            'label': _('Weighbridge vs declared quantity (%s tickets)') % len(tickets),
            'value': sum(values) / len(values),
            'weight': 15.0,
        }

    @api.model
    def _score_vehicle_inspection(self, partner, date_from, date_to):
        domain = [
            ('gate_entry_id.partner_id', 'child_of', partner.id),
            ('state', 'in', ('pass', 'fail')),
        ]
        if date_from:
            domain.append(('date_done', '>=', date_from))
        if date_to:
            domain.append(('date_done', '<', date_to + timedelta(days=1)))
        inspections = self.env['fp.quality.check'].sudo().search(domain)
        if not inspections:
            return None
        passed = inspections.filtered(lambda i: i.state == 'pass')
        return {
            'code': 'vehicle_inspection',
            'label': _('Vehicle inspections passed (%s)') % len(inspections),
            'value': len(passed) / len(inspections) * 100.0,
            'weight': 10.0,
        }

    @api.model
    def _score_audit(self, partner, date_from, date_to):
        audit = self.env['supplier.audit'].sudo().search([
            ('partner_id', 'child_of', partner.id),
            ('state', '=', 'done'),
        ], order='completion_date desc, id desc', limit=1)
        if not audit:
            return None
        return {
            'code': 'audit_result',
            'label': _('Latest audit %s') % audit.name,
            'value': audit.score,
            'weight': 20.0,
        }

    @api.model
    def _score_certificates(self, partner, date_from, date_to):
        certificates = self.env['supplier.certificate'].sudo().search([
            ('partner_id', 'child_of', partner.id),
            ('review_state', '=', 'approved'),
        ])
        if not certificates:
            return None
        valid = certificates.filtered(lambda c: c.state != 'expired')
        return {
            'code': 'certificate_compliance',
            'label': _('Certificates in date (%(ok)s of %(all)s)') % {'ok': len(valid), 'all': len(certificates)},
            'value': len(valid) / len(certificates) * 100.0,
            'weight': 10.0,
        }
