"""User-owned, versioned research workflows with stored, reproducible run reports.

A workflow is a saved recipe: which companies, which of the user's rule sets, and
which steps to run. Steps come from a fixed, deterministic vocabulary executed by
the server; no model runs inside a workflow. Every run stores an immutable report
(workflow version, rule-set version, cutoff, per-step results and a hash) and a
"what changed since the previous run" section, so reviews are auditable and
repeatable.
"""
from __future__ import annotations

import hashlib
import json
import re
import uuid
from datetime import datetime, timezone

from quant_brain.core import durable_db
from quant_brain.core.fact_store import FactStore, FactStoreError
from quant_brain.core.financial_facts import FactContractError
from quant_brain.core.research_analytics import cutoff, entities, text

STEP_TYPES = ("load_history", "financials", "evaluate_rules", "compare_peers", "theses")
STEP_FIELDS = {"load_history": {"type", "max_documents"}, "financials": {"type"},
               "evaluate_rules": {"type"}, "compare_peers": {"type", "metrics", "period"}, "theses": {"type"}}
MAX_WORKFLOWS = 50
MAX_VERSIONS = 200
MAX_RUNS_PER_WORKFLOW = 200
_NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,39}")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _canonical(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str)


def _sha(value) -> str:
    return hashlib.sha256(_canonical(value).encode()).hexdigest()


def normalize_definition(definition) -> dict:
    if not isinstance(definition, dict) or set(definition) - {"description", "companies", "rule_set", "rule_version", "steps"}:
        raise ValueError("workflow definition may contain description, companies, rule_set, rule_version and steps")
    out = {"description": text(definition["description"], "description", 500) if definition.get("description") else None,
           "companies": entities(definition.get("companies")),
           "rule_set": definition.get("rule_set", "default"),
           "rule_version": definition.get("rule_version")}
    if not isinstance(out["rule_set"], str) or not _NAME.fullmatch(out["rule_set"]):
        raise ValueError("rule_set must be the name of one of your rule sets")
    if out["rule_version"] is not None and (type(out["rule_version"]) is not int or out["rule_version"] < 1):
        raise ValueError("rule_version must be a positive integer or omitted (latest accepted)")
    steps = definition.get("steps")
    if not isinstance(steps, list) or not 1 <= len(steps) <= len(STEP_TYPES):
        raise ValueError(f"steps must list 1-{len(STEP_TYPES)} of: {', '.join(STEP_TYPES)}")
    normalized, seen = [], set()
    for step in steps:
        if not isinstance(step, dict) or step.get("type") not in STEP_TYPES:
            raise ValueError(f"each step needs a type from: {', '.join(STEP_TYPES)}")
        kind = step["type"]
        if kind in seen:
            raise ValueError(f"step {kind} appears more than once")
        seen.add(kind)
        if set(step) - STEP_FIELDS[kind]:
            raise ValueError(f"step {kind} accepts only: {', '.join(sorted(STEP_FIELDS[kind]))}")
        item = {"type": kind}
        if kind == "load_history":
            value = step.get("max_documents", 8)
            if type(value) is not int or not 1 <= value <= 12:
                raise ValueError("load_history.max_documents must be 1-12")
            item["max_documents"] = value
        if kind == "compare_peers":
            metrics = step.get("metrics", ["revenue", "net_income"])
            if not isinstance(metrics, list) or not 1 <= len(metrics) <= 20 or any(not isinstance(m, str) for m in metrics):
                raise ValueError("compare_peers.metrics must list 1-20 metric names")
            period = step.get("period", "quarterly")
            if period not in ("annual", "quarterly", "ttm", "instant"):
                raise ValueError("compare_peers.period must be annual, quarterly, ttm or instant")
            item.update(metrics=metrics, period=period)
        normalized.append(item)
    out["steps"] = normalized
    return out


