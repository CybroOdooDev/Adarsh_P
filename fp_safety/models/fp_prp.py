# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import UserError


def _default_plant(model):
    return model.env['stock.warehouse'].search([('company_id', '=', model.env.company.id)], limit=1)


class FpPrpMixin(models.AbstractModel):
    """Common part of the prerequisite registers (pest control, water tests, foreign bodies).

    A register entry is written, then signed. A signed entry is a record: only its note can
    be added to. A finding (high pest activity, a water result out of limit, a foreign body)
    opens an NCR with a corrective action, and holds the lot when one is concerned."""

    _name = 'fp.prp.mixin'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'fp.audit.mixin']
    _description = 'Prerequisite Register Entry'
    _order = 'date desc, id desc'
    _check_company_auto = True
    _fp_audit_state_field = 'state'
    _fp_sequence = None
    _fp_finding_label = ''

    name = fields.Char(copy=False, readonly=True, default='New')
    date = fields.Datetime(required=True, default=fields.Datetime.now, index=True, copy=False)
    plant_id = fields.Many2one(
        'stock.warehouse', string='Plant', required=True, index=True, check_company=True,
        default=lambda self: _default_plant(self))
    company_id = fields.Many2one('res.company', required=True, index=True, default=lambda self: self.env.company)
    state = fields.Selection(
        [('draft', 'Draft'), ('signed', 'Signed')], default='draft', required=True, readonly=True,
        copy=False, tracking=True, index=True)
    signed_by = fields.Many2one('res.users', readonly=True, copy=False)
    signed_date = fields.Datetime(readonly=True, copy=False)
    ncr_id = fields.Many2one('fp.ncr', string='NCR', readonly=True, copy=False, ondelete='set null')
    hold_id = fields.Many2one('fp.hold', string='Hold', readonly=True, copy=False, ondelete='set null')
    note = fields.Text()

    # ----- hooks of the register ----------------------------------------

    def _fp_is_finding(self):
        return False

    def _fp_finding_note(self):
        return self.env._("%s recorded.", self._description)

    def _fp_hold_reason(self):
        """Code of the hold reason to raise, or None when the finding needs no hold."""
        return None

    def _fp_chosen_reason(self):
        """The hold reason of the record: the one it carries, or the one its code names. Its Creates an NCR
        and Creates a CAPA settings decide what opens; a record without one opens both."""
        code = self._fp_hold_reason()
        return self.env['fp.hold.reason'].search([('code', '=', code)], limit=1) if code else self.env['fp.hold.reason']

    def _fp_lot(self):
        return self.env['stock.lot']

    def _fp_severity(self):
        return 'major'

    def _fp_alert_code(self):
        return None

    def _fp_action_text(self):
        return self.env._("Find the cause, correct it and record what was done.")

    # ----- life cycle ----------------------------------------------------

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', 'New') in ('New', False) and self._fp_sequence:
                vals['name'] = self.env['ir.sequence'].next_by_code(self._fp_sequence) or 'New'
        records = super().create(vals_list)
        for record in records.filtered(
                lambda rec: not self.env.context.get('fp_skip_finding') and rec._fp_is_finding()):
            record._fp_raise_finding()
        return records

    def write(self, vals):
        if not self.env.context.get('fp_prp_internal') and set(vals) - {'note'}:
            if self.filtered(lambda rec: rec.state == 'signed'):
                raise UserError(self.env._(
                    "A signed entry is a record and cannot be changed. Add a note, or enter a new entry."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_signed(self):
        if self.filtered(lambda rec: rec.state == 'signed'):
            raise UserError(self.env._("A signed entry cannot be deleted."))

    def action_sign(self):
        for record in self.filtered(lambda rec: rec.state == 'draft'):
            record.with_context(fp_prp_internal=True).write({
                'state': 'signed', 'signed_by': self.env.user.id, 'signed_date': fields.Datetime.now()})
        return True

    # ----- finding -------------------------------------------------------

    def _fp_raise_finding(self):
        """Hold the lot when asked, open the NCR with its CAPA and alert."""
        self.ensure_one()
        note = self._fp_finding_note()
        reason_code = self._fp_hold_reason()
        hold, ncr = self.env['fp.hold'], self.env['fp.ncr']
        chosen = self._fp_chosen_reason()
        open_ncr = chosen.creates_ncr if chosen else True
        open_capa = open_ncr and (chosen.creates_capa if chosen else True)
        if reason_code:
            lot = self._fp_lot()
            hold = self.env['fp.hold'].create_hold(
                lot=lot or None, reason_code=reason_code, source_module='fp_safety', note=note,
                plant=self.plant_id, target=None if lot else self)
            ncr = hold.ncr_id
        if not ncr and open_ncr:
            ncr = self.env['fp.ncr'].sudo().create({
                'description': note, 'source': 'fp_safety', 'severity': self._fp_severity(),
                'plant_id': self.plant_id.id, 'company_id': self.company_id.id,
            })
        if ncr:
            ncr.sudo().write({
                'source_model': self._name, 'source_res_id': self.id, 'severity': self._fp_severity()})
            if hold and not ncr.hold_id:
                ncr.sudo().hold_id = hold
                hold.sudo().ncr_id = ncr
            if open_capa and not ncr.capa_ids:
                ncr._fp_open_capa(self._fp_action_text())
        self.with_context(fp_prp_internal=True).write({'hold_id': hold.id, 'ncr_id': ncr.id})
        code = self._fp_alert_code()
        if code:
            self.env['fp.alert'].notify(code, self, plant=self.plant_id, body=note)


class FpPestDevice(models.Model):
    """A trap, bait station, fly killer or pheromone monitor and where it hangs."""

    _name = 'fp.pest.device'
    _inherit = ['fp.audit.mixin']
    _description = 'Pest Control Device'
    _order = 'plant_id, name'
    _check_company_auto = True
    _fp_audit_fields = ('name', 'plant_id', 'area', 'device_type', 'active')

    name = fields.Char(string='Device', required=True, help="Number or label on the device, for example RS-12.")
    device_type = fields.Selection(
        [('rodent', 'Rodent trap or bait station'), ('insect_light', 'Insect light trap'),
         ('pheromone', 'Pheromone monitor'), ('bird', 'Bird control'), ('other', 'Other')],
        string='Type', required=True, default='rodent')
    plant_id = fields.Many2one(
        'stock.warehouse', string='Plant', required=True, index=True, check_company=True,
        default=lambda self: _default_plant(self))
    area = fields.Char(help="Where the device is, for example dock door 2 or dry store.")
    active = fields.Boolean(default=True)
    company_id = fields.Many2one('res.company', required=True, index=True, default=lambda self: self.env.company)


class FpPestRecord(models.Model):
    """One pest control visit or device check, with what was found and done."""

    _name = 'fp.pest.record'
    _inherit = ['fp.prp.mixin']
    _description = 'Pest Control Record'
    _fp_audit_fields = ('activity', 'pest_type', 'device_id', 'action_taken')
    _fp_sequence = 'fp.pest.record'

    device_id = fields.Many2one(
        'fp.pest.device', string='Device', index='btree_not_null', check_company=True,
        domain="[('plant_id', '=', plant_id)]")
    area = fields.Char(help="Where it was found. Taken from the device when one is chosen.")
    pest_type = fields.Selection(
        [('none', 'None found'), ('rodent', 'Rodent'), ('insect', 'Insect'), ('bird', 'Bird'), ('other', 'Other')],
        string='Pest', required=True, default='none')
    activity = fields.Selection(
        [('none', 'None'), ('low', 'Low'), ('high', 'High')], string='Activity', required=True,
        default='none', tracking=True)
    action_taken = fields.Text(help="Bait replaced, proofing done, treatment applied.")
    contractor = fields.Char(string='Pest control contractor')
    inspector_id = fields.Many2one('res.users', string='Checked by', default=lambda self: self.env.user)

    @api.onchange('device_id')
    def _onchange_device_id(self):
        if self.device_id:
            self.area = self.device_id.area

    @api.constrains('pest_type', 'activity')
    def _check_pest_activity(self):
        for rec in self:
            if rec.pest_type == 'none' and rec.activity != 'none':
                raise UserError(self.env._("Choose the pest found, or set the activity to None."))

    def _fp_is_finding(self):
        return self.activity == 'high'

    def _fp_finding_note(self):
        return self.env._(
            "High %(pest)s activity found at %(where)s (%(name)s).",
            pest=dict(self._fields['pest_type'].selection).get(self.pest_type, ''),
            where=self.area or self.device_id.name or self.plant_id.name, name=self.name)

    def _fp_alert_code(self):
        return 'prp_pest_activity'

    def _fp_action_text(self):
        return self.env._("Treat the area, find how the pest got in and proof it. Check products stored nearby.")


WATER_CATEGORIES = [('micro', 'Microbiological'), ('chemical', 'Chemical'), ('physical', 'Physical')]
WATER_SOURCES = [
    ('incoming', 'Incoming (municipal, borehole, well)'), ('process', 'Process (ingredient, washing, steam, ice)'),
    ('treated', 'Treated (filter, softener, RO, chlorination)'), ('wastewater', 'Wastewater (before discharge)')]


def _water_state(result, min_limit, max_limit):
    """'fail' when the result is below the minimum or above the maximum, else 'pass'."""
    return 'fail' if (result < min_limit or result > max_limit) else 'pass'


class FpWaterParameter(models.Model):
    """A water quality parameter (pH, free chlorine, E. coli ...) with its usual unit and limit.

    The limit is a starting value copied to a test line, and can be changed there. Set it to
    the standard the plant follows (WHO, EPA, BIS IS 10500, FSSAI)."""

    _name = 'fp.water.parameter'
    _inherit = ['mail.thread']
    _description = 'Water Test Parameter'
    _order = 'category, name'

    # The parameters are a fixed list. QC analysts (and QA managers) can change only the limit,
    # every change is logged; adding or renaming a parameter is for the administrator.
    _LIMIT_FIELDS = {'min_limit', 'max_limit'}

    name = fields.Char(required=True, translate=True)
    water_source = fields.Selection(
        WATER_SOURCES, required=True, default='incoming', index=True,
        help="The limits differ by water source, so a parameter belongs to one source. Add the same "
             "parameter again with its own limits for another source.")
    category = fields.Selection(WATER_CATEGORIES, required=True, default='chemical')
    unit = fields.Char(help="For example mg/L, NTU, CFU/100 ml.")
    min_limit = fields.Float(
        string='Min', digits=(16, 3), tracking=True,
        help="The result must be at least this. Leave 0 when there is no lower limit.")
    max_limit = fields.Float(string='Max', digits=(16, 3), tracking=True, help="The result must be at most this.")
    method = fields.Selection(
        [('onsite', 'On site (meter or strip)'), ('lab', 'Laboratory')], string='Usual method',
        required=True, default='onsite')
    active = fields.Boolean(default=True)
    can_edit_limits = fields.Boolean(compute='_compute_can_edit_limits')

    def _compute_can_edit_limits(self):
        allowed = self.env.user.has_group('fp_base.group_fp_qc') or self.env.user.has_group('base.group_system')
        for rec in self:
            rec.can_edit_limits = allowed

    def write(self, vals):
        if set(vals) - self._LIMIT_FIELDS - {'message_follower_ids'} and not (
                self.env.su or self.env.user.has_group('base.group_system')):
            raise UserError(self.env._(
                "A water parameter is a fixed list. Only its limit can be changed, by a QC analyst or QA manager."))
        return super().write(vals)

    @api.constrains('min_limit', 'max_limit')
    def _check_limits(self):
        for rec in self:
            if rec.min_limit > rec.max_limit:
                raise UserError(self.env._("The lower limit cannot be above the upper limit."))

    @api.constrains('name', 'water_source')
    def _check_unique_per_source(self):
        for rec in self:
            if self.with_context(active_test=False).search_count([
                    ('id', '!=', rec.id), ('name', '=ilike', rec.name), ('water_source', '=', rec.water_source)]):
                raise UserError(self.env._(
                    "%(name)s already exists for this water source. Change its limits instead.", name=rec.name))

    @api.depends('name', 'water_source')
    def _compute_display_name(self):
        sources = dict(self._fields['water_source'].selection)
        for rec in self:
            rec.display_name = rec.name
            if self.env.context.get('fp_water_parameter_source') and rec.water_source:
                rec.display_name = '%s (%s)' % (rec.name, sources[rec.water_source].split(' (')[0])


class FpWaterPoint(models.Model):
    """A water sampling point of the sampling plan: where, how often, what to test and who samples."""

    _name = 'fp.water.point'
    _inherit = ['mail.thread']
    _description = 'Water Sampling Point'
    _order = 'plant_id, name'
    _check_company_auto = True

    name = fields.Char(string='Sampling point', required=True, help="Inlet, tank, tap or line.")
    water_source = fields.Selection(
        WATER_SOURCES, required=True, default='process', tracking=True)
    plant_id = fields.Many2one(
        'stock.warehouse', string='Plant', required=True, index=True, check_company=True,
        default=lambda self: _default_plant(self))
    area_id = fields.Many2one(
        'fp.production.area', string='Production Area', index='btree_not_null', check_company=True,
        domain="[('plant_id', '=', plant_id)]", tracking=True,
        help="Where the water is used or sampled. Leave it empty for a point that serves the whole plant, "
             "such as the incoming source or a storage tank. While water that touches product is on hold, "
             "this area is restricted.")
    on_hold = fields.Boolean(compute='_compute_on_hold', help="A test of this point has an open hold.")
    frequency = fields.Selection(
        [('daily', 'Daily'), ('weekly', 'Weekly'), ('monthly', 'Monthly')], required=True, default='weekly',
        tracking=True)
    parameter_ids = fields.Many2many(
        'fp.water.parameter', string='Parameters', domain="[('water_source', '=', water_source)]",
        help="Only the parameters of this water source. Copied to a new test taken at this point.")
    test_ids = fields.One2many('fp.water.test', 'point_id', string='Tests')
    test_count = fields.Integer(compute='_compute_test_count')
    last_test_date = fields.Datetime(compute='_compute_next_due', store=True)
    next_due = fields.Date(compute='_compute_next_due', store=True, index=True)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one('res.company', required=True, index=True, default=lambda self: self.env.company)

    @api.depends('test_ids')
    def _compute_test_count(self):
        for rec in self:
            rec.test_count = len(rec.test_ids)

    def action_view_tests(self):
        self.ensure_one()
        action = self.env['ir.actions.actions']._for_xml_id('fp_safety.fp_water_test_action')
        action['domain'] = [('point_id', '=', self.id)]
        action['context'] = {'default_point_id': self.id, 'default_plant_id': self.plant_id.id}
        return action

    @api.onchange('water_source')
    def _onchange_water_source(self):
        self.parameter_ids = self.parameter_ids.filtered(lambda par: par.water_source == self.water_source)

    @api.onchange('plant_id')
    def _onchange_plant_id(self):
        """Forget the area when it does not belong to the chosen plant."""
        if self.area_id and self.area_id.plant_id != self.plant_id:
            self.area_id = False

    @api.constrains('plant_id', 'area_id')
    def _check_area_in_plant(self):
        for rec in self:
            if rec.area_id and rec.area_id.plant_id != rec.plant_id:
                raise UserError(self.env._(
                    "Area %(area)s does not belong to plant %(plant)s.",
                    area=rec.area_id.display_name, plant=rec.plant_id.display_name))

    @api.depends('test_ids.hold_id.state')
    def _compute_on_hold(self):
        held = self.env['fp.water.test'].sudo().search([
            ('point_id', 'in', self.ids), ('hold_state', '=', 'open')]).point_id
        for rec in self:
            rec.on_hold = rec in held

    @api.constrains('water_source', 'parameter_ids')
    def _check_parameter_source(self):
        for rec in self:
            if rec.parameter_ids.filtered(lambda par: par.water_source != rec.water_source):
                raise UserError(self.env._("Choose only parameters of the water source of this point."))

    @api.depends('test_ids.date', 'test_ids.state', 'frequency', 'create_date')
    def _compute_next_due(self):
        days = {'daily': 1, 'weekly': 7, 'monthly': 30}
        for rec in self:
            dates = rec.test_ids.filtered(lambda test: test.state == 'signed').mapped('date')
            rec.last_test_date = max(dates) if dates else False
            base = rec.last_test_date or rec.create_date or fields.Datetime.now()
            rec.next_due = fields.Date.to_date(base) + timedelta(days=days[rec.frequency])

    def _prepare_test_vals(self):
        self.ensure_one()
        values = self.env['fp.water.test.line'].parameter_values
        return {
            'point_id': self.id, 'plant_id': self.plant_id.id, 'company_id': self.company_id.id,
            'sampler_id': False,
            'product_contact': self.water_source != 'wastewater',
            'water_planned': True,
            'line_ids': [fields.Command.create(values(parameter))
                         for parameter in self.parameter_ids],
        }

    @api.model
    def _cron_plan_tests(self):
        """Cron: for every active point that is due and has no open test, plan a draft test with its
        parameters and alert the food safety team. Then warn once about planned tests left undone."""
        today = fields.Date.context_today(self)
        for point in self.search([('active', '=', True), ('parameter_ids', '!=', False)]):
            if point.next_due > today or point.test_ids.filtered(lambda test: test.state == 'draft'):
                continue
            test = self.env['fp.water.test'].create(point._prepare_test_vals())
            self.env['fp.alert'].notify('prp_water_due', test)
        late = self.env['fp.water.test'].search([
            ('water_planned', '=', True), ('state', '=', 'draft'), ('overdue_alerted', '=', False),
            ('date', '<', fields.Datetime.now() - timedelta(days=1))])
        for test in late:
            self.env['fp.alert'].notify('prp_water_overdue', test)
        late.sudo().with_context(fp_prp_internal=True).write({'overdue_alerted': True})


class FpWaterTest(models.Model):
    """A water test: one sample, one or more parameters, each against its limit.

    A test needs at least one parameter line before it can be signed."""

    _name = 'fp.water.test'
    _inherit = ['fp.prp.mixin']
    _description = 'Water Test'
    _fp_audit_fields = ('lab_type', 'point_id')
    _fp_sequence = 'fp.water.test'

    point_id = fields.Many2one(
        'fp.water.point', string='Sampling point', required=True, index=True, check_company=True,
        domain="[('plant_id', '=', plant_id)]")
    water_source = fields.Selection(related='point_id.water_source', store=True, index=True)
    area_id = fields.Many2one(related='point_id.area_id', string='Production Area', store=True, index='btree_not_null')
    sampler_id = fields.Many2one('res.users', string='Sampled by', default=lambda self: self.env.user)
    lab_type = fields.Selection(
        [('onsite', 'On site only'), ('in_house', 'In-house lab'), ('external', 'Accredited lab')],
        string='Tested at', required=True, default='onsite')
    lab_name = fields.Char(string='Laboratory')
    water_planned = fields.Boolean(
        string='Planned', readonly=True, copy=False, help="Created by the sampling plan, not yet filled in.")
    overdue_alerted = fields.Boolean(copy=False, readonly=True)
    retest_of_id = fields.Many2one('fp.water.test', string='Re-test of', copy=False, readonly=True, index=True)
    retest_ids = fields.One2many('fp.water.test', 'retest_of_id', string='Re-tests')
    retest_count = fields.Integer(compute='_compute_retest_count')
    retest_passed = fields.Boolean(compute='_compute_retest_passed')
    capa_count = fields.Integer(compute='_compute_capa_count', string='CAPAs')
    hold_reason_id = fields.Many2one(
        'fp.hold.reason', string='Hold reason', copy=False, tracking=True,
        default=lambda self: self.env['fp.hold.reason'].search([('code', '=', 'water_out_of_limit')], limit=1),
        help="Set in Configuration > Hold Reasons (code water_out_of_limit): it decides whether a failed "
             "water test opens an NCR and a CAPA. Raise NCR also opens a hold with this reason.")
    hold_state = fields.Selection(related='hold_id.state', string='Hold status')
    ncr_enabled = fields.Boolean(
        compute='_compute_ncr_enabled',
        help="The hold reason opens an NCR. When it does not, Create Re-test and Hold is shown instead of Raise NCR.")
    has_micro = fields.Boolean(compute='_compute_has_micro')
    neutralizer_added = fields.Boolean(
        string='Neutralizer added', copy=False,
        help="Sterile bottle with sodium thiosulfate, so chlorine does not keep killing bacteria after "
             "sampling. Needed for a microbiological sample of chlorinated water.")
    line_ids = fields.One2many('fp.water.test.line', 'test_id', string='Parameters', copy=True)
    product_contact = fields.Boolean(
        default=True, help="The water touches product or food-contact surfaces. A failure is then a "
                           "critical NCR instead of a major one.")
    result_state = fields.Selection(
        [('pass', 'Within limit'), ('fail', 'Out of limit')], compute='_compute_result_state', store=True,
        index=True)

    @api.depends('retest_ids')
    def _compute_retest_count(self):
        for rec in self:
            rec.retest_count = len(rec.retest_ids)

    @api.depends('retest_ids.state', 'retest_ids.result_state')
    def _compute_retest_passed(self):
        """A failed test is cleared once a signed re-test of it passed, or a later re-test in its chain did."""
        for rec in self:
            pending, passed = rec.retest_ids, False
            while pending and not passed:
                passed = any(t.state == 'signed' and t.result_state == 'pass' for t in pending)
                pending = pending.retest_ids
            rec.retest_passed = passed

    @api.depends('ncr_id.capa_ids')
    def _compute_capa_count(self):
        for rec in self:
            rec.capa_count = len(rec.ncr_id.sudo().capa_ids)

    def action_view_ncr(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': 'fp.ncr', 'res_id': self.ncr_id.id,
                'view_mode': 'form', 'target': 'current'}

    def action_view_capa(self):
        self.ensure_one()
        capas = self.ncr_id.capa_ids
        action = self.env['ir.actions.act_window']._for_xml_id('fp_base.action_fp_capa')
        if len(capas) == 1:
            action.update(view_mode='form', views=[(False, 'form')], res_id=capas.id)
        else:
            action['domain'] = [('id', 'in', capas.ids)]
        return action

    @api.depends('line_ids.category')
    def _compute_has_micro(self):
        for rec in self:
            rec.has_micro = any(line.category == 'micro' for line in rec.line_ids)

    @api.depends('line_ids.result_state')
    def _compute_result_state(self):
        for rec in self:
            states = rec.line_ids.mapped('result_state')
            rec.result_state = 'fail' if 'fail' in states else ('pass' if states else False)

    @api.constrains('lab_type', 'lab_name')
    def _check_lab(self):
        for rec in self:
            if rec.lab_type == 'external' and not rec.lab_name:
                raise UserError(self.env._("Enter the name of the accredited laboratory."))

    @api.onchange('point_id')
    def _onchange_point_id(self):
        point = self.point_id
        if not point:
            return
        self.product_contact = point.water_source != 'wastewater'
        values = self.env['fp.water.test.line'].parameter_values
        self.line_ids = [fields.Command.clear()] + [
            fields.Command.create(values(parameter)) for parameter in point.parameter_ids]

    def _fp_is_finding(self):
        # not automatic: the user raises the incident with the button
        return False

    def _fp_finding_note(self):
        failed = self.line_ids.filtered(lambda line: line.result_state == 'fail')
        what = ', '.join('%s %s %s' % (line.parameter_id.name, line.result, line.unit or '') for line in failed)
        return self.env._(
            "Water test at %(point)s: %(what)s outside the limit (%(name)s).",
            point=self.point_id.name, what=what, name=self.name)

    def action_sign(self):
        if self.filtered(lambda rec: rec.state == 'draft' and not rec.line_ids):
            raise UserError(self.env._("Add at least one parameter result before signing the water test."))
        if self.filtered(lambda rec: rec.state == 'draft' and rec.has_micro and not rec.neutralizer_added):
            raise UserError(self.env._(
                "Tick 'Neutralizer added' before signing: a microbiological sample needs a sterile bottle "
                "with sodium thiosulfate so chlorine does not distort the result."))
        result = super().action_sign()
        for rec in self.filtered(lambda test: test.retest_of_id and test.result_state == 'pass'):
            action = rec._close_investigation()
            if action:
                return action  # the button asked: close the NCR and CAPA now or keep them open
        return result

    # ----- failure: NCR, CAPA and a re-test ----------------------------------

    def _get_root(self):
        self.ensure_one()
        test = self
        while test.retest_of_id:
            test = test.retest_of_id
        return test

    @api.depends('hold_reason_id.creates_ncr')
    def _compute_ncr_enabled(self):
        for rec in self:
            rec.ncr_enabled = not rec.hold_reason_id or rec.hold_reason_id.creates_ncr

    def action_raise_ncr(self):
        """A failed test opens the NCR with its CAPA and plans the re-test of all its parameters.
        A failed re-test keeps the one NCR and CAPA of the investigation, raises the NCR severity
        and plans the next re-test. Used when the hold reason creates an NCR."""
        self.ensure_one()
        if not self.ncr_enabled:
            raise UserError(self.env._("The hold reason of this test does not create an NCR. Use Create Re-test and Hold."))
        return self._raise_finding_and_retest()

    def action_create_retest(self):
        """The hold reason creates no NCR: open the hold and plan the re-test of all the parameters."""
        self.ensure_one()
        if self.ncr_enabled:
            raise UserError(self.env._("The hold reason of this test creates an NCR. Use Raise NCR."))
        return self._raise_finding_and_retest()

    def _raise_finding_and_retest(self):
        self.ensure_one()
        if self.result_state != 'fail':
            raise UserError(self.env._("Only a water test with a result out of limit can be re-tested."))
        if self.ncr_id or self.hold_id:
            raise UserError(self.env._("The re-test of this test is already planned."))
        root = self._get_root()
        if root != self and (root.ncr_id or root.hold_id):
            ncr = root.ncr_id
            self.with_context(fp_prp_internal=True).write({'ncr_id': ncr.id, 'hold_id': root.hold_id.id})
            if ncr:
                levels = ['minor', 'major', 'critical']
                ncr.sudo().write({'severity': levels[min(levels.index(ncr.severity) + 1, 2)]})
                ncr.sudo().message_post(body=self.env._(
                    "Re-test %(retest)s of %(root)s failed again: %(note)s. The corrective action was not "
                    "effective, review the CAPA and the root cause.",
                    retest=self.name, root=root.name, note=self._fp_finding_note()))
            self.env['fp.alert'].notify(self._fp_alert_code(), self, plant=self.plant_id, body=self._fp_finding_note())
        else:
            self._fp_raise_finding()
        self._create_retest()
        return {'type': 'ir.actions.client', 'tag': 'reload'}

    def _create_retest(self):
        """Plan the follow-up test of every parameter of this test, not only the failed ones: the fix
        can affect the others, and a pass on the whole panel is the proof the water is back in control."""
        self.ensure_one()
        values = self.env['fp.water.test.line'].parameter_values
        # WAT/00010 is re-tested as WAT/00010/RE1, then WAT/00010/RE2 and so on
        root, number = self._get_root(), 1
        test = self
        while test.retest_of_id:
            number += 1
            test = test.retest_of_id
        return self.create({
            'name': '%s/RE%d' % (root.name, number),
            'point_id': self.point_id.id, 'plant_id': self.plant_id.id, 'company_id': self.company_id.id,
            'product_contact': self.product_contact, 'lab_type': self.lab_type, 'lab_name': self.lab_name,
            'sampler_id': False, 'retest_of_id': self.id, 'water_planned': True,
            'hold_reason_id': self.hold_reason_id.id,
            'note': self.env._("Re-test after %s.", self.name),
            'line_ids': [fields.Command.create(values(line.parameter_id)) for line in self.line_ids],
        })

    def _close_investigation(self):
        """A re-test passed and is signed: the corrective action worked, so close the CAPA and the NCR.
        The passing re-test is the effectiveness verification."""
        self.ensure_one()
        root = self._get_root()
        ncr = root.ncr_id
        results = '; '.join(
            '%s %s %s' % (line.parameter_id.name, line.result, line.unit or '') for line in self.line_ids)
        reason = self.env._(
            "Re-test %(retest)s of %(root)s passed on %(date)s, signed by %(user)s. Results: %(results)s. "
            "The corrective action was effective, so the investigation is closed.",
            retest=self.name, root=root.name, date=fields.Date.to_string(fields.Date.context_today(self)),
            user=self.env.user.name, results=results)
        if not ncr:
            # the hold reason creates no NCR: the passing re-test alone releases the hold
            if root.hold_id.state == 'open':
                root.hold_id.sudo().action_close('release', reason)
                root.message_post(body=self.env._("Hold %s released: %s", root.hold_id.name, reason))
            return
        if ncr.state == 'closed':
            return
        capas = ncr.sudo().capa_ids.filtered(lambda capa: capa.state not in ('closed', 'cancel'))
        if self.env.context.get('fp_ask_closure'):
            return self.env['fp.closure.wizard']._fp_open_for(ncr, reason, capas=capas)
        capas._fp_auto_close(reason)
        if ncr.hold_id.state == 'open':
            ncr.hold_id.sudo().action_close('release', reason)
        ncr.sudo().action_close(reason)
        root.message_post(body=self.env._("NCR %s and its CAPA closed: %s", ncr.name, reason))

    def action_view_retests(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('fp_safety.fp_water_test_action')
        action['domain'] = [('retest_of_id', '=', self.id)]
        if len(self.retest_ids) == 1:
            action.update(view_mode='form', views=[(False, 'form')], res_id=self.retest_ids.id)
        return action

    def _fp_hold_reason(self):
        return self.hold_reason_id.code or None

    def _fp_chosen_reason(self):
        return self.hold_reason_id

    def action_view_hold(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': 'fp.hold', 'res_id': self.hold_id.id,
                'view_mode': 'form', 'target': 'current'}

    def _fp_severity(self):
        return 'critical' if self.product_contact else 'major'

    def _fp_alert_code(self):
        return 'prp_water_out_of_limit'

    def _fp_action_text(self):
        return self.env._(
            "Stop using this water point for product, flush and disinfect (re-chlorinate if needed), "
            "then retest.")


class FpWaterTestLine(models.Model):
    """One parameter of a water test, with its result and limit."""

    _name = 'fp.water.test.line'
    _description = 'Water Test Parameter Result'
    _order = 'test_id, category, id'

    test_id = fields.Many2one('fp.water.test', required=True, index=True, ondelete='cascade')
    parameter_id = fields.Many2one('fp.water.parameter', string='Parameter', required=True, ondelete='restrict')
    category = fields.Selection(related='parameter_id.category', store=True)
    method = fields.Selection(
        [('onsite', 'On site'), ('lab', 'Laboratory')], required=True, default='onsite')
    # a copied line starts fresh: no result, and the limit is read again from the parameter
    result = fields.Float(digits=(16, 3), copy=False)
    unit = fields.Char(readonly=True, copy=False)
    min_limit = fields.Float(string='Min', digits=(16, 3), readonly=True, copy=False)
    max_limit = fields.Float(string='Max', digits=(16, 3), readonly=True, copy=False)
    result_state = fields.Selection(
        [('pass', 'Within limit'), ('fail', 'Out of limit')], compute='_compute_result_state', store=True,
        index=True)
    company_id = fields.Many2one(related='test_id.company_id', store=True, index=True)

    @api.model
    def parameter_values(self, parameter):
        """The values a line takes from its parameter."""
        return {
            'parameter_id': parameter.id, 'method': parameter.method, 'unit': parameter.unit,
            'min_limit': parameter.min_limit, 'max_limit': parameter.max_limit}

    @api.depends('result', 'min_limit', 'max_limit')
    def _compute_result_state(self):
        for line in self:
            line.result_state = _water_state(line.result, line.min_limit, line.max_limit)

    @api.constrains('min_limit', 'max_limit')
    def _check_limits(self):
        for line in self:
            if line.min_limit > line.max_limit:
                raise UserError(self.env._("The lower limit cannot be above the upper limit."))

    @api.constrains('parameter_id', 'test_id')
    def _check_parameter_source(self):
        for line in self:
            if line.parameter_id.water_source != line.test_id.water_source:
                raise UserError(self.env._(
                    "%(parameter)s is not a parameter of this water source.", parameter=line.parameter_id.name))

    @api.onchange('parameter_id')
    def _onchange_parameter_id(self):
        if self.parameter_id:
            for fname, value in self.parameter_values(self.parameter_id).items():
                self[fname] = value

    def _check_test_open(self):
        if self.test_id.filtered(lambda test: test.state == 'signed'):
            raise UserError(self.env._("A signed water test cannot be changed. Add a note, or enter a new test."))

    @api.model_create_multi
    def create(self, vals_list):
        parameters = self.env['fp.water.parameter'].browse(
            [vals['parameter_id'] for vals in vals_list if vals.get('parameter_id')])
        by_id = {parameter.id: parameter for parameter in parameters}
        for vals in vals_list:
            parameter = by_id.get(vals.get('parameter_id'))
            if parameter:
                for fname, value in self.parameter_values(parameter).items():
                    vals.setdefault(fname, value)
        lines = super().create(vals_list)
        lines._check_test_open()
        return lines

    def write(self, vals):
        self._check_test_open()
        return super().write(vals)

    def unlink(self):
        self._check_test_open()
        return super().unlink()


class FpForeignBody(models.Model):
    """A foreign body found in product, on the line or reported by a customer."""

    _name = 'fp.foreign.body'
    _inherit = ['fp.prp.mixin']
    _description = 'Foreign Body Record'
    _fp_audit_fields = ('body_type', 'lot_id', 'cause')
    _fp_sequence = 'fp.foreign.body'

    body_type = fields.Selection(
        [('metal', 'Metal'), ('glass', 'Glass'), ('hard_plastic', 'Hard plastic'), ('plastic', 'Soft plastic'),
         ('wood', 'Wood'), ('stone', 'Stone'), ('hair', 'Hair'), ('insect', 'Insect'), ('other', 'Other')],
        string='Foreign body', required=True, default='metal')
    found_by = fields.Selection(
        [('inspection', 'Line inspection'), ('detector', 'Metal detector or X-ray'), ('customer', 'Customer'),
         ('internal', 'Internal audit'), ('other', 'Other')], string='Found by', required=True, default='inspection')
    found_where = fields.Char(string='Found at', required=True, help="Stage, machine or place where it was found.")
    line_id = fields.Many2one(
        'mrp.workcenter', string='Production Line', index='btree_not_null', check_company=True, ondelete='restrict',
        domain="[('plant_id', '=', plant_id)]")
    lot_id = fields.Many2one('stock.lot', string='Lot', index='btree_not_null', check_company=True)
    photo = fields.Image(max_width=1024, max_height=1024)
    cause = fields.Text(help="Where the foreign body came from, once known.")
    action_taken = fields.Text()

    def _fp_is_finding(self):
        return True

    def _fp_finding_note(self):
        return self.env._(
            "%(body)s found at %(where)s (%(name)s).",
            body=dict(self._fields['body_type'].selection).get(self.body_type, ''),
            where=self.found_where, name=self.name)

    def _fp_hold_reason(self):
        return 'foreign_body'

    def _fp_lot(self):
        return self.lot_id

    def _fp_severity(self):
        return 'critical' if self.body_type in ('metal', 'glass', 'hard_plastic') else 'major'

    def _fp_alert_code(self):
        return 'prp_foreign_body'

    def _fp_action_text(self):
        return self.env._(
            "Find the source of the foreign body, check the lots made before and after, "
            "and fix the cause before the line restarts.")
