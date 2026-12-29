from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools import float_compare

from .product_template import SPECIES


class InspectionRightsMixin(models.AbstractModel):
    """Who may decide on animals and carcasses, and the optional findings report switch."""
    _name = 'fp.inspection.rights.mixin'
    _description = 'Inspection Rights'

    company_id = fields.Many2one('res.company')  # redefined by the models that use this mixin
    can_inspect = fields.Boolean(compute='_compute_can_inspect',
                                 help='The current user is an inspector and may record the inspection decisions.')
    fp_findings_report_enabled = fields.Boolean(related='company_id.fp_findings_report_enabled')

    def _compute_can_inspect(self):
        allowed = self._user_can_inspect()
        for rec in self:
            rec.can_inspect = allowed

    @api.model
    def _user_can_inspect(self):
        return self.env.su or self.env.user.has_group('fp_procurement.group_carcass_inspector')

    @api.model
    def _check_can_inspect(self):
        if not self._user_can_inspect():
            raise AccessError(_('Only an inspector can record the health check and the inspection decisions. '
                                'Ask an administrator to give you the Inspector role.'))

    def _check_findings_enabled(self):
        if not all(rec.company_id.fp_findings_report_enabled for rec in self):
            raise UserError(_('The inspection findings report is switched off. Switch it on in the Food '
                              'Processing settings.'))

    _findings_report = None    # xml id of the report, set by the model
    _findings_template = None  # xml id of the email template, set by the model

    def action_print_findings(self):
        self._check_findings_enabled()
        return self.env.ref(self._findings_report).report_action(self)

    def action_send_findings(self):
        """Open the email composer with the findings report attached, addressed to the supplier."""
        self.ensure_one()
        self._check_findings_enabled()
        template = self.env.ref(self._findings_template)
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'mail.compose.message',
            'views': [(False, 'form')],
            'target': 'new',
            'context': {
                'default_model': self._name,
                'default_res_ids': self.ids,
                'default_template_id': template.id,
                'default_composition_mode': 'comment',
                'force_email': True,
            },
        }


class ResCompany(models.Model):
    _inherit = 'res.company'

    fp_carcass_enabled = fields.Boolean(
        string='Carcass Intake',
        help='The company handles meat: carcass intake and carcass inspection records.',
    )
    fp_livestock_enabled = fields.Boolean(
        string='Livestock Intake',
        help='Switch on live-animal intake (lairage and health check). It needs carcass intake, '
             'because the animals become carcass records.',
    )
    fp_findings_report_enabled = fields.Boolean(
        string='Inspection Findings Report',
        help='Print or email the supplier a summary of what the health check and the carcass inspection found.',
    )

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('fp_livestock_enabled'):
                vals['fp_carcass_enabled'] = True
        companies = super().create(vals_list)
        companies._fp_sync_feature_data()
        return companies

    @api.model
    def _fp_sync_feature_data(self):
        """The hold reasons, QC parameters and QC templates of the vehicle inspection, the animal health check
        and the carcass inspection are offered only while a company uses the feature: they are archived otherwise."""
        companies = self.sudo().search([])
        for xmlid, flag, check_type, used in (
                ('fp_procurement.hold_reason_vehicle_inspection_failed', 'is_vehicle_inspection', 'vehicle',
                 any(companies.mapped('fp_gate_entry_enabled'))),
                ('fp_procurement.hold_reason_livestock_health_failed', 'is_livestock_check', 'livestock',
                 any(companies.mapped('fp_livestock_enabled'))),
                ('fp_procurement.hold_reason_carcass_inspection_failed', 'is_carcass_check', 'carcass',
                 any(companies.mapped('fp_carcass_enabled')))):
            reason = self.env.ref(xmlid, raise_if_not_found=False)
            switched = reason and reason.sudo().active != used
            if switched:
                reason.sudo().active = used
            # Restore only when the feature is switched on, so that a parameter or template the user
            # archived while using it stays archived.
            if not used or switched:
                for model, domain in (('fp.qc.parameter', [(flag, '=', True)]),
                                      ('fp.quality.test.template', [('check_type', '=', check_type)])):
                    records = self.env[model].sudo().search(domain + [('active', '=', not used)])
                    if used and model == 'fp.quality.test.template':
                        # the templates that used to be delivered stay archived (see the migration)
                        records -= records.browse(filter(None, (
                            self.env['ir.model.data']._xmlid_to_res_id(f'fp_procurement.{name}', raise_if_not_found=False)
                            for name in ('qc_template_livestock_health', 'qc_template_carcass'))))
                    records.active = used

    def write(self, vals):
        if vals.get('fp_livestock_enabled'):
            vals = dict(vals, fp_carcass_enabled=True)  # live animals become carcass records
        if vals.get('fp_carcass_enabled') is False:
            if 'fp_livestock_enabled' not in vals and self.filtered('fp_livestock_enabled'):
                raise UserError(_('Carcass intake cannot be switched off while livestock intake is on. '
                                  'Switch livestock intake off first.'))
            vals = dict(vals, fp_livestock_enabled=False)
            for company in self.filtered('fp_carcass_enabled'):
                open_carcasses = self.env['carcass.intake'].sudo().search_count([
                    ('company_id', '=', company.id), ('state', 'in', ('draft', 'retained', 'disposal'))])
                if open_carcasses:
                    raise UserError(_(
                        'Carcass intake cannot be switched off for %(company)s while %(count)s carcass '
                        'record(s) are not finished (awaiting inspection, retained or awaiting disposal). '
                        'Finish or cancel them first.',
                        company=company.display_name, count=open_carcasses,
                    ))
        if vals.get('fp_livestock_enabled') is False:
            for company in self.filtered('fp_livestock_enabled'):
                open_records = self.env['livestock.intake'].sudo().search_count([
                    ('company_id', '=', company.id),
                    ('state', 'in', ('draft', 'lairage', 'inspected')),
                ])
                if open_records:
                    raise UserError(_(
                        'Livestock intake cannot be switched off for %(company)s while %(count)s animal '
                        'intake record(s) are still open. Finish or cancel them first.',
                        company=company.display_name, count=open_records,
                    ))
        res = super().write(vals)
        if vals.keys() & {'fp_livestock_enabled', 'fp_carcass_enabled', 'fp_gate_entry_enabled'}:
            self._fp_sync_feature_data()
        return res


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    fp_carcass_enabled = fields.Boolean(related='company_id.fp_carcass_enabled', readonly=False)
    fp_livestock_enabled = fields.Boolean(related='company_id.fp_livestock_enabled', readonly=False)
    fp_findings_report_enabled = fields.Boolean(related='company_id.fp_findings_report_enabled', readonly=False)

    @api.model_create_multi
    def create(self, vals_list):
        """The settings are written on the company one by one: carcass intake first would be refused because
        livestock intake is still on, so both are switched off together."""
        for vals in vals_list:
            if vals.get('fp_carcass_enabled') is False and vals.get('fp_livestock_enabled') is False:
                company = self.env['res.company'].browse(vals.get('company_id')) or self.env.company
                if company.fp_livestock_enabled:
                    company.write({'fp_livestock_enabled': False, 'fp_carcass_enabled': False})
        return super().create(vals_list)

    @api.onchange('fp_livestock_enabled')
    def _onchange_fp_livestock_enabled(self):
        if self.fp_livestock_enabled:
            self.fp_carcass_enabled = True

    @api.onchange('fp_carcass_enabled')
    def _onchange_fp_carcass_enabled(self):
        if not self.fp_carcass_enabled:
            self.fp_livestock_enabled = False


class IrUiMenu(models.Model):
    _inherit = 'ir.ui.menu'

    def load_web_menus(self, debug):
        """Hide the gate, meat intake and farmer menus the current company does not use.

        The cached menu loader does not know about companies, so the menus are removed here, from
        the copy handed to the web client, and the cached data is never touched."""
        web_menus = super().load_web_menus(debug)
        company = self.env.company
        wanted = (
            ('fp_procurement.menu_gate_entry', company.fp_gate_entry_enabled),
            ('fp_procurement.menu_weighbridge_ticket', company.fp_gate_entry_enabled),
            ('fp_procurement.menu_carcass_intake', company.fp_carcass_enabled),
            ('fp_procurement.menu_livestock_intake', company.fp_livestock_enabled),
            ('fp_procurement.menu_fp_farmer_collection', company.fp_farmer_collection_enabled),
            ('fp_procurement.menu_fp_fc_sec_reporting', company.fp_farmer_collection_enabled),
        )
        hidden = set()
        for xmlid, enabled in wanted:
            menu = self.env.ref(xmlid, raise_if_not_found=False)
            if menu and not enabled:
                hidden.add(menu.id)
        hidden &= set(web_menus)
        below = list(hidden)
        while below:  # the menus under a hidden one go with it
            children = [c for c in web_menus[below.pop()]['children'] if c in web_menus and c not in hidden]
            hidden.update(children)
            below += children
        if hidden:
            for menu_id in hidden:
                del web_menus[menu_id]
            for key, item in web_menus.items():
                if hidden.intersection(item['children']):
                    web_menus[key] = dict(item, children=[c for c in item['children'] if c not in hidden])
        return web_menus


