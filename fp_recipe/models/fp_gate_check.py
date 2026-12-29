# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, models


class FpGateCheck(models.AbstractModel):
    _inherit = 'fp.gate.check'

    @api.model
    def _fp_gate_rules(self, event, record):
        failures = super()._fp_gate_rules(event, record)
        if event == 'sign_off' and record and record._name == 'fp.recipe.version':
            if not self.env.su and not (
                self.env.user.has_group('fp_recipe.group_fp_rnd_manager')
                or self.env.user.has_group('fp_base.group_fp_qa_manager')
            ):
                if record.state == 'qa_approved':
                    failures.append(('recipe_qa_role', self.env._("Only an R&D Manager or QA Manager can activate a recipe version.")))
                else:
                    failures.append(('recipe_rnd_role', self.env._("Only an R&D Manager can approve a recipe version.")))
            if record.state == 'qa_approved' and record.open_substitute_warning:
                failures.append((
                    'open_allergen_warning',
                    self.env._("Unapproved substitute with allergen changes requires R&D approval first."),
                ))
            # Approval checked it too, but the study may have stopped counting since (other storage condition).
            if (record.state == 'qa_approved' and not record.shelf_life_days
                    and self.env.user.has_group('fp_recipe.group_fp_recipe_shelf_life')):
                failures.append((
                    'shelf_life_study',
                    self.env._("An approved shelf-life study is required before this version can be Active."),
                ))
            if record.formulation_mode == 'percentage':
                tolerance = record.company_id.fp_recipe_percentage_tolerance
                if abs(record.total_ingredient_pct - 100.0) > tolerance:
                    failures.append((
                        'percentage_total',
                        record._percentage_tolerance_message(record.total_ingredient_pct, tolerance),
                    ))
        return failures
