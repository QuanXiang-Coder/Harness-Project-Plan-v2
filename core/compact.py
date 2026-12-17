"""Short navigation summaries. Original rules and execution constraints stay intact."""
import json

from .common import require, sha, text
from .db import one, rows


def source(db):
    active = rows(db, "SELECT r.*,s.status FROM rule_revisions r JOIN rule_state s USING(rule_id,rule_rev) "
                       "WHERE s.status='active' ORDER BY r.rule_id,r.rule_rev")
    relations = rows(db, "SELECT * FROM rule_relations ORDER BY relation_id")
    deprecated = rows(db, "SELECT r.rule_id,r.rule_rev,r.content_sha256 FROM rule_revisions r JOIN rule_state s "
                        "USING(rule_id,rule_rev) WHERE s.status='deprecated' ORDER BY r.rule_id,r.rule_rev")
    return dict(active=active, relations=relations, deprecated=deprecated)


def preview(db):
    data = source(db)
    return dict(source_digest=sha(data), summary_kind="extractive_preview", authoritative=False,
                summaries=[dict(rule_id=r["rule_id"], rule_rev=r["rule_rev"],
                                summary=" ".join(r["content"].split())[:140] +
                                ("…" if len(" ".join(r["content"].split())) > 140 else "")) for r in data["active"]],
                archive_index=data["deprecated"],
                notice="摘要仅用于导航，不能替代原规则、作用范围或例外。执行仍读取完整 Tier 1。")


def apply(engine, payload):
    require(set(payload) == {"source_digest", "summaries"}, "compact payload needs source_digest and summaries only")
    proposal = preview(engine.db)
    require(payload["source_digest"] == proposal["source_digest"], "rules changed since compact preview")
    require(isinstance(payload["summaries"], list), "summaries must be a list")
    expected = {(r["rule_id"], r["rule_rev"]) for r in proposal["summaries"]}
    found = set()
    for r in payload["summaries"]:
        require(isinstance(r, dict) and set(r) == {"rule_id", "rule_rev", "summary"}, "summary cannot redefine scope or relationships")
        key = (r["rule_id"], r["rule_rev"])
        require(key in expected and key not in found, "unknown, stale or duplicate summary reference")
        require(text(r["summary"]) and len(r["summary"]) <= 160, "summary needs 1..160 characters")
        found.add(key)
    require(found == expected, "summary omitted active rules")
    data = dict(source_digest=proposal["source_digest"], summaries=payload["summaries"],
                archive_index=proposal["archive_index"], summary_kind="submitted_navigation_summary", authoritative=False)
    engine.event("rules_compacted", data=data)
    return dict(compacted=len(found), deprecated_indexed=len(data["archive_index"]), originals_deleted=0,
                source_digest=data["source_digest"], authoritative=False)


def current(db):
    row = one(db, "SELECT detail_json FROM events WHERE event_type='rules_compacted' ORDER BY event_id DESC LIMIT 1")
    if not row:
        return dict(status="not_compacted", summaries=[], archive_index=[])
    data = json.loads(row["detail_json"])
    valid = data["source_digest"] == sha(source(db))
    return dict(data, status="current" if valid else "stale", summaries=data["summaries"] if valid else [],
                expand="start --query rule --id RULE_ID")
