from odoo import _, api, fields, models
from odoo.exceptions import RedirectWarning, UserError, ValidationError

HEALTH_RESULTS = [
    ('pending', 'Pending'),
    ('fit', 'Fit for Processing'),
    ('held', 'Held for Re-examination'),
    ('rejected', 'Rejected'),
    ('dead', 'Dead on Arrival'),
]
# Fit for Processing is the only result that passes; the others fail the check


PRODUCTION_TYPES = ('in_process', 'finished')


def _fp_production_installed(env):
    return 'fp.process.stage' in env


def _fp_hide_production_types(env, field):
    """Without the production module, do not offer the In-process and Finished Goods types."""
    if field and field.get('selection') and not _fp_production_installed(env):
        field['selection'] = [option for option in field['selection'] if option[0] not in PRODUCTION_TYPES]


def _fp_hide_production_filters(env, arch, view_type):
    """The same for the search filters of those types."""
    if view_type == 'search' and not _fp_production_installed(env):
        for name in PRODUCTION_TYPES:
            for node in arch.xpath("//filter[@name='%s']" % name):
                node.set('invisible', '1')
    return arch


def _fp_hide_unused_types(env, field):
    """Take the types of the features the company does not use out of the description of a selection field, so
    that the web client does not offer them."""
    _fp_hide_production_types(env, field)
    company = env.company
    hidden = {name for name, used in (('vehicle', company.fp_gate_entry_enabled),
                                      ('livestock', company.fp_livestock_enabled),
                                      ('carcass', company.fp_carcass_enabled)) if not used}
    if hidden and field and field.get('selection'):
        field['selection'] = [option for option in field['selection'] if option[0] not in hidden]


class FpQcParameter(models.Model):
    _inherit = 'fp.qc.parameter'

    is_livestock_check = fields.Boolean(
        string='Live Animal Health Check',
        help='A condition of the health check of live animals at intake. It is offered on live animal '
             'specifications and templates only, and not on product ones.')
    is_carcass_check = fields.Boolean(
        string='Carcass Inspection',
        help='A condition of the inspection of a carcass. It is offered on carcass specifications and '
             'templates only, and not on product ones.')

    def _get_view_cache_key(self, view_id=None, view_type='form', **options):
        company = self.env.company
        return super()._get_view_cache_key(view_id, view_type, **options) + (
            company.fp_gate_entry_enabled, company.fp_livestock_enabled, company.fp_carcass_enabled)

    def _get_view(self, view_id=None, view_type='form', **options):
        """Hide the flags of the features the company does not use."""
        arch, view = super()._get_view(view_id, view_type, **options)
        company = self.env.company
        if view_type == 'search' and not company.fp_gate_entry_enabled:
            for node in arch.xpath("//filter[@name='vehicle_inspection']"):
                node.set('invisible', '1')
        for name, used in (('is_vehicle_inspection', company.fp_gate_entry_enabled),
                           ('is_livestock_check', company.fp_livestock_enabled),
                           ('is_carcass_check', company.fp_carcass_enabled)):
            if not used and view_type in ('form', 'list'):
                for node in arch.xpath("//field[@name='%s']" % name):
                    node.set('column_invisible' if view_type == 'list' else 'invisible', '1')
        return arch, view

    @api.constrains('is_livestock_check', 'is_carcass_check')
    def _check_feature_enabled(self):
        """The health check and carcass inspection conditions need their feature switched on in the settings."""
        if self.env.context.get('install_mode'):
            return
        company = self.env.company
        for parameter in self:
            if parameter.is_livestock_check and not company.fp_livestock_enabled:
                raise ValidationError(_('Switch on Livestock intake in the settings to use a health check parameter.'))
            if parameter.is_carcass_check and not company.fp_carcass_enabled:
                raise ValidationError(_('Switch on Carcass intake in the settings to use a carcass inspection '
                                        'parameter.'))


