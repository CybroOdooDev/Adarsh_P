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
"""Read-only tools of the AI copilot.

Every tool runs with the environment of the user who asks (never sudo), so
Odoo's access rights and record rules decide what Claude can see. Secrets
are kept out on top of that: some models and fields are never served, even
to administrators.
"""
import json
import re

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.fields import Domain
from odoo.models import BaseModel

# Models never served: secrets, logs and the copilot's own transcripts.
BLOCKED_MODELS = {
    "ir.config_parameter",
    "res.users.apikeys",
    "res.users.apikeys.description",
    "res.users.identitycheck",
    "res.users.log",
    "res.device",
    "res.device.log",
    "auth_totp.device",
    "ir.logging",
    "bus.bus",
    "mbt.copilot.chat",
}
# Field names that may hold secrets.
BLOCKED_FIELD_RE = re.compile(r"pass(word|wd)|secret|token|api_?key|totp|signature|\bpin\b", re.IGNORECASE)
BLOCKED_FIELD_TYPES = {"binary", "image"}

MAX_LIMIT = 50
MAX_RESULT_CHARS = 30000
MAX_X2MANY_NAMES = 10


class ToolError(Exception):
    """A problem to report back to Claude, which can then try again."""


TOOLS = [
    {
        "name": "find_models",
        "description": (
            "Find Odoo models (record types) by name, e.g. 'invoice', 'customer', 'task'. "
            "Call this first whenever you do not already know the technical model name "
            "(like 'account.move' or 'res.partner') for what the user asks about. "
            "Only models the user may read are returned."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Words to look for in the model's name or technical name."},
            },
            "required": ["query"],
        },
    },
    {
        "name": "get_fields",
        "description": (
            "List the fields of a model: technical name, label, type, related model and "
            "selection values. Call this before searching or grouping on fields you have "
            "not seen yet, so domains and field names are right."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "model": {"type": "string", "description": "Technical model name, e.g. 'sale.order'."},
                "query": {"type": "string", "description": "Optional words to filter fields by name or label."},
            },
            "required": ["model"],
        },
    },
    {
        "name": "search_records",
        "description": (
            "Search records of a model with an Odoo domain and read some of their fields. "
            "Use it to list or look up records, e.g. a customer's open quotations. "
            "Each record comes with its URL in the web client."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "model": {"type": "string", "description": "Technical model name."},
                "domain": {
                    "type": "array",
                    "description": "Odoo domain, e.g. [[\"state\", \"=\", \"sale\"], [\"amount_total\", \">\", 1000]]. Empty for all records.",
                    "items": {},
                },
                "fields": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Fields to read. display_name is always included.",
                },
                "order": {"type": "string", "description": "Sort order, e.g. 'amount_total desc'."},
                "limit": {"type": "integer", "description": f"At most {MAX_LIMIT}. Default 20."},
            },
            "required": ["model", "domain"],
        },
    },
    {
        "name": "count_and_group",
        "description": (
            "Count records and total numeric fields, optionally grouped. Use it for questions "
            "like 'how many', 'how much in total', 'per customer' or 'per month', instead of "
            "reading many records."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "model": {"type": "string", "description": "Technical model name."},
                "domain": {"type": "array", "description": "Odoo domain. Empty for all records.", "items": {}},
                "groupby": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Fields to group by; dates may take ':day', ':week', ':month', ':quarter' or ':year'. Empty for one total.",
                },
                "aggregates": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "e.g. ['amount_total:sum', 'id:count_distinct']. The record count is always given.",
                },
                "order": {"type": "string", "description": "e.g. 'amount_total:sum desc'."},
                "limit": {"type": "integer", "description": f"At most {MAX_LIMIT} groups. Default 20."},
            },
            "required": ["model", "domain"],
        },
    },
    {
        "name": "read_record",
        "description": (
            "Read one record in detail: its fields and, for lists of linked records, the "
            "first names. Use it for the record the user has open, or one found by a search."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "model": {"type": "string", "description": "Technical model name."},
                "id": {"type": "integer", "description": "Record id."},
                "fields": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Fields to read. Empty: the main stored fields.",
                },
            },
            "required": ["model", "id"],
        },
    },
]


