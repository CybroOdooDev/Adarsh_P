=================
My Backend Theme
=================

Settings-driven theme for the Odoo 20 backend (Community and Enterprise).

License: LGPL-3. Depends on ``web`` and ``mail``.

Status
======

This module is built in stages. **Stage 1 (skeleton and settings)** is done.

=====  ==================================================  =======
Stage  Content                                             Status
=====  ==================================================  =======
1      Settings, ``/my_theme/theme.css`` controller        Done
2      SCSS using the CSS variables, Google/local fonts    Planned
3      Branding: logo, favicon, brand name, login page     Planned
4      Dark mode with a per-user preference                Planned
5      Layouts: sidebar, icon bar, top menu                Planned
6      Home dashboard client action                        Planned
=====  ==================================================  =======

Configuration
=============

*Settings > Backend Theme* (administrators only, ``base.group_system``).

All values are stored as system parameters (``ir.config_parameter``):

=========================  ====================================  ==========
Setting                    Parameter                             Default
=========================  ====================================  ==========
Primary Colour             ``my_backend_theme.primary_color``    ``#2f5d8a``
Secondary Colour           ``my_backend_theme.secondary_color``  ``#e07a3f``
Font                       ``my_backend_theme.font_family``      System
Menu Layout                ``my_backend_theme.layout``           Top menu
Default Colour Scheme      ``my_backend_theme.color_scheme``     Light
=========================  ====================================  ==========

Colours must be ``#rrggbb``; anything else is refused on save.

Menu Layout and Default Colour Scheme are saved now but take effect in
stages 5 and 4.

Theme stylesheet
================

``GET /my_theme/theme.css`` returns the settings as CSS custom properties::

    :root {
      --mbt-primary: #2f5d8a;
      --mbt-secondary: #e07a3f;
      --mbt-font-family: system-ui, ...;
    }

The backend page (``web.webclient_bootstrap``) links it after the core
stylesheets. The route is public so the login page can use it later; it only
exposes colours and a font name. Values are re-validated when served, so a
bad value typed in *System Parameters* falls back to the default rather than
reaching the CSS. Responses carry an ``ETag`` with ``Cache-Control: no-cache``,
so browsers revalidate on each load and normally get a ``304``.

Tests
=====

::

    ./odoo-bin -c odoo.conf -d <test_db> -i my_backend_theme \
        --test-tags /my_backend_theme --stop-after-init
