======================
Advanced Backend Theme
======================

A settings-driven theme for the Odoo 20 backend, for Community and Enterprise.
It covers colours, fonts, screen layouts, menu layouts, dark mode, branding,
a styled login page and a personal home dashboard.

License: LGPL-3. Depends on ``web`` and ``mail``.

Features
========

* **Colours.** A primary and a secondary colour, or one of 16 presets
  (Harbour, Cobalt, Lagoon, Forest, Jade, Olive, Plum, Amethyst, Mulberry,
  Ruby, Cherry, Terracotta, Saffron, Slate, Graphite, Midnight). They are
  applied to the top bar, the app rail, buttons, links, form controls, tabs,
  badges, the search bar and the settings menu. Text on coloured surfaces
  turns black or white automatically, for contrast.
* **Fonts.** Choose the system font, a font shipped with Odoo (Roboto, Open
  Sans, Lato, Montserrat, Raleway), one of 14 Google fonts (Inter, Poppins,
  Nunito, Manrope, Plus Jakarta Sans, DM Sans, Outfit, Figtree, Work Sans,
  IBM Plex Sans, Noto Sans, Rubik, Karla, Jost) or any other Google font by
  name. There are five text sizes.
* **Screen layouts.** How each screen is framed (they change the look, not the
  row height):

  * *Classic*: Odoo's own frame, in the theme colours.
  * *Workspace*: the top bar and each screen float on a canvas tinted with
    the primary colour; the screen header is its own card, and list rows,
    kanban cards and form sheets are rounded tiles.
  * *Banner*: a band of the primary colour behind each screen header, with
    the content overlapping it as a card.
  * *Aurora*: a soft gradient of the two theme colours behind frosted-glass
    panels. Where the browser cannot blur, or the user asked for reduced
    transparency, the panels are opaque.
  * *Studio*: a page-coloured top bar with a primary-colour accent, a large
    title with the breadcrumbs above it, the search on its own row, and thin
    lines instead of boxes.

* **Menu layouts.**

  * *Top menu*: Odoo's own layout.
  * *Sidebar*: a rail with app names that also lists the current app's menus.
  * *Icon bar*: a narrow rail with app icons only.
  * *Icon bar and panel*: the icon rail, with the current app's menus in a
    panel beside it.
  * *Apps bar*: the apps in a bar above the top bar.

  The rail hides on small screens and in fullscreen actions.
* **Styles.** The top bar (*Solid*, *Light* or *Glass*), tabs (*Default*,
  *Underline*, *Pills*, *Segmented*), buttons (*Default*, *Rounded*, *Pill*,
  *Square*, *Soft*), fields (*Underline*, *Filled*, *Outlined*), checkboxes
  (*Square*, *Round*), the animation of pop-ups (*Fade*, *Zoom*, *Slide up*,
  *Slide in* or none) and the chatter position (automatic, beside or below
  the form).
* **Productivity.** Switches for:

  * *Search in lines*: a search box above order lines and other lists inside
    a form, from 5 lines.
  * *Record preview*: an eye button on list rows opens the record in a
    pop-up, to check or edit it without leaving the list.
  * *Print preview*: PDF reports open in a preview with Print and Download
    buttons.
  * *Bookmarks*: each user pins the pages they use most and opens them from
    the top bar.
  * *Language menu*: change the interface language from the top bar, when
    several languages are installed.
* **Dark mode.** Each user picks *Company default*, *Light*, *Dark* or
  *Follow the device* in their preferences. A moon/sun button in the top bar
  switches between light and dark. The choice is applied when the page loads,
  so there is no flash of the wrong colours. In dark mode the theme colour is
  lightened for text and links and kept deeper behind button text, so both
  stay readable; an optional *Dark primary colour* replaces it.
* **Branding.** Per company: a brand name (browser tab, rail, login page), a
  backend logo, a favicon and a login picture. Switches hide "Powered by
  Odoo", the "Manage Databases" link, the Help link, "My Subscription" and
  upgrade prompts.
* **Login page.** A centred card, a split screen with the picture, a frosted
  card over the picture, a side panel or a minimal page, in light, dark or
  follow-the-device colours.
