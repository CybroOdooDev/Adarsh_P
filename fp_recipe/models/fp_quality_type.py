# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
"""Types of specifications and QC templates, offered by the module that uses them:

* Recipe Product ('recipe'): this module, for the products made from a recipe (shelf-life studies)
* Incoming Raw Material ('receipt'): fp_procurement
* In-process ('in_process') and Finished Goods ('finished'): fp_production

fp_base defines receipt, in-process and finished goods because the other modules rely on them, so the ones of a
module that is not installed are only hidden here. Stored values do not change.
"""
from odoo import api, fields, models

RECIPE_PRODUCT = [('recipe', 'Recipe Product')]


def _hidden_types(env):
    return {name for name, model in (
        ('receipt', 'gate.entry'), ('in_process', 'fp.process.stage'), ('finished', 'fp.process.stage'),
    ) if model not in env}


def _only_recipe(env):
    """Without Procurement and Production, Recipe Product is the only type to choose."""
    return {'receipt', 'in_process', 'finished'} <= _hidden_types(env)


def _default_type(env):
    return 'recipe' if 'receipt' in _hidden_types(env) else 'receipt'


def _offer_types(model, fname, description):
    """Keep the types of the installed modules in the description of a selection field."""
    field = description.get(fname)
    if field and field.get('selection'):
        offered = {value for value, _label in field['selection']} - _hidden_types(model.env) | {'recipe'}
        options = model._fields[fname]._description_selection(model.env)
        field['selection'] = [option for option in options if option[0] in offered]


def _offer_filters(env, arch, view_type):
    """The same for the search filters of the types."""
    if view_type == 'search':
        hidden = _hidden_types(env)
        for name in ('receipt', 'in_process', 'finished', 'recipe'):
            for node in arch.xpath("//filter[@name='%s']" % name):
                node.set('invisible', '1' if name in hidden else '0')
    return arch


def _hide_for_recipe_product(arch, xpath, fname):
    """Hide nodes when the type is Recipe Product, on top of the conditions they already have."""
    for node in arch.xpath(xpath):
        others = node.get('invisible')
        node.set('invisible', f"{fname} == 'recipe'" + (f" or ({others})" if others else ''))


class FpQualitySpec(models.Model):
    _inherit = 'fp.quality.spec'

    # filled in when it is the only type to choose
    spec_type = fields.Selection(
        selection_add=RECIPE_PRODUCT, ondelete={'recipe': 'set finished'},
        default=lambda self: _only_recipe(self.env) and 'recipe')
    product_id = fields.Many2one(required=False)  # without product: for every recipe product

    @api.model
    def fields_get(self, allfields=None, attributes=None):
        res = super().fields_get(allfields, attributes)
        _offer_types(self, 'spec_type', res)
        return res

    @api.model
    def _get_view(self, view_id=None, view_type='form', **options):
        arch, view = super()._get_view(view_id, view_type, **options)
        if view_type == 'form':
            # The shelf life of a recipe product comes from its approved shelf-life study.
            _hide_for_recipe_product(arch, "//page[@name='shelf_life']", 'spec_type')
            _hide_for_recipe_product(arch, "//button[@name='action_apply_shelf_life']", 'spec_type')
        elif view_type == 'list' and 'receipt' in _hidden_types(self.env):
            for node in arch.xpath("//field[@name='shelf_life_days']"):
                node.set('column_invisible', '1')
        return arch, view


class FpQualityTestTemplate(models.Model):
    _inherit = 'fp.quality.test.template'

    check_type = fields.Selection(selection_add=RECIPE_PRODUCT, ondelete={'recipe': 'set finished'})

    @api.depends('spec_id.spec_type')
    def _compute_check_type(self):
        untyped = self.filtered(lambda template: not template.spec_id.spec_type and not template.check_type)
        super()._compute_check_type()
        untyped.check_type = _default_type(self.env)

    @api.model
    def fields_get(self, allfields=None, attributes=None):
        res = super().fields_get(allfields, attributes)
        _offer_types(self, 'check_type', res)
        return res

    @api.model
    def _get_view(self, view_id=None, view_type='form', **options):
        arch, view = super()._get_view(view_id, view_type, **options)
        if view_type == 'form':
            # Options of a receipt and of the finished goods of fp_production, not of a recipe product.
            for name in ('blocking', 'auto_create_lot', 'release_on_pass'):
                _hide_for_recipe_product(arch, "//field[@name='%s']" % name, 'check_type')
        return _offer_filters(self.env, arch, view_type), view


class FpQualityTrigger(models.Model):
    _inherit = 'fp.quality.trigger'

    check_type = fields.Selection(selection_add=RECIPE_PRODUCT, ondelete={'recipe': 'set finished'},
                                  default=lambda self: _default_type(self.env))

    @api.model
    def fields_get(self, allfields=None, attributes=None):
        res = super().fields_get(allfields, attributes)
        _offer_types(self, 'check_type', res)
        return res


class FpQualityCheck(models.Model):
    _inherit = 'fp.quality.check'

    check_type = fields.Selection(selection_add=RECIPE_PRODUCT, ondelete={'recipe': 'set finished'},
                                  default=lambda self: _default_type(self.env))

    @api.model
    def fields_get(self, allfields=None, attributes=None):
        res = super().fields_get(allfields, attributes)
        _offer_types(self, 'check_type', res)
        return res

    @api.model
    def _get_view(self, view_id=None, view_type='form', **options):
        arch, view = super()._get_view(view_id, view_type, **options)
        return _offer_filters(self.env, arch, view_type), view
