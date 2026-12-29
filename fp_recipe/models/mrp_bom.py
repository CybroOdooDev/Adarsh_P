# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import sql

from .fp_recipe_line import LOCKED_STATES


class MrpBom(models.Model):
    _inherit = 'mrp.bom'

    fp_recipe_id = fields.Many2one('fp.recipe', string='Recipe', readonly=True, index=True, copy=False)
    fp_recipe_version_id = fields.Many2one(
        'fp.recipe.version', string='Recipe Version', readonly=True, index=True, copy=False,
    )
    fp_last_sync_date = fields.Datetime(string='Last Recipe Sync', readonly=True, copy=False)
    fp_manually_edited = fields.Boolean(
        string='Manually Edited Since Sync', readonly=True, copy=False,
        help="Set automatically when a recipe-linked BoM is modified directly. Next sync overwrites and logs differences.",
    )

    def write(self, vals):
        res = super().write(vals)
        if not self.env.context.get('fp_recipe_bom_sync') and not self.env.context.get('install_mode'):
            tracked = {'bom_line_ids', 'product_qty', 'product_uom_id', 'product_tmpl_id', 'product_id'}
            if vals.keys() & tracked:
                linked = self.filtered('fp_recipe_version_id')
                if linked:
                    super(MrpBom, linked.sudo()).write({'fp_manually_edited': True})
        return res

    def action_open_fp_recipe_version(self):
        self.ensure_one()
        if not self.fp_recipe_version_id:
            return False
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._("Recipe Version"),
            'res_model': 'fp.recipe.version',
            'res_id': self.fp_recipe_version_id.id,
            'view_mode': 'form',
        }

    def action_sync_from_recipe(self):
        for bom in self.filtered('fp_recipe_version_id'):
            bom.fp_recipe_version_id.action_sync_bom()
        return True


class MrpBomLine(models.Model):
    _inherit = 'mrp.bom.line'

    fp_recipe_line_id = fields.Many2one(
        'fp.recipe.line', string='Recipe Line', readonly=True, ondelete='set null', copy=False,
    )
    fp_line_type = fields.Selection(related='fp_recipe_line_id.line_type', string='Recipe Line Type')
    fp_allowed_substitute_ids = fields.Many2many(
        'fp.recipe.substitute', string='Approved Substitutes',
        compute='_compute_fp_allowed_substitutes',
    )

    @api.depends('fp_recipe_line_id.substitute_ids.state', 'fp_recipe_line_id.substitute_ids.active')
    def _compute_fp_allowed_substitutes(self):
        for bom_line in self:
            bom_line.fp_allowed_substitute_ids = bom_line.fp_recipe_line_id.substitute_ids.filtered(
                lambda s: s.active and s.state == 'approved'
            )

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        if not self.env.context.get('fp_recipe_bom_sync') and not self.env.context.get('install_mode'):
            boms = lines.mapped('bom_id').filtered('fp_recipe_version_id')
            if boms:
                boms.sudo().with_context(fp_recipe_bom_sync=True).write({'fp_manually_edited': True})
        return lines

    def write(self, vals):
        res = super().write(vals)
        if not self.env.context.get('fp_recipe_bom_sync') and not self.env.context.get('install_mode'):
            boms = self.mapped('bom_id').filtered('fp_recipe_version_id')
            if boms:
                boms.sudo().with_context(fp_recipe_bom_sync=True).write({'fp_manually_edited': True})
        return res

    def unlink(self):
        boms = self.mapped('bom_id').filtered('fp_recipe_version_id')
        res = super().unlink()
        if boms and not self.env.context.get('fp_recipe_bom_sync') and not self.env.context.get('install_mode'):
            boms.sudo().with_context(fp_recipe_bom_sync=True).write({'fp_manually_edited': True})
        return res


