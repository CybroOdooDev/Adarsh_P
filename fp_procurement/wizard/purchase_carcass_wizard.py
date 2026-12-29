from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError


class PurchaseCarcassWizard(models.TransientModel):
    """Asked by Receive on an order of meat that has no carcass yet: is a carcass inspection needed? For several
    products they are listed, to tick the ones that need a carcass; Create Carcass uses the same list."""
    _name = 'purchase.carcass.wizard'
    _description = 'Carcass Inspection Before Receiving'

    purchase_id = fields.Many2one('purchase.order', string='Purchase Order', required=True, ondelete='cascade')
    meat_names = fields.Char(string='Meat Without Carcass', compute='_compute_meat_names')
    before_receipt = fields.Boolean(readonly=True, help='Asked by Receive, which goes on when no carcass is needed.')
    line_ids = fields.One2many('purchase.carcass.wizard.line', 'wizard_id', string='Meat')
    missing_template_names = fields.Char(compute='_compute_missing_template_names')

    @api.depends('line_ids.create_carcass', 'line_ids.template_name')
    def _compute_missing_template_names(self):
        for wizard in self:
            wizard.missing_template_names = ', '.join(wizard.line_ids.filtered(
                lambda l: l.create_carcass and not l.template_name).product_id.mapped('display_name'))

    def _compute_meat_names(self):
        for wizard in self:
            wizard.meat_names = ', '.join(wizard.purchase_id._fp_meat_to_ask().mapped('display_name'))

    def action_create_carcass(self):
        """The goods are received after the carcass passed its inspection."""
        self.ensure_one()
        if not self.env['carcass.intake'].has_access('create'):
            raise UserError(_('You cannot create carcass records. Ask the gate or carcass inspection team to create '
                              'the carcass of %s.', self.purchase_id.name))
        return self.purchase_id.action_fp_create_carcass()

    def action_receive(self):
        """No carcass is needed: remember the answer and go on with the normal receipt."""
        self.ensure_one()
        order = self.purchase_id
        order.check_access('read')
        order.sudo().fp_carcass_not_needed = True
        order.sudo().message_post(
            body=Markup('%s') % _('Received without a carcass inspection: chosen by %s.', self.env.user.name))
        return order.action_fp_receive()

    def action_confirm(self):
        """Make the carcasses of all the ticked meat at once. The rest needs none, and is not asked again."""
        self.ensure_one()
        order = self.purchase_id
        order.check_access('read')
        ticked = self.line_ids.filtered('create_carcass')
        others = self.line_ids - ticked
        carcasses = self.env['carcass.intake']
        if ticked:
            if not carcasses.has_access('create'):
                raise UserError(_('You cannot create carcass records. Ask the gate or carcass inspection team to '
                                  'create the carcasses of %s.', order.name))
            missing = ticked.filtered(lambda l: not l.template_name).product_id
            if missing:
                self.env['fp.quality.test.template']._fp_require_intake_template('carcass', missing)
            made = ticked.product_id - order._fp_meat_without_carcass()
            if made or not order.fp_can_create_carcass:
                raise UserError(_('The carcasses of %s were changed in the meantime. Close this window and try again.',
                                  order.name))
            for line in ticked:  # one by one: each takes the first vehicle that has no carcass yet
                carcasses |= carcasses.create(line._prepare_carcass_vals())
        if others:
            order.sudo().fp_no_carcass_product_ids |= others.product_id
            order.sudo().message_post(body=Markup('%s') % _(
                'No carcass inspection for %(meat)s: chosen by %(user)s.',
                meat=', '.join(others.product_id.mapped('display_name')), user=self.env.user.name))
        if carcasses:
            return order._fp_intake_action(_('Carcasses'), 'carcass.intake', carcasses)
        return order.action_fp_receive() if self.before_receipt else {'type': 'ir.actions.act_window_close'}


class PurchaseCarcassWizardLine(models.TransientModel):
    _name = 'purchase.carcass.wizard.line'
    _description = 'Meat of an Order That Needs a Carcass or Not'

    wizard_id = fields.Many2one('purchase.carcass.wizard', required=True, ondelete='cascade')
    product_id = fields.Many2one('product.product', string='Product', required=True, readonly=True)
    quantity = fields.Float(string='Ordered', digits='Product Unit', readonly=True)
    uom_id = fields.Many2one(related='product_id.uom_id', string='Unit')
    hot_weight = fields.Float(string='Carcass Weight (kg)', digits=(12, 2),
                              help='The weight the carcass starts with. It can be corrected on the carcass.')
    template_name = fields.Char(string='QC Template', compute='_compute_template_name', compute_sudo=True)
    create_carcass = fields.Boolean(string='Create Carcass', default=True)

    @api.depends('product_id')
    def _compute_template_name(self):
        for line in self:
            line.template_name = self.env['fp.quality.test.template']._fp_intake_template(
                'carcass', line.product_id).display_name or False

    def _prepare_carcass_vals(self):
        self.ensure_one()
        order, meat = self.wizard_id.purchase_id, self.product_id
        entry = order._fp_entry_without_carcass() if order.sudo().company_id.fp_gate_entry_enabled \
            else self.env['gate.entry']
        vals = {
            'purchase_id': order.id, 'partner_id': order.partner_id.id, 'company_id': order.company_id.id,
            'product_id': meat.id, 'gate_entry_id': entry.id, 'hot_weight': self.hot_weight,
        }
        if meat.fp_species:
            vals['species'] = meat.fp_species
        return vals