class GateEntry(models.Model):
    _inherit = 'gate.entry'

    livestock_intake_ids = fields.One2many('livestock.intake', 'gate_entry_id', string='Animal Intakes')
    livestock_intake_id = fields.Many2one(
        'livestock.intake', string='Animal Intake', compute='_compute_livestock_intake_id',
        help='The animal intake of the animals this truck brought. A gate entry has one, besides cancelled ones.')
    fp_livestock_enabled = fields.Boolean(related='company_id.fp_livestock_enabled')
    fp_has_animal = fields.Boolean(
        string='Animal Purchase', compute='_compute_fp_has_animal',
        help='The purchase order of the entry has a live animal product. Only then the animals go through the '
             'animal intake and the carcass inspection.')

    fp_carcass_enabled = fields.Boolean(related='company_id.fp_carcass_enabled')
    fp_has_meat = fields.Boolean(
        string='Meat Purchase', compute='_compute_fp_has_meat',
        help='The purchase order of the entry has a meat product: the carcasses it brought are recorded and '
             'inspected in the carcass intake.')
    carcass_ids = fields.One2many('carcass.intake', 'gate_entry_id', string='Carcasses')
    carcass_count = fields.Integer(compute='_compute_carcass_count')

    @api.depends('purchase_id.order_line.product_id.fp_is_meat')
    def _compute_fp_has_meat(self):
        for rec in self:
            rec.fp_has_meat = any(rec.sudo().purchase_id.order_line.product_id.mapped('fp_is_meat'))

    @api.depends('carcass_ids.state')
    def _compute_carcass_count(self):
        for rec in self:
            rec.carcass_count = len(rec.carcass_ids.filtered(lambda c: c.state != 'cancel'))

    def action_open_carcass_intake(self):
        """Show the carcasses of the truck, or start one with the vendor, gate entry and meat product filled in."""
        self.ensure_one()
        if not self.carcass_count and not self.fp_has_meat:
            raise UserError(_('The purchase order of %s has no meat product (mark the product as Meat), so '
                              'there is no carcass to create.', self.name))
        meat = self.sudo().purchase_id.order_line.product_id.filtered('fp_is_meat')[:1]
        action = {
            'type': 'ir.actions.act_window', 'res_model': 'carcass.intake', 'target': 'current',
            'name': _('Carcass'), 'view_mode': 'form',
            'context': {  # also for New from the carcasses of the truck
                'default_gate_entry_id': self.id, 'default_partner_id': self.partner_id.id,
                'default_company_id': self.company_id.id, 'default_product_id': meat.id},
        }
        carcasses = self.carcass_ids.filtered(lambda c: c.state != 'cancel')
        if len(carcasses) == 1:
            action['res_id'] = carcasses.id
        elif carcasses:
            action.update(name=_('Carcasses'), view_mode='list,form', domain=[('gate_entry_id', '=', self.id)])
        return action

    @api.depends('purchase_id.order_line.product_id.fp_is_animal')
    def _compute_fp_has_animal(self):
        for rec in self:
            rec.fp_has_animal = any(rec.sudo().purchase_id.order_line.product_id.mapped('fp_is_animal'))

    @api.depends('livestock_intake_ids.state')
    def _compute_livestock_intake_id(self):
        for rec in self:
            rec.livestock_intake_id = rec.livestock_intake_ids.filtered(lambda i: i.state != 'cancel')[:1]

    def action_open_livestock_intake(self):
        """Open the animal intake of the truck, or start it with the vendor and gate entry filled in."""
        self.ensure_one()
        if not self.livestock_intake_id and not self.fp_has_animal:
            raise UserError(_('The purchase order of %s has no live animal product (mark the product as '
                              'Live Animal), so there is no animal intake to create.', self.name))
        action = {
            'name': _('Animal Intake'),
            'type': 'ir.actions.act_window',
            'res_model': 'livestock.intake',
            'view_mode': 'form',
            'target': 'current',
        }
        if self.livestock_intake_id:
            action['res_id'] = self.livestock_intake_id.id
        else:
            action['context'] = {
                'default_gate_entry_id': self.id,
                'default_partner_id': self.partner_id.id,
                'default_company_id': self.company_id.id,
            }
        return action


