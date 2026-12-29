# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
"""Food safety incidents.

An incident is a serious event that could make food unsafe: a foreign body or allergen in
product, a CCP failure that reached product, pests in a production area, a contaminated water
result, a consumer illness, a regulator notice. It is handled end to end in one record:

reported -> under investigation -> contained -> (withdrawal / recall) -> closed

Reporting an incident pops up a warning, with a beep, for every other user of the company.
Starting the investigation opens the NCR with its CAPA. Affected lots are held, traced to the customers who received them,
and given a disposition. The incident closes only once the CAPA is closed, every lot has a
disposition and the recall is complete.
"""
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

from .fp_prework import _default_plant

SEVERITY = [('minor', 'Minor'), ('major', 'Major'), ('critical', 'Critical')]
SEVERITY_RANK = {'minor': 1, 'major': 2, 'critical': 3}


class FpIncident(models.Model):
    _name = 'fp.incident'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'fp.production.place.mixin']
    _description = 'Food Safety Incident'
    _order = 'discovered_on desc, id desc'
    _check_company_auto = True

    name = fields.Char(copy=False, readonly=True, default='New')
    title = fields.Char(required=True, tracking=True)
    discovered_on = fields.Datetime(required=True, default=fields.Datetime.now, tracking=True,
                                    help="When the incident was found. Notification deadlines count from here.")
    reported_by = fields.Many2one('res.users', required=True, default=lambda self: self.env.user, readonly=True)
    plant_id = fields.Many2one('stock.warehouse', string='Plant', required=True, check_company=True,
                               default=lambda self: _default_plant(self))
    area = fields.Char(string='Exact place', help="Room, machine or spot where it happened.")
    source = fields.Selection(
        [('complaint', 'Customer complaint'), ('ccp', 'CCP deviation'), ('foreign_body', 'Foreign body'),
         ('pest', 'Pest activity'), ('water', 'Water test'), ('prework', 'Hygiene inspection'),
         ('visit', 'Visitor / Contractor'),
         ('internal', 'Internal finding'), ('regulator', 'Regulator / authority'), ('other', 'Other')],
        required=True, default='internal', tracking=True)
    visit_incident_type = fields.Selection(
        [('hygiene_violation', 'Hygiene violation'),
         ('unauthorized_access', 'Unauthorized area access'),
         ('ppe_non_compliance', 'PPE non-compliance'),
         ('safety_incident', 'Safety incident'),
         ('contamination_risk', 'Contamination risk'),
         ('other', 'Other')],
        string='Visitor incident type', tracking=True,
        help="Category of visitor or contractor non-compliance.")
    source_model = fields.Char(readonly=True, copy=False)
    source_res_id = fields.Many2oneReference(model_field='source_model', readonly=True, copy=False)
    source_name = fields.Char(string='Raised from', readonly=True, copy=False)
    category = fields.Selection(
        [('physical', 'Physical (foreign body)'), ('chemical', 'Chemical'), ('biological', 'Biological (pathogen)'),
         ('allergen', 'Allergen'), ('labelling', 'Labelling / mislabel'), ('other', 'Other')],
        tracking=True)
    severity = fields.Selection(SEVERITY, tracking=True)
    consumer_risk = fields.Selection(
        [('none', 'No product reached consumers'), ('possible', 'Possible'), ('confirmed', 'Confirmed illness or injury')],
        tracking=True)
    description = fields.Text(required=True)
    immediate_action = fields.Text(help="What was done straight away, for example line stopped.")
    lead_id = fields.Many2one('res.users', string='Incident lead', tracking=True,
                              domain=lambda self: [('all_group_ids', 'in', self.env.ref(
                                  'fp_safety.group_fp_incident_manager').id)])
    team_ids = fields.Many2many('res.users', string='Team')
    state = fields.Selection(
        [('reported', 'Reported'), ('investigating', 'Under Investigation'), ('contained', 'Contained'),
         ('recall', 'Recall in Progress'), ('closed', 'Closed'), ('cancelled', 'Cancelled')],
        default='reported', required=True, readonly=True, copy=False, tracking=True, index=True)
    lot_ids = fields.One2many('fp.incident.lot', 'incident_id', string='Affected lots')
    product_ids = fields.Many2many('product.product', compute='_compute_product_ids', string='Products')
    lot_count = fields.Integer(compute='_compute_lot_stats')
    held_count = fields.Integer(compute='_compute_lot_stats')
    delivered_qty = fields.Float(compute='_compute_lot_stats', digits='Product Unit')
    ncr_id = fields.Many2one('fp.ncr', string='NCR', readonly=True, copy=False, ondelete='set null')
    capa_id = fields.Many2one('fp.capa', string='CAPA', compute='_compute_capa_state')
    capa_state = fields.Char(string='CAPA status', compute='_compute_capa_state')
    market_action = fields.Selection(
        [('none', 'No market action'), ('withdrawal', 'Stock withdrawal (trade)'), ('recall', 'Public recall')],
        default='none', required=True, tracking=True)
    recall_line_ids = fields.One2many('fp.incident.recall.line', 'incident_id', string='Customers')
    recall_approved_by = fields.Many2one('res.users', readonly=True, copy=False)
    recall_approved_on = fields.Datetime(readonly=True, copy=False)
    recall_effectiveness = fields.Float(compute='_compute_recall_stats', string='Recovered %')
    recall_confirmed_count = fields.Integer(compute='_compute_recall_stats')
    log_ids = fields.One2many('fp.incident.log', 'incident_id', string='Timeline')
    root_cause = fields.Text(tracking=True)
    lessons_learned = fields.Text()
    closed_by = fields.Many2one('res.users', readonly=True, copy=False)
    closed_on = fields.Datetime(readonly=True, copy=False)
    cancel_reason = fields.Char(copy=False)
    company_id = fields.Many2one('res.company', required=True, index=True, default=lambda self: self.env.company)

    @api.depends('lot_ids.product_id')
    def _compute_product_ids(self):
        for incident in self:
            incident.product_ids = incident.lot_ids.product_id

    @api.depends('lot_ids.hold_id.state', 'lot_ids.delivered_qty')
    def _compute_lot_stats(self):
        for incident in self:
            incident.lot_count = len(incident.lot_ids)
            incident.held_count = len(incident.lot_ids.filtered(lambda l: l.hold_id.state == 'open'))
            incident.delivered_qty = sum(incident.lot_ids.mapped('delivered_qty'))

    @api.depends('ncr_id')
    def _compute_capa_state(self):
        for incident in self:
            capas = self.env['fp.capa'].sudo().search([('ncr_id', '=', incident.ncr_id.id)]) if incident.ncr_id else []
            states = dict(self.env['fp.capa']._fields['state'].selection)
            open_capas = capas.filtered(lambda c: c.state != 'cancel') if capas else capas
            incident.capa_id = (open_capas or capas)[:1] if capas else False
            incident.capa_state = ', '.join(states.get(c.state, c.state) for c in capas) if capas else False

    @api.depends('recall_line_ids.delivered_qty', 'recall_line_ids.returned_qty', 'recall_line_ids.confirmed')
    def _compute_recall_stats(self):
        for incident in self:
            delivered = sum(incident.recall_line_ids.mapped('delivered_qty'))
            returned = sum(incident.recall_line_ids.mapped('returned_qty'))
            incident.recall_effectiveness = 100.0 * returned / delivered if delivered else 0.0
            incident.recall_confirmed_count = len(incident.recall_line_ids.filtered('confirmed'))

    # ----- life cycle ----------------------------------------------------

    @api.constrains('source_model', 'source_res_id', 'discovered_on')
    def _check_visit_source(self):
        future_limit = fields.Datetime.now() + timedelta(minutes=5)
        for incident in self:
            if incident.source_model != 'fp.visit' or not incident.source_res_id:
                continue
            visit = self.env['fp.visit'].sudo().browse(incident.source_res_id).exists()
            if not visit:
                raise ValidationError(self.env._("The linked visit does not exist."))
            if not visit.checkin_time:
                raise ValidationError(self.env._(
                    "An incident can only be reported for a visit that has checked in (%s).", visit.name))
            if incident.discovered_on and incident.discovered_on > future_limit:
                raise ValidationError(self.env._("Incident time cannot be in the future."))
            if incident.discovered_on and incident.discovered_on < visit.checkin_time:
                raise ValidationError(self.env._(
                    "Incident time cannot be before check-in time (%s).", visit.checkin_time))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', 'New') in ('New', False):
                vals['name'] = self.env['ir.sequence'].next_by_code('fp.incident') or 'New'
        incidents = super().create(vals_list)
        for incident in incidents:
            incident._fp_log('note', self.env._("Incident reported."))
            managers = self.env.ref('fp_safety.group_fp_incident_manager').all_user_ids
            if managers:
                incident.message_subscribe(partner_ids=managers.partner_id.ids)
            if incident.source_model == 'fp.visit' and incident.source_res_id:
                visit = self.env['fp.visit'].sudo().browse(incident.source_res_id).exists()
                if visit and visit.state == 'checked_in':
                    visit.with_context(fp_visit_internal=True).write({'state': 'incident_reported'})
            incident._fp_broadcast()
        return incidents

    def _fp_broadcast(self):
        """Pop up a warning, with a beep, in the browser of every other active internal user of
        the company. Users allowed to open incidents get an Open button."""
        self.ensure_one()
        users = self.env['res.users'].sudo().search([
            ('share', '=', False), ('company_ids', 'in', self.company_id.id), ('id', '!=', self.env.uid)])
        severity = dict(self._fields['severity'].selection).get(self.severity) if self.severity else False
        message = self.env._("%(name)s: %(title)s at %(plant)s%(area)s. Reported by %(user)s.",
                             name=self.name, title=self.title, plant=self.plant_id.name,
                             area=' (%s)' % self.area if self.area else '', user=self.reported_by.name)
        for user in users:
            user.partner_id._bus_send('fp_incident_reported', {
                'id': self.id,
                'title': self.env._("Food safety incident reported") + (' - %s' % severity if severity else ''),
                'message': message,
                'critical': self.severity == 'critical',
                'can_open': user.has_group('fp_safety.group_fp_incident_manager')
                or user.has_group('fp_base.group_fp_manager'),
            })

    def write(self, vals):
        if not self.env.context.get('fp_incident_internal'):
            if not self._fp_is_manager() and self.filtered(lambda i: i.state != 'reported') \
                    and set(vals) - {'message_follower_ids', 'activity_ids'}:
                raise UserError(self.env._("Once the investigation has started, only an Incident Manager can "
                                           "change the incident."))
            if self.filtered(lambda i: i.state in ('closed', 'cancelled')) and set(vals) - {
                    'lessons_learned', 'message_follower_ids', 'activity_ids'}:
                raise UserError(self.env._("A closed incident cannot be changed."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_only_reported(self):
        if self.filtered(lambda i: i.state not in ('reported', 'cancelled')):
            raise UserError(self.env._("Only a reported or cancelled incident can be deleted."))

    # ----- helpers -------------------------------------------------------

    def _fp_log(self, kind, text):
        self.env['fp.incident.log'].sudo().create(
            [{'incident_id': incident.id, 'kind': kind, 'text': text} for incident in self])

    def _fp_set_state(self, state, text):
        self.with_context(fp_incident_internal=True).write({'state': state})
        self._fp_log('decision', text)

    def _fp_is_manager(self):
        return self.env.su or self.env.user.has_group('fp_safety.group_fp_incident_manager')

    def _fp_check_manager(self):
        if not self._fp_is_manager():
            raise UserError(self.env._("Only an Incident Manager can do this."))

    # ----- actions -------------------------------------------------------

    def action_start_investigation(self):
        self._fp_check_manager()
        for incident in self.filtered(lambda i: i.state == 'reported'):
            if not (incident.category and incident.severity):
                raise UserError(self.env._("Set the category and the severity before starting the investigation."))
            vals = {'lead_id': incident.lead_id.id or self.env.user.id}
            incident.with_context(fp_incident_internal=True).write(vals)
            incident._fp_set_state('investigating', self.env._("Investigation started by %s.", self.env.user.name))
            if incident.severity == 'critical':
                self.env['fp.alert'].notify(
                    'incident_critical', incident, plant=incident.plant_id,
                    body=self.env._("Critical food safety incident %(name)s: %(title)s",
                                    name=incident.name, title=incident.title))
        return True

    def action_hold_lots(self):
        self._fp_check_manager()
        for incident in self:
            lines = incident.lot_ids.filtered(lambda l: l.lot_id and not (l.hold_id and l.hold_id.state == 'open')
                                              and not l.disposition)
            # the suspected source lot first, so the NCR is raised on it
            for line in lines.sorted(lambda l: (bool(l.derived_from_id), l.id)):
                line.hold_id = incident._fp_hold_lot(line.lot_id)
            if lines:
                incident._fp_log('containment', self.env._(
                    "Lots put on hold: %s.", ', '.join(lines.lot_id.mapped('name'))))
        return True

    def _fp_hold_lot(self, lot):
        """Hold one lot with the incident hold reason. The first hold opens the incident's
        NCR when the reason says so (Configuration > Hold Reasons > Creates an NCR), carrying
        the lot and its product; the other lots' holds share that NCR."""
        self.ensure_one()
        reason = self.env['fp.hold.reason'].sudo().search([('code', '=', 'food_safety_incident')], limit=1)
        if not reason:
            raise UserError(self.env._("The hold reason 'food_safety_incident' is missing."))
        hold = self.env['fp.hold'].sudo().create({
            'reason_id': reason.id,
            'reason_note': self.env._("Incident %(name)s: %(title)s", name=self.name, title=self.title),
            'source_module': 'fp_safety',
            'lot_id': lot.id,
            'company_id': lot.company_id.id or self.company_id.id,
            'plant_id': self.plant_id.id,
            'release_rule': reason.release_rule,
            'ncr_id': self.ncr_id.id,  # set: no second NCR
        })
        if hold.ncr_id and not self.ncr_id:
            ncr = hold.ncr_id
            ncr.write({
                'description': '%s: %s' % (self.title, self.description),
                'severity': self.severity or 'major',
                'source_model': self._name, 'source_res_id': self.id,
            })
            if not ncr.sudo().capa_ids:
                ncr._fp_open_capa(
                    self.immediate_action or self.env._("Find the root cause of the incident, correct it and "
                                                        "prevent it from happening again."),
                    responsible=self.lead_id or self.env.user)
            self.with_context(fp_incident_internal=True).write({'ncr_id': ncr.id})
            self._fp_log('decision', self.env._(
                "%(ncr)s raised from hold %(hold)s on lot %(lot)s.", ncr=ncr.name, hold=hold.name, lot=lot.name))
        return hold

    def action_trace(self):
        """Fill in stock and deliveries of the affected lots, add the finished lots they went
        into, and build the customer list for a withdrawal or recall."""
        self._fp_check_manager()
        MoveLine = self.env['stock.move.line'].sudo()
        for incident in self:
            # lots made from an affected lot are affected too
            todo = incident.lot_ids.lot_id
            seen = self.env['stock.lot']
            while todo:
                lot = todo[0]
                todo -= lot
                seen |= lot
                consumed = MoveLine.search([('lot_id', '=', lot.id), ('state', '=', 'done')])
                for produced in consumed.produce_line_ids.lot_id - seen - incident.lot_ids.lot_id:
                    self.env['fp.incident.lot'].create({
                        'incident_id': incident.id, 'lot_id': produced.id, 'derived_from_id': lot.id})
                    todo |= produced
            for line in incident.lot_ids:
                line._fp_refresh_quantities()
            # customers who received the lots
            deliveries = MoveLine.search([
                ('lot_id', 'in', incident.lot_ids.lot_id.ids), ('state', '=', 'done'),
                ('location_dest_id.usage', '=', 'customer')])
            existing = {(r.partner_id.id, r.lot_id.id): r for r in incident.recall_line_ids}
            totals = {}
            for move_line in deliveries:
                partner = (move_line.picking_id.partner_id or move_line.move_id.partner_id).commercial_partner_id
                key = (partner.id, move_line.lot_id.id)
                totals.setdefault(key, [0.0, move_line.picking_id])
                totals[key][0] += move_line.product_uom_id._compute_quantity(
                    move_line.quantity, move_line.product_id.uom_id)
            anonymous = sum(qty for (partner_id, __), (qty, __) in totals.items() if not partner_id)
            for (partner_id, lot_id), (qty, picking) in totals.items():
                if not partner_id:
                    continue  # delivery without a customer (e.g. walk-in sale): logged below
                if (partner_id, lot_id) in existing:
                    existing[(partner_id, lot_id)].delivered_qty = qty
                else:
                    self.env['fp.incident.recall.line'].create({
                        'incident_id': incident.id, 'partner_id': partner_id or False, 'lot_id': lot_id,
                        'delivered_qty': qty, 'picking_id': picking.id})
            incident._fp_log('containment', self.env._(
                "Trace run: %(lots)s lot(s), %(customers)s customer delivery line(s).",
                lots=len(incident.lot_ids), customers=len(incident.recall_line_ids)))
            if anonymous:
                incident._fp_log('containment', self.env._(
                    "%s delivered without a customer name (walk-in sales): these cannot be contacted.", anonymous))
        return True

    def action_mark_contained(self):
        self._fp_check_manager()
        for incident in self.filtered(lambda i: i.state == 'investigating'):
            loose = incident.lot_ids.filtered(lambda l: l.in_stock_qty > 0 and not l.disposition
                                              and not (l.hold_id and l.hold_id.state == 'open'))
            if loose:
                raise UserError(self.env._(
                    "These lots are still in stock and not on hold: %s. Hold them first.",
                    ', '.join(loose.lot_id.mapped('name'))))
            incident._fp_set_state('contained', self.env._("Incident contained."))
        return True

    def action_start_recall(self):
        """Start the withdrawal or recall. A Food Processing Manager approves it."""
        if not (self.env.su or self.env.user.has_group('fp_base.group_fp_manager')):
            raise UserError(self.env._("A Food Processing Manager must approve a withdrawal or recall."))
        for incident in self.filtered(lambda i: i.state in ('investigating', 'contained')):
            if incident.market_action == 'none':
                raise UserError(self.env._("Choose the market action (withdrawal or recall) first."))
            if not incident.recall_line_ids:
                raise UserError(self.env._("No customer received the affected lots. Run the trace first, or "
                                           "add the customers by hand."))
            incident.with_context(fp_incident_internal=True).write({
                'recall_approved_by': self.env.user.id, 'recall_approved_on': fields.Datetime.now()})
            label = dict(self._fields['market_action'].selection)[incident.market_action]
            incident._fp_set_state('recall', self.env._("%(action)s approved by %(user)s.",
                                                        action=label, user=self.env.user.name))
            self.env['fp.alert'].notify(
                'incident_recall', incident, plant=incident.plant_id,
                body=self.env._("%(action)s started for %(name)s: %(title)s",
                                action=label, name=incident.name, title=incident.title))
        return True

    def _fp_close_blockers(self):
        self.ensure_one()
        blockers = []
        if not self.root_cause:
            blockers.append(self.env._("Record the root cause."))
        if self.ncr_id:
            open_capas = self.env['fp.capa'].sudo().search(
                [('ncr_id', '=', self.ncr_id.id), ('state', 'not in', ('closed', 'cancel'))])
            if open_capas:
                blockers.append(self.env._("Close the CAPA %s.", ', '.join(open_capas.mapped('display_name'))))
        no_disposition = self.lot_ids.filtered(lambda l: not l.disposition)
        if no_disposition:
            blockers.append(self.env._("Set the disposition of lots %s.",
                                       ', '.join(no_disposition.lot_id.mapped('name'))))
        if self.market_action != 'none':
            unconfirmed = self.recall_line_ids.filtered(lambda r: not r.confirmed)
            if unconfirmed:
                blockers.append(self.env._("%s customer(s) have not confirmed the recall.", len(unconfirmed)))
        if not self.lessons_learned:
            blockers.append(self.env._("Record the lessons learned."))
        return blockers

    def action_close(self):
        self._fp_check_manager()
        for incident in self.filtered(lambda i: i.state in ('investigating', 'contained', 'recall')):
            blockers = incident._fp_close_blockers()
            if blockers:
                raise UserError(self.env._("%(name)s cannot be closed yet:\n- %(items)s",
                                           name=incident.name, items='\n- '.join(blockers)))
            for line in incident.lot_ids.filtered(lambda l: l.hold_id.state == 'open'):
                decision = 'reject' if line.disposition == 'destroy' else 'release'
                line.hold_id.sudo().action_close(decision, self.env._(
                    "Incident %(name)s closed: %(disposition)s.", name=incident.name,
                    disposition=dict(line._fields['disposition'].selection)[line.disposition]))
            incident.with_context(fp_incident_internal=True).write(
                {'closed_by': self.env.user.id, 'closed_on': fields.Datetime.now()})
            incident._fp_set_state('closed', self.env._("Incident closed by %s.", self.env.user.name))
            incident.activity_unlink(['mail.mail_activity_data_todo'])
        return True

    def action_cancel(self):
        self._fp_check_manager()
        for incident in self.filtered(lambda i: i.state not in ('closed', 'cancelled')):
            if not incident.cancel_reason:
                raise UserError(self.env._("Give the reason for cancelling (for example: false alarm)."))
            incident._fp_set_state('cancelled', self.env._("Cancelled: %s", incident.cancel_reason))
            incident.activity_unlink(['mail.mail_activity_data_todo'])
        return True

    def action_reopen(self):
        self._fp_check_manager()
        self.filtered(lambda i: i.state == 'cancelled')._fp_set_state('reported', self.env._("Reopened."))
        return True

    def action_open_source(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': self.source_model, 'res_id': self.source_res_id,
                'view_mode': 'form', 'target': 'current'}

    def action_print(self):
        return self.env.ref('fp_safety.action_report_fp_incident').report_action(self)

    def action_print_recall(self):
        return self.env.ref('fp_safety.action_report_fp_incident_recall').report_action(self)


class FpIncidentLot(models.Model):
    _name = 'fp.incident.lot'
    _description = 'Incident Affected Lot'
    _order = 'id'

    incident_id = fields.Many2one('fp.incident', required=True, index=True, ondelete='cascade')
    lot_id = fields.Many2one('stock.lot', string='Lot', required=True, index=True)
    product_id = fields.Many2one(related='lot_id.product_id', store=True)
    uom_id = fields.Many2one(related='product_id.uom_id')
    derived_from_id = fields.Many2one('stock.lot', string='Made from', readonly=True,
                                      help="Affected lot this one was made from (found by the trace).")
    in_stock_qty = fields.Float(string='In stock', digits='Product Unit', readonly=True)
    delivered_qty = fields.Float(string='Delivered', digits='Product Unit', readonly=True)
    hold_id = fields.Many2one('fp.hold', string='Hold', readonly=True, ondelete='set null')
    hold_state = fields.Selection(related='hold_id.state', string='Hold status')
    disposition = fields.Selection(
        [('release', 'Release'), ('rework', 'Rework'), ('destroy', 'Destroy')],
        help="What happens to the lot. Applied to its hold when the incident closes.")
    note = fields.Char()
    company_id = fields.Many2one(related='incident_id.company_id', store=True, index=True)

    _incident_lot_uniq = models.Constraint('unique(incident_id, lot_id)', "A lot is listed once per incident.")

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        lines._fp_refresh_quantities()
        return lines

    def _fp_refresh_quantities(self):
        Quant = self.env['stock.quant'].sudo()
        MoveLine = self.env['stock.move.line'].sudo()
        for line in self:
            quants = Quant.search([('lot_id', '=', line.lot_id.id), ('location_id.usage', '=', 'internal')])
            delivered = MoveLine.search([('lot_id', '=', line.lot_id.id), ('state', '=', 'done'),
                                         ('location_dest_id.usage', '=', 'customer')])
            returned = MoveLine.search([('lot_id', '=', line.lot_id.id), ('state', '=', 'done'),
                                        ('location_id.usage', '=', 'customer')])
            line.sudo().write({
                'in_stock_qty': sum(quants.mapped('quantity')),
                'delivered_qty': sum(delivered.mapped('quantity')) - sum(returned.mapped('quantity')),
            })


class FpIncidentRecallLine(models.Model):
    _name = 'fp.incident.recall.line'
    _description = 'Incident Recall Customer'
    _order = 'partner_id, id'

    incident_id = fields.Many2one('fp.incident', required=True, index=True, ondelete='cascade')
    partner_id = fields.Many2one('res.partner', string='Customer', required=True)
    lot_id = fields.Many2one('stock.lot', string='Lot')
    product_id = fields.Many2one(related='lot_id.product_id')
    picking_id = fields.Many2one('stock.picking', string='Delivery', readonly=True)
    delivered_qty = fields.Float(digits='Product Unit')
    contacted_on = fields.Datetime()
    confirmed = fields.Boolean(help="The customer confirmed they received the recall and acted on it.")
    confirmed_on = fields.Datetime(readonly=True)
    returned_qty = fields.Float(string='Returned / destroyed', digits='Product Unit')
    note = fields.Char()
    company_id = fields.Many2one(related='incident_id.company_id', store=True, index=True)

    def write(self, vals):
        if vals.get('confirmed') and 'confirmed_on' not in vals:
            vals['confirmed_on'] = fields.Datetime.now()
        if 'confirmed' in vals and not vals['confirmed']:
            vals['confirmed_on'] = False
        return super().write(vals)

    def action_mark_contacted(self):
        self.filtered(lambda r: not r.contacted_on).contacted_on = fields.Datetime.now()
        return True


class FpIncidentLog(models.Model):
    _name = 'fp.incident.log'
    _description = 'Incident Timeline Entry'
    _order = 'date desc, id desc'

    incident_id = fields.Many2one('fp.incident', required=True, index=True, ondelete='cascade')
    date = fields.Datetime(required=True, default=fields.Datetime.now)
    user_id = fields.Many2one('res.users', required=True, default=lambda self: self.env.user)
    kind = fields.Selection(
        [('note', 'Note'), ('decision', 'Decision'), ('containment', 'Containment'), ('call', 'Call / contact'),
         ('test', 'Test result')], required=True, default='note')
    text = fields.Text(required=True)
    company_id = fields.Many2one(related='incident_id.company_id', store=True, index=True)


class FpIncidentSourceMixin(models.AbstractModel):
    """Raise Incident from another record (complaint, CCP deviation, register finding...)."""
    _name = 'fp.incident.source.mixin'
    _description = 'Food Safety Incident Source'

    fp_incident_count = fields.Integer(compute='_compute_fp_incident_count', string='Incidents')

    _fp_incident_source = 'other'

    def _compute_fp_incident_count(self):
        Incident = self.env['fp.incident'].sudo()
        for record in self:
            record.fp_incident_count = Incident.search_count(
                [('source_model', '=', record._name), ('source_res_id', '=', record.id)]) if record.id else 0

    def _fp_incident_values(self):
        self.ensure_one()
        plant = getattr(self, 'plant_id', False)
        values = {
            'title': self.display_name,
            'description': self.display_name,
            'source': self._fp_incident_source,
            'plant_id': plant.id if plant else _default_plant(self).id,
        }
        # a source record on a work center or area places the incident there
        for fname in ('production_line_id', 'line_id', 'production_area_id', 'area_id'):
            place = self[fname] if fname in self._fields else None
            if place and place._name in ('mrp.workcenter', 'fp.production.area'):
                values = {**values, **self.env['fp.incident']._fp_place_values(
                    line=place if place._name == 'mrp.workcenter' else None,
                    area=place if place._name == 'fp.production.area' else None)}
                break
        return values

    def _fp_incident_lot(self):
        return getattr(self, 'lot_id', self.env['stock.lot'])

    def action_raise_incident(self):
        self.ensure_one()
        values = self._fp_incident_values()
        values.update(source_model=self._name, source_res_id=self.id, source_name=self.display_name)
        lot = self._fp_incident_lot()
        if lot:
            values['lot_ids'] = [fields.Command.create({'lot_id': lot.id})]
        incident = self.env['fp.incident'].create(values)
        return {'type': 'ir.actions.act_window', 'res_model': 'fp.incident', 'res_id': incident.id,
                'view_mode': 'form', 'target': 'current'}

    def action_view_incidents(self):
        self.ensure_one()
        incidents = self.env['fp.incident'].search([('source_model', '=', self._name), ('source_res_id', '=', self.id)])
        action = self.env['ir.actions.act_window']._for_xml_id('fp_safety.fp_incident_action')
        if len(incidents) == 1:
            action.update(view_mode='form', views=[(False, 'form')], res_id=incidents.id)
        else:
            action['domain'] = [('id', 'in', incidents.ids)]
        return action


class FpComplaint(models.Model):
    _name = 'fp.complaint'
    _inherit = ['fp.complaint', 'fp.incident.source.mixin']
    _fp_incident_source = 'complaint'

    def _fp_incident_values(self):
        values = super()._fp_incident_values()
        values.update(title=self.env._("Complaint %(name)s from %(customer)s", name=self.name,
                                       customer=self.partner_id.name),
                      description=self.description, severity=self.severity
                      if self.severity in ('minor', 'major', 'critical') else False)
        return values


class FpCcpLog(models.Model):
    _name = 'fp.ccp.log'
    _inherit = ['fp.ccp.log', 'fp.incident.source.mixin']
    _fp_incident_source = 'ccp'

    def _fp_incident_values(self):
        values = super()._fp_incident_values()
        values.update(title=self.env._("CCP deviation %s", self.display_name),
                      description=self.deviation_reason or self.display_name, category='biological')
        return values


class FpForeignBody(models.Model):
    _name = 'fp.foreign.body'
    _inherit = ['fp.foreign.body', 'fp.incident.source.mixin']
    _fp_incident_source = 'foreign_body'

    def _fp_incident_values(self):
        values = super()._fp_incident_values()
        values.update(title=self.env._("Foreign body %s", self.display_name), category='physical',
                      area=self.found_where, description=self.note or self.found_where)
        return values


class FpPestRecord(models.Model):
    _name = 'fp.pest.record'
    _inherit = ['fp.pest.record', 'fp.incident.source.mixin']
    _fp_incident_source = 'pest'

    def _fp_incident_values(self):
        values = super()._fp_incident_values()
        values.update(title=self.env._("Pest activity %s", self.display_name), category='biological',
                      area=self.area, description=self.action_taken or self.note or self.display_name)
        return values


class FpPreworkInspection(models.Model):
    _name = 'fp.prework.inspection'
    _inherit = ['fp.prework.inspection', 'fp.incident.source.mixin']
    _fp_incident_source = 'prework'

    def _fp_incident_values(self):
        values = super()._fp_incident_values()
        issues = self.line_ids.filtered(lambda l: l.finding != 'compliant')
        values.update(
            title=self.env._("Hygiene inspection %s", self.name), category='biological', area=self.area,
            production_area_id=self.production_area_id.id, production_line_id=self.production_line_id.id,
            description=self.env._("Workers with issues: %s", ', '.join(issues.employee_id.mapped('name')))
            if issues else self.name)
        return values