* **Installed app (PWA).** When Odoo is installed as an app on a phone or
  desktop, its title bar, splash screen and the mobile browser toolbar take
  the top bar colour (switch *Installed app*, on by default). Each company can
  upload an app icon (PNG, JPEG or WebP, square, at least 192 × 192), served
  as 192, 512 and 180 px (iPhone and iPad) PNGs. The app is named after the
  brand name, unless *Web App Name* is set in the general settings.
* **Customer portal and Point of Sale.** Two switches, off by default, give
  portal pages (without the Website app) and the Point of Sale the theme
  colours. The Point of Sale gets its stylesheet inside the page, so it keeps
  the colours offline.
* **AI copilot (Claude).** Off by default. A chat panel, opened from the top
  bar, that answers questions about the business data: "my overdue
  activities", "top customers this year", "summarise this quotation". It
  knows the page and record that is open, and links records in its answers.

  * It only *reads*: its tools search, count, group and read records, with
    the asking user's own access rights and record rules. It cannot create,
    change or delete anything.
  * Some data is never given to it, even for administrators: system
    parameters (the API key among them), API keys, login logs, devices, other
    people's copilot chats, passwords, tokens, signatures and pictures.
  * The administrator chooses the model (Claude Opus 5.5 by default, Sonnet
    5.5 or Haiku 5.5) and enters an Anthropic API key in the drawer
    (*Features > AI copilot*); *Test* checks the key without spending tokens.
    The key is stored as the system parameter
    ``advanced_backend_theme.copilot_api_key`` and never sent to the browser.
    Without it, the server's ``ANTHROPIC_API_KEY`` environment variable is
    used.
  * Each user has one conversation (``mbt.copilot.chat``), visible only to
    them, until they start a new chat.
  * Needs the ``anthropic`` Python package on the server
    (``pip install anthropic``). The rest of the theme works without it.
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

=========================  =============================================  ===================
Setting                    Parameter                                      Default
=========================  =============================================  ===================
Primary Colour             ``advanced_backend_theme.primary_color``       ``#2f5d8a``
Secondary Colour           ``advanced_backend_theme.secondary_color``     ``#e07a3f``
Font                       ``advanced_backend_theme.font_family``         System default
Text Size                  ``advanced_backend_theme.font_size``           Medium
Screen Layout              ``advanced_backend_theme.theme_layout``        Classic
Menu Layout                ``advanced_backend_theme.layout``              Top menu
Default Colour Scheme      ``advanced_backend_theme.color_scheme``        Light
Login Page Style           ``advanced_backend_theme.login_style``         Centred card
Login Page Colours         ``advanced_backend_theme.login_color_scheme``  Light
Installed App Colours      ``advanced_backend_theme.pwa_colors``          On
Portal Colours             ``advanced_backend_theme.portal_colors``       Off
Point of Sale Colours      ``advanced_backend_theme.pos_colors``          Off
AI Copilot                 ``advanced_backend_theme.copilot``             Off
AI Copilot Model           ``advanced_backend_theme.copilot_model``       ``claude-opus-5-5``
=========================  =============================================  ===================

Brand name, logo, favicon, login picture and app icon are fields on the company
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
    (``advanced_backend_theme.assets_web_dark``) from Odoo's ``*.dark.scss`` files
    and its own dark palette.
  * *Follow the device:* the device's preference is passed to the server in a
    cookie (``mbt_os_scheme``).
* **Layouts.** ``mbt_theme_layout_*`` and ``mbt_layout_*`` classes on
  ``<body>`` select the screen and menu layouts. The rail is an OWL component
  in the ``main_components`` registry. No core component is patched.
  Version 20.0.3.5.0 replaced the *Cards* and *Contrast* screen layouts,
  which were too close to Odoo's own: on upgrade, *Cards* becomes
  *Workspace* and *Contrast* becomes *Classic*.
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
* With the Website app installed, the portal switch does nothing: portal
  pages use the website's theme (edit it in the website editor).
* Apps installed from a single Odoo app's "Install" shortcut (scoped apps)
  keep Odoo's colours and icons.
