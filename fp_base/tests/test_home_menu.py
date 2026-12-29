# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo.tests import HttpCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestHomeMenu(HttpCase):

    def test_order_is_per_user(self):
        users = [new_test_user(self.env, f'fp_home_{n}', groups='fp_base.group_fp_user') for n in (1, 2)]
        first, second = [self.env['res.users.settings']._find_or_create_for_user(user) for user in users]
        self.assertFalse(first._res_users_settings_format()['fp_home_menu_order'])
        order = ['stock.menu_stock_root', 'fp_base.menu_fp_root']
        first.with_user(users[0]).set_res_users_settings({'fp_home_menu_order': order})
        self.assertEqual(first._res_users_settings_format()['fp_home_menu_order'], order)
        self.assertFalse(second.fp_home_menu_order)

    def test_move_app_tour(self):
        admin = self.env.ref('base.user_admin')
        admin.group_ids += self.env.ref('fp_base.group_fp_manager')
        settings = self.env['res.users.settings']._find_or_create_for_user(admin)
        # the app the tour opens is on the first page, whatever is installed
        settings.fp_home_menu_order = ['stock.menu_stock_root', 'fp_base.menu_fp_root']
        self.start_tour('/odoo', 'fp_home_menu_tour', login='admin', timeout=120)
        order = settings.fp_home_menu_order
        self.assertEqual((order[0], order[2]), ('fp_base.menu_fp_root', 'stock.menu_stock_root'))
        self.assertGreater(len(order), 3)

    def test_app_of_a_page_in_no_menu(self):
        user = new_test_user(self.env, 'fp_app_user', groups='fp_base.group_fp_manager')
        menus = self.env['ir.ui.menu'].with_user(user)
        self.assertEqual(menus.fp_app_of_model('fp.hold'), self.env.ref('fp_base.menu_fp_root').id)
        self.assertFalse(menus.fp_app_of_model('ir.logging'))
        # nothing of an app that the user does not see
        self.assertNotIn(self.env.ref('base.menu_administration').id, menus.load_menus(False))
        self.assertFalse(menus.fp_app_of_model('res.company'))

    def test_every_food_processing_page_has_the_app(self):
        """ Also the records without a menu, e.g. opened from the button of an email. """
        user = new_test_user(self.env, 'fp_app_user', groups='fp_base.group_fp_manager')
        menus = self.env['ir.ui.menu'].with_user(user)
        root = self.env.ref('fp_base.menu_fp_root')
        views = self.env['ir.ui.view'].search([('type', '=', 'form'), ('model', '=like', 'fp.%')])
        models = {
            model for model in views.mapped('model')
            if model in self.env and self.env[model]._original_module.startswith('fp_')
            and not self.env[model]._transient
        }
        self.assertTrue(models)
        for model in sorted(models):
            with self.subTest(model=model):
                self.assertEqual(menus.fp_app_of_model(model), root.id)
