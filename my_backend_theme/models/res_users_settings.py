from odoo import models


class ResUsersSettings(models.Model):
    _inherit = "res.users.settings"

    def write(self, vals):
        res = super().write(vals)
        # Odoo Enterprise adds ``color_scheme`` here and lets users change it
        # from their preferences; mirror that choice into our own field.
        if vals.get("color_scheme") and not self.env.context.get("mbt_no_scheme_sync"):
            self.user_id.sudo().with_context(mbt_no_scheme_sync=True).write(
                {"mbt_color_scheme": vals["color_scheme"]},
            )
        return res
