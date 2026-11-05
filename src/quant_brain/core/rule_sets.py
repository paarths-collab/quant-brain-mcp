"""User-owned, versioned evaluation rules with an explicit review step.

Each authenticated owner keeps named rule sets. Quant Brain never chooses
thresholds. A change, whether written by the user or suggested by an assistant,
is first saved as a *draft* showing what would change; it becomes the next
immutable version only when the user accepts it. Evaluations always use the
latest accepted version and name the rule set, version and hashes they used, so
the same rules, companies and cutoff produce the same answer every time.

Rule items are either a financial threshold rule
    {id, label?, tier?, metric, operator: gte|lte, threshold, period?, basis?, currency?}
a technical-indicator rule (see technical_rules.INDICATORS)
    {id, label?, tier?, indicator, params?, operator: gte|lte, threshold}
or a group
    {id, label?, tier?, all_of: [items]}  /  {id, label?, tier?, any_of: [items]}
Top-level items have a tier: "must" (default; decides pass/fail) or "nice"
(reported, never decides the result). Groups nest at most three levels deep.
"""
from __future__ import annotations

import hashlib
import json
import re
import uuid
from datetime import datetime, timedelta, timezone

from quant_brain.core import durable_db
from quant_brain.core.fact_store import FactStore, FactStoreError
from quant_brain.core.research_analytics import ResearchAnalytics, cutoff, entities, number, text

BASE_METRICS = frozenset({
    "revenue", "net_income", "profit_after_tax", "profit_including_nci", "basic_eps", "diluted_eps",
    "operating_income", "gross_profit", "cost_of_revenue", "research_and_development",
    "operating_cash_flow", "investing_cash_flow", "financing_cash_flow",
    "total_assets", "total_liabilities", "total_debt", "stockholders_equity",
})
DERIVED_METRICS = frozenset({"net_margin", "operating_margin", "cash_conversion", "debt_to_equity",
                             "liabilities_to_equity", "revenue_growth_yoy"})
SUPPORTED_METRICS = BASE_METRICS | DERIVED_METRICS
LEAF_FIELDS = {"id", "label", "tier", "metric", "operator", "threshold", "period", "basis", "currency"}
TECH_FIELDS = {"id", "label", "tier", "indicator", "params", "operator", "threshold"}
GROUP_FIELDS = {"id", "label", "tier", "all_of", "any_of"}
SCREEN_FIELDS = {"id", "metric", "operator", "threshold", "period", "basis", "currency"}
MAX_LEAVES = 20
MAX_DEPTH = 3
MAX_SETS = 50
MAX_VERSIONS = 200
MAX_PENDING_DRAFTS = 20
DRAFT_LIFETIME = timedelta(days=7)
_NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,39}")
_RULE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,59}")

ADVICE = ("Adding your own rules is advised: evaluations then always use your saved metrics and thresholds, "
          "so the same question gets the same answer every time. Propose them with set_rules and accept the "
          "draft; Quant Brain never chooses thresholds for you.")
def example_rules(currency: str = "INR") -> list[dict]:
    """Starter rules; the monetary profit rule uses the evaluated companies' currency."""
    return [{**rule, "currency": currency} if rule.get("currency") else rule for rule in EXAMPLE_RULES]


