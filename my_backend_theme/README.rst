================
My Backend Theme
================

A settings-driven theme for the Odoo 20 backend, for Community and Enterprise.
It covers colours, fonts, three menu layouts, dark mode, branding, a styled
login page and a personal home dashboard.

License: LGPL-3. Depends on ``web`` and ``mail``.

Features
========

* **Colours.** A primary and a secondary colour, or one of five presets
  (Harbour, Forest, Plum, Graphite, Terracotta). They are applied to the top
  bar, the app rail, buttons, links, form controls, tabs, badges, the search
  bar and the settings menu. Text on coloured surfaces turns black or white
  automatically, for contrast.
* **Fonts.** Choose the system font, a font shipped with Odoo (Roboto, Open
  Sans, Lato, Montserrat, Raleway), or a Google font (Inter, Poppins, Nunito).
  There are three text sizes.
* **Menu layouts.**

  * *Top menu*: Odoo's own layout.
  * *Sidebar*: a rail with app names that also lists the current app's menus.
  * *Icon bar*: a narrow rail with app icons only.

  The rail hides on small screens and in fullscreen actions.
* **Dark mode.** Each user picks *Company default*, *Light*, *Dark* or
  *Follow the device* in their preferences. A moon/sun button in the top bar
  switches between light and dark. The choice is applied when the page loads,
  so there is no flash of the wrong colours.
* **Branding.** Per company: a brand name (browser tab, rail, login page), a
  backend logo, a favicon and a login picture.
* **Login page.** A centred card or a split screen with the picture, in light,
  dark or follow-the-device colours.
* **Home dashboard.** An app opened by default, showing the current user's:

  * overdue activities and tasks, and those due today;
  * confirmed sales this month;
  * unpaid and past-due invoices;
  * customer payments registered this month.

  Click any line to open the matching records.

Configuration
=============

Open *Settings > Backend Theme*. It is for administrators only
(``base.group_system``).

The global settings are stored as system parameters (``ir.config_parameter``):

=========================  ==========================================  ===============
Setting                    Parameter                                   Default
=========================  ==========================================  ===============
Primary Colour             ``my_backend_theme.primary_color``          ``#2f5d8a``
Secondary Colour           ``my_backend_theme.secondary_color``        ``#e07a3f``
Font                       ``my_backend_theme.font_family``            System default
Text Size                  ``my_backend_theme.font_size``              Medium
Menu Layout                ``my_backend_theme.layout``                 Top menu
Default Colour Scheme      ``my_backend_theme.color_scheme``           Light
Login Page Style           ``my_backend_theme.login_style``            Centred card
Login Page Colours         ``my_backend_theme.login_color_scheme``     Light
=========================  ==========================================  ===============

Brand name, logo, favicon and login picture are fields on the company
(``res.company``). The per-user colour scheme is ``res.users.mbt_color_scheme``,
and users can change their own.

Colours must be ``#rrggbb``. Pictures must be PNG, JPEG, GIF, WebP or ICO;
SVG is refused because it can carry scripts.

How it works
============

* ``GET /my_theme/theme.css`` turns the settings into CSS custom properties
  (``--mbt-primary``, ``--mbt-on-primary``, ``--mbt-font-family``, ...). The
  module's SCSS uses only these variables, so saving the settings needs no
  asset rebuild. Values are re-validated when served, so a bad value typed
  in *System Parameters* falls back to the default. Responses carry an
  ``ETag``, so browsers usually get a ``304``.
* ``GET /my_theme/image/<company>/<field>`` serves the branding pictures. It
  is public, because the login page shows them, and it only serves the
  module's own three fields.
* **Dark mode** uses Odoo's own mechanism: ``ir.http.color_scheme()`` chooses
  the dark stylesheet and ``<html data-theme>``.

  * *Enterprise:* the module uses Enterprise's complete dark stylesheet and
    keeps the user's choice in step with Enterprise's own setting, both ways.
  * *Community:* Community ships no dark stylesheet, so the module builds one
    (``my_backend_theme.assets_web_dark``) from Odoo's ``*.dark.scss`` files
    and its own dark palette.
  * *Follow the device:* the device's preference is passed to the server in a
    cookie (``mbt_os_scheme``).
* **Layouts.** A ``mbt_layout_*`` class on ``<body>`` selects the layout. The
  rail is an OWL component in the ``main_components`` registry. No core
  component is patched.
* **Dashboard.** ``res.users.mbt_get_dashboard_data`` runs with the caller's
  own rights. A card appears only when the user can read its model and the
  app is installed (Sales, Invoicing, Project). Record rules apply to every
  count, and amounts are in the current company's currency.

Limitations
===========

* Some colours are compiled into Odoo's stylesheets from its brand colour
  (for example a few widgets and the Enterprise home menu). Only the most
  visible ones are overridden.
* With the Website app installed, the login page keeps the website's header
  and look. The module adds the logo, brand name and colours inside the
  login form only.
* Google fonts are loaded from ``fonts.googleapis.com``, so the browser
  contacts Google. Choose a local font if that is not wanted.
* Dashboard: "Payments" are inbound payments created by the user, and
  "today" for task deadlines uses the server's UTC day.
* Not included: an AI assistant, chatter position, record preview,
  bookmarks, a language switcher and PWA settings.

Tests
=====

::

    ./odoo-bin -c odoo.conf -d <test_db> -i my_backend_theme \
        --test-tags /my_backend_theme --stop-after-init

The tests cover:

* settings: storage, presets, validation and admin-only access;
* the stylesheet: values, fonts, contrast, dark accents, invalid values and
  ``ETag``;
* branding: picture types, the image route, the login and backend pages;
* dark mode: the preference, page load, follow-the-device and Enterprise
  sync;
* dashboard access rights.

One browser tour (``test_ui``) runs the sidebar, the dashboard and the dark
toggle. It needs the ``websocket-client`` Python package and Chrome, and Odoo
skips it otherwise.