class Workflows:
    def __init__(self, path=None):
        self.store = FactStore(path)
        self.path = self.store.path

    @staticmethod
    def _schema(db):
        db.execute("""CREATE TABLE IF NOT EXISTS workflow_versions (
            owner TEXT NOT NULL, name TEXT NOT NULL, version INTEGER NOT NULL, definition TEXT NOT NULL,
            definition_sha256 TEXT NOT NULL, note TEXT, created_at TEXT NOT NULL, PRIMARY KEY(owner, name, version))""")
        db.execute("""CREATE TABLE IF NOT EXISTS workflow_runs (
            owner TEXT NOT NULL, id TEXT NOT NULL, name TEXT NOT NULL, workflow_version INTEGER NOT NULL,
            as_of TEXT NOT NULL, started_at TEXT NOT NULL, finished_at TEXT NOT NULL, status TEXT NOT NULL,
            report TEXT NOT NULL, report_sha256 TEXT NOT NULL, PRIMARY KEY(owner, id))""")

    @staticmethod
    def _name(name):
        if not isinstance(name, str) or not _NAME.fullmatch(name):
            raise ValueError("workflow name must be 1-40 lowercase letters, digits, '_' or '-'")
        return name

    @staticmethod
    def _version(row):
        definition = json.loads(row["definition"])
        if _sha(definition) != row["definition_sha256"]:
            raise FactStoreError("stored workflow does not match its checksum")
        return {"name": row["name"], "version": row["version"], "definition": definition,
                "definition_sha256": row["definition_sha256"], "note": row["note"], "created_at": row["created_at"]}

    @staticmethod
    def _run(row, full=True):
        report = json.loads(row["report"])
        if _sha(report) != row["report_sha256"]:
            raise FactStoreError("stored workflow run does not match its checksum")
        out = {"run_id": row["id"], "name": row["name"], "workflow_version": row["workflow_version"], "as_of": row["as_of"],
               "started_at": row["started_at"], "finished_at": row["finished_at"], "status": row["status"],
               "report_sha256": row["report_sha256"]}
        return {**out, "report": report} if full else out

    # ----------------------------- definitions -----------------------------

    def save_workflow(self, owner, name, definition, note=None):
        owner, name = text(owner, "owner"), self._name(name)
        normalized = normalize_definition(definition)
        note = text(note, "note", 500) if note is not None else None
        with durable_db.connect(self.path) as db:
            durable_db.ensure_schema(db, "workflows", self._schema)
            db.begin_exclusive(owner)
            row = db.execute("SELECT * FROM workflow_versions WHERE owner=? AND name=? ORDER BY version DESC LIMIT 1",
                             (owner, name)).fetchone()
            current = self._version(row) if row else None
            if current and _canonical(current["definition"]) == _canonical(normalized):
                return {**current, "unchanged": True}
            if current is None and db.execute("SELECT count(DISTINCT name) AS n FROM workflow_versions WHERE owner=?",
                                              (owner,)).fetchone()["n"] >= MAX_WORKFLOWS:
                raise ValueError(f"workflow limit reached ({MAX_WORKFLOWS} per owner)")
            version = current["version"] + 1 if current else 1
            if version > MAX_VERSIONS:
                raise ValueError("workflow version limit reached; save under a new name")
            db.execute("INSERT INTO workflow_versions VALUES (?,?,?,?,?,?,?)",
                       (owner, name, version, _canonical(normalized), _sha(normalized), note, _now().isoformat()))
            saved = self._version(db.execute("SELECT * FROM workflow_versions WHERE owner=? AND name=? AND version=?",
                                             (owner, name, version)).fetchone())
        return {**saved, "unchanged": False}

    def get_workflows(self, owner, name=None, version=None):
        owner = text(owner, "owner")
        with durable_db.connect(self.path) as db:
            durable_db.ensure_schema(db, "workflows", self._schema)
            if name is None:
                rows = db.execute("""SELECT name, max(version) AS version, count(*) AS versions FROM workflow_versions
                                     WHERE owner=? GROUP BY name ORDER BY name""", (owner,)).fetchall()
                return {"workflows": [dict(r) for r in rows]}
            name = self._name(name)
            if version is None:
                row = db.execute("SELECT * FROM workflow_versions WHERE owner=? AND name=? ORDER BY version DESC LIMIT 1",
                                 (owner, name)).fetchone()
            else:
                if type(version) is not int or version < 1:
                    raise ValueError("version must be a positive integer")
                row = db.execute("SELECT * FROM workflow_versions WHERE owner=? AND name=? AND version=?",
                                 (owner, name, version)).fetchone()
            if row is None:
                raise ValueError(f"no workflow {name!r}" + (f" version {version}" if version else ""))
            runs = db.execute("SELECT count(*) AS n FROM workflow_runs WHERE owner=? AND name=?", (owner, name)).fetchone()["n"]
        return {**self._version(row), "runs": runs}

    def get_workflow_runs(self, owner, name, limit=10, run_id=None):
        owner, name = text(owner, "owner"), self._name(name)
        with durable_db.connect(self.path) as db:
            durable_db.ensure_schema(db, "workflows", self._schema)
            if run_id is not None:
                row = db.execute("SELECT * FROM workflow_runs WHERE owner=? AND name=? AND id=?",
                                 (owner, name, text(run_id, "run_id"))).fetchone()
                if row is None:
                    raise ValueError("unknown workflow run")
                return self._run(row)
            if type(limit) is not int or not 1 <= limit <= 50:
                raise ValueError("limit must be 1-50")
            rows = db.execute("SELECT * FROM workflow_runs WHERE owner=? AND name=? ORDER BY started_at DESC LIMIT ?",
                              (owner, name, limit)).fetchall()
        return {"runs": [self._run(r, full=False) for r in rows]}

    # ----------------------------- runs -----------------------------

    def _names(self, owner, ids):
        from quant_brain.core.market_identity import ListingStore
        listings, names = ListingStore(self.path), {}
        for entity in ids:
            market = "NSE" if entity.startswith("IN:") else "US"
            found = {x.get("name") for x in listings.search(owner, market, entity, limit=100)["listings"]
                     if x["entity_id"] == entity and x.get("name")}
            names[entity] = found.pop() if len(found) == 1 else None
        return names

    def run_workflow(self, owner, name, as_of=None, _search=None, _fetch_feed=None, _price_fetch=None):
        owner, name = text(owner, "owner"), self._name(name)
        workflow = self.get_workflows(owner, name)
        definition = workflow["definition"]
        started = _now()
        as_of = as_of or started.replace(microsecond=0).isoformat()
        cutoff(as_of)
        ids = definition["companies"]
        steps, problems = [], 0
        for step in definition["steps"]:
            try:
                result = getattr(self, "_step_" + step["type"])(owner, ids, as_of, step, definition,
                                                                 _search=_search, _fetch_feed=_fetch_feed, _price_fetch=_price_fetch)
                status = result.pop("_status", "completed")
            except (ValueError, FactContractError) as exc:
                result, status = {"error": str(exc)[:500]}, "failed"
            problems += status != "completed"
            steps.append({"type": step["type"], "status": status, "result": result})
        previous = self.get_workflow_runs(owner, name, limit=1)["runs"]
        prior = self.get_workflow_runs(owner, name, run_id=previous[0]["run_id"])["report"] if previous else None
        report = {"workflow": {"name": name, "version": workflow["version"], "definition_sha256": workflow["definition_sha256"],
                               "description": definition["description"]},
                  "as_of": as_of, "companies": ids, "steps": steps,
                  "changes_since_previous_run": self._changes(prior, steps),
                  "notes": ["Every step is deterministic server work over stored evidence and your saved rules; no model ran inside this workflow.",
                            "Rule results describe your criteria, not a recommendation to buy or sell."]}
        status = "completed" if not problems else ("partial" if problems < len(steps) else "failed")
        finished = _now()
        run_id = "run-" + uuid.uuid4().hex[:16]
        with durable_db.connect(self.path) as db:
            durable_db.ensure_schema(db, "workflows", self._schema)
            db.begin_exclusive(owner)
            db.execute("INSERT INTO workflow_runs VALUES (?,?,?,?,?,?,?,?,?,?)",
                       (owner, run_id, name, workflow["version"], as_of, started.isoformat(), finished.isoformat(), status,
                        _canonical(report), _sha(report)))
            # Keep the newest runs per workflow; older ones are pruned.
            db.execute("""DELETE FROM workflow_runs WHERE owner=? AND name=? AND id NOT IN (
                          SELECT id FROM workflow_runs WHERE owner=? AND name=? ORDER BY started_at DESC LIMIT ?)""",
                       (owner, name, owner, name, MAX_RUNS_PER_WORKFLOW))
        return {"run_id": run_id, "status": status, "report_sha256": _sha(report), **report}

    def _step_load_history(self, owner, ids, as_of, step, definition, _search=None, _fetch_feed=None, **_):
        from quant_brain.core.filing_monitor import FilingMonitor
        names, out, missing = self._names(owner, ids), {}, 0
        for entity in ids:
            if not entity.startswith("IN:"):
                out[entity] = {"skipped": "results history search covers NSE issuers; use us_sync_company_filings for US issuers"}
                continue
            if not names[entity]:
                out[entity] = {"skipped": "register exactly one listing name for this company first"}
                missing += 1
                continue
            try:
                result = FilingMonitor(self.path).load_results_history(owner, entity, names[entity], as_of=as_of,
                                                                       max_documents=step["max_documents"], _search=_search,
                                                                       _fetch_feed=_fetch_feed)
            except (ValueError, FactContractError) as exc:
                out[entity] = {"error": str(exc)[:300]}
                missing += 1
                continue
            out[entity] = {"imported": len(result["imported"]), "skipped": len(result["skipped"]),
                           "quarters_on_file": result["quarters_on_file"],
                           "needs_client_search": "client_search" in result}
        return {"companies": out, "_status": "completed" if not missing else "partial"}

    def _step_financials(self, owner, ids, as_of, step, definition, **_):
        from quant_brain.core.company_financials import CompanyFinancials
        out = {}
        for entity in ids:
            view = CompanyFinancials(self.path).get_company_financials(owner, entity, as_of)
            latest = {}
            for row in view["rows"]:
                fact = row["fact"]
                if fact["metric"] in ("revenue", "net_income") and row.get("fact") and fact.get("value") is not None:
                    key = fact["metric"]
                    if key not in latest or fact["period_end"] > latest[key]["period_end"]:
                        latest[key] = {"period_end": fact["period_end"], "period_start": fact["period_start"],
                                       "value": fact["value"], "scale": fact["scale"], "currency": fact["currency"],
                                       "fact_id": fact["id"]}
            changes = {f"{c['metric']}_{c['period']}": (c["calculation"]["value"] if "calculation" in c else None)
                       for c in view["comparisons"] if c["metric"] in ("revenue", "net_income")}
            out[entity] = {"latest": latest, "changes_pct": changes, "warnings": view["warnings"][:5]}
        return {"companies": out}

    def _step_evaluate_rules(self, owner, ids, as_of, step, definition, _price_fetch=None, **_):
        from quant_brain.core.rule_sets import RuleSets
        result = RuleSets(self.path).evaluate(owner, ids, as_of, name=definition["rule_set"],
                                              version=definition["rule_version"], _price_fetch=_price_fetch)
        if result.get("status") == "no_rules":
            return {**result, "_status": "partial"}
        return result

    def _step_compare_peers(self, owner, ids, as_of, step, definition, **_):
        from quant_brain.core.research_analytics import ResearchAnalytics
        return ResearchAnalytics(self.path).compare_peers(owner, ids, step["metrics"], as_of, period=step["period"])

    def _step_theses(self, owner, ids, as_of, step, definition, **_):
        from quant_brain.core.thesis_service import ThesisService
        service = ThesisService(self.path)
        out = {entity: [] for entity in ids}
        for summary in service.list_theses(owner, limit=100)["theses"]:
            if summary["entity_id"] in out:
                latest = service.get_thesis(owner, summary["id"])["latest"]
                report = (latest or {}).get("report") or {}
                out[summary["entity_id"]].append({"thesis_id": summary["id"], "title": summary["title"],
                                                  "status": report.get("status"), "coverage": report.get("coverage"),
                                                  "last_checked": (latest or {}).get("as_of")})
        return {"companies": out}

    @staticmethod
    def _changes(prior, steps):
        """Compare rule results and stored quarters with the previous run of this workflow."""
        if prior is None:
            return {"first_run": True}
        def by_type(report_steps):
            return {s["type"]: s for s in report_steps}
        old, new = by_type(prior["steps"]), by_type(steps)
        changes = {"first_run": False, "previous_as_of": prior["as_of"], "rule_results": [], "new_quarters": {},
                   "rule_version": None}
        if "evaluate_rules" in old and "evaluate_rules" in new:
            o, n = old["evaluate_rules"]["result"], new["evaluate_rules"]["result"]
            ors, nrs = o.get("rule_set") or {}, n.get("rule_set") or {}
            ov, nv = ors.get("version"), nrs.get("version")
            # Compare content too: the same number can never mean different rules, but be explicit.
            if ov != nv or ors.get("rules_sha256") != nrs.get("rules_sha256"):
                changes["rule_version"] = {"from": ov, "to": nv,
                                           "rules_changed": ors.get("rules_sha256") != nrs.get("rules_sha256")}
            before = {c["entity_id"]: c for c in o.get("companies", [])}
            for company in n.get("companies", []):
                prev = before.get(company["entity_id"])
                if prev and prev["status"] != company["status"]:
                    changes["rule_results"].append({"entity_id": company["entity_id"], "from": prev["status"], "to": company["status"]})
        if "load_history" in old and "load_history" in new:
            for entity, item in new["load_history"]["result"].get("companies", {}).items():
                gained = sorted(set(item.get("quarters_on_file") or []) -
                                set((old["load_history"]["result"].get("companies", {}).get(entity) or {}).get("quarters_on_file") or []))
                if gained:
                    changes["new_quarters"][entity] = gained
        return changes