class FpQualitySpec(models.Model):
    _inherit = 'fp.quality.spec'

    spec_type = fields.Selection(
        selection_add=[('livestock', 'Live Animal Health Check'), ('carcass', 'Carcass Inspection')],
        ondelete={'livestock': 'set null', 'carcass': 'set null'})

    def fields_get(self, allfields=None, attributes=None):
        res = super().fields_get(allfields, attributes)
        _fp_hide_unused_types(self.env, res.get('spec_type'))
        return res

    def _fp_product_fits_type(self, product):
        """Live animals: health check, carcass inspection or raw material. Meat: carcass inspection or raw
        material. Other products: neither the health check nor the carcass inspection. A vehicle has no product.
        An animal or carcass specification without product is for all of them."""
        self.ensure_one()
        if self.spec_type == 'vehicle' or not product:
            return not product
        tmpl = product.product_tmpl_id
        if tmpl.fp_is_animal:
            return self.spec_type in ('livestock', 'carcass', 'receipt')
        if tmpl.fp_is_meat:
            return self.spec_type in ('carcass', 'receipt')
        return self.spec_type not in ('livestock', 'carcass')

    def write(self, vals):
        """The templates follow the type of their specification, and so do their transfer options."""
        if 'spec_type' not in vals:
            return super().write(vals)
        templates = self.env['fp.quality.test.template'].sudo().with_context(active_test=False).search(
            [('spec_id', 'in', self.ids)])
        no_transfer = templates.filtered(lambda t: t.check_type in t._FP_NO_TRANSFER_TYPES)
        res = super().write(vals)
        templates._fp_sync_transfer_options(no_transfer)
        return res

    @api.onchange('spec_type')
    def _onchange_spec_type_product(self):
        if self.product_id and not self._fp_product_fits_type(self.product_id):
            self.product_id = False

    @api.constrains('product_id', 'spec_type')
    def _check_animal_product_spec_type(self):
        """The product fits the type, and the animal and carcass types need their feature on in the settings."""
        if self.env.context.get('install_mode'):
            return
        types = dict(self._fields['spec_type']._description_selection(self.env))
        for spec in self:
            if spec.product_id and spec.spec_type != 'vehicle' and not spec._fp_product_fits_type(spec.product_id):
                raise ValidationError(_(
                    '%(product)s cannot have a %(type)s specification. Live animals have a health check, a carcass '
                    'inspection or a raw material specification, and meat a carcass inspection or a raw material one.',
                    product=spec.product_id.display_name, type=types.get(spec.spec_type, '')))
            company = spec.company_id or self.env.company
            if spec.spec_type == 'livestock' and not company.fp_livestock_enabled:
                raise ValidationError(_('Switch on Livestock intake in the settings to use this specification type.'))
            if spec.spec_type == 'carcass' and not company.fp_carcass_enabled:
                raise ValidationError(_('Switch on Carcass intake in the settings to use this specification type.'))


