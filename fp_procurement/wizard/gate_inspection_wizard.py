from odoo import _, api, fields, models


class GateInspectionWizard(models.TransientModel):
    """Asked when a vehicle arrives and there is no vehicle inspection template to inspect it with."""
    _name = 'gate.inspection.wizard'
    _description = 'No Vehicle Inspection Template'

    gate_entry_id = fields.Many2one('gate.entry', string='Gate Entry', required=True, ondelete='cascade')

    def action_continue(self):
        """Mark the vehicle as entered without a vehicle & container inspection."""
        self.ensure_one()
        return self.gate_entry_id.with_context(fp_skip_vehicle_inspection=True).action_mark_entered()

    def action_open_specification(self):
        """Open a new vehicle & container inspection specification, to define the checklist."""
        self.ensure_one()
        action = self.env['ir.actions.actions']._for_xml_id('fp_base.action_fp_quality_spec')
        action.update(
            name=_('New Vehicle & Container Inspection Specification'),
            view_mode='form', views=[(False, 'form')], res_id=False, domain=[],
            context={'default_spec_type': 'vehicle', 'default_title': _('Vehicle & Container Inspection')},
        )
        return action


class VendorInspectionFailureWizard(models.TransientModel):
    """Asked when the vehicle of a vendor fails the inspection for the second time in a row."""
    _name = 'vendor.inspection.failure.wizard'
    _description = 'Repeated Failed Vehicle Inspection'

    partner_id = fields.Many2one('res.partner', string='Vendor', required=True, ondelete='cascade')
    gate_entry_id = fields.Many2one('gate.entry', string='Gate Entry', required=True, ondelete='cascade')
    failure_count = fields.Integer(compute='_compute_failure_count')
    details = fields.Text(compute='_compute_failure_count')

    @api.depends('partner_id')
    def _compute_failure_count(self):
        for wizard in self:
            failed = wizard.partner_id._fp_vehicle_failed_checks()
            wizard.failure_count = len(failed)
            wizard.details = failed._fp_vehicle_failure_details()

    def action_new_entry(self):
        """Let the vendor try again: a new gate entry for the same vendor and vehicle, inspection ready."""
        self.ensure_one()
        entry = self.gate_entry_id._fp_create_retry_entry()
        return {'type': 'ir.actions.act_window', 'res_model': 'gate.entry', 'res_id': entry.id, 'view_mode': 'form'}

    def action_remove_approval(self):
        """Remove the approval of the vendor now."""
        self.ensure_one()
        self.partner_id._fp_suspend_for_vehicle_inspections(
            _('%(count)s failed vehicle & container inspections in a row: %(details)s',
              count=self.failure_count, details=self.details))
        return True
