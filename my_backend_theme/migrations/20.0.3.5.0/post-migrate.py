"""Layouts Cards and Contrast were replaced: Cards by Workspace (the same
floating frame, with more to it), Contrast by Classic."""

RENAMED = {"cards": "workspace", "contrast": "classic"}


def migrate(cr, version):
    for old, new in RENAMED.items():
        cr.execute(
            "UPDATE ir_config_parameter SET value = %s WHERE key = %s AND value = %s",
            (new, "my_backend_theme.theme_layout", old),
        )