class LivestockIntake(models.Model):
    _name = 'livestock.intake'
    _findings_report = 'fp_procurement.action_report_livestock_findings'
    _findings_template = 'fp_procurement.mail_template_livestock_findings'
    _description = 'Live Animal Intake'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'fp.inspection.rights.mixin']
    _order = 'arrival_datetime desc, id desc'

    name = fields.Char(string='Reference', required=True, copy=False, readonly=True,
                       default=lambda self: _('New'))
    state = fields.Selection(
        selection=[
            ('draft', 'Received'),
            ('lairage', 'In Lairage'),
            ('inspected', 'Inspected'),
            ('done', 'Sent to Processing'),
            ('cancel', 'Cancelled'),
        ],
        string='Status', default='draft', required=True, tracking=True, copy=False)
    company_id = fields.Many2one('res.company', string='Company', required=True,
                                 default=lambda self: self.env.company)
    partner_id = fields.Many2one('res.partner', string='Vendor', required=True, tracking=True,
                                 domain=[('is_company', '=', True)])
    gate_entry_id = fields.Many2one('gate.entry', string='Gate Entry', tracking=True,
                                    domain="[('partner_id', '=', partner_id)]")
    fp_gate_entry_enabled = fields.Boolean(related='company_id.fp_gate_entry_enabled')
    purchase_id = fields.Many2one(
        'purchase.order', string='Purchase Order', compute='_compute_purchase_id', store=True, readonly=False,
        index='btree_not_null', tracking=True,
        domain="[('partner_id', '=', partner_id), ('state', 'in', ('purchase', 'done')), "
               "('order_line.product_id.fp_is_animal', '=', True)]",
        help='The order the animals were bought on: the one of the gate entry, or chosen here. The animals cannot '
             'move to lairage without it.')
    fp_gate_purchase_id = fields.Many2one(related='gate_entry_id.purchase_id', string='Order of the Gate Entry')
    fp_ncr_id = fields.Many2one('fp.ncr', string='NCR', readonly=True, copy=False,
                                help='Quality non-conformance report raised for the animals found unfit at the health check.')
    fp_animal_product_ids = fields.Many2many(
        'product.product', string='Ordered Animals', compute='_compute_fp_animal_products', compute_sudo=True)
    fp_several_animals = fields.Boolean(compute='_compute_fp_animal_products', compute_sudo=True)
    qc_template_id = fields.Many2one(
        'fp.quality.test.template', string='Health Check Template',
        domain="[('check_type', '=', 'livestock'), '|', ('product_id', '=', False), "
               "('product_id', 'in', fp_animal_product_ids)]",
        default=lambda self: self._default_qc_template(), copy=False, tracking=True,
        help='The tests of the health check: the template of the ordered animal, else the one without product. '
             'When the order has several animals, every line uses the template of its own animal. The check is made '
             'when the animals move to lairage.')
    qc_check_ids = fields.One2many('fp.quality.check', 'livestock_intake_id', string='Health Checks', copy=False)
    qc_check_id = fields.Many2one('fp.quality.check', string='Health Check', compute='_compute_qc_check')
    qc_check_count = fields.Integer(compute='_compute_qc_check')
    qc_missing_count = fields.Integer(compute='_compute_qc_check', help='Animal lines that have no health check yet.')
    qc_open_count = fields.Integer(compute='_compute_qc_check', help='Health checks that are not done yet.')
    species = fields.Selection(SPECIES, string='Species', required=True, tracking=True,
                               default=lambda self: self._default_species(),
                               help='From the ordered animal. With several animals, every line has its own.')
    fp_shared_truck = fields.Boolean(
        string='Truck With Other Goods', compute='_compute_fp_shared_truck', store=True,
        help='The order has other goods than live animals, so the weighbridge weight is not only that of the '
             'animals: their weights are entered here, and together cannot be more than it.')
    holding_reference = fields.Char(string='Farm / Holding No.', tracking=True,
                                    help='Registration number of the farm the animals came from.')
    vet_certificate = fields.Binary(
        string='Health / Movement Certificate', attachment=True, copy=False,
        help='Scan or photo of the veterinary health certificate or movement permit that came with the animals.')
    vet_certificate_filename = fields.Char(string='Certificate File Name', copy=False)
    arrival_datetime = fields.Datetime(string='Arrival', required=True, default=fields.Datetime.now)
    lairage_start = fields.Datetime(string='Lairage Start', copy=False)
    lairage_end = fields.Datetime(string='Lairage End', copy=False)
    inspector_id = fields.Many2one('res.users', string='Inspecting Vet / Inspector', tracking=True)
    declared_count = fields.Integer(string='Declared Animals', help='Animals or birds the vendor says were sent.')
    line_ids = fields.One2many('livestock.intake.line', 'intake_id', string='Animals', copy=True)
    received_count = fields.Integer(string='Received', compute='_compute_totals', store=True)
    fit_count = fields.Integer(string='Fit for Processing', compute='_compute_totals', store=True)
    rejected_count = fields.Integer(string='Rejected / Dead', compute='_compute_totals', store=True)
    weighbridge_weight = fields.Float(
        string='Weighbridge Weight (kg)', compute='_compute_weighbridge_weight', store=True,
        help='Net weight of the arriving truck: full minus empty, from the validated weighbridge ticket '
             'of the linked gate entry. Without gate entry, from the vehicle weights entered here.')
    # Without gate entry there is no weighbridge ticket: the vehicle is weighed on the intake itself
    gross_weight = fields.Float(
        string='Loaded Vehicle (kg)', digits=(12, 2), tracking=True, copy=False,
        help='Weight of the vehicle with the animals. Leave both vehicle weights empty when the animals are '
             'weighed one by one or per batch.')
    tare_weight = fields.Float(
        string='Empty Vehicle (kg)', digits=(12, 2), tracking=True, copy=False,
        help='Weight of the vehicle after the animals are unloaded.')
    line_weight_total = fields.Float(string='Sum of Lines (kg)', compute='_compute_totals', store=True,
                                     help='Total of the live weights typed on the lines.')
    weight_difference = fields.Float(string='Difference (kg)', compute='_compute_totals', store=True,
                                     help='Sum of the lines minus the weighbridge weight.')
    weight_difference_percent = fields.Float(string='Difference (%)', compute='_compute_totals', store=True)
    total_live_weight = fields.Float(
        string='Live Weight (kg)', compute='_compute_totals', store=True,
        help='The weighbridge weight when the truck has been weighed, otherwise the sum of the lines.')
    dead_count = fields.Integer(string='Dead on Arrival', compute='_compute_totals', store=True)
    average_live_weight = fields.Float(string='Average Live Weight (kg)', compute='_compute_totals', store=True,
                                       digits=(10, 3))
    count_difference = fields.Integer(string='Count Difference', compute='_compute_totals', store=True,
                                      help='Received minus declared. Negative means animals are missing.')
    carcass_ids = fields.One2many('carcass.intake', 'livestock_intake_id', string='Carcasses')
    carcass_count = fields.Integer(compute='_compute_carcass_count')
    pending_carcass_count = fields.Integer(
        string='Animals Without Carcass Record', compute='_compute_pending_carcass_count',
        help='Animals that passed the health check, or were slaughtered separately as suspects, and do not '
             'have a carcass record yet.')
    disposal_ids = fields.One2many('livestock.disposal', 'intake_id', string='Disposal Records')
    disposal_pending_count = fields.Integer(
        string='Lines Awaiting Disposal', compute='_compute_disposal_pending_count',
        help='Dead or condemned animal lines whose disposal has not been fully confirmed.')
    disposal_draft_count = fields.Integer(
        string='Disposals to Confirm', compute='_compute_disposal_draft_count',
        help='Disposal records proposed by the health check, or added by hand, that are not confirmed yet.')
    note = fields.Text(string='Welfare / Arrival Notes')

    @api.model
    def default_get(self, fields):
        """A new intake cannot be started before the health check is configured."""
        if 'qc_template_id' in fields and self.env.company.fp_livestock_enabled:
            order = self.env['purchase.order'].sudo().browse(self.env.context.get('default_purchase_id'))
            self.env['fp.quality.test.template']._fp_require_intake_template(
                'livestock', order.order_line.product_id.filtered('fp_is_animal'))
        return super().default_get(fields)

    @api.depends('purchase_id.order_line.product_id.fp_is_animal')
    def _compute_fp_animal_products(self):
        for rec in self:
            rec.fp_animal_product_ids = rec.purchase_id.order_line.product_id.filtered('fp_is_animal')
            rec.fp_several_animals = len(rec.fp_animal_product_ids) > 1

    @api.model
    def _default_qc_template(self):
        """The live animal health check template of the order the intake is made from."""
        order = self.env['purchase.order'].sudo().browse(self.env.context.get('default_purchase_id'))
        return self._fp_template_of_order(order)

    @api.model
    def _default_species(self):
        order = self.env['purchase.order'].sudo().browse(self.env.context.get('default_purchase_id'))
        return self._fp_species_of_order(order) or 'cattle'

    @api.model
    def _fp_species_of_order(self, order):
        return next((p.fp_species for p in order.sudo().order_line.product_id
                     if p.fp_is_animal and p.fp_species), False)

    @api.depends('purchase_id', 'gate_entry_id')
    def _compute_fp_shared_truck(self):
        for rec in self:
            goods = rec.sudo().purchase_id.order_line.product_id.filtered(lambda p: p.type == 'consu')
            rec.fp_shared_truck = bool(rec.gate_entry_id and goods.filtered(lambda p: not p.fp_is_animal))

    @api.model
    def _fp_template_of_order(self, order):
        """The health check template for the animal of the order. None for several animals: every line of the
        intake then uses the template of its own animal."""
        Template = self.env['fp.quality.test.template']
        animals = order.sudo().order_line.product_id.filtered('fp_is_animal')
        return Template if len(animals) > 1 else Template._fp_intake_template('livestock', animals)

    @api.onchange('purchase_id')
    def _onchange_purchase_id_template(self):
        if self.purchase_id and self.state == 'draft':
            self.qc_template_id = self._fp_template_of_order(self.purchase_id)
            self.species = self._fp_species_of_order(self.purchase_id) or self.species

    @api.depends('qc_check_ids.state', 'qc_check_ids.livestock_line_id', 'line_ids')
    def _compute_qc_check(self):
        for rec in self:
            live = rec.qc_check_ids.sudo().filtered(lambda c: c.state != 'cancel')
            rec.qc_check_id = live[:1]
            rec.qc_check_count = len(rec.qc_check_ids)
            rec.qc_missing_count = len(rec.line_ids - live.livestock_line_id)
            rec.qc_open_count = len(live.filtered(lambda c: c.state in ('draft', 'in_progress')))

    def _fp_create_qc_check(self):
        """One health check for every animal line (batch): the tests of the template and the result of the animals
        of the batch. The result already chosen on the line is carried over."""
        Check = self.env['fp.quality.check'].sudo()
        for rec in self:
            covered = rec.qc_check_ids.sudo().filtered(lambda c: c.state != 'cancel').livestock_line_id
            for line in rec.line_ids - covered:
                Check.create({
                    'check_type': 'livestock', 'livestock_intake_id': rec.id, 'livestock_line_id': line.id,
                    'origin': '%s / %s' % (rec.name, line.tag_number), 'product_id': line.product_id.id,
                    'template_id': line._fp_health_template().id,
                    'blocking': False, 'company_id': rec.company_id.id, 'user_id': self.env.user.id,
                    'health_result': line.health_check_result, 'rejection_reason_id': line.rejection_reason_id.id,
                    'outcome': line.outcome,
                })
            if rec.line_ids - covered:
                rec.message_post(body=_('Health check made for: %s.', ', '.join((rec.line_ids - covered).mapped('tag_number'))))
        return True

    def action_create_qc_check(self):
        for rec in self:
            if rec.state != 'lairage':
                raise UserError(_('The health check is made while the animals are in lairage.'))
        self._fp_create_qc_check()
        return self.action_view_qc_checks()

    def _fp_auto_inspect(self):
        """When every health check is done (passed or failed, none to do or in progress), the animals move to
        Inspected by themselves. If the inspection cannot be completed (for example the weights are far from
        the weighbridge), the intake stays in lairage with the reason noted, and moves on when the next check
        is validated or the weights are put right and a check is validated again."""
        for rec in self.filtered(lambda r: r.state == 'lairage' and r.qc_check_ids):
            if rec.qc_missing_count or rec.qc_open_count:
                continue
            try:
                with self.env.cr.savepoint():
                    rec.action_complete_health_check()
            except UserError as error:
                rec.message_post(body=_('The animals were not moved to Inspected automatically: %s', error.args[0]))

    def action_view_qc_checks(self):
        self.ensure_one()
        action = {
            'type': 'ir.actions.act_window', 'name': _('Health Check'), 'res_model': 'fp.quality.check',
            'domain': [('livestock_intake_id', '=', self.id)], 'context': {'default_check_type': 'livestock'},
        }
        if self.qc_check_count == 1:
            action.update(view_mode='form', res_id=self.qc_check_ids.id)
        else:
            action['view_mode'] = 'list,form'
        return action

    @api.depends('line_ids.health_check_result', 'line_ids.live_weight', 'line_ids.animal_count',
                 'line_ids.dead_count', 'declared_count', 'weighbridge_weight', 'fp_shared_truck')
    def _compute_totals(self):
        for rec in self:
            lines = rec.line_ids
            fit = lines.filtered(lambda l: l.health_check_result == 'fit')
            unfit = lines.filtered(lambda l: l.health_check_result in ('rejected', 'dead'))
            rec.received_count = sum(lines.mapped('animal_count'))
            # a line judged 'Dead on Arrival' counts whole, whatever its own dead_count says
            rec.dead_count = sum(l.animal_count if l.health_check_result == 'dead' else l.dead_count for l in lines)
            rec.fit_count = sum(l.animal_count - l.dead_count for l in fit)
            # whole lines that were turned away, plus the birds that arrived dead in lines that passed
            rec.rejected_count = sum(unfit.mapped('animal_count')) + sum(fit.mapped('dead_count'))
            rec.line_weight_total = sum(lines.mapped('live_weight'))
            bridge = 0.0 if rec.fp_shared_truck else rec.weighbridge_weight  # not the weight of the animals alone
            rec.total_live_weight = bridge or rec.line_weight_total
            if bridge and rec.line_weight_total:
                rec.weight_difference = rec.line_weight_total - rec.weighbridge_weight
                rec.weight_difference_percent = rec.weight_difference / rec.weighbridge_weight * 100.0
            else:
                rec.weight_difference = rec.weight_difference_percent = 0.0
            rec.average_live_weight = rec.total_live_weight / rec.received_count if rec.received_count else 0.0
            rec.count_difference = rec.received_count - rec.declared_count if rec.declared_count else 0

    @api.depends('carcass_ids')
    def _compute_carcass_count(self):
        for rec in self:
            rec.carcass_count = len(rec.carcass_ids)

    @api.depends('line_ids.health_check_result', 'line_ids.outcome', 'line_ids.carcass_id',
                 'line_ids.animal_count', 'line_ids.dead_count')
    def _compute_pending_carcass_count(self):
        for rec in self:
            rec.pending_carcass_count = len(rec.line_ids.filtered(lambda l: l._needs_carcass()))

    @api.depends('line_ids.needs_disposal', 'line_ids.disposal_complete')
    def _compute_disposal_pending_count(self):
        for rec in self:
            rec.disposal_pending_count = len(rec.line_ids.filtered(lambda l: not l.disposal_complete))

    @api.depends('disposal_ids.state')
    def _compute_disposal_draft_count(self):
        for rec in self:
            rec.disposal_draft_count = len(rec.disposal_ids.filtered(lambda d: d.state == 'draft'))

    def _create_draft_disposals(self):
        """Propose a disposal record, at its live weight, for every dead or condemned animal that has none.
        Nothing counts as disposed of until the record is confirmed."""
        vals_list = [
            {'intake_id': rec.id, 'line_id': line.id, 'weight': line.live_weight}
            for rec in self
            for line in rec.line_ids
            if line.needs_disposal and not line.disposal_ids
        ]
        if vals_list:
            self.env['livestock.disposal'].create(vals_list)

    def action_confirm_disposals(self):
        """Confirm every disposal record of the intake that is still to be confirmed."""
        self.disposal_ids.filtered(lambda d: d.state == 'draft').action_confirm()
        return True

    def _fp_unfinished(self):
        """What is still to be done with the inspected animals before they are received: the carcass of every animal
        that is processed, inspected, and the disposal of the dead and condemned ones. '' when nothing."""
        self.ensure_one()
        waiting = self.line_ids.filtered(lambda l: l._needs_carcass())
        if waiting:
            return _('Animal intake %(intake)s has no carcass for %(tags)s. Use Create Carcass Records on the intake '
                     'and complete the inspection of the carcasses first.',
                     intake=self.name, tags=', '.join(waiting.mapped('tag_number')))
        states = dict(self.env['carcass.intake']._fields['state']._description_selection(self.env))
        carcasses = self.carcass_ids.filtered(lambda c: c.state not in ('inspected', 'cancel'))
        if carcasses:
            return _('The carcasses of animal intake %(intake)s are not Inspected yet: %(carcasses)s. Complete their '
                     'inspection (check, weight, and disposal of a rejected part) first.', intake=self.name,
                     carcasses=', '.join('%s (%s)' % (c.carcass_number, states[c.state]) for c in carcasses))
        if self.disposal_pending_count:
            return _('Animal intake %s has dead or condemned animals that are not disposed of yet. Confirm their '
                     'disposal first.', self.name)
        return ''

    def _finish_if_ready(self):
        """Mark the intake as sent to processing once every fit animal has a carcass record and every dead
        or condemned animal has been disposed of."""
        for rec in self.filtered(lambda r: r.state == 'inspected'):
            if not rec.pending_carcass_count and not rec.disposal_pending_count:
                rec.state = 'done'

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            company = self.env['res.company'].browse(vals.get('company_id') or self.env.company.id)
            if not company.fp_livestock_enabled:
                raise UserError(_(
                    'Livestock intake is switched off for %s. Turn it on in Settings > Food Processing first.',
                    company.display_name,
                ))
            if vals.get('name', _('New')) == _('New'):
                vals['name'] = self.env['ir.sequence'].next_by_code('livestock.intake') or _('New')
        intakes = super().create(vals_list)
        for intake, vals in zip(intakes, vals_list):
            if 'qc_template_id' not in vals and intake.purchase_id:
                intake.qc_template_id = self._fp_template_of_order(intake.purchase_id)
            if 'species' not in vals and self._fp_species_of_order(intake.purchase_id):
                intake.species = self._fp_species_of_order(intake.purchase_id)
        return intakes

    @api.depends('gate_entry_id.purchase_id')
    def _compute_purchase_id(self):
        for rec in self:
            rec.purchase_id = rec.gate_entry_id.purchase_id or rec.purchase_id

    def write(self, vals):
        res = super().write(vals)
        if vals.keys() & {'line_ids', 'gross_weight', 'tare_weight'}:
            self._fp_weights_corrected()
            self._fp_update_receipt()
        return res

    def _fp_weights_corrected(self):
        """Without gate entry: animals whose health checks are all done, and that only waited for their weights to
        be put right, move on to Inspected."""
        self.filtered(lambda r: r.state == 'lairage' and not r.gate_entry_id)._fp_auto_inspect()

    @api.depends('gate_entry_id.latest_net_weight', 'gross_weight', 'tare_weight')
    def _compute_weighbridge_weight(self):
        for rec in self:
            if rec.gate_entry_id:
                rec.weighbridge_weight = rec.gate_entry_id.latest_net_weight
            else:  # like a weighbridge ticket: no net weight before both are entered
                rec.weighbridge_weight = max(rec.gross_weight - rec.tare_weight, 0.0) if rec.tare_weight else 0.0

    @api.constrains('gross_weight', 'tare_weight')
    def _check_vehicle_weights(self):
        for rec in self:
            if rec.gross_weight < 0 or rec.tare_weight < 0:
                raise ValidationError(_('Weights cannot be negative.'))
            if rec.gross_weight and rec.tare_weight and rec.gross_weight <= rec.tare_weight:
                raise ValidationError(_('The loaded vehicle must weigh more than the empty vehicle.'))

    def _fp_check_order_and_template(self):
        """The animals belong to an order of live animals, and get a health check with tests."""
        self.ensure_one()
        order = self.purchase_id.sudo()
        if not order:
            raise UserError(_('Choose the purchase order the animals of %s were bought on first.', self.name))
        if not any(order.order_line.product_id.mapped('fp_is_animal')):
            raise UserError(_('Purchase order %s has no live animal product.', order.name))
        if self.fp_several_animals:
            for line in self.line_ids:
                line._fp_health_template()  # says what is missing
            return
        template, animal = self.qc_template_id.sudo(), self.fp_animal_product_ids
        if not template.line_ids or template.product_id not in (animal, animal.browse()):
            # empty, or the template of another animal: take the right one, or say how to make it
            self.qc_template_id = self.env['fp.quality.test.template']._fp_require_intake_template('livestock', animal)

    def _fp_check_weighed(self):
        """Without gate entry nothing was weighed at the gate: the weights are entered and checked here."""
        self.ensure_one()
        if self.gate_entry_id and not self.fp_shared_truck:
            return
        if bool(self.gross_weight) != bool(self.tare_weight):
            raise UserError(_('Enter the weight of both the loaded and the empty vehicle, or leave both empty.'))
        missing = self.line_ids.filtered(lambda l: l.live_weight <= 0)
        if missing:
            raise UserError(_(
                'Enter the live weight of every animal or batch first. Missing for: %(tags)s.%(hint)s',
                tags=', '.join(missing.mapped('tag_number')),
                hint=_(' "Use Vehicle Weight" shares the weight of the vehicle over them.')
                if self.weighbridge_weight and not self.fp_shared_truck else ''))
        self._fp_check_weight_difference()

    def _fp_check_weight_difference(self):
        """The line weights may differ from the weight of the vehicle by the tolerance only."""
        self.ensure_one()
        tolerance = self._weight_tolerance()
        if self.fp_shared_truck:
            if self.weighbridge_weight and self.line_weight_total > self.weighbridge_weight * (1 + tolerance / 100.0):
                raise UserError(_(
                    'The animals (%(lines).2f kg) weigh more than the whole load on the weighbridge ticket '
                    '(%(bridge).2f kg). Correct the weights, or remove the animals that did not come.', lines=self.line_weight_total,
                    bridge=self.weighbridge_weight))
            return
        if not self.weighbridge_weight or not self.line_weight_total \
                or abs(self.weight_difference_percent) <= tolerance:
            return
        values = {'lines': self.line_weight_total, 'bridge': self.weighbridge_weight,
                  'percent': abs(self.weight_difference_percent), 'tolerance': tolerance}
        if self.gate_entry_id:
            raise UserError(_(
                'The line weights (%(lines).2f kg) differ from the weighbridge weight (%(bridge).2f kg) '
                'by %(percent).1f%%, more than the allowed %(tolerance).1f%%. Correct the weights, or use '
                '"Use Weighbridge Weight" to share the weighbridge weight over the lines.', **values))
        raise UserError(_(
            'The line weights (%(lines).2f kg) differ from the net weight of the vehicle (%(bridge).2f kg) '
            'by %(percent).1f%%, more than the allowed %(tolerance).1f%%. Correct the weights, or use '
            '"Use Vehicle Weight" to share the net weight over the lines.', **values))

    @api.constrains('gate_entry_id', 'state')
    def _check_one_intake_per_gate_entry(self):
        """A truck brings one animal intake. The weighbridge weight is the whole truck's, so a second intake on
        the same gate entry would be checked, and its weights scaled, against animals it does not hold."""
        for rec in self.filtered(lambda r: r.gate_entry_id and r.state != 'cancel'):
            other = self.search([
                ('id', '!=', rec.id), ('gate_entry_id', '=', rec.gate_entry_id.id), ('state', '!=', 'cancel'),
            ], limit=1)
            if other:
                raise ValidationError(_(
                    'Gate entry %(gate)s already has animal intake %(intake)s. Add the animals to that intake, '
                    'or cancel it first.', gate=rec.gate_entry_id.name, intake=other.name))

    def action_start_lairage(self):
        for rec in self:
            if rec.state != 'draft':
                raise UserError(_('Only received animals can be moved to lairage.'))
            if not rec.line_ids:
                raise UserError(_('Add the animals (tag or batch numbers) before moving them to lairage.'))
            rec._fp_check_order_and_template()
            rec._fp_check_weighed()
            rec.write({'state': 'lairage', 'lairage_start': fields.Datetime.now()})
            rec._fp_create_qc_check()  # the health check is done there, before the next step

    def _weight_tolerance(self):
        return float(self.env['ir.config_parameter'].sudo().get_param('fp_procurement.livestock_weight_tolerance', 2.0) or 2.0)

    def action_apply_weighbridge_weight(self):
        """Make the line weights add up to the weighbridge weight. Lines that already have a weight are
        scaled in proportion; when none has, the weight is shared by the animal count."""
        for rec in self:
            if rec.state not in ('draft', 'lairage'):
                raise UserError(_('The weights can only be changed before the health check is complete.'))
            if rec.fp_shared_truck:
                raise UserError(_('The truck also brought other goods: enter the weight of the animals themselves.'))
            if not rec.weighbridge_weight:
                raise UserError(
                    _('There is no validated weighbridge ticket on the gate entry yet.') if rec.gate_entry_id
                    else _('Enter the weight of the loaded and the empty vehicle first.'))
            lines = rec.line_ids
            if not lines:
                raise UserError(_('Add the animals first.'))
            weighed = sum(lines.mapped('live_weight'))
            basis = {l: (l.live_weight if weighed else l.animal_count) for l in lines}
            total = sum(basis.values())
            remaining = rec.weighbridge_weight
            ordered = list(lines)
            for line in ordered[:-1]:
                share = round(rec.weighbridge_weight * basis[line] / total, 3)
                line.live_weight = share
                remaining -= share
            ordered[-1].live_weight = round(remaining, 3)  # the last line takes the rounding
        self._fp_weights_corrected()

    def action_complete_health_check(self):
        self._check_can_inspect()
        for rec in self:
            if rec.state != 'lairage':
                raise UserError(_('Only animals in lairage can be inspected.'))
            if rec.qc_missing_count:
                raise UserError(_('Make the health check of every animal line first (button Create Health Check). '
                                  'Missing for: %s.', ', '.join(
                                      (rec.line_ids - rec.qc_check_ids.filtered(
                                          lambda c: c.state != 'cancel').livestock_line_id).mapped('tag_number'))))
            if rec.qc_open_count:
                raise UserError(_('Complete the health checks first: the animals can be inspected only after '
                                  'every check is done (%s).', ', '.join(rec.qc_check_ids.filtered(
                                      lambda c: c.state in ('draft', 'in_progress')).mapped('name'))))
            rec._fp_check_weighed()
            rec._fp_check_weight_difference()
            pending = rec.line_ids.filtered(lambda l: l.health_check_result == 'pending')
            if pending:
                raise UserError(_(
                    'Record the health check result for every animal first. Still pending: %s.',
                    ', '.join(pending.mapped('tag_number')),
                ))
            no_reason = rec.line_ids.filtered(
                lambda l: l.health_check_result in ('rejected', 'held') and not l.rejection_reason_id)
            if no_reason:
                raise UserError(_(
                    'Choose the reason for every rejected or held-back animal first. Missing for: %s.',
                    ', '.join(no_reason.mapped('tag_number')),
                ))
            no_outcome = rec.line_ids.filtered(lambda l: l.health_check_result == 'rejected' and not l.outcome)
            if no_outcome:
                raise UserError(_(
                    'Choose what happens to every rejected animal first (slaughtered separately or condemned). '
                    'Missing for: %s.',
                    ', '.join(no_outcome.mapped('tag_number')),
                ))
            rec.write({
                'state': 'inspected',
                'lairage_end': fields.Datetime.now(),
                'inspector_id': rec.inspector_id.id or self.env.user.id,
            })
            rec._create_draft_disposals()
            rec._fp_update_receipt()
            rec._finish_if_ready()  # nothing to process and nothing to dispose of: the intake is finished

    def _fp_update_receipt(self):
        """The receipt of the order takes in the weight of the accepted animals, when they are bought by weight."""
        for rec in self.filtered(lambda r: r.state in ('inspected', 'done') and r.purchase_id):
            for animal in rec.fp_animal_product_ids:
                rec.purchase_id._fp_set_accepted_quantity(animal)

    def action_create_carcasses(self):
        """One carcass record for every animal that was fit for processing and has none yet.

        An animal that was rejected and slaughtered separately (a suspect) gets one too. It starts Retained,
        with the reason of the health check, and nothing goes to stock until the inspector decides on it.
        """
        Carcass = self.env['carcass.intake']
        for rec in self:
            if rec.state not in ('inspected', 'done'):
                raise UserError(_('Complete the health check before creating carcass records.'))
            for line in rec.line_ids.filtered(lambda l: l._needs_carcass()):
                vals = {
                    'piece_count': line.animal_count - line.dead_count,
                    'partner_id': rec.partner_id.id,
                    'species': line.species,
                    # a cancelled carcass keeps the number of the animal: its replacement gets its own
                    'carcass_number': False if Carcass.sudo().search_count([
                        ('carcass_number', '=', line.tag_number), ('company_id', '=', rec.company_id.id),
                        ('livestock_line_id', '=', line.id)], limit=1) else line.tag_number,
                    'livestock_intake_id': rec.id,
                    'livestock_line_id': line.id,
                    'gate_entry_id': rec.gate_entry_id.id,
                    'purchase_id': rec.purchase_id.id,
                    'company_id': rec.company_id.id,
                }
                if line.health_check_result == 'fit':
                    line.carcass_id = Carcass.create(vals)
                    continue
                # The inspector's health check already decided this animal is a suspect, so whoever creates the
                # records may start it as retained.
                vals.update({
                    'is_suspect': True,
                    'state': 'retained',
                    'retained_datetime': fields.Datetime.now(),
                    'inspector_id': rec.inspector_id.id,
                    'rejection_reason_id': line.rejection_reason_id.id,
                    'rejection_reason': line.note or False,
                })
                carcass = Carcass.sudo().create(vals)
                line.carcass_id = carcass
                carcass.message_post(body=_(
                    'Slaughtered separately as a suspect at the health check of %(intake)s: %(reason)s. '
                    'Retained until the inspector decides.',
                    intake=rec.name, reason=carcass._reason_text()))
            rec._finish_if_ready()
        return self.action_view_carcasses()

    def action_view_carcasses(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Carcasses'),
            'res_model': 'carcass.intake',
            'view_mode': 'list,form',
            'domain': [('livestock_intake_id', '=', self.id)],
            'context': {'default_livestock_intake_id': self.id},
        }

    def action_cancel(self):
        for rec in self:
            if rec.state == 'done':
                raise UserError(_('Animals already sent to processing cannot be cancelled.'))
            rec.qc_check_ids.sudo().filtered(lambda c: c.state in ('draft', 'in_progress')).action_cancel()
            rec.state = 'cancel'


