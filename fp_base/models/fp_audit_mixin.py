# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models


class FpAuditMixin(models.AbstractModel):
    """Append-only log of field changes and state transitions with a reason.

    A model lists the fields to log in ``_fp_audit_fields`` and, when it has a
    lifecycle, the transition field in ``_fp_audit_state_field``. A reason
    given in the context key ``fp_reason`` is stored with each row.
    """

    _name = 'fp.audit.mixin'
    _description = 'Food Processing Audit Mixin'

    _fp_audit_fields = ()
    _fp_audit_state_field = None

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        if not (self.env.context.get('fp_audit_skip') or self.env.context.get('install_mode')):
            logged = set(self._fp_audit_fields)
            rows = []
            for record, vals in zip(records, vals_list):
                for fname in logged & set(vals):
                    rows.append(record._fp_audit_row('change', fname, False, record[fname]))
            if rows:
                self.env['fp.audit.log'].sudo().create(rows)
        return records

    def write(self, vals):
        if self.env.context.get('fp_audit_skip') or self.env.context.get('install_mode'):
            return super().write(vals)
        state_field = self._fp_audit_state_field
        tracked = [f for f in self._fp_audit_fields if f in vals]
        if state_field and state_field in vals and state_field not in tracked:
            tracked.append(state_field)
        before = {}
        if tracked:
            for record in self:
                before[record.id] = {f: record._fp_audit_format(f) for f in tracked}
        result = super().write(vals)
        rows = []
        for record in self:
            for fname in tracked:
                old = before[record.id][fname]
                new = record._fp_audit_format(fname)
                if old == new:
                    continue
                kind = 'transition' if fname == state_field else 'change'
                rows.append(record._fp_audit_row(kind, fname, old, new, formatted=True))
        if rows:
            self.env['fp.audit.log'].sudo().create(rows)
        return result

    def _fp_audit_format(self, fname):
        self.ensure_one()
        value = self[fname]
        field = self._fields[fname]
        if field.type == 'many2one':
            return value.display_name or False
        if field.type in ('many2many', 'one2many'):
            return ', '.join(sorted(value.mapped('display_name'))) or False
        if field.type == 'selection':
            return dict(field._description_selection(self.env)).get(value, value) if value else False
        if value in (False, None):
            return False
        return str(value)

    def _fp_audit_row(self, kind, fname, old, new, formatted=False):
        self.ensure_one()
        return {
            'kind': kind,
            'res_model': self._name,
            'res_id': self.id,
            'record_name': self.display_name,
            'field_name': fname,
            'old_value': old,
            'new_value': new if formatted else self._fp_audit_format(fname),
            'reason': self.env.context.get('fp_reason') or False,
            'user_id': self.env.user.id,
            'company_id': self._fp_audit_company().id,
        }

    def _fp_audit_company(self):
        self.ensure_one()
        if 'company_id' in self._fields and self.company_id:
            return self.company_id
        return self.env.company

    def action_view_audit_log(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._("Audit log"),
            'res_model': 'fp.audit.log',
            'view_mode': 'list,form',
            'domain': [('res_model', '=', self._name), ('res_id', '=', self.id)],
        }