def record_url(model, res_id):
    return f"/odoo/{model}/{res_id}"


class CopilotTools:
    """Runs the tools above for ``env`` (the user who asks)."""

    def __init__(self, env):
        self.env = env

    def run(self, name, arguments):
        """The tool's result as JSON text; raise ToolError for Claude to see."""
        method = getattr(self, f"_tool_{name}", None)
        if method is None or not isinstance(arguments, dict):
            raise ToolError(f"Unknown tool: {name}")
        try:
            result = method(**arguments)
        except TypeError as e:
            raise ToolError(f"Wrong arguments for {name}: {e}") from e
        except AccessError as e:
            raise ToolError(f"The user is not allowed to see this: {e}") from e
        except (UserError, ValidationError, ValueError, KeyError) as e:
            raise ToolError(str(e)) from e
        text = json.dumps(result, default=str, ensure_ascii=False)
        if len(text) > MAX_RESULT_CHARS:
            text = text[:MAX_RESULT_CHARS] + " ... [truncated: ask for fewer records or fields]"
        return text

    # ---- Checks ------------------------------------------------------------

    def _model(self, model):
        if not isinstance(model, str) or model in BLOCKED_MODELS or model not in self.env:
            raise ToolError(f"No such model: {model}")
        records = self.env[model]
        if records._abstract or records._transient or not records.has_access("read"):
            raise ToolError(f"The user cannot read {model}.")
        return records

    def _allowed_fields(self, records):
        """Fields the user may read, minus secrets and pictures."""
        fields = records.fields_get(attributes=["string", "type", "relation", "selection", "store"])
        return {
            name: info for name, info in fields.items()
            if info["type"] not in BLOCKED_FIELD_TYPES and not BLOCKED_FIELD_RE.search(name)
        }

    def _check_fields(self, records, names):
        allowed = self._allowed_fields(records)
        names = [name for name in (names or []) if isinstance(name, str)]
        unknown = [name for name in names if name.split(":")[0].split(".")[0] not in allowed and name != "id"]
        if unknown:
            raise ToolError(f"Unknown or unavailable fields on {records._name}: {', '.join(unknown)}")
        return names, allowed

    def _domain(self, records, domain):
        if not isinstance(domain, list):
            raise ToolError("The domain must be a list.")
        try:
            parsed = Domain(domain)
            parsed.validate(records)
        except (ValueError, TypeError) as e:
            raise ToolError(f"Invalid domain: {e}") from e
        # No filtering on secret fields either (it would reveal them bit by bit).
        allowed = self._allowed_fields(records)
        for condition in parsed.iter_conditions():
            if condition.field_expr.split(".")[0] not in allowed and condition.field_expr != "id":
                raise ToolError(f"Cannot filter on {condition.field_expr}.")
        return parsed

    @staticmethod
    def _limit(limit):
        try:
            return max(1, min(int(limit or 20), MAX_LIMIT))
        except (TypeError, ValueError):
            return 20

    # ---- Tools -------------------------------------------------------------

    def _tool_find_models(self, query):
        words = (query or "").strip()
        Model = self.env["ir.model"].sudo()  # names only; access checked below
        candidates = Model.search(
            ["|", ("name", "ilike", words), ("model", "ilike", words), ("transient", "=", False)],
            limit=60,
        )
        found = []
        for ir_model in candidates:
            name = ir_model.model
            if name in BLOCKED_MODELS or name not in self.env:
                continue
            records = self.env[name]
            if records._abstract or not records.has_access("read"):
                continue
            found.append({"model": name, "name": ir_model.name})
            if len(found) == 20:
                break
        return found or f"No readable model matches {words!r}. Try another word."

    def _tool_get_fields(self, model, query=None):
        records = self._model(model)
        fields = self._allowed_fields(records)
        if query:
            words = query.lower().split()
            fields = {
                name: info for name, info in fields.items()
                if any(word in name.lower() or word in (info.get("string") or "").lower() for word in words)
            }
        result = []
        for name, info in sorted(fields.items()):
            entry = {"name": name, "label": info.get("string"), "type": info["type"]}
            if info.get("relation"):
                entry["model"] = info["relation"]
            if info.get("selection"):
                entry["values"] = [key for key, _label in info["selection"]]
            if not info.get("store"):
                entry["not_stored"] = True  # cannot be grouped on or sorted by
            result.append(entry)
        return result[:120]

    def _tool_search_records(self, model, domain, fields=None, order=None, limit=None):
        records = self._model(model)
        domain = self._domain(records, domain)
        names, allowed = self._check_fields(records, fields)
        names = list(dict.fromkeys(["display_name", *names]))
        if order and not re.fullmatch(r"[\w.]+( (asc|desc))?(, *[\w.]+( (asc|desc))?)*", order, re.IGNORECASE):
            raise ToolError(f"Invalid order: {order}")
        found = records.search(domain, order=order or None, limit=self._limit(limit))
        total = records.search_count(domain)
        rows = []
        for values in found.read(names):
            row = self._format_values(values, allowed)
            row["url"] = record_url(model, values["id"])
            rows.append(row)
        return {"total_matching": total, "records": rows}

    def _tool_count_and_group(self, model, domain, groupby=None, aggregates=None, order=None, limit=None):
        records = self._model(model)
        domain = self._domain(records, domain)
        groupby, allowed = self._check_fields(records, groupby)
        aggregates, _allowed = self._check_fields(records, [a for a in aggregates or [] if a != "__count"])
        aggregates = ["__count", *aggregates]
        # _read_group (not read_group) keeps linked records, for their names.
        # It checks access rights and record rules the same way.
        groups = records._read_group(domain, groupby, aggregates, limit=self._limit(limit), order=order or None)
        rows = []
        for group in groups:
            row = {}
            for key, value in zip([*groupby, *aggregates], group):
                if isinstance(value, BaseModel):
                    value = self._record_names(value)
                row["count" if key == "__count" else key] = value
            rows.append(row)
        return rows

    @staticmethod
    def _record_names(records):
        """{id, name} of one record, a list of them for several, None for none."""
        def describe(record):
            try:
                return {"id": record.id, "name": record.display_name}
            except AccessError:
                return {"id": record.id}
        if not records:
            return None
        if len(records) == 1:
            return describe(records)
        return [describe(record) for record in records[:MAX_X2MANY_NAMES]]

    def _tool_read_record(self, model, id, fields=None):  # noqa: A002 (the tool's argument name)
        records = self._model(model)
        record = records.browse(int(id)).exists()
        if not record:
            raise ToolError(f"No {model} record with id {id}.")
        record.check_access("read")
        names, allowed = self._check_fields(records, fields)
        if not names:
            names = [
                name for name, info in allowed.items()
                if info.get("store") and not name.startswith(("message_", "activity_", "website_message"))
                and name not in ("create_uid", "write_uid", "__last_update")
            ][:60]
        values = record.read(list(dict.fromkeys(["display_name", *names])))[0]
        row = self._format_values(values, allowed, record=record)
        row["url"] = record_url(model, record.id)
        return row

    # ---- Formatting --------------------------------------------------------

    def _format_values(self, values, allowed, record=None):
        """Many2one as {id, name}; x2many as a count and the first names."""
        row = {}
        for name, value in values.items():
            info = allowed.get(name, {})
            if info.get("type") == "many2one":
                value = {"id": value[0], "name": value[1]} if value else None
            elif info.get("type") in ("one2many", "many2many") and isinstance(value, list):
                linked = self.env[info["relation"]].browse(value[:MAX_X2MANY_NAMES])
                names = [r.display_name for r in linked._filtered_access("read")]
                value = {"count": len(value), "first": names}
            row[name] = value
        return row