class FpQualityTestTemplate(models.Model):
    _inherit = 'fp.quality.test.template'

    check_type = fields.Selection(
        selection_add=[('livestock', 'Live Animal Health Check'), ('carcass', 'Carcass Inspection')],
        ondelete={'livestock': 'set receipt', 'carcass': 'set receipt'})

    def fields_get(self, allfields=None, attributes=None):
        res = super().fields_get(allfields, attributes)
        _fp_hide_unused_types(self.env, res.get('check_type'))
        return res

    def _get_view(self, view_id=None, view_type='form', **options):
        arch, view = super()._get_view(view_id, view_type, **options)
        return _fp_hide_production_filters(self.env, arch, view_type), view

    # Options of a transfer and its lots. A vehicle, animal or carcass check has neither: they are hidden and off.
    _FP_TRANSFER_OPTIONS = ('blocking', 'auto_create_lot', 'release_on_pass')
    _FP_NO_TRANSFER_TYPES = ('vehicle', 'livestock', 'carcass')

    @api.model_create_multi
    def create(self, vals_list):
        templates = super().create(vals_list)
        templates._fp_clear_transfer_options()
        return templates

    def write(self, vals):
        no_transfer = self.filtered(lambda t: t.check_type in self._FP_NO_TRANSFER_TYPES)
        res = super().write(vals)
        if vals.keys() & {'check_type', 'spec_id', *self._FP_TRANSFER_OPTIONS}:
            self._fp_sync_transfer_options(no_transfer, vals)
        return res

    def _fp_sync_transfer_options(self, no_transfer, chosen=()):
        """After a change of type. ``no_transfer``: the templates that had no transfer options before; those that
        are now a receipt or product template get them on again, unless chosen now."""
        back = no_transfer.filtered(lambda t: t.check_type not in self._FP_NO_TRANSFER_TYPES)
        if back:
            super(FpQualityTestTemplate, back).write(
                {name: True for name in self._FP_TRANSFER_OPTIONS if name not in chosen})
        self._fp_clear_transfer_options()

    def _fp_clear_transfer_options(self):
        templates = self.filtered(lambda t: t.check_type in self._FP_NO_TRANSFER_TYPES
                                  and any(t[name] for name in self._FP_TRANSFER_OPTIONS))
        if templates:
            super(FpQualityTestTemplate, templates).write(dict.fromkeys(self._FP_TRANSFER_OPTIONS, False))

    def _fp_covers(self, product):
        """A template without product is for live animals and meat too."""
        tmpl = product.product_tmpl_id
        if tmpl.fp_is_animal or tmpl.fp_is_meat:
            return True
        return super()._fp_covers(product)

    @api.model
    def _fp_intake_template(self, check_type, products=None):
        """The latest template with tests of the animal health check or the carcass inspection: the one of the
        products, else the one without product, which is for all of them. Never the one of another product."""
        templates = self.search([
            ('check_type', '=', check_type), ('line_ids', '!=', False),
            ('product_id', 'in', (products.ids if products else []) + [False])], order='id desc')
        return (templates.filtered('product_id') or templates)[:1]

    @api.model
    def _fp_has_intake_template(self, check_type):
        return bool(self.sudo().search_count([('check_type', '=', check_type), ('line_ids', '!=', False)], limit=1))

    @api.model
    def _fp_require_intake_template(self, check_type, products=None):
        """The same, or a message saying how to make one: no animal or carcass goes without a quality check.
        While the products are not known yet, it is enough that there is a template at all."""
        template = self.sudo()._fp_intake_template(check_type, products)
        if not products and not template and self._fp_has_intake_template(check_type):
            return template
        if template:
            return template
        if check_type == 'livestock':
            message = _('Configure the live animal health check first: approve a Live Animal Health Check '
                        'specification with its parameters and use Create QC Template on it. Without it the animals '
                        'would have no quality check.')
        else:
            message = _('Configure the carcass inspection first: approve a Carcass Inspection specification with its '
                        'parameters and use Create QC Template on it. Without it the carcass would have no quality '
                        'check.')
        if products and self._fp_has_intake_template(check_type):
            message += '\n\n' + _('The templates there are belong to other products. Make one for %s, or one without '
                                  'product for all.', ', '.join(products.mapped('display_name')))
        if not self.env.user.has_group('fp_base.group_fp_qc'):
            raise UserError(message)
        action = self.env['ir.actions.actions']._for_xml_id('fp_base.action_fp_quality_spec')
        action.update(domain=[('spec_type', '=', check_type)], context={'default_spec_type': check_type})
        raise RedirectWarning(message, action, _('Go to Specifications'))


class StockLot(models.Model):
    _inherit = 'stock.lot'

    def _fp_release_checks(self):
        """The inspector already decided on the carcass (a cooking-only one has a failed check): its inspection
        does not stop the release by the other checks of the lot."""
        return super()._fp_release_checks().filtered(lambda c: not c.carcass_id)


class FpQualityTrigger(models.Model):
    _inherit = 'fp.quality.trigger'

    def fields_get(self, allfields=None, attributes=None):
        res = super().fields_get(allfields, attributes)
        _fp_hide_production_types(self.env, res.get('check_type'))
        return res


