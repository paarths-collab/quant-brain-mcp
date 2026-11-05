"""Starter-rule guardrail, deleting rules, running specific rules and permanent (Postgres) storage."""
import os
import uuid

import pytest

from quant_brain.core.rule_sets import EXAMPLE_RULES, RuleSets
from tests.test_rule_sets import AS_OF, GROWTH, PROFIT, accept, db  # noqa: F401  (fixture)

MARGIN = {"id": "margin", "metric": "net_margin", "operator": "gte", "threshold": "15", "period": "quarterly", "tier": "nice"}


def test_no_rules_prepares_one_inactive_starter_draft(db):
    rules = RuleSets(db)
    first = rules.evaluate("alice", ["IN:SYNTH"], AS_OF)
    assert first["status"] == "no_rules" and first["companies"] == []
    draft = first["draft"]
    assert draft["proposed_by"] == "quant_brain_starter" and draft["status"] == "pending"
    assert [r["id"] for r in draft["rules"]] == [r["id"] for r in EXAMPLE_RULES]
    assert "nothing is active until you accept" in first["advice"]
    # Asking again reuses the same draft instead of piling up new ones.
    assert rules.evaluate("alice", ["IN:SYNTH"], AS_OF)["draft"]["id"] == draft["id"]
    assert rules.get_rules("alice")["rule_sets"] == []  # still nothing active
    rules.decide("alice", draft["id"], "accept")
    assert rules.evaluate("alice", ["IN:SYNTH"], AS_OF)["status"] == "evaluated"


def test_run_specific_rules_only(db):
    rules = RuleSets(db)
    accept(rules, rules.set_rules("alice", "default", [PROFIT, GROWTH, MARGIN]))
    full = rules.evaluate("alice", ["IN:SYNTH"], AS_OF)
    only = rules.evaluate("alice", ["IN:SYNTH"], AS_OF, rule_ids=["growth"])
    assert full["companies"][0]["status"] == "fail"  # loss-making
    assert only["companies"][0]["status"] == "pass" and only["rule_set"]["only_rules"] == ["growth"]
    assert [i["id"] for i in only["companies"][0]["must"]] == ["growth"]
    assert only["evaluation_sha256"] != full["evaluation_sha256"]
    for bad, message in [(["missing"], "unknown rule ids"), (["margin"], "must"), ([], "at least one")]:
        with pytest.raises(ValueError, match=message):
            rules.evaluate("alice", ["IN:SYNTH"], AS_OF, rule_ids=bad)


def test_delete_rules_and_whole_set_need_approval(db):
    rules = RuleSets(db)
    accept(rules, rules.set_rules("alice", "default", [PROFIT, GROWTH]))
    with pytest.raises(ValueError, match="delete_rule_set"):
        rules.delete_rules("alice", "default", ["profitable", "growth"])
    removal = rules.delete_rules("alice", "default", ["growth"])
    assert removal["changes"]["removed"] == ["growth"]
    assert rules.get_rules("alice", "default")["version"] == 1  # not applied yet
    accept(rules, removal)
    assert [r["id"] for r in rules.get_rules("alice", "default")["rules"]] == ["profitable"]

    deletion = rules.delete_rule_set("alice", "default", reason="starting over")
    assert deletion["status"] == "pending_approval" and deletion["changes"]["delete_rule_set"] == "default"
    assert rules.get_rules("alice", "default")["version"] == 2  # still there
    done = rules.decide("alice", deletion["draft"]["id"], "accept")
    assert done["status"] == "deleted"
    assert rules.get_rules("alice")["rule_sets"] == []
    assert rules.evaluate("alice", ["IN:SYNTH"], AS_OF)["status"] == "no_rules"
    with pytest.raises(ValueError, match="does not exist"):
        rules.delete_rule_set("alice", "default")