class MrpRoutingWorkcenter(models.Model):
    """An operation of a bill of materials. On a recipe version's bill of materials the operations are the
    version's process stages: each carries its expected yield, its parameter limits and its instructions."""

    _inherit = 'mrp.routing.workcenter'

    fp_recipe_version_id = fields.Many2one(
        'fp.recipe.version', string='Recipe Version', index='btree_not_null', ondelete='cascade', copy=False,
        help="Recipe version whose process stage this operation is.")
    fp_target_yield_pct = fields.Float(
        string='Stage Yield (%)', default=100.0,
        help="Expected output of the stage as a share of its input. Completing a stage further below it than "
             "the yield tolerance asks for a loss reason.")
    fp_stage_parameter_ids = fields.One2many(
        'fp.recipe.stage.parameter', 'operation_id', string='Parameters and Limits', copy=True,
        help="Process parameters read during this stage (temperature, pH...), with their limits.")
    fp_instructions = fields.Html(string='Stage Instructions')

    @api.constrains('fp_target_yield_pct')
    def _check_fp_target_yield_pct(self):
        for operation in self:
            if not 0 < operation.fp_target_yield_pct <= 200:
                raise ValidationError(self.env._("The stage yield must be above 0%% and at most 200%%."))

    def init(self):
        """Databases made before recipe stages were replaced by operations: queue the move of each recipe
        stage onto an operation of its version's own bill of materials (see _fp_migrate_recipe_stages)."""
        super().init()
        cr = self.env.cr
        if sql.table_exists(cr, 'fp_recipe_stage'):
            self.pool.post_init(self._fp_migrate_recipe_stages)

    def _fp_migrate_recipe_stages(self):
        """Give every recipe version its own bill of materials and turn its recipe stages into operations of it.
        The old link stays in the mrp_routing_workcenter.fp_recipe_stage_id column until the end of the upgrade,
        so fp_production can move its own stage data too; Odoo then drops the old table and columns."""
        cr = self.env.cr
        env = self.env(context=dict(self.env.context, fp_version_system_update=True, fp_recipe_bom_sync=True,
                                    fp_audit_skip=True, active_test=False, tracking_disable=True))
        Version = env['fp.recipe.version'].sudo()
        Operation = env['mrp.routing.workcenter'].sudo()
        has_stage_wc = sql.column_exists(cr, 'fp_recipe_stage', 'workcenter_id')
        cr.execute(f"""
            SELECT id, version_id, sequence, name, expected_duration, target_yield_pct, instructions,
                   {'workcenter_id' if has_stage_wc else 'NULL'}
              FROM fp_recipe_stage ORDER BY version_id, sequence, id
        """)
        stages_by_version = {}
        for row in cr.fetchall():
            stages_by_version.setdefault(row[1], []).append(row)
        cr.execute("SELECT id, fp_recipe_stage_id FROM mrp_routing_workcenter WHERE fp_recipe_stage_id IS NOT NULL")
        op_by_stage = {stage_id: op_id for op_id, stage_id in cr.fetchall()}
        fallback_wc = env['mrp.workcenter'].sudo().search([], limit=1)
        stage_to_op = {}
        for version in Version.search([]):
            bom = version.bom_id
            if not bom or bom.fp_recipe_version_id != version:
                version.bom_id = bom = version._fp_ensure_bom(active=False)
            for (stage_id, _v, sequence, name, duration, yield_pct, instructions, wc_id) in stages_by_version.get(version.id, []):
                operation = Operation.browse(op_by_stage.get(stage_id))
                if not operation.exists() or operation.bom_id != bom:
                    workcenter = env['mrp.workcenter'].browse(wc_id) if wc_id else fallback_wc
                    if not workcenter:
                        workcenter = fallback_wc = env['mrp.workcenter'].sudo().create({'name': name or 'Stage'})
                    operation = Operation.create({
                        'name': name or 'Stage', 'bom_id': bom.id, 'workcenter_id': workcenter.id,
                        'sequence': sequence, 'time_mode': 'manual', 'time_cycle_manual': duration or 0.0,
                    })
                operation.write({'fp_recipe_version_id': version.id, 'sequence': sequence,
                                 'fp_target_yield_pct': yield_pct or 100.0, 'fp_instructions': instructions})
                stage_to_op[stage_id] = operation.id
            # operations added by hand on the version's own bill of materials are its stages too
            bom.operation_ids.filtered(lambda op: not op.fp_recipe_version_id).write({'fp_recipe_version_id': version.id})
        for stage_id, op_id in stage_to_op.items():
            cr.execute("UPDATE mrp_routing_workcenter SET fp_recipe_stage_id = %s WHERE id = %s", (stage_id, op_id))
            cr.execute("UPDATE fp_recipe_stage_parameter SET operation_id = %s WHERE stage_id = %s", (op_id, stage_id))
            if sql.column_exists(cr, 'fp_recipe_line', 'stage_id'):
                cr.execute("UPDATE fp_recipe_line SET operation_id = %s WHERE stage_id = %s", (op_id, stage_id))
        cr.execute("DELETE FROM fp_recipe_stage_parameter WHERE operation_id IS NULL")
        # done: the old links are not needed any more (this also stops the migration from running twice)
        cr.execute("ALTER TABLE fp_recipe_stage_parameter DROP COLUMN IF EXISTS stage_id")
        cr.execute("DELETE FROM ir_model_data WHERE model = 'fp.recipe.stage'")
        if sql.column_exists(cr, 'fp_recipe_stage', 'fp_qc_template_id'):
            # in-process checks of the stages (fp_production): the operation takes them over
            cr.execute("ALTER TABLE mrp_routing_workcenter ADD COLUMN IF NOT EXISTS fp_qc_template_id int4")
            cr.execute("ALTER TABLE mrp_routing_workcenter ADD COLUMN IF NOT EXISTS fp_qc_trigger varchar")
            cr.execute("""
                UPDATE mrp_routing_workcenter op
                   SET fp_qc_template_id = s.fp_qc_template_id, fp_qc_trigger = COALESCE(s.fp_qc_trigger, 'end')
                  FROM fp_recipe_stage s
                 WHERE op.fp_recipe_stage_id = s.id
            """)
        # Odoo keeps the tables of removed models: drop it (fp_production's stages keep their operation link,
        # see fp.process.stage init)
        cr.execute("DROP TABLE fp_recipe_stage CASCADE")
        if sql.column_exists(cr, 'fp_recipe_line', 'stage_id'):
            cr.execute("ALTER TABLE fp_recipe_line DROP COLUMN stage_id")
        env.invalidate_all()
        params = env['fp.recipe.stage.parameter'].sudo().search([])
        env.add_to_compute(params._fields['version_id'], params)
        env.add_to_compute(params._fields['company_id'], params)
        params.flush_recordset()

    @api.model
    def _fp_default_stage_workcenter(self, version, name):
        """Production line of a stage added without one: the line named like the stage, else the company's
        first line, else a new line named like the stage."""
        Workcenter = self.env['mrp.workcenter'].sudo()
        company = [('company_id', 'in', [version.company_id.id, False])]
        workcenter = name and Workcenter.search(company + [('name', '=', name)], limit=1)
        workcenter = workcenter or Workcenter.search(company, limit=1)
        return workcenter or Workcenter.create({'name': name or 'Stage', 'company_id': version.company_id.id})

    def _fp_check_version_editable(self, vals=None):
        if self.env.context.get('fp_version_system_update') or self.env.context.get('install_mode'):
            return
        if vals is not None and not set(vals) - {'active'}:
            return
        for version in self.fp_recipe_version_id:
            if version.state in LOCKED_STATES:
                raise UserError(self.env._(
                    "Recipe version %(version)s is %(state)s: its process stages cannot be changed. "
                    "Use 'New Version' to change them.", version=version.display_name, state=version.state))

    @api.model_create_multi
    def create(self, vals_list):
        Version = self.env['fp.recipe.version']
        for vals in vals_list:
            if vals.get('fp_recipe_version_id'):
                version = Version.browse(vals['fp_recipe_version_id'])
                if not vals.get('bom_id'):
                    vals['bom_id'] = version._fp_ensure_bom().id
                if not vals.get('workcenter_id'):
                    vals['workcenter_id'] = self._fp_default_stage_workcenter(version, vals.get('name')).id
        ops = super().create(vals_list)
        ops._fp_check_version_editable()
        return ops

    def write(self, vals):
        self._fp_check_version_editable(vals)
        return super().write(vals)

    def unlink(self):
        self._fp_check_version_editable()
        return super().unlink()
