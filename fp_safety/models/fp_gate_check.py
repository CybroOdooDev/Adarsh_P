# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models


class FpGateCheck(models.AbstractModel):
    """Contract: fp.gate.check. Readiness rules of the CCP reading entry."""

    _inherit = 'fp.gate.check'

    @api.model
    def _fp_gate_rules(self, event, record):
        failures = super()._fp_gate_rules(event, record)
        if event == 'ccp_entry' and record and record._name == 'fp.ccp.log':
            if record.plan_id.state != 'active':
                failures.append(('ccp_plan_inactive', self.env._(
                    "HACCP plan %s is not active, so its CCPs cannot be monitored.", record.plan_id.reference)))
        if event == 'ccp_entry' and record and record._name == 'fp.ccp.log':
            message = record._fp_line_not_ready_message()
            if message:
                failures.append(('ccp_line_not_ready', message))
        if event == 'ccp_entry' and record and record._name == 'fp.ccp.log' and record.equipment_id:
            equipment = record.equipment_id
            state = equipment._fp_calibration_state_on(fields.Date.context_today(record))
            if state in ('never', 'overdue', 'failed'):
                failures.append(('equipment_not_calibrated', self.env._(
                    "%(equipment)s is not in calibration (%(state)s). Calibrate it before using it for a CCP reading.",
                    equipment=equipment.display_name,
                    state=dict(equipment._fields['fp_calibration_state'].selection)[state])))
        if event == 'ccp_entry' and record and record._name == 'fp.ccp.log' and record.equipment_id \
                and self.env.user.has_group('fp_safety.group_fp_safety_hygiene'):
            pending = record.equipment_id._fp_hygiene_pending_requests()
            if pending:
                failures.append(('equipment_hygiene_signoff', self.env._(
                    "%(equipment)s was maintained (%(request)s) and has no verified hygiene sign-off yet.",
                    equipment=record.equipment_id.display_name, request=pending[0].display_name)))
        if event == 'ccp_entry' and record and record._name == 'fp.ccp.log' and record.equipment_id \
                and record.equipment_id.fp_is_detector:
            det_state = record.equipment_id._fp_detector_state_on(fields.Datetime.now())
            if det_state in ('never', 'overdue', 'failed'):
                failures.append(('detector_not_verified', self.env._(
                    "%(equipment)s detector verification is %(state)s. Verify it before using it for a CCP reading.",
                    equipment=record.equipment_id.display_name,
                    state=dict(record.equipment_id._fields['fp_detector_state'].selection)[det_state])))
        line_field = 'workcenter_id' if record and 'workcenter_id' in record._fields else 'line_id'
        if event == 'stage_start' and record and {'plant_id', line_field} <= set(record._fields):
            # the work center the stage runs on is its production line
            now = fields.Datetime.now()
            line = record[line_field]
            if self._fp_sanitation_enabled():
                failures += self._fp_line_sanitation_failures(record.plant_id, line)
            for detector in self.env['maintenance.equipment']._fp_detectors_for(record.plant_id, line):
                det_state = detector._fp_detector_state_on(now)
                if det_state in ('never', 'overdue', 'failed'):
                    failures.append(('detector_not_verified', self.env._(
                        "Line detector %(detector)s is %(state)s, so production cannot start on this line.",
                        detector=detector.display_name,
                        state=dict(detector._fields['fp_detector_state'].selection)[det_state])))
        return failures

    @api.model
    def _fp_sanitation_enabled(self):
        """The 'Sanitation and line readiness' feature is switched on in the settings."""
        return self.env.ref('base.group_user') in self.env.ref(
            'fp_safety.group_fp_safety_sanitation').sudo().implied_by_ids

    @api.model
    def _fp_line_sanitation_failures(self, plant, line):
        """Production can start on a line only when a sanitation plan covers it and that plan has a
        verified cleaning that is still valid. Without a line, only the plant-wide plans are checked."""
        Plan = self.env['fp.sanitation.plan'].sudo()
        now = fields.Datetime.now()
        failures = []
        if line and not Plan.search_count([
                ('plant_id', '=', plant.id), '|', ('line_id', '=', False), ('line_id', '=', line.id)]):
            failures.append(('line_no_sanitation_plan', self.env._(
                "Clean line %(line)s first. It has no sanitation plan, so there is no record that it was cleaned. "
                "Create a sanitation plan for the line (Configuration > Sanitation Plans), record the cleaning "
                "and have it verified, then start the stage.", line=line.display_name)))
            return failures
        for plan in Plan._fp_plans_for(plant, line):
            readiness = plan._fp_readiness_on(now)
            if readiness == 'ready':
                continue
            where = line.display_name if line else plant.display_name
            if readiness == 'failed':
                message = self.env._(
                    "Clean line %(line)s first. The last cleaning under %(plan)s failed verification. Clean it "
                    "again (Safety Control > Cleaning Records) and have it verified, then start the stage.",
                    line=where, plan=plan.name)
            elif plan.ready_until:
                message = self.env._(
                    "Clean line %(line)s first. The last verified cleaning under %(plan)s expired on %(date)s. "
                    "Record a new cleaning (Safety Control > Cleaning Records) and have it verified, then start "
                    "the stage.", line=where, plan=plan.name,
                    date=fields.Datetime.context_timestamp(self, plan.ready_until).strftime('%d/%m/%Y %H:%M'))
            else:
                message = self.env._(
                    "Clean line %(line)s first. %(plan)s has no verified cleaning yet. Record the cleaning "
                    "(Safety Control > Cleaning Records) and have it verified, then start the stage.",
                    line=where, plan=plan.name)
            failures.append(('line_not_ready', message))
        return failures
