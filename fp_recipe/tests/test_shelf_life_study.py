# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError, RedirectWarning, UserError, ValidationError
from odoo.tests import Form, tagged
from odoo.tools.safe_eval import safe_eval

from .common import FpRecipeCommon


@tagged('post_install', '-at_install')
class TestShelfLifeStudy(FpRecipeCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.today = fields.Date.today()
        cls.tmpl = cls.finished_product.product_tmpl_id
        cls.chilled = cls.env['fp.storage.class'].create({'name': 'Chilled T', 'code': 'chill_t', 'max_temperature': 5})
        cls.frozen = cls.env['fp.storage.class'].create({'name': 'Frozen T', 'code': 'froz_t', 'max_temperature': -18})
        cls.tmpl.fp_storage_class_id = cls.chilled
        cls.qc_user = cls.env['res.users'].create({
            'name': 'Analyst', 'login': 'fp_sl_qc', 'email': 'sl_qc@example.com',
            'group_ids': [(6, 0, [cls.env.ref('fp_base.group_fp_qc').id])],
        })

    def _version(self, activate=False):
        _recipe, version = self._create_basic_recipe_version()
        version.with_user(self.rnd_user).action_move_to_trial()
        if activate:
            self._activate(version)
        return version

    def _activate(self, version):
        if version.state in ('draft', 'trial'):
            version.with_user(self.rnd_user).action_approve('ok')
        version.with_user(self.qa_user).action_activate('ok')

    def _study(self, version, days=(0, 10, 20, 30), start_ago=60, **vals):
        return self.env['fp.shelf.life.study'].with_user(self.rnd_user).create({
            'version_id': version.id,
            'start_date': self.today - timedelta(days=start_ago),
            'criterion_ids': [
                (0, 0, {'name': 'Total plate count', 'max_value': 100}),
                (0, 0, {'name': 'Taste', 'test_type': 'pass_fail'}),
            ],
            'test_day_ids': [(0, 0, {'day': day}) for day in days],
            **vals,
        })

    def _record(self, study, day, value=10, verdict='pass'):
        results = study.result_ids.filtered(lambda r: r.day == day)
        results.filtered(lambda r: r.test_type == 'numeric').value = value
        results.filtered(lambda r: r.test_type == 'pass_fail').verdict = verdict

    def _approved(self, version, days=(0, 10, 20, 30), **vals):
        study = self._study(version, days=days, **vals)
        study.action_start()
        for day in days:
            self._record(study, day)
        study.action_complete()
        study.with_user(self.qa_user).action_approve()
        return study

    def test_full_flow_sets_product_expiry(self):
        version = self._version(activate=True)
        study = self._study(version)
        self.assertTrue(study.name.startswith('SLS/'))
        self.assertEqual(study.storage_class_id, self.chilled)
        study.action_start()
        self.assertEqual(len(study.result_ids), 8)
        self.assertEqual(study.next_test_date, study.start_date)
        for day in (0, 10, 20):
            self._record(study, day)
        self._record(study, 30, value=500)
        self.assertTrue(study.has_failed)
        self.assertEqual((study.failed_day, study.validated_days, study.recommended_days), (30, 20, 18))
        study.action_complete()
        self.assertEqual(study.approved_days, 18)
        self.assertFalse(self.tmpl.use_expiration_date)
        study.with_user(self.qa_user).action_approve()
        self.assertEqual(version.shelf_life_days, 18)
        self.assertTrue(self.tmpl.use_expiration_date)
        self.assertEqual(self.tmpl.expiration_time, 18)
        lot = self.env['stock.lot'].create({'name': 'SL-1', 'product_id': self.finished_product.id})
        self.assertEqual((lot.expiration_date.date() - fields.Datetime.now().date()).days, 18)

    def test_applied_when_version_becomes_active(self):
        version = self._version()
        self._approved(version)
        self.assertEqual(self.tmpl.expiration_time, 0, "a trial version must not change the product")
        self._activate(version)
        self.assertEqual(self.tmpl.expiration_time, 27)

    def test_new_version_does_not_inherit_study(self):
        version = self._version(activate=True)
        self._approved(version)
        new = version.with_user(self.rnd_user)._copy_as_new_draft()
        self.assertFalse(new.shelf_life_study_ids)
        self.assertFalse(new.shelf_life_days)
        self._activate(new)
        self.assertEqual(self.tmpl.expiration_time, 27, "the product keeps its expiry")
        self.assertIn('no approved shelf-life study', ''.join(new.message_ids.mapped('body')))
        header = {row['field'] for row in version.get_comparison_data(new)['header']}
        self.assertIn('shelf_life_days', header)

    def test_activation_needs_a_valid_shelf_life(self):
        version = self._version()
        version.with_user(self.rnd_user).action_approve('ok')  # approved before the feature was switched on
        self.env.ref('base.group_user').implied_ids += self.env.ref('fp_recipe.group_fp_recipe_shelf_life')
        with self.assertRaisesRegex(UserError, 'shelf-life study is required'):
            version.with_user(self.qa_user).action_activate('ok')
        self._approved(version)
        version.with_user(self.qa_user).action_activate('ok')
        self.assertEqual(version.state, 'active')

    def test_accelerated(self):
        version = self._version()
        with self.assertRaises(ValidationError):
            self._study(version, study_type='accelerated', test_temperature=5)
        study = self._study(
            version, study_type='accelerated', test_temperature=25, target_days=90, safety_margin_pct=10)
        self.assertAlmostEqual(study.acceleration_factor, 4.0)
        study.action_plan_test_days()
        self.assertEqual(study.test_day_ids.sorted('day').mapped('day'), [0, 6, 12, 19, 25])
        study.action_start()
        for day in (0, 6, 12, 19, 25):
            self._record(study, day)
        self.assertEqual((study.validated_days, study.recommended_days), (100, 90))

    def test_real_time_preferred_and_storage_must_match(self):
        version = self._version()
        real = self._approved(version)
        self._approved(version, days=(0, 20), study_type='accelerated', test_temperature=25)
        self.assertEqual(version.shelf_life_study_id, real)
        other = self._version()
        self._approved(other, storage_class_id=self.frozen.id)
        self.assertFalse(other.shelf_life_days, "a frozen result must not apply to a chilled product")

    def test_shortest_shelf_life_of_active_versions(self):
        plant = self.env['stock.warehouse'].create({'name': 'Plant 2', 'code': 'SLP2'})
        main = self._version(activate=True)
        self._approved(main, days=(0, 10))
        _recipe, second = self._create_basic_recipe_version(plant=plant)
        second.with_user(self.rnd_user).action_move_to_trial()
        self._approved(second)
        self._activate(second)
        self.assertEqual(second.shelf_life_days, 27)
        self.assertEqual(self.tmpl.expiration_time, 9)

    def test_formula_change_invalidates_study(self):
        version = self._version()
        study = self._study(version)
        study.action_start()
        for day in (0, 10, 20, 30):
            self._record(study, day)
        study.action_complete()
        self.assertFalse(study.formula_changed)
        version.with_user(self.rnd_user).line_ids[0].quantity = 250
        self.assertTrue(study.formula_changed)
        with self.assertRaisesRegex(UserError, 'formula'):
            study.with_user(self.qa_user).action_approve()

    def test_early_finish_and_gaps(self):
        study = self._study(self._version())
        study.action_start()
        with self.assertRaises(UserError):
            study.action_complete()
        self._record(study, 0)
        self._record(study, 20)
        with self.assertRaisesRegex(UserError, 'day 10'):
            study.action_complete()
        self._record(study, 10)
        study.action_complete()
        self.assertEqual(study.validated_days, 20)
        self.assertEqual(study.test_day_ids.sorted('day')[-1].state, 'skipped')
        study.approved_days = 21
        with self.assertRaisesRegex(UserError, 'from 1 to 20'):
            study.with_user(self.qa_user).action_approve()

    def test_no_result_before_its_day(self):
        study = self._study(self._version(), start_ago=0)
        study.action_start()
        self._record(study, 0)
        with self.assertRaisesRegex(ValidationError, 'not old enough'):
            self._record(study, 10)

    def test_zero_is_a_result(self):
        study = self._study(self._version())
        study.action_start()
        self._record(study, 0, value=0)
        self.assertEqual(study.test_day_ids.sorted('day')[0].state, 'pass')

    def test_start_requirements_and_locks(self):
        _recipe, draft = self._create_basic_recipe_version()
        study = self._study(draft)
        with self.assertRaisesRegex(UserError, 'R&D Trial'):
            study.action_start()
        draft.with_user(self.rnd_user).action_move_to_trial()
        study.action_start()
        with self.assertRaises(UserError):
            study.target_days = 99
        with self.assertRaises(UserError):
            study.criterion_ids[0].max_value = 9999
        with self.assertRaises(UserError):
            study.test_day_ids[0].unlink()
        with self.assertRaises(UserError):
            study.state = 'approved'
        with self.assertRaises(UserError):
            study.unlink()
        with self.assertRaises(UserError):
            study.action_reject('')
        study.action_reject('Fridge broke down')
        self.assertEqual(study.state, 'rejected')
        with self.assertRaises(UserError):
            self._record(study, 0)

    def test_roles(self):
        study = self._study(self._version())
        study.action_start()
        for day in (0, 10):
            self._record(study.with_user(self.qc_user), day)
        self.assertEqual(study.result_ids[0].tested_by, self.qc_user)
        with self.assertRaises(AccessError):
            study.with_user(self.planner_user).result_ids[0].write({'observation': 'x'})
        study.action_complete()
        with self.assertRaises(UserError):
            study.with_user(self.rnd_user).action_approve()

    def test_due_alert_once(self):
        study = self._study(self._version(), start_ago=10)
        study.action_start()
        Study = self.env['fp.shelf.life.study']
        Study._cron_test_due_alerts()
        self.assertEqual(study.test_day_ids.filtered('alerted').mapped('day'), [0, 10])
        activities = study.activity_ids.filtered(lambda a: a.user_id == self.rnd_user)
        self.assertEqual(len(activities), 1)
        Study._cron_test_due_alerts()
        self.assertEqual(study.activity_ids.filtered(lambda a: a.user_id == self.rnd_user), activities)

    def test_forms(self):
        self.env.ref('base.group_user').implied_ids += self.env.ref('fp_recipe.group_fp_recipe_shelf_life')
        _recipe, version = self._create_basic_recipe_version()
        action = version.with_user(self.rnd_user).action_open_shelf_life_studies()
        form = Form(self.env['fp.shelf.life.study'].with_user(self.rnd_user).with_context(action['context']))
        self.assertEqual(form.storage_class_id, self.chilled)
        self.assertEqual(form.storage_temperature, 5)
        with form.criterion_ids.new() as line:
            line.parameter_id = self.env.ref('fp_base.qc_ph')
            line.max_value = 7
        with form.test_day_ids.new() as line:
            line.day = 0
        with form.test_day_ids.new() as line:
            line.day = 5
        study = form.save()
        version.with_user(self.rnd_user).action_move_to_trial()
        study.action_start()
        with Form(study.with_user(self.qc_user)) as form:
            with form.result_ids.edit(0) as line:
                line.value = 6.5
        self.assertEqual(study.result_ids[0].state, 'pass')
        Form(version.with_user(self.rnd_user))
        self.assertEqual(self.env['fp.section.provider']._fp_sections(version)[0]['lines'][-1]['value'], 'Not established')

    def test_study_must_be_planned_before_trial(self):
        self.env.ref('base.group_user').implied_ids += self.env.ref('fp_recipe.group_fp_recipe_shelf_life')
        _recipe, version = self._create_basic_recipe_version()
        version = version.with_user(self.rnd_user)
        with self.assertRaisesRegex(UserError, 'add a shelf-life study first'):
            version.action_move_to_trial()
        empty = self._study(version, days=(), criterion_ids=[])
        with self.assertRaisesRegex(UserError, '(?s)not complete.*Acceptance Criteria.*Test Days'):
            version.action_move_to_trial()
        empty.unlink()
        study = self._study(version, days=(0,))
        with self.assertRaisesRegex(UserError, 'not complete') as error:
            version.action_move_to_trial()  # day 0 alone is not a plan
        self.assertNotIn('Acceptance Criteria', str(error.exception), "only what is missing")
        study.test_day_ids = [(0, 0, {'day': 10})]
        version.action_move_to_trial()
        self.assertEqual((version.state, study.state), ('trial', 'draft'))
        # back to draft: a rejected study, or one of an older formula, does not count
        study.action_start()
        version.action_set_draft()
        self.assertTrue(version.shelf_life_planned)
        version.line_ids[0].quantity = 250
        self.assertFalse(version.shelf_life_planned)
        version.line_ids[0].quantity = 300
        study.action_reject('spoiled samples')
        with self.assertRaisesRegex(UserError, 'add a new shelf-life study'):
            version.action_move_to_trial()

    def test_approved_shelf_life_needed_before_approval(self):
        version = self._version()
        self.env.ref('base.group_user').implied_ids += self.env.ref('fp_recipe.group_fp_recipe_shelf_life')
        version = version.with_user(self.rnd_user)
        with self.assertRaisesRegex(UserError, 'shelf life is not approved yet'):
            version.action_approve('ok')
        study = self._study(version)
        study.action_start()
        for day in (0, 10, 20, 30):
            self._record(study, day)
        study.action_complete()
        with self.assertRaisesRegex(UserError, 'shelf life is not approved yet'):
            version.action_approve('ok')  # tested, but not approved by QA
        self.assertEqual(version.state, 'trial')
        study.with_user(self.qa_user).action_approve()
        version.action_approve('ok')
        self.assertEqual((version.state, version.shelf_life_days), ('qa_approved', study.approved_days))

    def test_approval_message_for_other_storage(self):
        version = self._version()
        self._approved(version)
        self.env.ref('base.group_user').implied_ids += self.env.ref('fp_recipe.group_fp_recipe_shelf_life')
        self.tmpl.fp_storage_class_id = self.chilled.copy({'name': 'Other', 'code': 'other_storage'})
        with self.assertRaisesRegex(UserError, 'does not match the storage condition'):
            version.with_user(self.rnd_user).action_approve('ok')

    def test_trial_not_checked_when_feature_is_off(self):
        self.assertFalse(self.rnd_user.has_group('fp_recipe.group_fp_recipe_shelf_life'))
        self.assertEqual(self._version().state, 'trial')

    def test_create_recipe_and_versions(self):
        """Save the recipe first; its versions are only created with the Create New Version button."""
        menu = safe_eval(self.env.ref('fp_recipe.fp_recipe_action').context)
        product_button = self.tmpl.with_user(self.rnd_user).action_view_fp_recipes()['context']
        Version = self.env['fp.recipe.version'].with_user(self.rnd_user)
        for context in (menu, product_button):
            with Form(self.env['fp.recipe'].with_user(self.rnd_user).with_context(**context)) as form:
                form.product_tmpl_id = self.tmpl
            recipe = form.record
            self.assertEqual(recipe.name, 'Nutty Biscuit')
            self.assertEqual(recipe.display_name, recipe.code)
            self.assertIn('Nutty Biscuit', recipe.with_context(formatted_display_name=True).display_name)
            self.assertIn(recipe.id, [r[0] for r in recipe.name_search(recipe.code)])
            self.assertFalse(recipe.version_ids)
            for number, batch_size in ((1, 7), (2, 9)):
                action = recipe.action_create_version()
                self.assertEqual(recipe.version_count, number - 1, "nothing is created before the form is saved")
                with Form(Version.with_context(**action['context'])) as form:
                    self.assertEqual((form.recipe_id, form.version_number), (recipe, number))
                    form.batch_size = batch_size
            self.assertEqual(recipe.version_ids.sorted('version_number').mapped('batch_size'), [7, 9])

    def test_open_draft_version_needs_ingredients(self):
        recipe, version = self._create_basic_recipe_version()
        self.assertEqual(recipe.action_open_draft_version()['res_id'], version.id)
        version.line_ids.unlink()
        with self.assertRaisesRegex(RedirectWarning, 'has no ingredients') as error:
            recipe.action_open_draft_version()
        self.assertEqual(error.exception.args[1]['res_id'], version.id, "the message leads to the version")

    def test_recipe_product_choice_excludes_ingredients(self):
        domain = safe_eval(self.env['fp.recipe']._fields['product_tmpl_id'].domain)
        found = self.env['product.template'].search(domain)
        self.assertIn(self.tmpl, found)
        self.assertNotIn(self.flour.product_tmpl_id, found, "ingredient")
        self.assertNotIn(self.box.product_tmpl_id, found, "not a food product")

    def test_new_study_button_opens_the_form(self):
        version = self._version().with_user(self.rnd_user)
        action = version.action_new_shelf_life_study()
        self.assertEqual((action['view_mode'], action.get('target', 'current')), ('form', 'current'))
        form = Form(self.env['fp.shelf.life.study'].with_user(self.rnd_user).with_context(**action['context']))
        self.assertEqual(form.version_id, version)

    def test_version_of_study_is_not_editable(self):
        version, other = self._version(), self._version()
        Study = self.env['fp.shelf.life.study'].with_user(self.rnd_user)
        new = Form(Study.with_context(**version.action_new_shelf_life_study()['context']))
        for form in (new, Form(self._study(version).with_user(self.rnd_user))):
            with self.assertRaisesRegex(AssertionError, 'readonly'):
                form.version_id = other
        self.assertEqual(new.save().version_id, version)
        # from the Shelf-Life Studies menu no version is known yet, so it is chosen there
        with Form(Study) as form:
            form.version_id = other
        self.assertEqual(form.record.version_id, other)

    def test_studies_smart_button(self):
        version = self._version().with_user(self.rnd_user)
        action = version.action_open_shelf_life_studies()
        self.assertEqual(action['context'], {'default_version_id': version.id, 'create': True})
        study = self._study(version)
        self.assertEqual(self.env['fp.shelf.life.study'].search(action['domain']), study)
        version.with_user(self.qa_user).action_set_obsolete('Retired')
        self.assertFalse(version.action_open_shelf_life_studies()['context']['create'])

    def test_recipe_of_version_is_not_editable(self):
        recipe, version = self._create_basic_recipe_version()
        other = recipe.copy()
        Version = self.env['fp.recipe.version'].with_user(self.rnd_user)
        new = Form(Version.with_context(**recipe.action_create_version()['context']))
        for form in (new, Form(version.with_user(self.rnd_user))):
            with self.assertRaisesRegex(AssertionError, 'readonly'):
                form.recipe_id = other
        self.assertEqual(new.save().recipe_id, recipe)
        # from the Recipe Versions menu no recipe is known yet, so it is chosen there
        with Form(Version) as form:
            form.recipe_id = other
        self.assertEqual(form.record.recipe_id, other)

    def test_version_shows_its_code(self):
        recipe, version = self._create_basic_recipe_version()
        self.assertEqual(version.display_name, f'{recipe.code}/V1')
        self.assertIn(recipe.name, version.with_context(formatted_display_name=True).display_name)
        for text in (version.code, recipe.name):
            self.assertIn(version.id, [r[0] for r in version.name_search(text)])

    def test_shelf_life_parameters(self):
        Parameter = self.env['fp.qc.parameter']
        taste = self.env.ref('fp_recipe.qc_shelf_life_taste')
        texture = self.env.ref('fp_recipe.qc_shelf_life_texture')
        ph, fat = self.env.ref('fp_base.qc_ph'), self.env.ref('fp_base.qc_fat')
        self.assertTrue(ph.is_shelf_life)
        self.assertFalse(fat.is_shelf_life)
        self.assertFalse(taste.active, "not offered while the feature is off")
        Settings = self.env['res.config.settings']
        Settings.create({'group_fp_recipe': True, 'group_fp_recipe_shelf_life': True}).execute()
        self.assertTrue(taste.active)
        texture.active = False
        Settings.create({}).execute()
        Parameter._fp_sync_shelf_life_parameters()
        self.assertEqual((taste.active, texture.active), (True, False), "archived by the user")
        # the study offers these parameters only, and fills in the type of test
        form = Form(self.env['fp.shelf.life.study'].with_user(self.rnd_user).with_context(
            default_version_id=self._create_basic_recipe_version()[1].id))
        domain = safe_eval(form._view['tree'].xpath("//field[@name='parameter_id']")[0].get('domain'))
        self.assertEqual(domain, [('is_shelf_life', '=', True)])
        found = Parameter.search(domain)
        self.assertTrue(taste + ph <= found)
        self.assertNotIn(fat, found)
        with form.criterion_ids.new() as line:
            line.parameter_id = taste
            self.assertEqual((line.name, line.test_type), ('Taste', 'pass_fail'))
        Settings.create({'group_fp_recipe_shelf_life': False}).execute()
        self.assertEqual((taste.active, ph.active), (False, True), "pH is used by other checks too")

    def _qc_template(self, product, names, parameter=None, spec_type='recipe'):
        """QC template made from an approved specification, as users do."""
        spec = self.env['fp.quality.spec'].create({
            'title': 'Biscuit', 'product_id': product.id, 'spec_type': spec_type,
            'line_ids': [(0, 0, {'name': name, 'has_min': False, 'max_value': 5, 'parameter_id': parameter and parameter.id})
                         for name in names],
        })
        spec.with_user(self.qa_user).action_approve()
        return self.env['fp.quality.test.template'].browse(spec.action_create_template()['res_id'])

    def test_load_criteria_from_qc_template(self):
        version, no_product = self._version(), self.env['product.product']

        def load():
            study = self._study(version, criterion_ids=[])
            study.action_load_criteria()
            return study.criterion_ids.mapped('name')

        self._qc_template(self.finished_product, ['Receipt test'], spec_type='receipt')
        self._qc_template(self.flour, ['Other product'])
        with self.assertRaisesRegex(UserError, 'No active QC template found'):
            load()
        general = self._qc_template(no_product, ['General'])
        self.assertEqual(load(), ['General'], "no template of its own")
        first = self._qc_template(self.finished_product, ['First'])
        latest = self._qc_template(self.finished_product, ['Moisture', 'Taste'])
        newer_general = self._qc_template(no_product, ['Newer general'])
        self.assertEqual(load(), ['Moisture', 'Taste'], "the latest one of the product")
        latest.active = False
        self.assertEqual(load(), ['First'], "archived templates are not used")
        first.active = False
        self.assertEqual(load(), ['Newer general'])
        (general + newer_general).active = False
        with self.assertRaisesRegex(UserError, 'No active QC template found'):
            load()

    def test_load_criteria_takes_all_tests_of_the_template(self):
        fat, ph = self.env.ref('fp_base.qc_fat'), self.env.ref('fp_base.qc_ph')
        template = self._qc_template(self.finished_product, ['Fat'], parameter=fat)
        study = self._study(self._version())
        template.line_ids = [(0, 0, {'name': 'pH', 'has_min': False, 'max_value': 7, 'parameter_id': ph.id})]
        study.action_load_criteria()
        study.action_load_criteria()
        self.assertEqual(sorted(study.criterion_ids.mapped('name')), ['Fat', 'Taste', 'Total plate count', 'pH'], "added once")
        self.assertEqual({c.parameter_id: c.max_value for c in study.criterion_ids if c.parameter_id}, {fat: 5, ph: 7})

    def test_criteria_from_the_template_are_readonly(self):
        self._qc_template(self.finished_product, ['Moisture', 'Salt'])
        # Moisture as an earlier load left it, Salt with a limit of its own
        study = self._study(self._version(), criterion_ids=[
            (0, 0, {'name': 'Moisture', 'max_value': 5}), (0, 0, {'name': 'Salt', 'max_value': 2})])
        study.action_load_criteria()
        self.assertEqual({c.name: c.from_template for c in study.criterion_ids}, {'Moisture': True, 'Salt': False})
        with Form(study) as form:
            for index, criterion in enumerate(study.criterion_ids):
                with form.criterion_ids.edit(index) as line:
                    if criterion.from_template:
                        with self.assertRaisesRegex(AssertionError, 'readonly'):
                            line.max_value = 9
                    else:
                        line.max_value = 3
            with form.criterion_ids.new() as line:
                line.name = 'Smell'
                line.test_type = 'pass_fail'
        self.assertEqual({c.name: c.max_value for c in study.criterion_ids}, {'Moisture': 5, 'Salt': 3, 'Smell': 0})

    def test_storage_condition_comes_from_the_product(self):
        version = self._version()
        draft, started = self._study(version), self._study(version)
        started.action_start()
        self.tmpl.fp_storage_class_id = self.frozen
        self.assertEqual((draft.storage_class_id, draft.storage_temperature), (self.frozen, self.frozen.max_temperature))
        self.assertEqual((started.storage_class_id, started.storage_temperature), (self.chilled, 5), "as tested")
        self.assertEqual(started.copy().storage_class_id, self.frozen)
        form = Form(draft)
        for fname, value in (('storage_class_id', self.chilled), ('storage_temperature', 9)):
            with self.assertRaises(AssertionError):
                form[fname] = value
        self.tmpl.fp_storage_class_id = False
        self.assertFalse(draft.storage_class_id)
        accelerated = self._study(version, study_type='accelerated', test_temperature=25)
        with self.assertRaisesRegex(UserError, 'set the Storage Class on the product'):
            accelerated.action_start()
        draft.action_start()
        self.assertEqual(draft.state, 'running')

    def _finish_wizard(self, study):
        action = study.action_open_finish_wizard()
        return self.env[action['res_model']].with_user(self.rnd_user).with_context(**action['context']).create({})

    def test_finish_wizard(self):
        study = self._study(self._version())
        study.action_start()
        with self.assertRaisesRegex(UserError, 'at least one test day'):
            study.action_open_finish_wizard()
        for day in (0, 10):
            self._record(study, day)
        wizard = self._finish_wizard(study)
        self.assertEqual((wizard.finish_date, wizard.untested_days, wizard.recommended_days, wizard.same_day_only),
                         (self.today, '20, 30', 9, False))
        self.assertEqual((study.state, study.next_test_date), ('running', study.start_date + timedelta(days=20)),
                         "nothing happens before OK")
        self._record(study, 20)  # cancelled: testing goes on
        self._finish_wizard(study).action_confirm()
        self.assertEqual((study.state, study.finish_date, study.approved_days), ('done', self.today, 18))
        self.assertEqual({r.state for r in study.result_ids if r.day == 30}, {'skipped'})
        self.assertEqual({r.state for r in study.result_ids if r.day < 30}, {'pass'})

    def test_sell_on_the_day_it_is_made(self):
        version = self._version()
        study = self._study(version, start_ago=0)
        study.action_start()
        self.assertEqual(study.validated_days, 0)
        self._record(study, 0)
        wizard = self._finish_wizard(study)
        self.assertEqual((wizard.same_day_only, wizard.recommended_days), (True, 1))
        wizard.action_confirm()
        study.with_user(self.qa_user).action_approve()
        self._activate(version)
        self.assertEqual((version.state, version.shelf_life_days, self.tmpl.expiration_time), ('active', 1, 1))

        failed = self._study(self._version(), start_ago=0)
        failed.action_start()
        self._record(failed, 0, verdict='fail')
        self.assertEqual((failed.validated_days, failed.recommended_days), (0, 0))
