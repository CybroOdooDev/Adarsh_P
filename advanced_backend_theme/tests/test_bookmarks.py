#############################################################################
#
#    Cybrosys Technologies Pvt. Ltd.
#
#    Copyright (C) 2026-TODAY Cybrosys Technologies(<https://www.cybrosys.com>)
#    Author: Cybrosys Techno Solutions (odoo@cybrosys.com)
#
#    You can modify it under the terms of the GNU LESSER
#    GENERAL PUBLIC LICENSE (LGPL v3), Version 3.
#
#    This program is distributed in the hope that it will be useful,
#    but WITHOUT ANY WARRANTY; without even the implied warranty of
#    MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#    GNU LESSER GENERAL PUBLIC LICENSE (LGPL v3) for more details.
#
#    You should have received a copy of the GNU LESSER GENERAL PUBLIC LICENSE
#    (LGPL v3) along with this program.
#    If not, see <https://www.gnu.org/licenses/>.
#
#############################################################################
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.advanced_backend_theme.models.bookmark import MAX_BOOKMARKS


@tagged("post_install", "-at_install")
class TestBookmarks(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.alice = new_test_user(cls.env, "mbt_alice", groups="base.group_user")
        cls.bob = new_test_user(cls.env, "mbt_bob", groups="base.group_user")
        cls.Bookmark = cls.env["mbt.bookmark"]

    def test_users_only_see_their_own(self):
        alice_bookmark = self.Bookmark.with_user(self.alice).create({"name": "Quotes", "url": "/odoo/sales"})
        self.assertEqual(alice_bookmark.user_id, self.alice)
        self.Bookmark.with_user(self.bob).create({"name": "Contacts", "url": "/odoo/contacts"})

        self.assertEqual(self.Bookmark.with_user(self.alice).search([]).mapped("name"), ["Quotes"])
        self.assertEqual(self.Bookmark.with_user(self.bob).search([]).mapped("name"), ["Contacts"])
        for operation in (
            lambda b: b.read(["name"]),
            lambda b: b.write({"name": "Mine now"}),
            lambda b: b.unlink(),
        ):
            with self.assertRaises(AccessError):
                operation(alice_bookmark.with_user(self.bob))
        # Nor can a bookmark be created for someone else.
        with self.assertRaises(AccessError):
            self.Bookmark.with_user(self.bob).create({"name": "X", "url": "/odoo", "user_id": self.alice.id})

    def test_cannot_be_given_away(self):
        bookmark = self.Bookmark.with_user(self.alice).create({"name": "Quotes", "url": "/odoo/sales"})
        with self.assertRaises((AccessError, ValidationError)):
            bookmark.with_user(self.alice).write({"user_id": self.bob.id})

    def test_only_pages_of_the_backend(self):
        Bookmark = self.Bookmark.with_user(self.alice)
        for url in ("/odoo", "/odoo/sales", "/odoo/action-123?view_type=list", "/odoo/contacts/7#tab"):
            with self.subTest(url=url):
                Bookmark.create({"name": "Ok", "url": url})
        for url in (
            "https://example.com/odoo", "//example.com/odoo", "/odoo//example.com", "javascript:alert(1)",
            "/web/login", "/odoofoo", "/odoo/sales list", "odoo/sales", "",
        ):
            with self.subTest(url=url), self.assertRaises(ValidationError):
                Bookmark.create({"name": "Bad", "url": url})

    def test_names_are_trimmed(self):
        bookmark = self.Bookmark.with_user(self.alice).create({"name": "  Quotes  ", "url": "/odoo/sales"})
        self.assertEqual(bookmark.name, "Quotes")
        bookmark.write({"name": "x" * 300})
        self.assertEqual(len(bookmark.name), 128)

    def test_limit(self):
        Bookmark = self.Bookmark.with_user(self.alice)
        Bookmark.create([{"name": f"Page {i}", "url": f"/odoo/action-{i}"} for i in range(MAX_BOOKMARKS)])
        with self.assertRaises(ValidationError):
            Bookmark.create({"name": "One more", "url": "/odoo"})

    def test_removed_with_the_user(self):
        bookmark = self.Bookmark.with_user(self.bob).create({"name": "Contacts", "url": "/odoo/contacts"})
        self.bob.unlink()
        self.assertFalse(bookmark.exists())