class LivestockIntakeLine(models.Model):
    _name = 'livestock.intake.line'
    _description = 'Live Animal Intake Line'
    _rec_name = 'tag_number'
    _order = 'id'

    intake_id = fields.Many2one('livestock.intake', string='Intake', required=True, ondelete='cascade')
    tag_number = fields.Char(string='Tag / Batch No.', copy=False,
                             help='An animal tag, or a batch / crate number when many animals are counted together. '
                                  'Leave it empty and a batch number (BAT/year/number) is given when the line is saved.')
    product_id = fields.Many2one(
        'product.product', string='Animal', compute='_compute_product_id', store=True, readonly=False,
        help='The ordered animal of this line. Its health check uses the template of this product. Chosen by itself '
             'when the order has one animal product.')
    animal_count = fields.Integer(string='Count', default=1, required=True,
                                  help='1 for a single animal. For poultry and other batches, the number in the batch.')
    dead_count = fields.Integer(string='Dead on Arrival',
                                help='Animals of this batch that arrived dead. They are not processed.')
    average_weight = fields.Float(string='Average Weight (kg)', compute='_compute_average_weight',
                                  digits=(10, 3))
    sex = fields.Selection([('male', 'Male'), ('female', 'Female'), ('mixed', 'Mixed batch')], string='Sex')
    live_weight = fields.Float(string='Live Weight (kg)', help='Total for the whole line.')
    health_check_result = fields.Selection(
        selection=[
            ('pending', 'Pending'),
            ('fit', 'Fit for Processing'),
            ('held', 'Held for Re-examination'),
            ('rejected', 'Rejected'),
            ('dead', 'Dead on Arrival'),
        ],
        string='Health Check Result', default='pending', required=True)
    rejection_reason_id = fields.Many2one(
        'carcass.rejection.reason', string='Reason', domain="[('applies_to', 'in', ('animal', 'both'))]",
        help='Why the animals were rejected or held back at the health check.')
    outcome = fields.Selection(
        selection=[
            ('separate_slaughter', 'Slaughtered separately (suspect)'),
            ('condemned', 'Condemned and disposed of'),
        ],
        string='Outcome',
        help='What happens to a rejected animal. Condemned animals, like animals that arrived dead, need a disposal record.')
    disposal_ids = fields.One2many('livestock.disposal', 'line_id', string='Disposal Records')
    needs_disposal = fields.Boolean(compute='_compute_disposal', help='A dead or condemned animal that has to be disposed of.')
    disposed_weight = fields.Float(string='Disposed (kg)', compute='_compute_disposal', digits=(10, 3),
                                   help='Weight of the confirmed disposal records.')
    disposal_complete = fields.Boolean(compute='_compute_disposal')
    note = fields.Char(string='Remarks')
    carcass_id = fields.Many2one('carcass.intake', string='Carcass', readonly=True, copy=False)
    qc_check_id = fields.Many2one('fp.quality.check', string='Health Check', compute='_compute_qc_check_id')

    @api.depends('intake_id.purchase_id')
    def _compute_product_id(self):
        for line in self:
            animals = line.intake_id.fp_animal_product_ids._origin  # an unsaved form holds copies of them
            if line.product_id._origin not in animals or len(animals) == 1:
                line.product_id = animals if len(animals) == 1 else False

    species = fields.Selection(
        SPECIES, string='Species', compute='_compute_species', store=True, readonly=False,
        help='Of the ordered animal. The carcass is stocked as the carcass product of this species.')

    @api.depends('product_id', 'intake_id.species', 'intake_id.purchase_id')
    def _compute_species(self):
        for line in self:
            own = line.product_id.fp_species if line.intake_id.fp_several_animals else False
            line.species = own or line.intake_id.species

    fp_ordered_weight = fields.Float(
        string='Ordered (kg)', compute='_compute_fp_ordered_weight', compute_sudo=True, digits=(12, 3),
        help='The weight of this animal product on the purchase order.')

    @api.depends('product_id', 'intake_id.purchase_id.order_line.product_qty')
    def _compute_fp_ordered_weight(self):
        for line in self:
            line.fp_ordered_weight = line.intake_id.purchase_id._fp_ordered_weight(line.product_id)

    def _fp_weights(self):
        """{line: weight}. Lines of an intake that has no line weights share its weighbridge weight by the number of
        animals; that is only possible for one kind of animal on a truck that brought nothing else."""
        weights = {}
        for line in self:
            intake = line.intake_id
            if intake.line_weight_total:
                weights[line] = line.live_weight
            elif intake.weighbridge_weight and not intake.fp_shared_truck and not intake.fp_several_animals:
                weights[line] = intake.weighbridge_weight * line.animal_count / (intake.received_count or 1)
        return weights

    def _fp_results(self):
        """{line: (accepted weight, rejected weight)}: of the carcass once it is inspected, until then of the living
        animals. The weight lost by slaughter is neither accepted nor rejected."""
        carcasses = self.env['carcass.intake'].sudo().search([
            ('livestock_line_id', 'in', self.ids), ('state', '!=', 'cancel')]) if self else self.env['carcass.intake']
        results = {}
        for line, weight in self._fp_weights().items():
            accepted = weight * line._fp_accepted_share()
            rejected = weight - accepted
            own = carcasses.filtered(lambda c, l=line: c.livestock_line_id == l)
            if own and all(c.state == 'inspected' for c in own):
                # never more than the living animals weighed: that is a mistyped carcass weight
                rejected += min(sum(own.mapped('rejected_weight')), accepted)
                accepted = min(sum(own.mapped('accepted_weight')), accepted)
            results[line] = accepted, rejected
        return results

    def _fp_accepted_share(self):
        """The part of the line that is accepted: dead and condemned animals are not received."""
        self.ensure_one()
        if self.health_check_result == 'dead' or (
                self.health_check_result == 'rejected' and self.outcome == 'condemned'):
            return 0.0
        return (self.animal_count - self.dead_count) / self.animal_count if self.animal_count else 1.0

    def _fp_health_template(self):
        """The template of the health check of this line: the one of its animal, else the one for every animal."""
        self.ensure_one()
        intake = self.intake_id
        if not intake.fp_several_animals and intake.qc_template_id:
            return intake.qc_template_id
        if intake.fp_several_animals and not self.product_id:
            raise UserError(_('Order %(order)s has several animals. Choose the animal of line %(tag)s first.',
                              order=intake.sudo().purchase_id.name, tag=self.tag_number))
        return self.env['fp.quality.test.template']._fp_require_intake_template('livestock', self.product_id)

    @api.depends('intake_id.qc_check_ids.state', 'intake_id.qc_check_ids.livestock_line_id')
    def _compute_qc_check_id(self):
        for line in self:
            line.qc_check_id = line.intake_id.qc_check_ids.sudo().filtered(
                lambda c: c.livestock_line_id == line and c.state != 'cancel')[:1]

    _INSPECTOR_FIELDS = {'health_check_result', 'rejection_reason_id', 'outcome'}

    def _needs_carcass(self):
        """The line still has to be turned into a carcass record: fit animals, and rejected animals that were
        slaughtered separately as suspects."""
        self.ensure_one()
        wanted = self.health_check_result == 'fit' or (
            self.health_check_result == 'rejected' and self.outcome == 'separate_slaughter')
        return wanted and not self.carcass_id and self.animal_count > self.dead_count

    @api.depends('health_check_result', 'outcome', 'live_weight', 'disposal_ids.weight', 'disposal_ids.state')
    def _compute_disposal(self):
        for line in self:
            confirmed = line.disposal_ids.filtered(lambda d: d.state == 'done')
            line.needs_disposal = line.health_check_result == 'dead' or (
                line.health_check_result == 'rejected' and line.outcome == 'condemned')
            line.disposed_weight = sum(confirmed.mapped('weight'))
            line.disposal_complete = not line.needs_disposal or bool(
                confirmed and float_compare(line.disposed_weight, line.live_weight, precision_digits=3) >= 0)

    def _check_inspector_vals(self, vals_list):
        for vals in vals_list:
            if vals.get('rejection_reason_id') or vals.get('outcome') \
                    or vals.get('health_check_result', 'pending') != 'pending':
                self.env['fp.inspection.rights.mixin']._check_can_inspect()
                break

    def findings_counts(self):
        """The animals of the line by outcome: dead on arrival, rejected, held back, fit or still pending."""
        self.ensure_one()
        counts = {'dead': 0, 'rejected': 0, 'held': 0, 'fit': 0, 'pending': 0}
        if self.health_check_result == 'dead':
            counts['dead'] = self.animal_count
            return counts
        counts['dead'] = self.dead_count
        counts[self.health_check_result] = self.animal_count - self.dead_count
        return counts

    @api.model_create_multi
    def create(self, vals_list):
        self._check_inspector_vals(vals_list)
        Sequence = self.env['ir.sequence']
        for vals in vals_list:
            if not (vals.get('tag_number') or '').strip():
                vals['tag_number'] = Sequence.next_by_code('livestock.intake.line') or _('New')
        lines = super().create(vals_list)
        # animals added in lairage get their own health check
        lines.intake_id.filtered(lambda i: i.state == 'lairage' and i.qc_check_ids)._fp_create_qc_check()
        return lines

    def write(self, vals):
        if vals.keys() & self._INSPECTOR_FIELDS:
            self.env['fp.inspection.rights.mixin']._check_can_inspect()
        return super().write(vals)

    @api.constrains('tag_number')
    def _check_tag_number(self):
        if any(not (line.tag_number or '').strip() for line in self):
            raise ValidationError(_('The tag / batch number cannot be empty.'))

    _tag_uniq = models.Constraint(
        'unique(intake_id, tag_number)',
        'The same tag or batch number appears twice in one intake.',
    )

    @api.depends('live_weight', 'animal_count')
    def _compute_average_weight(self):
        for line in self:
            line.average_weight = line.live_weight / line.animal_count if line.animal_count else 0.0

    @api.constrains('live_weight')
    def _check_weight(self):
        if any(line.live_weight < 0 for line in self):
            raise ValidationError(_('Live weight cannot be negative.'))

    @api.constrains('animal_count', 'dead_count')
    def _check_counts(self):
        for line in self:
            if line.animal_count < 1:
                raise ValidationError(_('The count of a line must be at least 1.'))
            if not 0 <= line.dead_count <= line.animal_count:
                raise ValidationError(_('Dead on arrival must be between 0 and the count of the line.'))