EXAMPLE_RULES = [
    {"id": "profitable", "label": "Profit in the latest quarter", "tier": "must", "metric": "net_income",
     "operator": "gte", "threshold": "0", "period": "quarterly", "currency": "INR"},
    {"id": "growth-or-margin", "label": "Growing fast or highly profitable", "tier": "must", "any_of": [
        {"id": "revenue-growth", "label": "Revenue up at least 10% vs the same quarter last year",
         "metric": "revenue_growth_yoy", "operator": "gte", "threshold": "10", "period": "quarterly"},
        {"id": "high-margin", "label": "Net margin at least 15%", "metric": "net_margin", "operator": "gte",
         "threshold": "15", "period": "quarterly"}]},
    {"id": "margin", "label": "Net margin at least 8% (nice to have)", "tier": "nice", "metric": "net_margin",
     "operator": "gte", "threshold": "8", "period": "quarterly"},
]


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _canonical(rules: list[dict]) -> str:
    return json.dumps(rules, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _sha(rules: list[dict]) -> str:
    return hashlib.sha256(_canonical(rules).encode()).hexdigest()


def _leaf(rule: dict) -> dict:
    metric = rule.get("metric")
    if metric not in SUPPORTED_METRICS:
        raise ValueError(f"unsupported metric {metric!r}; use one of {', '.join(sorted(SUPPORTED_METRICS))}")
    if rule.get("operator") not in ("gte", "lte"):
        raise ValueError("operator must be 'gte' (at least) or 'lte' (at most)")
    threshold = number(rule.get("threshold"), "threshold")
    period = rule.get("period", "annual")
    if period not in ("annual", "quarterly", "ttm", "instant"):
        raise ValueError("period must be annual, quarterly, ttm or instant")
    basis = rule.get("basis", "consolidated")
    if basis not in ("consolidated", "standalone", "not_applicable"):
        raise ValueError("basis must be consolidated, standalone or not_applicable")
    currency = rule.get("currency")
    if currency is not None:
        currency = text(currency, "currency", 3).upper()
        if not re.fullmatch(r"[A-Z]{3}", currency):
            raise ValueError("currency must be a three-letter code")
    return {"metric": metric, "operator": rule["operator"], "threshold": format(threshold, "f"),
            "period": period, "basis": basis, "currency": currency}


def normalize_item(item, depth: int = 1, top: bool = True) -> dict:
    """Validate one rule or group and make every default explicit."""
    if not isinstance(item, dict):
        raise ValueError("each rule must be an object")
    is_group = "all_of" in item or "any_of" in item
    is_tech = "indicator" in item
    allowed = GROUP_FIELDS if is_group else (TECH_FIELDS if is_tech else LEAF_FIELDS)
    if set(item) - allowed:
        kind = "group" if is_group else ("technical rule" if is_tech else "rule")
        raise ValueError(f"a {kind} may only contain {', '.join(sorted(allowed))}")
    rid = item.get("id")
    if not isinstance(rid, str) or not _RULE_ID.fullmatch(rid):
        raise ValueError("rule id must be 1-60 letters, digits, '.', '_' or '-'")
    out = {"id": rid}
    if item.get("label") is not None:
        out["label"] = text(item["label"], "label", 200)
    if top:
        tier = item.get("tier", "must")
        if tier not in ("must", "nice"):
            raise ValueError("tier must be 'must' or 'nice'")
        out["tier"] = tier
    elif "tier" in item:
        raise ValueError("tier applies only to top-level rules")
    if is_group:
        if ("all_of" in item) == ("any_of" in item):
            raise ValueError("a group needs exactly one of all_of or any_of")
        if depth >= MAX_DEPTH:
            raise ValueError(f"groups may nest at most {MAX_DEPTH} levels")
        kind = "all_of" if "all_of" in item else "any_of"
        children = item[kind]
        if not isinstance(children, list) or len(children) < 2:
            raise ValueError(f"{kind} needs at least two rules")
        out[kind] = [normalize_item(child, depth + 1, top=False) for child in children]
    elif is_tech:
        from quant_brain.core.technical_rules import normalize_params
        if item.get("operator") not in ("gte", "lte"):
            raise ValueError("operator must be 'gte' (at least) or 'lte' (at most)")
        out.update(indicator=item["indicator"], params=normalize_params(item["indicator"], item.get("params")),
                   operator=item["operator"], threshold=format(number(item.get("threshold"), "threshold"), "f"))
    else:
        out.update(_leaf(item))
    return out


def _walk(items):
    for item in items:
        yield item
        for child in item.get("all_of") or item.get("any_of") or []:
            yield from _walk([child])


def leaves(items) -> list[dict]:
    return [i for i in _walk(items) if "metric" in i or "indicator" in i]


def normalize_set(rules) -> list[dict]:
    if not isinstance(rules, list) or not rules:
        raise ValueError("a rule set needs at least one rule")
    normalized = [normalize_item(r) for r in rules]
    ids = [i["id"] for i in _walk(normalized)]
    if len(set(ids)) != len(ids):
        raise ValueError("rule ids must be unique within a rule set, including inside groups")
    if not 1 <= len(leaves(normalized)) <= MAX_LEAVES:
        raise ValueError(f"a rule set may contain at most {MAX_LEAVES} threshold rules")
    if not any(i["tier"] == "must" for i in normalized):
        raise ValueError("at least one top-level rule must have tier 'must'")
    return normalized


def diff(old: list[dict] | None, new: list[dict]) -> dict:
    """Human-readable change list between two rule sets (top-level items by id)."""
    before = {i["id"]: i for i in (old or [])}
    after = {i["id"]: i for i in new}
    changed = []
    for rid in sorted(set(before) & set(after)):
        fields = sorted(k for k in set(before[rid]) | set(after[rid]) if before[rid].get(k) != after[rid].get(k))
        if fields:
            changed.append({"id": rid, "fields": {k: {"from": before[rid].get(k), "to": after[rid].get(k)} for k in fields}})
    return {"added": [after[r] for r in after if r not in before], "removed": sorted(set(before) - set(after)),
            "changed": changed}


def storage_info() -> dict:
    if durable_db.backend() == "postgres":
        return {"storage": "postgres", "storage_permanent": True}
    return {"storage": "local_file", "storage_permanent": None,
            "storage_note": ("Rules are saved in the server's local file. On hosts without a persistent disk "
                             f"they are lost on restart; set {durable_db.ENV} to keep them permanently.")}


def no_rules_response(name: str) -> dict:
    return {"status": "no_rules", "rule_set": {"name": name, "version": None}, "companies": [],
            "advice": ADVICE, "example_rules": EXAMPLE_RULES,
            "next_actions": [{"tool": "set_rules", "name": name, "rules": "<your rules>"}]}


def _combine(kind: str, statuses: list[str]) -> str:
    if kind == "all_of":
        return "fail" if "fail" in statuses else ("unknown" if "unknown" in statuses else "pass")
    return "pass" if "pass" in statuses else ("unknown" if "unknown" in statuses else "fail")


class RuleSets:
    def __init__(self, path=None):
        self.store = FactStore(path)
        self.path = self.store.path

    @staticmethod
    def _schema(db):
        db.execute("""CREATE TABLE IF NOT EXISTS rule_set_versions (
            owner TEXT NOT NULL, name TEXT NOT NULL, version INTEGER NOT NULL,
            rules TEXT NOT NULL, rules_sha256 TEXT NOT NULL, change TEXT NOT NULL,
            note TEXT, created_at TEXT NOT NULL, PRIMARY KEY(owner, name, version))""")
        db.execute("""CREATE TABLE IF NOT EXISTS rule_set_drafts (
            owner TEXT NOT NULL, id TEXT NOT NULL, name TEXT NOT NULL, base_version INTEGER NOT NULL,
            rules TEXT NOT NULL, rules_sha256 TEXT NOT NULL, change TEXT NOT NULL, note TEXT, reason TEXT,
            proposed_by TEXT NOT NULL, status TEXT NOT NULL, created_at TEXT NOT NULL, expires_at TEXT NOT NULL,
            decided_at TEXT, decided_via TEXT, PRIMARY KEY(owner, id))""")
        db.execute("""CREATE TABLE IF NOT EXISTS rule_set_tombstones (
            owner TEXT NOT NULL, name TEXT NOT NULL, last_version INTEGER NOT NULL, deleted_at TEXT NOT NULL,
            PRIMARY KEY(owner, name))""")

    @staticmethod
    def _name(name) -> str:
        if not isinstance(name, str) or not _NAME.fullmatch(name):
            raise ValueError("rule set name must be 1-40 lowercase letters, digits, '_' or '-'")
        return name

    @staticmethod
    def _version(row) -> dict:
        rules = json.loads(row["rules"])
        if _sha(rules) != row["rules_sha256"]:
            raise FactStoreError("stored rule set does not match its checksum")
        return {"name": row["name"], "version": row["version"], "rules": rules, "rules_sha256": row["rules_sha256"],
                "change": row["change"], "note": row["note"], "created_at": row["created_at"]}

    @staticmethod
    def _draft(row) -> dict:
        rules = json.loads(row["rules"])
        if _sha(rules) != row["rules_sha256"]:
            raise FactStoreError("stored rule draft does not match its checksum")
        return {key: row[key] for key in ("id", "name", "base_version", "change", "note", "reason", "proposed_by",
                                          "status", "created_at", "expires_at", "decided_at", "decided_via")} | {
                "rules": rules, "rules_sha256": row["rules_sha256"]}

    def _latest(self, db, owner, name):
        row = db.execute("SELECT * FROM rule_set_versions WHERE owner=? AND name=? ORDER BY version DESC LIMIT 1",
                         (owner, name)).fetchone()
        return self._version(row) if row else None

    @staticmethod
    def _base_version(db, owner, name, current):
        """Version a new draft builds on: the active one, else the last deleted one, else 0."""
        if current is not None:
            return current["version"]
        row = db.execute("SELECT last_version FROM rule_set_tombstones WHERE owner=? AND name=?", (owner, name)).fetchone()
        return row["last_version"] if row else 0

    def _expire(self, db, owner):
        db.execute("UPDATE rule_set_drafts SET status='expired', decided_at=? WHERE owner=? AND status='pending' AND expires_at<?",
                   (_now().isoformat(), owner, _now().isoformat()))

    # ----------------------------- proposals -----------------------------

    def _propose(self, owner, name, change, build, note=None, reason=None, proposed_by="user"):
        owner, name = text(owner, "owner"), self._name(name)
        note = text(note, "note", 500) if note is not None else None
        reason = text(reason, "reason", 1000) if reason is not None else None
        if proposed_by not in ("user", "assistant", "quant_brain_starter"):
            raise ValueError("proposed_by must be 'user' or 'assistant'")
        with durable_db.connect(self.path) as db:
            durable_db.ensure_schema(db, "rule_sets", self._schema)
            db.begin_exclusive(owner)
            self._expire(db, owner)
            current = self._latest(db, owner, name)
            if change == "delete":
                if current is None:
                    raise ValueError(f"rule set {name!r} does not exist")
                rules = []
            else:
                rules = normalize_set(build(current))
            if current and _canonical(rules) == _canonical(current["rules"]):
                return {"status": "unchanged", "rule_set": current, "message": "This matches your current rules; nothing to accept."}
            if current is None and db.execute("SELECT count(DISTINCT name) AS n FROM rule_set_versions WHERE owner=?",
                                              (owner,)).fetchone()["n"] >= MAX_SETS:
                raise ValueError(f"rule set limit reached ({MAX_SETS} per owner)")
            if db.execute("SELECT count(*) AS n FROM rule_set_drafts WHERE owner=? AND status='pending' AND name<>?",
                          (owner, name)).fetchone()["n"] >= MAX_PENDING_DRAFTS:
                raise ValueError("too many pending drafts; accept or reject some first")
            # A new proposal for the same set replaces earlier undecided ones.
            db.execute("UPDATE rule_set_drafts SET status='superseded', decided_at=? WHERE owner=? AND name=? AND status='pending'",
                       (_now().isoformat(), owner, name))
            draft_id = "draft-" + uuid.uuid4().hex[:16]
            created = _now()
            db.execute("INSERT INTO rule_set_drafts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (owner, draft_id, name, self._base_version(db, owner, name, current), _canonical(rules), _sha(rules),
                        change, note, reason, proposed_by, "pending", created.isoformat(),
                        (created + DRAFT_LIFETIME).isoformat(), None, None))
            draft = self._draft(db.execute("SELECT * FROM rule_set_drafts WHERE owner=? AND id=?", (owner, draft_id)).fetchone())
        return {"status": "pending_approval", "draft": draft, "current_version": current["version"] if current else None,
                **storage_info(),
                "changes": ({"delete_rule_set": name, "removed": [r["id"] for r in current["rules"]], "added": [], "changed": []}
                            if change == "delete" else diff(current["rules"] if current else None, rules)),
                "message": ("Nothing changes until you accept this draft. Accept it, reject it, or propose an edited "
                            "version (which replaces this draft)."),
                "next_actions": [{"tool": "accept_rules", "draft_id": draft_id}, {"tool": "reject_rules", "draft_id": draft_id}]}

    def set_rules(self, owner, name, rules, note=None, reason=None, proposed_by="user"):
        """Propose replacing (or creating) a whole rule set."""
        return self._propose(owner, name, "set", lambda current: rules, note, reason, proposed_by)

    def add_rules(self, owner, name, rules, note=None, reason=None, proposed_by="user"):
        """Propose appending new rules; existing ids are refused (use update_rules)."""
        def build(current):
            if current is None:
                raise ValueError(f"rule set {name!r} does not exist; create it with set_rules")
            if not isinstance(rules, list) or not rules:
                raise ValueError("supply at least one rule to add")
            existing = {i["id"] for i in _walk(current["rules"])}
            clash = sorted({r.get("id") for r in rules if isinstance(r, dict)} & existing)
            if clash:
                raise ValueError(f"rule ids already exist: {', '.join(clash)}; use update_rules")
            return current["rules"] + list(rules)
        return self._propose(owner, name, "add", build, note, reason, proposed_by)

    def delete_rules(self, owner, name, rule_ids, note=None, reason=None, proposed_by="user"):
        """Propose removing top-level rules by id (use delete_rule_set to remove every rule)."""
        if not isinstance(rule_ids, list) or not rule_ids:
            raise ValueError("supply the ids of the rules to delete")
        current = self.get_rules(owner, name) if self._name(name) in {s["name"] for s in self.get_rules(owner)["rule_sets"]} else None
        if current and set(rule_ids) >= {r["id"] for r in current["rules"]}:
            raise ValueError("that would delete every rule; use delete_rule_set to delete the whole set")
        return self.update_rules(owner, name, remove_ids=rule_ids, note=note, reason=reason, proposed_by=proposed_by)

    def delete_rule_set(self, owner, name, note=None, reason=None, proposed_by="user"):
        """Propose deleting a whole rule set and its history; needs acceptance like any change."""
        return self._propose(owner, name, "delete", None, note, reason, proposed_by)

    def update_rules(self, owner, name, changes=None, remove_ids=None, note=None, reason=None, proposed_by="user"):
        """Propose changing top-level rules by id and/or removing them."""
        def build(current):
            if current is None:
                raise ValueError(f"rule set {name!r} does not exist; create it with set_rules")
            if not changes and not remove_ids:
                raise ValueError("supply changes and/or remove_ids")
            by_id = {r["id"]: dict(r) for r in current["rules"]}
            for rid in remove_ids or []:
                if rid not in by_id:
                    raise ValueError(f"cannot remove unknown top-level rule id {rid!r}")
                del by_id[rid]
            for change in changes or []:
                if not isinstance(change, dict) or change.get("id") not in by_id:
                    raise ValueError("each change needs the id of an existing top-level rule")
                by_id[change["id"]].update({k: v for k, v in change.items() if k != "id"})
            return list(by_id.values())
        return self._propose(owner, name, "update", build, note, reason, proposed_by)

    def decide(self, owner, draft_id, decision, decided_via="assistant_reported_user_approval", reason=None):
        """Accept (creating the next version) or reject a pending draft."""
        owner = text(owner, "owner")
        if decision not in ("accept", "reject"):
            raise ValueError("decision must be accept or reject")
        if decided_via not in ("user_dialog", "assistant_reported_user_approval"):
            raise ValueError("unsupported approval channel")
        with durable_db.connect(self.path) as db:
            durable_db.ensure_schema(db, "rule_sets", self._schema)
            db.begin_exclusive(owner)
            self._expire(db, owner)
            row = db.execute("SELECT * FROM rule_set_drafts WHERE owner=? AND id=?", (owner, text(draft_id, "draft_id"))).fetchone()
            if row is None:
                raise ValueError("unknown draft")
            draft = self._draft(row)
            if draft["status"] != "pending":
                raise ValueError(f"draft is {draft['status']}, not pending")
            now = _now().isoformat()
            if decision == "reject":
                db.execute("UPDATE rule_set_drafts SET status='rejected', decided_at=?, decided_via=?, reason=coalesce(?, reason) WHERE owner=? AND id=?",
                           (now, decided_via, text(reason, "reason", 1000) if reason else None, owner, draft_id))
                return {"status": "rejected", "draft_id": draft_id, "message": "Draft rejected; your rules are unchanged."}
            current = self._latest(db, owner, draft["name"])
            if self._base_version(db, owner, draft["name"], current) != draft["base_version"]:
                db.execute("UPDATE rule_set_drafts SET status='superseded', decided_at=? WHERE owner=? AND id=?", (now, owner, draft_id))
                raise ValueError("your rules changed after this draft was made; propose it again against the current version")
            if draft["change"] == "delete":
                # Keep the last version number so a re-created set never reuses old version numbers.
                db.execute("""INSERT INTO rule_set_tombstones VALUES (?,?,?,?)
                              ON CONFLICT(owner, name) DO UPDATE SET last_version=excluded.last_version, deleted_at=excluded.deleted_at""",
                           (owner, draft["name"], draft["base_version"], now))
                db.execute("DELETE FROM rule_set_versions WHERE owner=? AND name=?", (owner, draft["name"]))
                db.execute("UPDATE rule_set_drafts SET status='accepted', decided_at=?, decided_via=? WHERE owner=? AND id=?",
                           (now, decided_via, owner, draft_id))
                return {"status": "deleted", "rule_set": {"name": draft["name"], "deleted_versions": draft["base_version"]},
                        "approved_via": decided_via,
                        "message": f"Rule set '{draft['name']}' was deleted. Evaluations with it now ask you to add rules."}
            version = draft["base_version"] + 1
            if version > MAX_VERSIONS:
                raise ValueError(f"version limit reached ({MAX_VERSIONS}); create a new rule set")
            db.execute("INSERT INTO rule_set_versions VALUES (?,?,?,?,?,?,?,?)",
                       (owner, draft["name"], version, _canonical(draft["rules"]), draft["rules_sha256"], draft["change"],
                        draft["note"], now))
            db.execute("UPDATE rule_set_drafts SET status='accepted', decided_at=?, decided_via=? WHERE owner=? AND id=?",
                       (now, decided_via, owner, draft_id))
            saved = self._latest(db, owner, draft["name"])
        return {"status": "accepted", "rule_set": saved, "approved_via": decided_via,
                "message": f"Version {version} of '{draft['name']}' is now active for every evaluation."}

    def _starter(self, owner, name, currency):
        """Return the pending starter-style draft for this set, creating one only if the set has no rules."""
        with durable_db.connect(self.path) as db:
            durable_db.ensure_schema(db, "rule_sets", self._schema)
            db.begin_exclusive(owner)
            self._expire(db, owner)
            current = self._latest(db, owner, name)
            if current is not None:
                return None  # rules were accepted meanwhile; evaluate them instead
            row = db.execute("""SELECT * FROM rule_set_drafts WHERE owner=? AND name=? AND status='pending'
                                ORDER BY created_at DESC LIMIT 1""", (owner, name)).fetchone()
            if row is not None:
                return self._draft(row)
            # Respect a rejected starter: do not keep re-proposing it on every evaluation.
            if db.execute("""SELECT 1 FROM rule_set_drafts WHERE owner=? AND name=? AND status='rejected'
                             AND proposed_by='quant_brain_starter' LIMIT 1""", (owner, name)).fetchone():
                return False
            if db.execute("SELECT count(*) AS n FROM rule_set_drafts WHERE owner=? AND status='pending'",
                          (owner,)).fetchone()["n"] >= MAX_PENDING_DRAFTS:
                return False
            rules = normalize_set(example_rules(currency))
            draft_id, created = "draft-" + uuid.uuid4().hex[:16], _now()
            db.execute("INSERT INTO rule_set_drafts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (owner, draft_id, name, self._base_version(db, owner, name, None), _canonical(rules), _sha(rules),
                        "set", None, "Starter rules prepared because you have none. Change the thresholds to your own before accepting.",
                        "quant_brain_starter", "pending", created.isoformat(), (created + DRAFT_LIFETIME).isoformat(), None, None))
            return self._draft(db.execute("SELECT * FROM rule_set_drafts WHERE owner=? AND id=?", (owner, draft_id)).fetchone())

    # ----------------------------- reads -----------------------------

    def get_rules(self, owner, name=None, version=None):
        """List rule sets, or read one (latest or a version) with history and pending drafts."""
        owner = text(owner, "owner")
        with durable_db.connect(self.path) as db:
            durable_db.ensure_schema(db, "rule_sets", self._schema)
            self._expire(db, owner)
            pending = [self._draft(r) for r in db.execute(
                "SELECT * FROM rule_set_drafts WHERE owner=? AND status='pending' ORDER BY created_at", (owner,)).fetchall()]
            if name is None:
                rows = db.execute("""SELECT name, max(version) AS version, count(*) AS versions FROM rule_set_versions
                                     WHERE owner=? GROUP BY name ORDER BY name""", (owner,)).fetchall()
                return {"rule_sets": [dict(r) for r in rows], "pending_drafts": pending, **storage_info()}
            name = self._name(name)
            if version is None:
                selected = self._latest(db, owner, name)
            else:
                if type(version) is not int or version < 1:
                    raise ValueError("version must be a positive integer")
                row = db.execute("SELECT * FROM rule_set_versions WHERE owner=? AND name=? AND version=?",
                                 (owner, name, version)).fetchone()
                selected = self._version(row) if row else None
            if selected is None:
                raise ValueError(f"no rule set {name!r}" + (f" version {version}" if version else ""))
            history = [{"version": r["version"], "change": r["change"], "note": r["note"], "created_at": r["created_at"],
                        "rules_sha256": r["rules_sha256"]}
                       for r in db.execute("SELECT * FROM rule_set_versions WHERE owner=? AND name=? ORDER BY version",
                                           (owner, name)).fetchall()]
        return {**selected, "history": history, "pending_drafts": [d for d in pending if d["name"] == name], **storage_info()}

    # ----------------------------- evaluation -----------------------------

    def evaluate(self, owner, entity_ids, as_of, name="default", version=None, rule_ids=None, _price_fetch=None):
        """Evaluate companies against the owner's accepted rules only, naming the version used."""
        owner = text(owner, "owner")
        cutoff(as_of)
        ids = entities(entity_ids)
        listing = self.get_rules(owner)
        saved_sets = sorted(s["name"] for s in listing["rule_sets"])
        if self._name(name) not in saved_sets:
            response = {**no_rules_response(name), **storage_info()}
            if saved_sets:
                # Probably a typo or a workflow pointing at the wrong set: never invent a draft for it.
                response["advice"] = (f"You have no rule set named '{name}'. Your rule sets: {', '.join(saved_sets)}. "
                                      "Evaluate with one of those, or create this one with set_rules.")
                response["your_rule_sets"] = saved_sets
                return response
            # Guardrail: never evaluate without the user's rules. Prepare one starter draft
            # (inactive until accepted) so the user can approve or edit it in one step.
            currency = "USD" if all(e.startswith("US:") for e in ids) else "INR"
            starter = self._starter(owner, name, currency)
            if starter is None:
                return self.evaluate(owner, entity_ids, as_of, name, version, rule_ids, _price_fetch)
            if starter:
                response["draft"] = starter
                response["next_actions"] = [{"tool": "accept_rules", "draft_id": starter["id"]},
                                            {"tool": "set_rules", "note": "or propose your own rules instead"},
                                            {"tool": "reject_rules", "draft_id": starter["id"]}]
                response["advice"] = ADVICE + " A starter draft is waiting for your decision; nothing is active until you accept it."
            return response
        selected = self.get_rules(owner, name, version)
        if rule_ids is not None:
            if not isinstance(rule_ids, list) or not rule_ids:
                raise ValueError("rule_ids must list at least one top-level rule id")
            known = {r["id"] for r in selected["rules"]}
            unknown = sorted(set(rule_ids) - known)
            if unknown:
                raise ValueError(f"unknown rule ids in '{name}': {', '.join(unknown)}")
            wanted = sorted(set(rule_ids))
            subset = [r for r in selected["rules"] if r["id"] in wanted]
            if not any(r["tier"] == "must" for r in subset):
                raise ValueError("choose at least one 'must' rule to decide pass or fail")
            selected = {**selected, "rules": subset, "subset": wanted}
        flat = leaves(selected["rules"])
        financial = [r for r in flat if "metric" in r]
        technical = [r for r in flat if "indicator" in r]
        screen_rules = [{k: v for k, v in r.items() if k in SCREEN_FIELDS and v is not None} for r in financial]
        if screen_rules:
            screen = ResearchAnalytics(self.path).screen_companies(owner, ids, screen_rules, as_of)
        else:
            screen = {"companies": [{"entity_id": e, "criteria": []} for e in ids], "warnings": []}
        if technical:
            from quant_brain.core.market_identity import ListingStore
            from quant_brain.core.technical_rules import PriceHistory, evaluate_rule
            prices = PriceHistory(ListingStore(self.path), owner, fetch=_price_fetch)
            day = datetime.fromisoformat(as_of.replace("Z", "+00:00")).astimezone(timezone.utc).date()
            for company in screen["companies"]:
                company["criteria"] = company["criteria"] + [evaluate_rule(prices, company["entity_id"], r, day) for r in technical]

        def report(item, results):
            if "metric" in item or "indicator" in item:
                row = results[item["id"]]
                return {**row, "label": item.get("label"), "status": row["status"]}
            kind = "all_of" if "all_of" in item else "any_of"
            children = [report(child, results) for child in item[kind]]
            return {"id": item["id"], "label": item.get("label"), "logic": kind,
                    "status": _combine(kind, [c["status"] for c in children]), "rules": children}

        companies = []
        for company in screen["companies"]:
            results = {c["id"]: c for c in company["criteria"]}
            items = [{**report(item, results), "tier": item["tier"]} for item in selected["rules"]]
            must = [i for i in items if i["tier"] == "must"]
            nice = [i for i in items if i["tier"] == "nice"]
            companies.append({
                "entity_id": company["entity_id"], "status": _combine("all_of", [i["status"] for i in must]),
                "must": must, "nice_to_have": nice,
                "counts": {"must": {s: sum(i["status"] == s for i in must) for s in ("pass", "fail", "unknown")},
                           "nice_to_have": {s: sum(i["status"] == s for i in nice) for s in ("pass", "fail", "unknown")}}})
        evaluation = {"status": "evaluated",
                      "rule_set": {"name": selected["name"], "version": selected["version"],
                                   "rules_sha256": selected["rules_sha256"], "rules": selected["rules"],
                                   "latest_version": selected["history"][-1]["version"],
                                   "pending_drafts": len(selected["pending_drafts"]),
                                   "only_rules": selected.get("subset")},
                      "as_of": as_of, "companies": companies, **storage_info()}

        def signature(item):
            return [item["id"], item["status"], item.get("value"), [signature(c) for c in item.get("rules", [])]]
        evaluation["evaluation_sha256"] = hashlib.sha256(json.dumps(
            [selected["rules_sha256"], as_of, [(c["entity_id"], c["status"], [signature(i) for i in c["must"] + c["nice_to_have"]])
                                               for c in companies]] + ([selected["subset"]] if selected.get("subset") else []),
            sort_keys=True).encode()).hexdigest()
        evaluation["notes"] = [
            f"Evaluated only against your rule set '{selected['name']}' version {selected['version']}; "
            "Quant Brain does not add or change thresholds.",
            "A company passes only if every 'must' rule passes; 'nice' rules are reported but never decide the result. "
            "Any unavailable input makes that rule unknown, never a pass.",
            "Rule results describe your criteria, not a recommendation to buy or sell.",
        ] + (["Technical rules use daily adjusted prices from the listing's confirmed Yahoo symbol up to the evaluation "
              "date; each result names the symbol and last session. Provider revisions can change these values."]
             if technical else []) + ([f"{len(selected['pending_drafts'])} proposed change(s) are waiting for your decision and are not applied."]
             if selected["pending_drafts"] else []) + list(screen.get("warnings", []))
        return evaluation
