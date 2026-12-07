from odoo.addons.my_backend_theme.models.theme import PARAM_PREFIX, SETTINGS


def reset_theme_settings(env):
    """Remove every saved theme setting, so the defaults apply whatever the
    database the tests run on has saved."""
    icp = env["ir.config_parameter"].sudo()
    for key in SETTINGS:
        icp.set_str(PARAM_PREFIX + key, None)