class StockLot(models.Model):
    _inherit = 'stock.lot'

    fp_carcass_id = fields.Many2one('carcass.intake', string='Carcass Record', readonly=True, copy=False,
                                    index='btree_not_null', ondelete='set null')
    fp_holding_reference = fields.Char(related='fp_carcass_id.holding_reference', string='Farm / Holding No.')
    fp_use_restriction = fields.Char(
        string='Use Restriction', copy=False, readonly=True,
        help='A condition on how this lot may be used, for example "Cook only" for a carcass passed on that condition. '
             'A restricted lot cannot be delivered to a customer or invoiced as it is. It can still be moved '
             'internally and used in production (cooking).')

    @api.model
    def fp_assert_usable(self, lots, action, record=None):
        """A lot with a use restriction (for example "Cook only") cannot be delivered or invoiced as it is.
        A Food Processing Manager can continue for one delivery by giving a reason, which is logged."""
        result = super().fp_assert_usable(lots, action, record=record)
        restricted = lots.filtered('fp_use_restriction') if action in ('deliver', 'invoice') else lots.browse()
        if not restricted:
            return result
        messages = [
            _('Lot %(lot)s is restricted (%(restriction)s) and cannot be delivered or invoiced as it is.',
              lot=lot.name, restriction=lot.fp_use_restriction)
            for lot in restricted
        ]
        reason = self.env.context.get('fp_override_reason')
        if reason:
            self.env['fp.override'].check_override_allowed()
            for lot in restricted:
                self.env['fp.override'].log(action, lot, messages, reason)
            return True
        raise UserError('\n'.join(messages))


