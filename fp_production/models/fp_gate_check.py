# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, models


class FpGateCheck(models.AbstractModel):
    """Stage start: the allergen changeover rules of fp_recipe on the stage's line.

    Line cleaning readiness is a rule of fp_safety on the same event (it reads the stage's plant and line), so
    both apply when fp_safety is installed."""

    _inherit = 'fp.gate.check'

    @api.model
    def _fp_gate_rules(self, event, record):
        failures = super()._fp_gate_rules(event, record)
        if event == 'stage_start' and record and record._name == 'fp.process.stage':
            stage = record[:1]
            if self._fp_allergen_changeover_enabled():
                failure = self._fp_allergen_changeover_failure(stage)
                if failure:
                    failures.append(failure)
            weigh_failure = self._fp_weigh_incomplete_failure(stage)
            if weigh_failure:
                failures.append(weigh_failure)
        return failures

    @api.model
    def _fp_weigh_incomplete_failure(self, stage):
        """Block starting a stage if any weigh-up lines for that stage (or unlinked MO weigh-up lines) are incomplete."""
        if not self.env.user.has_group('fp_production.group_fp_weigh_dispense'):
            return False
        lines = stage.order_id.fp_weigh_line_ids.filtered(
            lambda l: l.stage_id == stage or not l.stage_id)
        incomplete = lines.filtered(lambda l: l.state in ('pending', 'needs_approval'))
        active_moves = stage.order_id.fp_weigh_line_ids.filtered(
            lambda l: l.state not in ('rejected', 'cancelled')).mapped('move_id')
        unresolved_rejected = lines.filtered(
            lambda l: l.state == 'rejected' and (not l.move_id or l.move_id not in active_moves))
        blocking = incomplete | unresolved_rejected
        if not blocking:
            return False
        names = ', '.join(blocking.mapped('product_id.display_name'))
        return ('weigh_incomplete', self.env._(
            "Complete weigh-up and dispensing before starting %(stage)s: %(items)s.",
            stage=stage.name, items=names))

    @api.model
    def _fp_allergen_changeover_enabled(self):
        """Both 'Recipes and formulation' and 'Allergen roll-up' are switched on in the settings."""
        employee = self.env.ref('base.group_user')
        return all(employee in self.env.ref(xmlid).sudo().implied_by_ids
                   for xmlid in ('fp_recipe.group_fp_recipe', 'fp_recipe.group_fp_recipe_allergen'))

    @api.model
    def _fp_allergen_changeover_failure(self, stage):
        """The previous production on the line was another product: fp_recipe says whether the changeover needs a
        verified cleaning; when it does, the line needs a verified cleaning (fp_safety) since that production."""
        previous = stage._fp_previous_on_line()
        if not previous or previous.product_id.product_tmpl_id == stage.product_id.product_tmpl_id:
            return False
        result = self.env['fp.allergen.changeover'].sudo().check_changeover(
            previous.product_id, stage.product_id, stage.company_id)
        if not result.get('cleaning_verification_required'):
            return False
        since = previous.date_end or previous.date_start
        if stage._fp_line_cleaned_since(since):
            return False
        allergens = self.env['fp.allergen'].browse(result.get('risk_allergen_ids') or []).mapped('name')
        level = dict(self.env['fp.allergen.changeover']._fields['cleaning_level'].selection).get(
            result.get('cleaning_level'), '')
        return ('allergen_changeover', self.env._(
            "Allergen changeover on line %(line)s: %(prev)s (%(order)s) ran before %(product)s. A verified cleaning "
            "(%(level)s) of the line is needed since %(since)s%(allergens)s.%(instructions)s",
            line=stage.workcenter_id.display_name or '-', prev=previous.product_id.display_name, order=previous.order_id.name,
            product=stage.product_id.display_name, level=level, since=since,
            allergens=f" to remove {', '.join(allergens)}" if allergens else '',
            instructions=f" {result['instructions']}" if result.get('instructions') else ''))
