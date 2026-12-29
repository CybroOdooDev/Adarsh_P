# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo.addons.fp_recipe.tests.common import FpRecipeCommon


class FpProductionCommon(FpRecipeCommon):
    """Users, work centers, a finished-goods QC template and the helpers that run an order through its stages."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # line sanitation (fp_safety) is tested on its own: the other tests run with the feature off
        cls.sanitation_group = cls.env.ref('fp_safety.group_fp_safety_sanitation', raise_if_not_found=False)
        if cls.sanitation_group:
            cls.env.ref('base.group_user').sudo().implied_ids -= cls.sanitation_group
        # the allergen changeover is checked only with Recipes and formulation and Allergen roll-up on
        cls.allergen_group = cls.env.ref('fp_recipe.group_fp_recipe_allergen')
        cls.env.ref('base.group_user').sudo().implied_ids |= (
            cls.env.ref('fp_recipe.group_fp_recipe') | cls.allergen_group)
        cls.operator = cls.env['res.users'].create({
            'name': 'Operator', 'login': 'fp_prod_operator', 'email': 'operator@example.com',
            'group_ids': [(6, 0, [cls.env.ref('fp_base.group_fp_user').id])],
        })
        cls.fp_manager = cls.env['res.users'].create({
            'name': 'FP Manager', 'login': 'fp_prod_manager', 'email': 'fpm@example.com',
            'group_ids': [(6, 0, [cls.env.ref('fp_base.group_fp_manager').id])],
        })
        cls.temperature = cls.env.ref('fp_base.qc_temperature')
        cls.analyst = cls.env['res.users'].create({
            'name': 'Analyst', 'login': 'fp_prod_analyst', 'email': 'analyst@example.com',
            'group_ids': [(6, 0, [cls.env.ref('fp_base.group_fp_qc').id, cls.env.ref('stock.group_stock_user').id])],
        })
        cls.plant = cls.env['stock.warehouse'].search([('company_id', '=', cls.env.company.id)], limit=1)
        cls.area = cls.env['fp.production.area'].create({'name': 'Bakery', 'plant_id': cls.plant.id})
        cls.line1, cls.line2, cls.line3 = cls.env['mrp.workcenter'].create([
            {'name': f'Line {n}', 'area_id': cls.area.id, 'plant_id': cls.plant.id} for n in (1, 2, 3)])
        cls.finished_template = cls.env['fp.quality.test.template'].create({
            'name': 'Biscuit finished', 'check_type': 'finished', 'product_id': cls.finished_product.id,
            'blocking': False,
            'line_ids': [(0, 0, {'name': 'Moisture', 'test_type': 'numeric', 'unit': '%',
                                 'has_min': True, 'min_value': 2.0, 'has_max': True, 'max_value': 4.0})],
        })

    def _active_version(self):
        recipe, version = self._create_basic_recipe_version()
        # Mixing: temperature 60-70 C; Cooking: temperature, pH and Brix without limits
        mixing = version.stage_ids.sorted('sequence')[0]
        mixing.fp_stage_parameter_ids.filtered(lambda p: p.parameter_id == self.temperature).write(
            {'min_value': 60.0, 'max_value': 70.0})
        version.with_user(self.rnd_user).action_move_to_trial()
        version.with_user(self.qa_user).action_approve('Trial passed')
        version.with_user(self.qa_user).action_activate('Release to production')
        return recipe, version

    def _order(self, product=None, version=None, **extra):
        if not version:
            _recipe, version = self._active_version()
        vals = {'product_id': (product or self.finished_product).id, 'bom_id': version.bom_id.id,
                'product_qty': 250.0}
        vals.update(extra)
        return self.env['mrp.production'].create(vals)

    def _other_product_version(self):
        other = self.env['product.product'].create({
            'name': 'Plain Cracker', 'is_storable': True, 'tracking': 'lot', 'uom_id': self.kg_uom.id,
            'fp_is_food': True})
        self.env['fp.quality.test.template'].create({
            'name': 'Cracker finished', 'check_type': 'finished', 'product_id': other.id,
            'line_ids': [(0, 0, {'name': 'Moisture', 'test_type': 'numeric', 'has_min': True, 'min_value': 1.0,
                                 'has_max': True, 'max_value': 5.0})]})
        _recipe, version = self._create_basic_recipe_version(product=other)
        version.with_user(self.rnd_user).action_move_to_trial()
        version.with_user(self.qa_user).action_approve('Trial passed')
        version.with_user(self.qa_user).action_activate('Release')
        return other, version

    def _read(self, stage, value, param=None, confirm=True):
        param = param or stage.parameter_ids[:1]
        reading = self.env['fp.process.reading'].with_user(self.operator).create(
            {'stage_id': stage.id, 'stage_parameter_id': param.id, 'value': value})
        if confirm:
            reading.action_confirm()
        return reading

    def _read_all(self, stage, value):
        for param in stage.parameter_ids:
            self._read(stage, value, param)

    def _run_all_stages(self, order):
        for stage in order.fp_stage_ids.sorted('sequence'):
            stage.with_user(self.operator).action_start()
            for param in stage.parameter_ids:
                self._read(stage, 65.0 if param.min_value else 5.0, param)
            self._complete(stage)

    def _complete(self, stage, output=None):
        """Complete a stage as the operator; a running stage without output gets its expected output."""
        if stage.state == 'in_progress' and not stage.output_qty:
            stage.with_user(self.operator).write({'output_qty': output or stage.expected_qty or stage.input_qty})
        return stage.with_user(self.operator).action_complete()

    def _record_qc(self, check, value):
        check = check.with_user(self.analyst)
        check.line_ids.write({'measured_value': value})
        check.action_validate()
