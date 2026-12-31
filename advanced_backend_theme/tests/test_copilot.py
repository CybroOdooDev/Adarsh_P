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
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

import anthropic
import httpx2

from odoo.exceptions import AccessError, UserError
from odoo.tests import HttpCase, new_test_user, tagged

from odoo.addons.advanced_backend_theme.models.copilot import (
    API_KEY_PARAM, FALLBACK_BETA, MbtCopilot, render_markdown,
)
from odoo.addons.advanced_backend_theme.models.copilot_tools import CopilotTools, ToolError
from odoo.addons.advanced_backend_theme.tests.common import reset_theme_settings


class Block(SimpleNamespace):
    """Stands in for the SDK's content blocks."""

    def to_dict(self):
        return dict(vars(self))


def text(value):
    return Block(type="text", text=value)


def tool_use(block_id, name, arguments):
    return Block(type="tool_use", id=block_id, name=name, input=arguments)


def reply(blocks, stop_reason="end_turn"):
    usage = SimpleNamespace(input_tokens=10, cache_read_input_tokens=0, output_tokens=5)
    return SimpleNamespace(content=blocks, stop_reason=stop_reason, model="claude-opus-5-5", usage=usage)


class FakeClient:
    """Answers with the scripted replies (or raises an exception given instead)."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.requests = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))
        self.models = SimpleNamespace(retrieve=lambda model: SimpleNamespace(display_name=f"Model {model}"))

    def _create(self, **request):
        # The transcript grows after the call: keep a copy as it was sent.
        self.requests.append({**request, "messages": list(request["messages"])})
        answer = self.replies.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


@contextmanager
def fake_claude(*replies):
    client = FakeClient(replies)
    with patch.object(MbtCopilot, "_client", lambda self, api_key=None: (anthropic, client)):
        yield client


@tagged("post_install", "-at_install")
class TestCopilot(HttpCase):

    def setUp(self):
        super().setUp()
        reset_theme_settings(self.env)
        self.icp = self.env["ir.config_parameter"].sudo()
        self.icp.set_str(API_KEY_PARAM, "sk-ant-test-1234")
        self.env["mbt.theme"].save_settings({"copilot": True})
        self.copilot = self.env["mbt.copilot"]
        self.partner = self.env["res.partner"].create({"name": "MBT Copilot Partner", "country_id": self.env.ref("base.be").id})

    # ---- Tools -------------------------------------------------------------

    def test_tools_run_with_the_users_rights(self):
        user = new_test_user(self.env, "mbt_copilot_user", groups="base.group_user")
        tools = CopilotTools(self.env(user=user))
        with self.assertRaises(ToolError):  # administrators only
            tools.run("search_records", {"model": "ir.cron", "domain": []})
        result = tools.run("search_records", {"model": "res.partner", "domain": [["id", "=", self.partner.id]]})
        self.assertIn("MBT Copilot Partner", result)
        self.assertNotIn('"ir.cron"', tools.run("find_models", {"query": "cron"}))

    def test_secrets_are_never_served(self):
        tools = CopilotTools(self.env)  # even to an administrator
        for model in ("ir.config_parameter", "res.users.apikeys", "mbt.copilot.chat"):
            with self.subTest(model=model), self.assertRaises(ToolError):
                tools.run("search_records", {"model": model, "domain": []})
        self.assertNotIn("ir.config_parameter", tools.run("find_models", {"query": "parameter"}))
        fields = tools.run("get_fields", {"model": "res.users"})
        self.assertNotIn('"password"', fields)
        with self.assertRaises(ToolError):
            tools.run("search_records", {"model": "res.users", "domain": [], "fields": ["password"]})
        with self.assertRaises(ToolError):  # nor guessed through a filter
            tools.run("search_records", {"model": "res.users", "domain": [["password", "like", "a"]]})
        with self.assertRaises(ToolError):  # pictures are not data
            tools.run("search_records", {"model": "res.partner", "domain": [], "fields": ["image_1920"]})

    def test_search_group_and_read(self):
        tools = CopilotTools(self.env)
        result = tools._tool_search_records("res.partner", [["id", "=", self.partner.id]], ["country_id"])
        self.assertEqual(result["total_matching"], 1)
        row = result["records"][0]
        self.assertEqual(row["url"], f"/odoo/res.partner/{self.partner.id}")
        self.assertEqual(row["country_id"]["name"], "Belgium")

        groups = tools._tool_count_and_group("res.partner", [["id", "=", self.partner.id]], ["country_id"])
        self.assertEqual(groups, [{"country_id": {"id": self.env.ref("base.be").id, "name": "Belgium"}, "count": 1}])

        record = tools._tool_read_record("res.partner", self.partner.id, ["name", "category_id"])
        self.assertEqual(record["name"], "MBT Copilot Partner")
        self.assertEqual(record["category_id"], {"count": 0, "first": []})

    def test_bad_input_is_reported_to_claude(self):
        tools = CopilotTools(self.env)
        for name, arguments in (
            ("search_records", {"model": "res.partner", "domain": "not a list"}),
            ("search_records", {"model": "res.partner", "domain": [["nope", "=", 1]]}),
            ("search_records", {"model": "res.partner", "domain": [], "order": "name; drop table"}),
            ("search_records", {"model": "no.such.model", "domain": []}),
            ("read_record", {"model": "res.partner", "id": 999999999}),
            ("search_records", {"model": "res.partner", "unexpected": 1, "domain": []}),
            ("drop_everything", {}),
        ):
            with self.subTest(name=name, arguments=arguments), self.assertRaises(ToolError):
                tools.run(name, arguments)

    # ---- Conversation ----------------------------------------------------------

    def test_answer_with_a_tool_call(self):
        partner = self.partner
        with fake_claude(
            reply([text("Let me look."), tool_use("t1", "search_records",
                                                    {"model": "res.partner", "domain": [["id", "=", partner.id]]})],
                  "tool_use"),
            reply([text(f"Found [{partner.name}](/odoo/res.partner/{partner.id}).")]),
        ) as claude:
            answer = self.copilot.send("Find the partner", {"model": "res.partner", "res_id": partner.id, "title": "x"})

        self.assertIn(f'<a href="/odoo/res.partner/{partner.id}">MBT Copilot Partner</a>', answer["html"])
        first, second = claude.requests
        self.assertEqual(first["model"], "claude-opus-5-5")
        self.assertEqual(first["fallbacks"], "default")
        self.assertEqual(first["betas"], [FALLBACK_BETA])
        self.assertEqual(first["cache_control"], {"type": "ephemeral"})
        question = first["messages"][0]["content"][0]["text"]
        self.assertIn('"record": "MBT Copilot Partner"', question)  # the page context
        self.assertTrue(question.endswith("Find the partner"))
        # Claude's turn goes back unchanged, then the tool result.
        self.assertEqual(second["messages"][1]["content"][1]["type"], "tool_use")
        result = second["messages"][2]["content"][0]
        self.assertEqual((result["tool_use_id"], result["is_error"]), ("t1", False))
        self.assertIn("MBT Copilot Partner", result["content"])

        state = self.copilot.get_state()
        self.assertEqual([m["role"] for m in state["messages"]], ["user", "assistant"])
        # The next question carries the whole conversation.
        with fake_claude(reply([text("Yes.")])) as claude:
            self.copilot.send("And?")
        self.assertEqual(len(claude.requests[0]["messages"]), 5)

        self.copilot.reset()
        self.assertEqual(self.copilot.get_state()["messages"], [])

    def test_failed_tool_and_failed_request(self):
        with fake_claude(
            reply([tool_use("t1", "search_records", {"model": "ir.config_parameter", "domain": []})], "tool_use"),
            reply([text("I cannot see that.")]),
        ) as claude:
            self.copilot.send("Show the API key")
        result = claude.requests[1]["messages"][2]["content"][0]
        self.assertTrue(result["is_error"])

        connection_error = anthropic.APIConnectionError(request=httpx2.Request("POST", "https://api.anthropic.com"))
        with fake_claude(connection_error), self.assertRaisesRegex(UserError, "could not reach"):
            self.copilot.send("Hello")
        # Not saved: the failed question can be asked again.
        self.assertEqual(len(self.copilot.get_state()["messages"]), 2)

    def test_refusal_and_other_models(self):
        self.env["mbt.theme"].save_settings({"copilot_model": "claude-haiku-5-5"})
        with fake_claude(reply([], "refusal")) as claude:
            answer = self.copilot.send("Something")
        self.assertIn("declined", answer["html"])
        self.assertNotIn("fallbacks", claude.requests[0])  # Haiku has no server-side fallback
        self.assertEqual(claude.requests[0]["model"], "claude-haiku-5-5")

    # ---- Configuration -----------------------------------------------------------

    def test_switch_key_and_access(self):
        self.env["mbt.theme"].save_settings({"copilot": False})
        with self.assertRaisesRegex(UserError, "turned off"):
            self.copilot.get_state()
        self.env["mbt.theme"].save_settings({"copilot": True}, copilot_api_key="")
        self.assertFalse(self.icp.get_str(API_KEY_PARAM))
        with patch.dict("os.environ", {}, clear=True):
            self.assertFalse(self.copilot.get_state()["configured"])
            with self.assertRaisesRegex(UserError, "no Claude API key"):
                self.copilot.send("Hello")

        result = self.env["mbt.theme"].save_settings({}, copilot_api_key=" sk-ant-new-9876 ")
        self.assertEqual(self.icp.get_str(API_KEY_PARAM), "sk-ant-new-9876")
        # The key never reaches the browser, only its end.
        self.assertEqual(result["copilot"]["key_hint"], "…9876")
        self.assertNotIn("sk-ant", str(self.env["mbt.theme"].get_settings()))
        self.authenticate("admin", "admin")
        self.assertNotIn("sk-ant", self.url_open("/odoo").text)

        user = new_test_user(self.env, "mbt_copilot_user2", groups="base.group_user")
        with self.assertRaises(AccessError):
            self.env["mbt.copilot"].with_user(user).test_connection()
        with fake_claude():
            self.assertEqual(self.copilot.test_connection(None, "claude-sonnet-5-5"), {"model": "Model claude-sonnet-5-5"})

    def test_conversations_are_private(self):
        with fake_claude(reply([text("Hi.")])):
            self.copilot.send("Hello")
        user = new_test_user(self.env, "mbt_copilot_user3", groups="base.group_user")
        self.assertFalse(self.env["mbt.copilot.chat"].with_user(user).search([]))
        self.assertEqual(self.env["mbt.copilot"].with_user(user).get_state()["messages"], [])

    # ---- Answers as HTML ---------------------------------------------------------

    def test_render_markdown(self):
        html = str(render_markdown(
            "**Total**: 3 <script>alert(1)</script>\n\n"
            "- [Mine](/odoo/res.partner/7)\n- [Evil](https://evil.example/?q=data)\n"
            "- [JS](javascript:alert(1))\n\n"
            "| Name | Amount |\n|---|---|\n| A | 1 |\n\n"
            "```\n<b>code</b>\n```"
        ))
        self.assertIn("<strong>Total</strong>", html)
        self.assertNotIn("<script", html)
        self.assertIn('<a href="/odoo/res.partner/7">Mine</a>', html)
        self.assertIn("<li>Evil</li>", html)  # other links stay plain text
        self.assertNotIn("javascript:", html)
        self.assertIn("<th>Name</th>", html)
        self.assertIn("<td>1</td>", html)
        self.assertIn("&lt;b&gt;code&lt;/b&gt;", html)

    # ---- Panel -----------------------------------------------------------------------

    def test_panel(self):
        with fake_claude(reply([text(f"It is [{self.partner.name}](/odoo/res.partner/{self.partner.id}).")])):
            self.start_tour("/odoo", "advanced_backend_theme_copilot_tour", login="admin")