class CarcassIntake(models.Model):
    _name = 'carcass.intake'
    _findings_report = 'fp_procurement.action_report_carcass_findings'
    _findings_template = 'fp_procurement.mail_template_carcass_findings'
    _description = 'Carcass Intake'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'fp.inspection.rights.mixin']
    _order = 'id desc'

    name = fields.Char(string='Reference', required=True, copy=False, readonly=True,
                       default=lambda self: _('New'))
    state = fields.Selection(
        selection=[
            ('draft', 'Awaiting Inspection'),
            ('retained', 'Retained'),
            ('disposal', 'Awaiting Disposal'),
            ('inspected', 'Inspected'),
            ('cancel', 'Cancelled'),
        ],
        string='Status', default='draft', required=True, tracking=True, copy=False,
        help='Awaiting Inspection: weighed and waiting for the inspector. Retained: held back while the inspector '
             'decides. Awaiting Disposal: decided, but the rejected part has not been disposed of yet. '
             'Inspected: finished, and the accepted weight is in stock.')
    company_id = fields.Many2one('res.company', string='Company', required=True,
                                 default=lambda self: self.env.company)
    livestock_enabled = fields.Boolean(related='company_id.fp_livestock_enabled')
    product_id = fields.Many2one('product.product', string='Carcass Product', tracking=True,
                                 domain="[('tracking', '=', 'lot'), ('is_storable', '=', True)]",
                                 compute='_compute_product_id', store=True, readonly=False,
                                 help='The stock product the passed carcass becomes a lot of. Follows the species.')
    location_id = fields.Many2one('stock.location', string='Store In',
                                  domain="[('usage', '=', 'internal'), ('company_id', 'in', (company_id, False))]",
                                  compute='_compute_location_id', store=True, readonly=False, precompute=True,
                                  help='Where the accepted carcass goes into stock.')
    lot_id = fields.Many2one('stock.lot', string='Stock Lot', readonly=True, copy=False, ondelete='restrict',
                             help='Lot created for the accepted carcass once it passes inspection.')
    lot_status = fields.Selection(related='lot_id.fp_status', string='Lot Status')
    hold_id = fields.Many2one('fp.hold', string='Hold', readonly=True, copy=False)
    partner_id = fields.Many2one('res.partner', string='Vendor', required=True, tracking=True,
                                 domain=[('is_company', '=', True)])
    gate_entry_id = fields.Many2one('gate.entry', string='Gate Entry', tracking=True,
                                    domain="[('partner_id', '=', partner_id)]")
    fp_gate_entry_enabled = fields.Boolean(related='company_id.fp_gate_entry_enabled')
    purchase_id = fields.Many2one(
        'purchase.order', string='Purchase Order', compute='_compute_purchase_id', store=True, readonly=False,
        index='btree_not_null', tracking=True, domain="[('partner_id', '=', partner_id), ('state', 'in', ('purchase', 'done'))]",
        help='The order the carcass or its animal was bought on: the one of the gate entry or animal intake, or '
             'chosen here without them.')
    species = fields.Selection(SPECIES, string='Species', required=True, default='cattle', tracking=True)
    piece_count = fields.Integer(string='Number of Carcasses', default=1, required=True,
                                 help='1 for a single carcass. For poultry the record can cover a whole batch of birds.')
    average_carcass_weight = fields.Float(string='Average Carcass Weight (kg)', compute='_compute_weights',
                                          digits=(10, 3),
                                          help='Cold weight (or hot weight if there is none) divided by the number of carcasses.')
    is_suspect = fields.Boolean(
        string='Suspect', readonly=True, copy=False, tracking=True,
        help='The animal was rejected at the health check and slaughtered separately. The carcass is retained '
             'until the inspector decides: pass it, trim it, restrict it to cooking, or reject it.')
    carcass_number = fields.Char(string='Carcass No.', required=True, tracking=True,
                                 help='Stays with the carcass and all its parts until inspection is finished.')
    holding_reference = fields.Char(string='Farm / Holding No.',
                                    help='Origin of the animal; filled from the live intake when there is one.')
    livestock_intake_id = fields.Many2one('livestock.intake', string='Animal Intake', readonly=True,
                                          copy=False, ondelete='restrict')
    livestock_line_id = fields.Many2one('livestock.intake.line', string='Animal', readonly=True,
                                        copy=False, ondelete='restrict')
    live_weight = fields.Float(related='livestock_line_id.live_weight', string='Live Weight (kg)',
                               help='Weight of the animal alive, before processing. Copied from the live intake line.')
    hot_weight = fields.Float(string='Hot Carcass Weight (kg)', tracking=True,
                              help='Carcass weighed right after processing and dressing (hide, head, feet and organs '
                                   'removed), while still warm. The yield is worked out from this.')
    fp_ordered_weight = fields.Float(
        string='Ordered (kg)', compute='_compute_fp_ordered_weight', compute_sudo=True, digits=(12, 3),
        help='The weight of this product on the purchase order.')
    fp_can_correct_weight = fields.Boolean(compute='_compute_fp_can_correct_weight', compute_sudo=True)
    cold_weight = fields.Float(string='Cold Carcass Weight (kg)',
                               help='Same carcass weighed again after chilling, usually after 24 hours. It is lower '
                                    'than the hot weight because moisture is lost. When filled, it is used instead of '
                                    'the hot weight for the accepted weight.')
    rejected_weight = fields.Float(string='Rejected Weight (kg)',
                                    help='Weight of the parts the inspector rejects at inspection and that are '
                                         'trimmed off and destroyed. It cannot be more than the carcass weight.')
    accepted_weight = fields.Float(string='Accepted Weight (kg)', compute='_compute_weights', store=True,
                                   help='Weight that goes into stock: cold weight (or hot weight if there is no cold '
                                        'weight) minus the rejected weight. Zero when the whole carcass is rejected.')
    yield_percent = fields.Float(string='Yield (%)', compute='_compute_weights', store=True,
                                 help='Hot carcass weight as a share of live weight. Empty without a live weight.')
    chill_temperature = fields.Float(string='Chill Temperature (°C)',
                                     help='Temperature the carcass was chilled to, kept for the food-safety record.')
    grade = fields.Char(string='Grade', help='Quality grade given to the carcass, for example a conformation or fat class.')
    inspection_result = fields.Selection(
        selection=[
            ('pending', 'Pending'),
            ('passed', 'Passed'),
            ('partial', 'Passed After Trimming'),
            ('cook_only', 'Passed for Cooking Only'),
            ('rejected', 'Rejected'),
        ],
        string='Inspection Result', default='pending', required=True, tracking=True,
        help='Passed: all of it goes into stock. Passed After Trimming: the affected part is cut off and rejected, '
             'the rest goes into stock once the rejected part has been disposed of. Passed for Cooking Only: goes '
             'into stock with a cook-only restriction. Rejected: the whole carcass is rejected and disposed of.')
    rejection_reason_id = fields.Many2one(
        'carcass.rejection.reason', string='Reason', tracking=True,
        domain="[('applies_to', 'in', ('carcass', 'both'))]",
        help='Why the carcass was retained, trimmed, restricted or rejected.')
    rejection_reason = fields.Text(string='Details')
    retained_datetime = fields.Datetime(string='Retained On', readonly=True, copy=False)
    disposal_ids = fields.One2many('carcass.disposal', 'carcass_id', string='Disposal Records')
    disposed_weight = fields.Float(string='Disposed Weight (kg)', compute='_compute_disposed_weight', digits=(10, 3),
                                   help='Total weight recorded as disposed of. It must cover the rejected weight.')
    inspector_id = fields.Many2one('res.users', string='Inspector', tracking=True)
    inspected_datetime = fields.Datetime(string='Inspected On', readonly=True, copy=False)
    ncr_id = fields.Many2one('arrival.ncr', string='Arrival Note', readonly=True, copy=False,
                             help='Older arrival note. New findings raise a quality NCR instead (see NCR).')
    fp_ncr_id = fields.Many2one('fp.ncr', string='NCR', readonly=True, copy=False,
                                help='Quality non-conformance report that lists this carcass. One report is shared by '
                                     'every carcass of the same gate entry that fails inspection.')

    qc_check_ids = fields.One2many('fp.quality.check', 'carcass_id', string='Inspection Checks', copy=False)
    qc_check_id = fields.Many2one('fp.quality.check', string='Inspection Check', compute='_compute_qc_check')
    qc_check_count = fields.Integer(compute='_compute_qc_check')

    @api.depends('state', 'inspection_result', 'purchase_id.picking_ids.state')
    def _compute_fp_can_correct_weight(self):
        """A wrong weight of bought meat can be put right until the meat is received."""
        for rec in self:
            rec.fp_can_correct_weight = rec.state in ('draft', 'retained') or bool(
                rec.state == 'inspected' and rec.inspection_result != 'rejected' and rec._fp_is_bought()
                and not any(m.state == 'done' and m.product_id == rec.product_id
                            for m in rec.purchase_id.picking_ids.move_ids))

    @api.depends('product_id', 'livestock_intake_id', 'purchase_id.order_line.product_qty')
    def _compute_fp_ordered_weight(self):
        for rec in self:  # the carcass of a live animal was not ordered itself
            rec.fp_ordered_weight = 0.0 if rec.livestock_intake_id \
                else rec.purchase_id._fp_ordered_weight(rec.product_id)

    @api.depends('qc_check_ids.state')
    def _compute_qc_check(self):
        for rec in self:
            live = rec.qc_check_ids.sudo().filtered(lambda c: c.state != 'cancel')
            rec.qc_check_id = live[:1]
            rec.qc_check_count = len(rec.qc_check_ids)

    @api.model
    def default_get(self, fields):
        """A new carcass cannot be started before its inspection is configured."""
        if self.env.company.fp_carcass_enabled:
            self.env['fp.quality.test.template']._fp_require_intake_template(
                'carcass', self.env['product.product'].browse(self.env.context.get('default_product_id')))
        return super().default_get(fields)

    def _fp_match_products(self):
        """The product the inspection template is looked up by: the one that was ordered. For a carcass of a live
        animal that is the animal, not the product its meat is stocked as."""
        if self.livestock_intake_id:
            return self.livestock_line_id.product_id or self.livestock_intake_id.fp_animal_product_ids
        return self.product_id

    def _fp_sync_qc_check(self):
        """The product of the carcass was changed: its open inspection check follows, with the template of the new
        product when the one it has is made for another."""
        for rec in self:
            for check in rec.qc_check_ids.sudo().filtered(lambda c: c.state in ('draft', 'in_progress')):
                if check.product_id == rec.product_id:
                    continue
                check.product_id = rec.product_id
                products = rec._fp_match_products()
                if not check.template_id.product_id or check.template_id.product_id in products:
                    continue
                if check.state != 'draft':
                    raise UserError(_('Inspection check %s has started with the template of another product. Cancel '
                                      'the carcass and create it again.', check.name))
                check.template_id = self.env['fp.quality.test.template']._fp_require_intake_template('carcass', products)
                check.action_generate_lines()

    def _fp_create_qc_check(self):
        """The inspection check of the carcass, from the carcass template of its product, else the one for all. A
        carcass always gets one: its product cannot be received or stocked without it."""
        for rec in self.filtered(lambda r: not r.qc_check_id):
            template = self.env['fp.quality.test.template']._fp_require_intake_template(
                'carcass', rec._fp_match_products())
            self.env['fp.quality.check'].sudo().create({
                'check_type': 'carcass', 'carcass_id': rec.id, 'origin': rec.name, 'product_id': rec.product_id.id,
                'template_id': template.id, 'blocking': False, 'company_id': rec.company_id.id,
                'user_id': self.env.user.id,
            })

    def action_view_qc_checks(self):
        self.ensure_one()
        action = {
            'type': 'ir.actions.act_window', 'name': _('Inspection Check'), 'res_model': 'fp.quality.check',
            'domain': [('carcass_id', '=', self.id)], 'context': {'default_check_type': 'carcass'},
        }
        if self.qc_check_count == 1:
            action.update(view_mode='form', res_id=self.qc_check_ids.id)
        else:
            action['view_mode'] = 'list,form'
        return action

    def action_create_qc_check(self):
        self._fp_create_qc_check()
        return self.action_view_qc_checks()

    _carcass_number_uniq = models.Constraint(
        'unique(company_id, carcass_number)',
        'This carcass number already exists.',
    )

    @api.depends('hot_weight', 'cold_weight', 'rejected_weight', 'live_weight', 'inspection_result',
                 'piece_count')
    def _compute_weights(self):
        for rec in self:
            base = rec.cold_weight or rec.hot_weight
            rec.average_carcass_weight = base / rec.piece_count if rec.piece_count else 0.0
            if rec.inspection_result == 'rejected':
                rec.accepted_weight = 0.0
            else:
                rec.accepted_weight = max(base - rec.rejected_weight, 0.0)
            rec.yield_percent = (rec.hot_weight / rec.live_weight * 100.0) if rec.live_weight else 0.0

    @api.depends('disposal_ids.weight')
    def _compute_disposed_weight(self):
        for rec in self:
            rec.disposed_weight = sum(rec.disposal_ids.mapped('weight'))

    @api.depends('species', 'purchase_id')
    def _compute_product_id(self):
        for rec in self:
            order = rec.sudo().purchase_id if not rec.livestock_intake_id else self.env['purchase.order']
            meat = order.order_line.product_id.filtered('fp_is_meat')
            if meat:  # bought meat is stocked as the product of its order, whatever the species
                rec.product_id = rec.product_id if rec.product_id in meat else meat[:1]
                continue
            if not rec.product_id or rec.state == 'draft':
                rec.product_id = self.env.ref('fp_procurement.product_carcass_%s' % (rec.species or 'other'),
                                              raise_if_not_found=False) or rec.product_id

    @api.depends('company_id')
    def _compute_location_id(self):
        for rec in self:
            if not rec.location_id:
                warehouse = self.env['stock.warehouse'].search([('company_id', '=', rec.company_id.id)], limit=1)
                rec.location_id = warehouse.lot_stock_id

    @api.constrains('piece_count')
    def _check_piece_count(self):
        if any(rec.piece_count < 1 for rec in self):
            raise ValidationError(_('The number of carcasses must be at least 1.'))

    @api.constrains('hot_weight', 'cold_weight', 'rejected_weight')
    def _check_weights(self):
        for rec in self:
            if min(rec.hot_weight, rec.cold_weight, rec.rejected_weight) < 0:
                raise ValidationError(_('Weights cannot be negative.'))
            if rec.rejected_weight > (rec.cold_weight or rec.hot_weight):
                raise ValidationError(_('The rejected weight cannot be more than the carcass weight.'))

    @api.depends('gate_entry_id.purchase_id', 'livestock_intake_id.purchase_id')
    def _compute_purchase_id(self):
        for rec in self:
            rec.purchase_id = (rec.gate_entry_id.purchase_id or rec.livestock_intake_id.purchase_id
                               or rec.purchase_id)

    @api.onchange('livestock_line_id')
    def _onchange_livestock_line_id(self):
        if self.livestock_line_id:
            self.carcass_number = self.livestock_line_id.tag_number

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            company = self.env['res.company'].browse(vals.get('company_id') or self.env.company.id)
            if not company.fp_carcass_enabled:
                raise UserError(_(
                    'Carcass intake is switched off for %s. Turn it on in Settings > Food Processing first.',
                    company.display_name,
                ))
            if vals.get('name', _('New')) == _('New'):
                vals['name'] = self.env['ir.sequence'].next_by_code('carcass.intake') or _('New')
            if not vals.get('carcass_number'):
                vals['carcass_number'] = vals['name']
            if vals.get('livestock_intake_id') and not vals.get('holding_reference'):
                vals['holding_reference'] = self.env['livestock.intake'].browse(
                    vals['livestock_intake_id']).holding_reference
            if vals.get('inspection_result', 'pending') != 'pending' or vals.get('rejected_weight') \
                    or vals.get('rejection_reason_id'):
                self._check_can_inspect()
        carcasses = super().create(vals_list)
        carcasses._fp_create_qc_check()  # the inspection is done there first
        return carcasses

    # What the inspector decides. Operators weigh the carcass; they do not decide on it.
    _INSPECTOR_FIELDS = {'inspection_result', 'rejected_weight', 'rejection_reason_id', 'rejection_reason'}

    def write(self, vals):
        if vals.keys() & self._INSPECTOR_FIELDS:
            self._check_can_inspect()
        res = super().write(vals)
        if vals.keys() & {'product_id', 'species', 'purchase_id'}:
            self._fp_sync_qc_check()
        if vals.keys() & {'hot_weight', 'cold_weight', 'rejected_weight', 'product_id', 'location_id'}:
            self._fp_auto_complete()  # what the inspection was still waiting for
            self._fp_update_receipt()  # a corrected weight of a finished one
        return res

    def _fp_auto_complete(self):
        """Once the inspection check is done, the carcass moves to Inspected and gets its lot by itself. When
        something is still missing (the weight, the trimmed weight), it says so in the chatter and tries again
        when that is entered."""
        if self.env.context.get('fp_completing'):
            return
        for rec in self:
            if rec.state not in ('draft', 'retained') or rec.inspection_result == 'pending' \
                    or rec.sudo().qc_check_id.state not in ('pass', 'fail'):
                continue
            try:
                with self.env.cr.savepoint():
                    rec.sudo().action_complete_inspection()  # the inspector decided in the check
            except UserError as error:
                rec.message_post(body=_('The inspection is not completed automatically yet: %s', error.args[0]))

    def _carcass_weight(self):
        self.ensure_one()
        return self.cold_weight or self.hot_weight

    def _reason_text(self):
        self.ensure_one()
        return ' - '.join(filter(None, [self.rejection_reason_id.name, self.rejection_reason]))

    def _raise_inspection_ncr(self):
        """Record a failed carcass on a quality NCR (fp_base) and return it.

        The carcasses of one gate entry share a single NCR for as long as it is not closed, with one line
        per carcass, so quality reviews a delivery once. A carcass without a gate entry gets its own NCR.
        A whole carcass rejected makes the NCR major; a partial or cook-only finding is minor.
        """
        self.ensure_one()
        line = _(
            'Carcass %(num)s (%(ref)s): %(result)s. %(reason)s',
            num=self.carcass_number, ref=self.name,
            result=dict(self._fields['inspection_result'].selection)[self.inspection_result],
            reason=self._reason_text(),
        )
        severity = 'major' if self.inspection_result == 'rejected' else 'minor'
        Ncr = self.env['fp.ncr'].sudo()
        source = self.gate_entry_id or self
        ncr = Ncr.search([
            ('source_model', '=', source._name), ('source_res_id', '=', source.id),
            ('state', '!=', 'closed'), ('company_id', '=', self.company_id.id),
        ], limit=1) if self.gate_entry_id else Ncr
        if ncr:
            ncr.description = '%s\n%s' % (ncr.description, line)
            if severity == 'major' and ncr.severity != 'major':
                ncr.severity = 'major'
            return ncr
        return Ncr.create({
            'description': _('Carcass inspection findings:\n%s', line),
            'source': 'fp_procurement',
            'source_model': source._name,
            'source_res_id': source.id,
            'severity': severity,
            'company_id': self.company_id.id,
        })

    def action_retain(self):
        """Hold the carcass back while the inspector decides. Nothing is released to stock."""
        self._check_can_inspect()
        for rec in self:
            if rec.state != 'draft':
                raise UserError(_('Only carcasses awaiting inspection can be retained.'))
            if not rec.rejection_reason_id:
                raise UserError(_('Choose the reason for retaining the carcass.'))
            rec.write({
                'state': 'retained',
                'retained_datetime': fields.Datetime.now(),
                'inspector_id': rec.inspector_id.id or self.env.user.id,
            })
            rec.message_post(body=_('Carcass retained: %s', rec._reason_text()))

    def _check_decision(self):
        self.ensure_one()
        if self.state not in ('draft', 'retained'):
            raise UserError(_('Only carcasses awaiting inspection or retained can be inspected.'))
        if self.inspection_result == 'pending':
            raise UserError(_('Choose the inspection result first.'))
        if not self._carcass_weight():
            raise UserError(_('Record the carcass weight first.'))
        if self.inspection_result != 'passed' and not self.rejection_reason_id:
            raise UserError(_('Choose the reason for the decision.'))
        if self.inspection_result == 'passed' and self.rejected_weight:
            raise UserError(_('A passed carcass has no rejected weight. Choose "Passed After Trimming" '
                              'if a part was cut off.'))
        if self.inspection_result == 'partial' and self.rejected_weight <= 0:
            raise UserError(_('Enter the weight of the part that was trimmed off and rejected.'))

    def _check_qc_done(self):
        """The decision comes after the inspection check is done, and agrees with it."""
        self.ensure_one()
        check = self.qc_check_id
        if not check:
            raise UserError(_('Make the inspection check of carcass %s first (button Create Inspection Check).',
                              self.carcass_number))
        if check.state not in ('pass', 'fail'):
            raise UserError(_('Complete the inspection check %(check)s of carcass %(num)s first.',
                              check=check.name, num=self.carcass_number))
        if check.state == 'pass' and self.inspection_result != 'passed':
            raise UserError(_('The inspection check %s passed, so the carcass can only be passed.', check.name))
        if check.state == 'fail' and self.inspection_result == 'passed':
            raise UserError(_('The inspection check %s failed: choose trimming, cooking only or rejection.',
                              check.name))

    def action_complete_inspection(self):
        """Record the inspector's decision. A carcass with a rejected part then waits for its disposal;
        any other carcass is finished here."""
        self._check_can_inspect()
        # The button saves the form first, and a weight that is saved then can already have finished the inspection
        # (see _fp_auto_complete): nothing is left to do for such a carcass.
        for rec in self.filtered(lambda r: r.state not in ('inspected', 'disposal')).with_context(fp_completing=True):
            rec._check_decision()
            rec._check_qc_done()
            if rec.inspection_result == 'rejected':
                rec.rejected_weight = rec._carcass_weight()  # the whole carcass has to be disposed of
            if rec.inspection_result != 'passed':
                rec.fp_ncr_id = rec.fp_ncr_id or rec._raise_inspection_ncr()
            rec.write({
                'state': 'disposal' if rec.rejected_weight > 0 else 'inspected',
                'inspector_id': rec.inspector_id.id or self.env.user.id,
                'inspected_datetime': fields.Datetime.now(),
            })
            rec._create_stock_lot()
            rec._fp_update_receipt()

    def _fp_update_receipt(self):
        """Finished here: the receipt of the order takes in the accepted weight, of bought meat and of live animals
        (what is left of an animal after slaughter is what is received)."""
        for rec in self.filtered(lambda r: r.state == 'inspected' and r.purchase_id):
            products = rec.livestock_line_id.product_id or rec.livestock_intake_id.fp_animal_product_ids \
                if rec.livestock_intake_id else rec.product_id if rec._fp_is_bought() else ()
            for product in products:
                rec.purchase_id._fp_set_accepted_quantity(product)

    def action_confirm_disposal(self):
        """The rejected part has been disposed of: finish the carcass and release the hold on the rest."""
        self._check_can_inspect()
        for rec in self:
            if rec.state != 'disposal':
                raise UserError(_('Only carcasses waiting for disposal can be confirmed.'))
            if not rec.disposal_ids:
                raise UserError(_('Record how the rejected part was disposed of first.'))
            if float_compare(rec.disposed_weight, rec.rejected_weight, precision_digits=3) < 0:
                raise UserError(_(
                    'The disposed weight (%(done).3f kg) is less than the rejected weight (%(rejected).3f kg).',
                    done=rec.disposed_weight, rejected=rec.rejected_weight))
            rec.hold_id.filtered(lambda h: h.state == 'open').sudo().action_close(
                'release', _('The rejected part of carcass %s was disposed of.', rec.carcass_number))
            rec.state = 'inspected'
            rec.message_post(body=_('Rejected part disposed of (%.3f kg).', rec.disposed_weight))
            rec._fp_update_receipt()

    def _create_stock_lot(self):
        """A carcass that was not fully rejected becomes a lot of its product, with the accepted
        weight in stock. A lot starts in Quarantine (QA releases it). When a part was trimmed off, the
        lot is held until that part has been disposed of; a cook-only carcass gets a restriction.
        A carcass bought as meat gets no lot and no stock here: both come with the receipt of its order."""
        self.ensure_one()
        if self._fp_is_bought():
            return
        if self.inspection_result == 'rejected' or self.accepted_weight <= 0 or self.lot_id:
            return
        if not self.product_id or not self.location_id:
            raise UserError(_('Choose the carcass product and where to store it before completing the inspection.'))
        # The inspector's decision is what creates the stock, so the bookkeeping does not need stock rights.
        lot = self.env['stock.lot'].sudo().create({
            'name': self.carcass_number,
            'product_id': self.product_id.id,
            'company_id': self.company_id.id,
            'ref': self.holding_reference or False,
            'fp_carcass_id': self.id,
            'fp_use_restriction': _('Cook only') if self.inspection_result == 'cook_only' else False,
        })
        self.lot_id = lot
        self._fp_link_check_to_lot()
        self.env['stock.quant'].sudo()._update_available_quantity(
            self.product_id, self.location_id, self.accepted_weight, lot_id=lot)
        if self.inspection_result == 'partial':
            self.hold_id = self._create_trimming_hold(lot)

    def _fp_link_check_to_lot(self):
        """The inspection check of the carcass is shown on its lot."""
        for rec in self.filtered('lot_id'):
            rec.sudo().qc_check_ids.filtered(lambda c: c.state != 'cancel' and not c.lot_id).lot_id = rec.lot_id

    def _fp_is_bought(self):
        """The order of the carcass receives this same product: it was bought as meat, or the live animal is stocked
        as its own carcass product. The receipt then brings it into stock, not the carcass record."""
        self.ensure_one()
        if self.livestock_intake_id:
            return bool(self.product_id and self.product_id == self.livestock_line_id.product_id)
        return self.product_id in self.sudo().purchase_id.order_line.product_id

    def _create_trimming_hold(self, lot):
        """Hold the lot of a trimmed carcass until the trimmed part is disposed of.

        The hold is filed under the NCR the inspection already raised. ``fp.hold.create_hold`` cannot take
        an NCR, and the "QC check failed" reason would then open a second, major NCR for the same finding.
        A hold created with its NCR set gets no other (``fp.hold._fp_after_raise``), and keeps the
        alert and the lot block every hold gets. The NCR points back at the lot and hold only while it has
        none: an NCR shared by several carcasses of one gate entry keeps the first, so closing the NCR
        never decides a hold it does not show. Each carcass still releases its own hold at disposal."""
        self.ensure_one()
        reason = self.env['fp.hold.reason'].sudo().search([('code', '=', 'qc_failed')], limit=1)
        if not reason:
            raise UserError(_('The hold reason with code "qc_failed" is missing or archived.'))
        ncr = self.fp_ncr_id.sudo()
        hold = self.env['fp.hold'].sudo().create({
            'lot_id': lot.id,
            'reason_id': reason.id,
            'reason_note': _('Carcass %(num)s: part trimmed off, held until it is disposed of. %(reason)s',
                             num=self.carcass_number, reason=self._reason_text()),
            'source_module': 'fp_procurement',
            'release_rule': reason.release_rule,
            'company_id': lot.company_id.id or self.company_id.id,
            'ncr_id': ncr.id,
        })
        if ncr and not ncr.hold_id and not ncr.lot_id:
            ncr.write({'hold_id': hold.id, 'lot_id': lot.id})
        return hold

    def action_view_lot(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Stock Lot'),
            'res_model': 'stock.lot',
            'view_mode': 'form',
            'res_id': self.lot_id.id,
        }

    def action_cancel(self):
        for rec in self:
            if rec.state in ('inspected', 'disposal'):
                raise UserError(_('A carcass that has been inspected cannot be cancelled.'))
            rec.qc_check_ids.sudo().filtered(lambda c: c.state in ('draft', 'in_progress')).action_cancel()
            rec.state = 'cancel'
            line = rec.livestock_line_id.sudo()
            if line.carcass_id == rec:  # the animal needs another carcass
                line.carcass_id = False
                if line.intake_id.state == 'done':
                    line.intake_id.state = 'inspected'