@pytest.mark.skipif(not os.getenv("TEST_DATABASE_URL"), reason="set TEST_DATABASE_URL to a disposable PostgreSQL database")
def test_rules_and_workflows_persist_in_postgres(tmp_path, monkeypatch):
    from quant_brain.core.workflows import Workflows
    monkeypatch.setenv("QUANT_RULES_DATABASE_URL", os.environ["TEST_DATABASE_URL"])
    owner = "pg-" + uuid.uuid4().hex[:8]
    first = RuleSets(tmp_path / "one.sqlite3")
    accept_owner = lambda p: first.decide(owner, p["draft"]["id"], "accept")  # noqa: E731
    accept_owner(first.set_rules(owner, "default", [PROFIT, GROWTH]))
    accept_owner(first.update_rules(owner, "default", changes=[{"id": "growth", "threshold": "12"}]))
    Workflows(tmp_path / "one.sqlite3").save_workflow(owner, "monthly", {"companies": ["IN:SYNTH"], "steps": [{"type": "financials"}]})
    # A different local file (as after a restart that wiped the disk) still sees everything.
    second = RuleSets(tmp_path / "fresh-after-restart.sqlite3")
    saved = second.get_rules(owner, "default")
    assert saved["storage"] == "postgres" and saved["storage_permanent"] is True
    assert saved["version"] == 2 and saved["rules"][1]["threshold"] == "12"
    assert Workflows(tmp_path / "fresh-after-restart.sqlite3").get_workflows(owner, "monthly")["version"] == 1
    accept_owner(second.delete_rule_set(owner, "default"))
    assert second.get_rules(owner)["rule_sets"] == []


def test_versions_never_repeat_after_delete_and_recreate(db):
    from quant_brain.core.workflows import Workflows
    rules = RuleSets(db)
    accept(rules, rules.set_rules("alice", "default", [PROFIT]))
    accept(rules, rules.add_rules("alice", "default", [GROWTH]))
    deleted = rules.decide("alice", rules.delete_rule_set("alice", "default")["draft"]["id"], "accept")
    assert deleted["rule_set"]["deleted_versions"] == 2
    recreated = accept(rules, rules.set_rules("alice", "default", [GROWTH]))
    assert recreated["rule_set"]["version"] == 3  # never reuses 1 or 2
    with pytest.raises(ValueError, match="no rule set 'default' version 1"):
        rules.get_rules("alice", "default", version=1)  # a pinned old version cannot silently mean new rules
    flows = Workflows(db)
    flows.save_workflow("alice", "pinned", {"companies": ["IN:SYNTH"], "rule_version": 1, "steps": [{"type": "evaluate_rules"}]})
    run = flows.run_workflow("alice", "pinned", as_of=AS_OF)
    assert run["steps"][0]["status"] == "failed" and "version 1" in run["steps"][0]["result"]["error"]


def test_subset_hash_ignores_duplicates_and_full_hash_is_stable(db):
    import hashlib, json
    rules = RuleSets(db)
    accept(rules, rules.set_rules("alice", "default", [PROFIT, GROWTH]))
    one = rules.evaluate("alice", ["IN:SYNTH"], AS_OF, rule_ids=["growth"])
    two = rules.evaluate("alice", ["IN:SYNTH"], AS_OF, rule_ids=["growth", "growth"])
    assert one["evaluation_sha256"] == two["evaluation_sha256"]
    full = rules.evaluate("alice", ["IN:SYNTH"], AS_OF)
    # The full-set hash keeps the earlier formula (no subset component), so stored reports still reproduce.
    def sig(i):
        return [i["id"], i["status"], i.get("value"), [sig(c) for c in i.get("rules", [])]]
    c = full["companies"][0]
    expected = hashlib.sha256(json.dumps([full["rule_set"]["rules_sha256"], AS_OF,
                                          [(c["entity_id"], c["status"], [sig(i) for i in c["must"] + c["nice_to_have"]])]],
                                         sort_keys=True).encode()).hexdigest()
    assert full["evaluation_sha256"] == expected


def test_concurrent_first_evaluations_share_one_starter(db):
    import threading
    rules, results = RuleSets(db), []
    threads = [threading.Thread(target=lambda: results.append(rules.evaluate("alice", ["IN:SYNTH"], AS_OF))) for _ in range(4)]
    [t.start() for t in threads]; [t.join() for t in threads]
    assert len({r["draft"]["id"] for r in results}) == 1
    assert len(rules.get_rules("alice")["pending_drafts"]) == 1


