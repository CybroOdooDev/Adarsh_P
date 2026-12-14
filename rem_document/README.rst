.. |license| image:: https://img.shields.io/badge/license-LGPL--3-blue.svg
    :target: http://www.gnu.org/licenses/lgpl-3.0-standalone.html
    :alt: License: LGPL-3

.. |odoo| image:: https://img.shields.io/badge/Odoo-20.0-875A7B.svg
    :target: https://www.odoo.com
    :alt: Odoo 20.0

.. |maintainer| image:: https://img.shields.io/badge/maintainer-Cybrosys-875A7B.svg
    :target: https://cybrosys.com
    :alt: Maintainer: Cybrosys Techno Solutions

|license| |odoo| |maintainer|

Real Estate - Document & Compliance Vault
=========================================

Enterprise document management and compliance enforcement vault tailored for real estate operations.
Attach typed documents (Title Deeds, Passports, National IDs, Tenancy Contracts, Permits, NOCs, Completion Certificates)
to properties and partners with automated expiry tracking and workflow gates.

Key Features
------------

* Attach typed documents to properties, units, buildings, communities, and partners.
* Automated expiry tracking with dynamic lifecycle states (Valid, Expiring Soon, Expired, No Expiry).
* Configurable reminder thresholds and automated daily cron jobs with activity scheduling.
* Document requirement gates (blocking errors or warning chatter notes) per workflow step.
* Reusable document mixin with integrated smart buttons and compliance checking.

Installation
------------

No external dependencies. Ensure the core dependency ``rem_base`` is installed.

Configuration
-------------

1. Go to Real Estate -> Configuration -> Document Types to define document types, categories, and reminder days.
2. Go to Real Estate -> Configuration -> Document Requirements to set mandatory document rules for workflow actions.
3. Access documents directly from property records, units, or via Real Estate -> Documents.

Company
-------
* `Cybrosys Techno Solutions <https://cybrosys.com/>`__

License
-------
Lesser General Public License, Version 3 (LGPL v3).
(http://www.gnu.org/licenses/lgpl-3.0-standalone.html)

Contacts
--------
* Mail Contact : odoo@cybrosys.com
* Website : https://cybrosys.com

Maintainer
==========
.. image:: https://cybrosys.com/images/logo.png
   :target: https://cybrosys.com

This module is maintained by Cybrosys Technologies.

For support and more information, please visit `Our Website <https://cybrosys.com/>`__