* The Point of Sale picks up a colour change when it reloads.
* AI copilot: questions, the page context and the records Claude looks up
  are sent to Anthropic, and every question is billed to the API key (the
  conversation is sent again with each question; prompt caching makes the
  repeated part cheaper). Answers can be wrong. While Claude answers, the
  request keeps a database transaction open (up to a few minutes for
  questions that need many look-ups). Requests use Anthropic's beta
  server-side fallback: if Opus or Sonnet declines a request, another Claude
  model answers it.

Installation
============

1. Put ``advanced_backend_theme`` in a folder on the addons path.
2. Install it, from *Apps* or from the command line::

       tools/dev.sh install <db>

3. Optional, for the AI copilot only: install the ``anthropic`` package in
   the Python that runs Odoo::

       tools/dev.sh copilot-deps

4. Open *Settings > Backend Theme*, or the palette button (*Theme Settings*)
   in the top bar.

After changing the module's files, run ``tools/dev.sh update <db>`` and
restart the server.

Development
===========

``tools/dev.sh`` runs everything with one command. It finds ``odoo-bin``,
the virtualenv's Python and ``odoo.conf`` from its own place
(``<odoo>/custom_addons/advanced_backend_theme/tools``); set ``ODOO_DIR``,
``ODOO_PYTHON``, ``ODOO_CONF`` or ``ODOO_ENTERPRISE`` when yours are
elsewhere. Tests use ports 8071 and 8073, so a running server on 8069 can
stay up.

===================================  ============================================
Command                              What it does
===================================  ============================================
``tools/dev.sh install <db>``        installs the module
``tools/dev.sh update <db>``         upgrades it
``tools/dev.sh test <db>``           upgrades it and runs all its tests
``tools/dev.sh test <db> <tags>``    runs some, e.g. ``/advanced_backend_theme:TestUi``
``tools/dev.sh shots <db>``          screenshots of every layout, light and dark
``tools/dev.sh copilot-deps``        installs ``anthropic`` for the AI copilot
===================================  ============================================

Put ``--ee`` before the command to run on Odoo Enterprise (its addons are
expected in ``<odoo>/enterprise-20.0``). Use a test database: tests and
screenshots change the theme settings.

Browser tests are skipped by Odoo when Chrome does not start in time;
``dev.sh`` runs those again, up to three times.

Tests
-----

The tests cover:

* settings: storage, presets, validation and admin-only access;
* the stylesheet: values, fonts, contrast, dark accents, invalid values and
  ``ETag``;
* branding: picture types, the image route, the login and backend pages;
* dark mode: the preference, page load, follow-the-device and Enterprise
  sync;
* dashboard access rights, the apps, the copilot's tools and access rules.

Browser tours (``test_ui``) run the sidebar, the dashboard, the dark toggle,
the theme drawer, record preview, line search and the top bar menus. They need Chrome and the ``websocket-client``
Python package.

Screenshots
-----------

``tools/dev.sh shots <db>`` takes 40 pictures: each of the five screen
layouts, in light and dark, on a list and a form, each with a top bar menu
open as well. They are written to ``/tmp/odoo_tests/<db>/screenshots``
(or the ``screenshots`` folder of ``odoo.conf``), named
``mbt_<layout>_<light|dark>_<list|form>[_menu]_*.png``. Moving things
(the cursor, animations, onboarding pointers) are hidden, so two runs give
the same pictures: compare them before and after a style change. These
tests are tagged ``mbt_screenshots`` and are not part of the normal run.

Where the styles are
--------------------

=============================================  ====================================
File                                           Contents
=============================================  ====================================
``static/src/scss/theme.scss``                 theme colours and fonts on Odoo
``static/src/scss/layouts/frame.scss``         top bar styles, rail, apps bar
``static/src/scss/layouts/floating.scss``      what the styled layouts share
``static/src/scss/layouts/<layout>.scss``      Workspace, Banner, Aurora, Studio
``static/src/scss/style.scss``                 tab, button, field, checkbox styles
``static/src/scss/login.scss``                 the login page
``static/src/webclient/<feature>/``            each OWL component with its styles
=============================================  ====================================