class FpQualityCheck(models.Model):
    """The health check of a batch of a live animal intake is a QC check of the base module:
    the tests of the template, and from their results the health result of the batch (all tests pass: fit for
    processing; all fail: rejected; mixed: the inspector chooses, with the reason)."""
    _inherit = 'fp.quality.check'

    check_type = fields.Selection(
        selection_add=[('livestock', 'Live Animal Health Check'), ('carcass', 'Carcass Inspection')],
        ondelete={'livestock': 'set default', 'carcass': 'set default'})
    carcass_id = fields.Many2one(
        'carcass.intake', string='Carcass', copy=False, index='btree_not_null', ondelete='cascade')
    fp_template_product_ids = fields.Many2many(
        'product.product', compute='_compute_fp_template_product_ids',
        help='The products whose templates can be used: for a carcass of a live animal, the animal that was ordered.')
    livestock_intake_id = fields.Many2one(
        'livestock.intake', string='Animal Intake', copy=False, index='btree_not_null', ondelete='cascade')
    livestock_line_id = fields.Many2one(
        'livestock.intake.line', string='Animal / Batch', copy=False, index='btree_not_null', ondelete='cascade',
        help='The animal or batch this health check is about: one check for every animal line of the intake.')

    def fields_get(self, allfields=None, attributes=None):
        res = super().fields_get(allfields, attributes)
        _fp_hide_production_types(self.env, res.get('check_type'))
        return res

    def _get_view(self, view_id=None, view_type='form', **options):
        arch, view = super()._get_view(view_id, view_type, **options)
        return _fp_hide_production_filters(self.env, arch, view_type), view
    health_result = fields.Selection(
        HEALTH_RESULTS, string='Health Result', default='pending', copy=False, readonly=True, tracking=True,
        help='Fit for Processing when every test passes, Rejected when every test fails. When some pass and some '
             'fail, the inspector chooses Held, Rejected or Dead on Arrival while validating, and gives the reason.')
    rejection_reason_id = fields.Many2one(
        'carcass.rejection.reason', string='Reason', domain="[('applies_to', 'in', ('animal', 'both'))]",
        copy=False, readonly=True)
    outcome = fields.Selection(
        selection=[('separate_slaughter', 'Slaughtered separately (suspect)'),
                   ('condemned', 'Condemned and disposed of')],
        string='Outcome', copy=False, readonly=True, help='What happens to a rejected animal.')

    fp_purchase_id = fields.Many2one(
        'purchase.order', string='Purchase Order', compute='_compute_fp_purchase_id', compute_sudo=True,
        help='The order the vehicle, animal or carcass of this check belongs to.')

    @api.depends('carcass_id.purchase_id', 'livestock_intake_id.purchase_id', 'gate_entry_id.purchase_id')
    def _compute_fp_purchase_id(self):
        for check in self:
            check.fp_purchase_id = (check.carcass_id.purchase_id or check.livestock_intake_id.purchase_id
                                    or check.gate_entry_id.purchase_id)

    @api.depends('product_id', 'carcass_id.livestock_intake_id')
    def _compute_fp_template_product_ids(self):
        for check in self:
            check.fp_template_product_ids = check.sudo().carcass_id._fp_match_products() or check.product_id

    _HEALTH_FIELDS = {'health_result', 'rejection_reason_id', 'outcome'}

    def write(self, vals):
        if vals.keys() & self._HEALTH_FIELDS and not self.env.su:
            self.env['fp.inspection.rights.mixin']._check_can_inspect()
        return super().write(vals)

    # ------------------------------------------------------------------
    # Validation of a health check: the result follows the tests
    # ------------------------------------------------------------------
    def _fp_health_problem(self, all_failed):
        """What is still missing for the health result of a check with failed tests, or False."""
        self.ensure_one()
        allowed = ('rejected', 'dead') if all_failed else ('held', 'rejected', 'dead')
        if self.health_result not in allowed:
            return _('choose the health result')
        if self.health_result in ('held', 'rejected') and not self.rejection_reason_id:
            return _('choose the reason')
        if self.health_result == 'rejected' and not self.outcome:
            return _('choose what happens to the animals')
        return False

    def _fp_decide_health_result(self):
        """Pass: fit for processing. Failed tests: the result must be chosen (a wizard asks for it)."""
        self.ensure_one()
        if not self.line_ids:
            raise UserError(_('Check %s has no tests. Choose a health check template that has tests.', self.name))
        self.line_ids._fp_check_results_entered()
        failing = self.line_ids.filtered(lambda l: l.state == 'fail')
        if not failing:
            self.write({'health_result': 'fit', 'rejection_reason_id': False, 'outcome': False})
            return False
        all_failed = len(failing) == len(self.line_ids)
        if not self._fp_health_problem(all_failed):
            return False
        wizard = self.env['livestock.health.result.wizard'].create({
            'check_id': self.id, 'all_failed': all_failed,
            'health_result': self.health_result if self.health_result in ('held', 'rejected', 'dead')
            and (not all_failed or self.health_result != 'held') else ('rejected' if all_failed else 'held'),
            'rejection_reason_id': self.rejection_reason_id.id, 'outcome': self.outcome,
        })
        return {
            'type': 'ir.actions.act_window', 'name': _('Health Result'), 'res_model': wizard._name,
            'res_id': wizard.id, 'view_mode': 'form', 'target': 'new',
        }

    def _fp_carcass_on_fail(self, failed_lines):
        """A failed carcass inspection holds the carcass record, raises the NCR and, if the hold reason asks,
        the CAPA."""
        self.ensure_one()
        carcass = self.carcass_id
        note = _('Inspection check %(check)s of carcass %(carcass)s failed: %(params)s',
                 check=self.name, carcass=carcass.carcass_number, params=', '.join(failed_lines.mapped('name')))
        hold = self.env['fp.hold'].create_hold(
            reason_code='carcass_inspection_failed', source_module='fp_procurement', note=note, target=carcass)
        ncr = hold.ncr_id
        if ncr:
            rank = {'minor': 0, 'major': 1, 'critical': 2}
            ncr.sudo().write({
                'severity': max(failed_lines.mapped('defect_class') or ['major'], key=rank.get),
                'source_model': self._name, 'source_res_id': self.id,
            })
            carcass.sudo().fp_ncr_id = ncr
            if hold.reason_id.creates_capa:
                ncr._fp_complete_capa({
                    'check_id': self.id, 'partner_id': carcass.partner_id.id,
                    'corrective_action': _(
                        'Decide what happens to the carcass (trim, cook only or reject) and agree the cause '
                        'with the supplier: %s.', ', '.join(failed_lines.mapped('name'))),
                })
        self.write({'hold_ids': [(4, hold.id)], 'ncr_id': ncr.id})
        self.env['fp.alert'].notify('qc_failed', self)

    def action_validate(self):
        open_checks = self.filtered(lambda c: c.state in ('draft', 'in_progress'))
        health = open_checks.filtered('livestock_intake_id')
        if open_checks.filtered('carcass_id') or health:
            self.env['fp.inspection.rights.mixin']._check_can_inspect()
        for check in health:
            action = check._fp_decide_health_result()
            if action:
                if len(self) > 1:
                    raise UserError(_('Health check %(check)s: %(problem)s (open it and validate it there).',
                                      check=check.name, problem=check._fp_health_problem(
                                          len(check.line_ids.filtered(lambda l: l.state == 'fail'))
                                          == len(check.line_ids))))
                return action
        carcass_checks = open_checks.filtered('carcass_id')
        if carcass_checks and not self.env.context.get('fp_carcass_decided'):
            for check in carcass_checks:
                action = check._fp_decide_carcass_result()
                if action:
                    if len(self) > 1:
                        raise UserError(_('Carcass check %s failed: open it and validate it there to choose '
                                          'the decision.', check.name))
                    return action
        res = super().action_validate()
        for check in carcass_checks.filtered(lambda c: c.state == 'pass'):
            carcass = check.carcass_id
            if carcass.state in ('draft', 'retained'):  # a passed check passes the carcass
                carcass.write({'inspection_result': 'passed', 'rejection_reason_id': False,
                               'rejection_reason': False})
        for carcass in carcass_checks.filtered(lambda c: c.state in ('pass', 'fail')).carcass_id:
            if not carcass.inspector_id:
                carcass.inspector_id = self.env.user
            carcass._fp_auto_complete()  # Inspected, with its lot
        for check in health.filtered(lambda c: c.state in ('pass', 'fail')):
            check.livestock_line_id.write({  # the animal line of the intake follows the result of the check
                'health_check_result': check.health_result,
                'rejection_reason_id': check.rejection_reason_id.id,
                'outcome': check.outcome,
            })
        health.livestock_intake_id._fp_auto_inspect()  # the last check done moves the intake to Inspected
        return res

    def _fp_decide_carcass_result(self):
        """A carcass check with failed tests asks (wizard) how the carcass is decided: trimmed, cooking only
        or rejected. Without failed tests nothing is asked: the carcass is passed."""
        self.ensure_one()
        if not self.line_ids:
            raise UserError(_('Check %s has no tests. Choose an inspection template that has tests.', self.name))
        self.line_ids._fp_check_results_entered()
        failing = self.line_ids.filtered(lambda l: l.state == 'fail')
        if not failing:
            return False
        carcass = self.carcass_id
        wizard = self.env['carcass.check.result.wizard'].create({
            'check_id': self.id,
            'inspection_result': carcass.inspection_result if carcass.inspection_result in (
                'partial', 'cook_only', 'rejected') else 'rejected',
            'rejection_reason_id': carcass.rejection_reason_id.id, 'rejected_weight': carcass.rejected_weight,
        })
        return {
            'type': 'ir.actions.act_window', 'name': _('Carcass Decision'), 'res_model': wizard._name,
            'res_id': wizard.id, 'view_mode': 'form', 'target': 'new',
        }

    def _fp_livestock_failure_text(self, failed_lines):
        """Readable summary: the result with its reason, then the failed tests."""
        self.ensure_one()
        results = dict(HEALTH_RESULTS)
        outcomes = dict(self._fields['outcome'].selection)
        head = '%s%s' % (
            self.rejection_reason_id.name or results.get(self.health_result, ''),
            ' (%s)' % outcomes[self.outcome] if self.outcome else '')
        return '%s: %s' % (head, ', '.join(failed_lines.mapped('name'))) if head else ', '.join(
            failed_lines.mapped('name'))

    def _on_fail(self, failed_lines):
        """A failed health check holds the intake, raises the NCR and, if the hold reason asks, the CAPA."""
        self.ensure_one()
        if self.carcass_id:
            return self._fp_carcass_on_fail(failed_lines)
        intake = self.livestock_intake_id
        if not intake:
            return super()._on_fail(failed_lines)
        note = _('Health check %(check)s of %(intake)s, %(batch)s: failed (%(details)s).',
                 check=self.name, intake=intake.name, batch=self.livestock_line_id.tag_number or '-',
                 details=self._fp_livestock_failure_text(failed_lines))
        hold = self.env['fp.hold'].create_hold(
            reason_code='livestock_health_failed', source_module='fp_procurement', note=note, target=intake)
        ncr = hold.ncr_id
        if ncr:
            rank = {'minor': 0, 'major': 1, 'critical': 2}
            severity = max(failed_lines.mapped('defect_class') or ['minor'], key=rank.get)
            if self.health_result == 'dead':  # arrived dead: a transport or welfare failure
                severity = max(severity, 'major', key=rank.get)
            ncr.sudo().write({
                'description': note, 'severity': severity,
                'source_model': self._name, 'source_res_id': self.id,
            })
            intake.sudo().fp_ncr_id = intake.fp_ncr_id or ncr  # the first NCR; the others are on the checks
            if hold.reason_id.creates_capa:  # the reason decides whether a CAPA is raised
                ncr._fp_complete_capa({
                    'check_id': self.id, 'partner_id': intake.partner_id.id,
                    'corrective_action': _(
                        'Decide what happens to the animals that are not fit (separate slaughter, disposal or a '
                        'second examination), and agree the cause with the supplier: %s.',
                        self._fp_livestock_failure_text(failed_lines)),
                })
        self.write({'hold_ids': [(4, hold.id)], 'ncr_id': ncr.id})
        self.env['fp.alert'].notify('qc_failed', self)