def test_unknown_set_name_with_other_sets_gives_advice_not_a_draft(db):
    rules = RuleSets(db)
    accept(rules, rules.set_rules("alice", "long-term", [PROFIT]))
    result = rules.evaluate("alice", ["IN:SYNTH"], AS_OF, name="lnog-term")
    assert result["status"] == "no_rules" and "draft" not in result and result["your_rule_sets"] == ["long-term"]
    assert rules.get_rules("alice")["pending_drafts"] == []


def test_pending_limit_falls_back_to_plain_advice_and_replacing_a_draft_is_allowed(db, monkeypatch):
    import quant_brain.core.rule_sets as rs
    monkeypatch.setattr(rs, "MAX_PENDING_DRAFTS", 2)
    rules = RuleSets(db)
    rules.set_rules("alice", "a", [PROFIT]); rules.set_rules("alice", "b", [PROFIT])
    assert rules.set_rules("alice", "b", [GROWTH])["status"] == "pending_approval"  # replaces b's draft
    result = rules.evaluate("alice", ["IN:SYNTH"], AS_OF)
    assert result["status"] == "no_rules" and "draft" not in result


def test_storage_details_do_not_overwrite_the_version_note(db):
    rules = RuleSets(db)
    accept(rules, rules.set_rules("alice", "default", [PROFIT], note="my first rules"))
    saved = rules.get_rules("alice", "default")
    assert saved["note"] == "my first rules" and saved["storage"] == "local_file" and "QUANT_RULES_DATABASE_URL" in saved["storage_note"]


def test_starter_uses_usd_for_us_companies(db):
    draft = RuleSets(db).evaluate("alice", ["US:0000000001"], AS_OF)["draft"]
    assert {r.get("currency") for r in draft["rules"] if r.get("currency")} == {"USD"}


def test_delete_dialog_says_it_is_permanent(db, monkeypatch):
    from tests.test_rule_sets import as_alice  # noqa: F401
    from quant_brain.core.http_security import authenticated_owner
    from quant_brain.core import thesis_runtime
    from quant_brain.mcp import server

    class Store:
        path = db

    class Service:
        store = Store()

    monkeypatch.setattr(thesis_runtime, "get_thesis_service", lambda: Service())
    token = authenticated_owner.set("alice")
    try:
        rules = RuleSets(db)
        accept(rules, rules.set_rules("alice", "default", [PROFIT]))
        asked = []
        monkeypatch.setattr(server, "_ask_user", lambda message, schema: asked.append((message, schema)) or None)
        assert server.delete_rule_set("default")["status"] == "pending_approval"
        message, schema = asked[0]
        assert "PERMANENTLY DELETE" in message and "cannot be undone" in message and schema is server._RuleDeletion
    finally:
        authenticated_owner.reset(token)


@pytest.mark.skipif(not os.getenv("TEST_DATABASE_URL"), reason="set TEST_DATABASE_URL to a disposable PostgreSQL database")
def test_concurrent_first_use_of_a_fresh_postgres_schema(tmp_path, monkeypatch):
    import threading
    import psycopg2
    import quant_brain.core.durable_db as durable_db
    schema = "qb_" + uuid.uuid4().hex[:10]
    admin = psycopg2.connect(os.environ["TEST_DATABASE_URL"]); admin.autocommit = True
    admin.cursor().execute(f"CREATE SCHEMA {schema}")
    try:
        monkeypatch.setenv("QUANT_RULES_DATABASE_URL", os.environ["TEST_DATABASE_URL"] + f"?options=-csearch_path%3D{schema}")
        monkeypatch.setattr(durable_db, "_SCHEMA_READY", set())
        errors = []
        def first_use():
            try:
                RuleSets(tmp_path / "x.sqlite3").get_rules("pg-first")
            except Exception as exc:  # pragma: no cover - reported below
                errors.append(repr(exc))
        threads = [threading.Thread(target=first_use) for _ in range(8)]
        [t.start() for t in threads]; [t.join() for t in threads]
        assert errors == []
    finally:
        admin.cursor().execute(f"DROP SCHEMA {schema} CASCADE"); admin.close()
