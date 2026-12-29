# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from unittest.mock import patch

from lxml import etree

from odoo.exceptions import ValidationError
from odoo.tests import Form, tagged

from .common import FpRecipeCommon


@tagged('post_install', '-at_install')
class TestQualityMenus(FpRecipeCommon):

    def _quality_menus(self):
        """Screens the QA manager sees in Quality Control and Quality Reports."""
        Menu = self.env['ir.ui.menu']
        parents = self.env.ref('fp_base.menu_fp_quality') + self.env.ref('fp_base.menu_fp_quality_reporting')
        visible = Menu.browse(Menu.with_user(self.qa_user)._visible_menu_ids())
        return visible.filtered(lambda m: m.action and any(m.parent_path.startswith(p.parent_path) for p in parents))

    def test_only_specifications_and_templates(self):
        Settings = self.env['res.config.settings']
        Settings.create({'group_fp_quality_control': False, 'group_fp_recipe_quality': False}).execute()
        self.assertFalse(self._quality_menus())
        settings = Settings.create({'group_fp_recipe_quality': True})
        full = settings.fp_recipe_full_quality_available
        settings.execute()
        both = self.env.ref('fp_base.menu_fp_quality_spec') + self.env.ref('fp_base.menu_fp_quality_template')
        # with Procurement or Production the switch of the full feature decides
        self.assertEqual(self._quality_menus(), self.env['ir.ui.menu'] if full else both)
        Settings.create({'group_fp_quality_control': True}).execute()
        self.assertGreater(self._quality_menus(), both)

    def test_recipe_product_is_its_own_type(self):
        for model, fname in (('fp.quality.spec', 'spec_type'), ('fp.quality.test.template', 'check_type'),
                             ('fp.quality.trigger', 'check_type'), ('fp.quality.check', 'check_type'),
                             ('fp.quality.check.line', 'check_type')):
            labels = dict(self.env[model]._fields[fname]._description_selection(self.env))
            self.assertEqual(labels['recipe'], 'Recipe Product', model)
            self.assertEqual(labels['finished'], 'Finished Goods', model)
            self.assertEqual(labels['receipt'], 'Incoming Raw Material', model)
        for model in ('fp.quality.check', 'fp.quality.test.template'):
            arch = self.env[model].get_view(view_type='search')['arch']
            self.assertIn('Recipe Product', arch)
            self.assertIn('Finished Goods', arch)

    def test_types_come_from_the_installed_modules(self):
        procurement, production = 'gate.entry' in self.env, 'fp.process.stage' in self.env
        for model, fname in (('fp.quality.spec', 'spec_type'), ('fp.quality.test.template', 'check_type'),
                             ('fp.quality.trigger', 'check_type'), ('fp.quality.check', 'check_type')):
            types = dict(self.env[model].fields_get([fname])[fname]['selection'])
            self.assertEqual(types.get('recipe'), 'Recipe Product', model)
            self.assertEqual('finished' in types, production, model)
            self.assertEqual('receipt' in types, procurement, model)
            self.assertEqual('in_process' in types, production, model)
        for model in ('fp.quality.check', 'fp.quality.test.template'):
            arch = etree.fromstring(self.env[model].get_view(view_type='search')['arch'])
            hidden = {f.get('name'): f.get('invisible') in ('1', 'True') for f in arch.iter('filter')}
            self.assertEqual((hidden['recipe'], hidden['receipt'], hidden['in_process'], hidden['finished']),
                             (False, not procurement, not production, not production), model)
        with Form(self.env['fp.quality.test.template'].with_user(self.qa_user)) as template:
            template.name = 'Biscuit'
        self.assertEqual(template.record.check_type, 'receipt' if procurement else 'recipe')
        spec = self.env['fp.quality.spec'].create({'title': 'Biscuit', 'product_id': self.finished_product.id})
        self.assertEqual(spec.spec_type, False if procurement or production else 'recipe')

    def test_template_of_a_recipe_product(self):
        def shown(template):
            form = Form(template.with_user(self.qa_user))
            with self.assertRaisesRegex(AssertionError, 'readonly'):
                form.spec_id = self.env['fp.quality.spec']
            return {name for name in ('blocking', 'auto_create_lot', 'release_on_pass')
                    if not form._get_modifier(name, 'invisible')}

        def template(spec_type, product):
            spec = self.env['fp.quality.spec'].create({
                'title': 'Test', 'product_id': product.id, 'spec_type': spec_type,
                'line_ids': [(0, 0, {'name': 'Moisture', 'max_value': 5})],
            })
            return self.env['fp.quality.test.template'].browse(spec.action_create_template()['res_id'])

        self.assertEqual(shown(template('recipe', self.finished_product)), set())
        self.assertEqual(shown(template('receipt', self.flour)), {'blocking', 'auto_create_lot', 'release_on_pass'})

    def test_specification_of_a_recipe_product_has_no_shelf_life(self):
        Spec = self.env['fp.quality.spec'].with_user(self.qa_user)
        for spec_type, product, hidden in (('recipe', self.finished_product, True), ('receipt', self.flour, False)):
            form = Form(Spec.create({'title': 'Test', 'product_id': product.id, 'spec_type': spec_type, 'shelf_life_days': 9}))
            self.assertEqual(bool(form._get_modifier('shelf_life_days', 'invisible')), hidden, spec_type)
        arch = etree.fromstring(Spec.get_view(view_type='form')['arch'])
        button = arch.xpath("//button[@name='action_apply_shelf_life']")[0].get('invisible')
        self.assertIn("spec_type == 'recipe' or (state != 'approved'", button)

    def test_uninstall_removes_the_settings_groups(self):
        if not hasattr(self.registry, 'uninstalling_modules'):
            self.skipTest("registry.uninstalling_modules is an Odoo 20+ feature")
        user_group = self.env.ref('base.group_user')
        groups = self.env['res.groups']
        for name in ('group_fp_recipe', 'group_fp_recipe_substitute', 'group_fp_recipe_allergen',
                     'group_fp_recipe_shelf_life', 'group_fp_recipe_quality'):
            groups += self.env.ref('fp_recipe.' + name)
        user_group.implied_ids += groups
        with self.assertRaises(ValidationError):
            groups.unlink()  # still protected in normal use
        with patch.object(self.registry, 'uninstalling_modules', {'fp_recipe'}):
            groups.unlink()
        self.assertFalse(groups.exists())
        self.assertFalse(user_group.implied_ids & groups)
