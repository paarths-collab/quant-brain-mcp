"""User-owned, versioned evaluation rules.

Each authenticated owner keeps named rule sets (metric, operator, threshold,
period, basis, currency). Quant Brain never chooses thresholds: the owner sets,
adds, updates or removes rules, and every change creates a new immutable version.
Evaluations always name the rule set, version and content hash they used, so the
same owner, rules, companies and cutoff produce the same answer every time.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from decimal import Decimal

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
RULE_FIELDS = {"id", "label", "metric", "operator", "threshold", "period", "basis", "currency"}
SCREEN_FIELDS = RULE_FIELDS - {"label"}
MAX_RULES = 20
MAX_SETS = 50
MAX_VERSIONS = 200
_NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,39}")
_RULE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,59}")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _canonical(rules: list[dict]) -> str:
    return json.dumps(rules, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def normalize_rule(rule) -> dict:
    """Validate one rule and fill explicit defaults, so stored versions are unambiguous."""
    if not isinstance(rule, dict) or set(rule) - RULE_FIELDS:
        raise ValueError(f"each rule may only contain {', '.join(sorted(RULE_FIELDS))}")
    rid = rule.get("id")
    if not isinstance(rid, str) or not _RULE_ID.fullmatch(rid):
        raise ValueError("rule id must be 1-60 letters, digits, '.', '_' or '-'")
    metric = rule.get("metric")
    if metric not in SUPPORTED_METRICS:
        raise ValueError(f"unsupported metric {metric!r}; use one of {', '.join(sorted(SUPPORTED_METRICS))}")
    operator = rule.get("operator")
    if operator not in ("gte", "lte"):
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
    label = rule.get("label")
    if label is not None:
        label = text(label, "label", 200)
    out = {"id": rid, "metric": metric, "operator": operator, "threshold": format(threshold, "f"),
           "period": period, "basis": basis, "currency": currency}
    if label:
        out["label"] = label
    return out


def _normalize_set(rules) -> list[dict]:
    if not isinstance(rules, list) or not 1 <= len(rules) <= MAX_RULES:
        raise ValueError(f"a rule set needs 1-{MAX_RULES} rules")
    normalized = [normalize_rule(r) for r in rules]
    ids = [r["id"] for r in normalized]
    if len(set(ids)) != len(ids):
        raise ValueError("rule ids must be unique within a rule set")
    return normalized


ADVICE = ("Adding your own rules is advised: evaluations then always use your saved metrics and thresholds, "
          "so the same question gets the same answer every time. Save them with set_rules; Quant Brain never "
          "chooses thresholds for you.")
EXAMPLE_RULES = [
    {"id": "profitable", "label": "Profit in the latest quarter", "metric": "net_income", "operator": "gte",
     "threshold": "0", "period": "quarterly", "currency": "INR"},
    {"id": "revenue-growth", "label": "Revenue up at least 10% vs the same quarter last year",
     "metric": "revenue_growth_yoy", "operator": "gte", "threshold": "10", "period": "quarterly"},
    {"id": "margin", "label": "Net margin at least 8%", "metric": "net_margin", "operator": "gte",
     "threshold": "8", "period": "quarterly"},
]


def no_rules_response(name: str) -> dict:
    return {"status": "no_rules", "rule_set": {"name": name, "version": None}, "companies": [],
            "advice": ADVICE, "example_rules": EXAMPLE_RULES,
            "next_actions": [{"tool": "set_rules", "name": name, "rules": "<your rules>"}]}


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

    @staticmethod
    def _name(name) -> str:
        if not isinstance(name, str) or not _NAME.fullmatch(name):
            raise ValueError("rule set name must be 1-40 lowercase letters, digits, '_' or '-'")
        return name

    @staticmethod
    def _row(row) -> dict:
        rules = json.loads(row["rules"])
        if hashlib.sha256(_canonical(rules).encode()).hexdigest() != row["rules_sha256"]:
            raise FactStoreError("stored rule set does not match its checksum")
        return {"name": row["name"], "version": row["version"], "rules": rules, "rules_sha256": row["rules_sha256"],
                "change": row["change"], "note": row["note"], "created_at": row["created_at"]}

    def _latest(self, db, owner, name):
        row = db.execute("SELECT * FROM rule_set_versions WHERE owner=? AND name=? ORDER BY version DESC LIMIT 1",
                         (owner, name)).fetchone()
        return self._row(row) if row else None

    def _write(self, owner, name, change, note, build):
        owner, name = text(owner, "owner"), self._name(name)
        if note is not None:
            note = text(note, "note", 500)
        with self.store._connection() as db:
            self._schema(db)
            db.execute("BEGIN IMMEDIATE")
            current = self._latest(db, owner, name)
            rules = _normalize_set(build(current))
            if current and _canonical(rules) == _canonical(current["rules"]):
                return {**current, "unchanged": True}
            if current is None and db.execute("SELECT count(DISTINCT name) FROM rule_set_versions WHERE owner=?",
                                              (owner,)).fetchone()[0] >= MAX_SETS:
                raise ValueError(f"rule set limit reached ({MAX_SETS} per owner)")
            version = (current["version"] + 1) if current else 1
            if version > MAX_VERSIONS:
                raise ValueError(f"version limit reached ({MAX_VERSIONS}); create a new rule set")
            canonical = _canonical(rules)
            row = (owner, name, version, canonical, hashlib.sha256(canonical.encode()).hexdigest(), change, note, _now())
            db.execute("INSERT INTO rule_set_versions VALUES (?,?,?,?,?,?,?,?)", row)
            saved = self._latest(db, owner, name)
        return {**saved, "unchanged": False}

    def set_rules(self, owner, name, rules, note=None):
        """Replace the whole rule set (creates it if needed)."""
        return self._write(owner, name, "set", note, lambda current: rules)

    def add_rules(self, owner, name, rules, note=None):
        """Append new rules; existing ids are refused (use update_rules)."""
        def build(current):
            if current is None:
                raise ValueError(f"rule set {name!r} does not exist; create it with set_rules")
            if not isinstance(rules, list) or not rules:
                raise ValueError("supply at least one rule to add")
            existing = {r["id"] for r in current["rules"]}
            clash = sorted({r.get("id") for r in rules if isinstance(r, dict)} & existing)
            if clash:
                raise ValueError(f"rule ids already exist: {', '.join(clash)}; use update_rules")
            return current["rules"] + list(rules)
        return self._write(owner, name, "add", note, build)

    def update_rules(self, owner, name, changes=None, remove_ids=None, note=None):
        """Change fields of existing rules by id and/or remove rules by id."""
        def build(current):
            if current is None:
                raise ValueError(f"rule set {name!r} does not exist; create it with set_rules")
            if not changes and not remove_ids:
                raise ValueError("supply changes and/or remove_ids")
            by_id = {r["id"]: dict(r) for r in current["rules"]}
            for rid in remove_ids or []:
                if rid not in by_id:
                    raise ValueError(f"cannot remove unknown rule id {rid!r}")
                del by_id[rid]
            for change in changes or []:
                if not isinstance(change, dict) or change.get("id") not in by_id:
                    raise ValueError("each change needs the id of an existing rule")
                by_id[change["id"]].update({k: v for k, v in change.items() if k != "id"})
            return list(by_id.values())
        return self._write(owner, name, "update", note, build)

    def get_rules(self, owner, name=None, version=None):
        """One rule set (latest or a specific version, with its history), or a list of all sets."""
        owner = text(owner, "owner")
        with self.store._connection() as db:
            self._schema(db)
            if name is None:
                rows = db.execute("""SELECT name, max(version) AS version, count(*) AS versions FROM rule_set_versions
                                     WHERE owner=? GROUP BY name ORDER BY name""", (owner,)).fetchall()
                return {"rule_sets": [dict(r) for r in rows]}
            name = self._name(name)
            if version is None:
                selected = self._latest(db, owner, name)
            else:
                if type(version) is not int or version < 1:
                    raise ValueError("version must be a positive integer")
                row = db.execute("SELECT * FROM rule_set_versions WHERE owner=? AND name=? AND version=?",
                                 (owner, name, version)).fetchone()
                selected = self._row(row) if row else None
            if selected is None:
                raise ValueError(f"no rule set {name!r}" + (f" version {version}" if version else ""))
            history = [{"version": r["version"], "change": r["change"], "note": r["note"], "created_at": r["created_at"],
                        "rules_sha256": r["rules_sha256"]}
                       for r in db.execute("SELECT * FROM rule_set_versions WHERE owner=? AND name=? ORDER BY version",
                                           (owner, name)).fetchall()]
        return {**selected, "history": history}

    def evaluate(self, owner, entity_ids, as_of, name="default", version=None):
        """Evaluate companies against the owner's saved rules only, naming the version used."""
        owner = text(owner, "owner")
        cutoff(as_of)
        ids = entities(entity_ids)
        saved = {s["name"] for s in self.get_rules(owner)["rule_sets"]}
        if self._name(name) not in saved:
            return no_rules_response(name)
        selected = self.get_rules(owner, name, version)
        screen_rules = [{k: v for k, v in r.items() if k in SCREEN_FIELDS and v is not None} for r in selected["rules"]]
        screen = ResearchAnalytics(self.path).screen_companies(owner, ids, screen_rules, as_of)
        labels = {r["id"]: r.get("label") for r in selected["rules"]}
        companies = []
        for company in screen["companies"]:
            counts = {s: sum(1 for c in company["criteria"] if c["status"] == s) for s in ("pass", "fail", "unknown")}
            criteria = [{**c, "label": labels.get(c["id"])} for c in company["criteria"]]
            companies.append({"entity_id": company["entity_id"], "status": company["status"], "counts": counts,
                              "criteria": criteria})
        evaluation = {"status": "evaluated", "rule_set": {"name": selected["name"], "version": selected["version"],
                                   "rules_sha256": selected["rules_sha256"], "rules": selected["rules"],
                                   "latest_version": selected["history"][-1]["version"]},
                      "as_of": as_of, "companies": companies}
        evaluation["evaluation_sha256"] = hashlib.sha256(json.dumps(
            [evaluation["rule_set"]["rules_sha256"], as_of, [(c["entity_id"], c["status"],
             [(x["id"], x["status"], x["value"]) for x in c["criteria"]]) for c in companies]],
            sort_keys=True).encode()).hexdigest()
        evaluation["notes"] = [
            f"Evaluated only against your rule set '{selected['name']}' version {selected['version']}; "
            "Quant Brain does not add or change thresholds.",
            "A company passes only if every rule passes; any unavailable input makes the result unknown, never a pass.",
            "Rule results describe your criteria, not a recommendation to buy or sell.",
        ] + list(screen.get("warnings", []))
        return evaluation
