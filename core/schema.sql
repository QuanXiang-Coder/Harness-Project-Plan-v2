PRAGMA foreign_keys=ON;
PRAGMA journal_mode=WAL;
PRAGMA busy_timeout=5000;

CREATE TABLE project_state(
 singleton INTEGER PRIMARY KEY CHECK(singleton=1),
 project_id TEXT NOT NULL UNIQUE,
 schema_version INTEGER NOT NULL,
 engine_version TEXT NOT NULL,
 state_rev INTEGER NOT NULL DEFAULT 0 CHECK(state_rev>=0),
 active_plan TEXT,
 FOREIGN KEY(active_plan) REFERENCES plan_versions(version_id)
);
CREATE TABLE runs(
 run_id TEXT PRIMARY KEY,
 turn_id TEXT NOT NULL,
 actor_id TEXT NOT NULL,
 actor_origin TEXT NOT NULL CHECK(actor_origin IN('model','host','local_operator','migration')),
 started_at TEXT NOT NULL,
 finished_at TEXT,
 state TEXT NOT NULL CHECK(state IN('running','committed','interrupted','failed')),
 request_id TEXT NOT NULL UNIQUE,
 request_digest TEXT NOT NULL,
 result_json TEXT
);
CREATE TABLE inputs(
 input_id TEXT PRIMARY KEY,
 raw_text TEXT NOT NULL CHECK(length(raw_text)>0),
 source_ref TEXT NOT NULL,
 raw_sha256 TEXT NOT NULL,
 redacted INTEGER NOT NULL CHECK(redacted IN(0,1)),
 status TEXT NOT NULL CHECK(status IN('captured','triaged_to_decision','applied','deferred','no_action')),
 capture_run TEXT NOT NULL REFERENCES runs(run_id),
 created_at TEXT NOT NULL
);
CREATE TABLE input_dispositions(
 disposition_id TEXT PRIMARY KEY,
 input_id TEXT NOT NULL REFERENCES inputs(input_id),
 disposition_type TEXT NOT NULL CHECK(disposition_type IN('triaged_to_decision','applied','deferred','no_action')),
 reason TEXT NOT NULL CHECK(length(trim(reason))>0),
 run_id TEXT NOT NULL REFERENCES runs(run_id),
 supersedes TEXT REFERENCES input_dispositions(disposition_id),
 created_at TEXT NOT NULL
);
CREATE TABLE disposition_refs(
 disposition_id TEXT NOT NULL REFERENCES input_dispositions(disposition_id),
 ref_key TEXT NOT NULL,
 rule_id TEXT, rule_rev INTEGER,
 plan_version TEXT,
 item_id TEXT,
 decision_id TEXT REFERENCES decisions(decision_id),
 PRIMARY KEY(disposition_id,ref_key),
 FOREIGN KEY(rule_id,rule_rev) REFERENCES rule_revisions(rule_id,rule_rev),
 FOREIGN KEY(plan_version) REFERENCES plan_versions(version_id),
 FOREIGN KEY(plan_version,item_id) REFERENCES plan_items(plan_version,item_id),
 CHECK(
  (rule_id IS NOT NULL AND rule_rev IS NOT NULL AND plan_version IS NULL AND item_id IS NULL AND decision_id IS NULL)
  OR (rule_id IS NULL AND rule_rev IS NULL AND plan_version IS NOT NULL AND decision_id IS NULL)
  OR (rule_id IS NULL AND rule_rev IS NULL AND plan_version IS NULL AND item_id IS NULL AND decision_id IS NOT NULL)
 )
);
CREATE TABLE plan_versions(
 version_id TEXT PRIMARY KEY,
 goal TEXT NOT NULL,
 non_goals_json TEXT NOT NULL,
 snapshot_json TEXT NOT NULL,
 snapshot_sha256 TEXT NOT NULL,
 approval_source TEXT NOT NULL,
 previous_version TEXT REFERENCES plan_versions(version_id),
 created_run TEXT NOT NULL REFERENCES runs(run_id),
 approved_at TEXT NOT NULL
);
CREATE TABLE plan_items(
 plan_version TEXT NOT NULL REFERENCES plan_versions(version_id),
 item_id TEXT NOT NULL,
 parent_id TEXT,
 kind TEXT NOT NULL CHECK(kind IN('plan','task','gate')),
 title TEXT NOT NULL,
 objective TEXT NOT NULL,
 required INTEGER NOT NULL CHECK(required IN(0,1)),
 sort_order INTEGER NOT NULL DEFAULT 0,
 status TEXT NOT NULL CHECK(status IN('todo','doing','blocked','stale','verified','accepted')),
 PRIMARY KEY(plan_version,item_id),
 FOREIGN KEY(plan_version,parent_id) REFERENCES plan_items(plan_version,item_id),
 CHECK(parent_id IS NULL OR parent_id<>item_id)
);
CREATE TABLE task_edges(
 plan_version TEXT NOT NULL,
 dependent_id TEXT NOT NULL,
 prerequisite_id TEXT NOT NULL,
 edge_type TEXT NOT NULL CHECK(edge_type IN('artifact_dep','verify_dep','order_only')),
 PRIMARY KEY(plan_version,dependent_id,prerequisite_id,edge_type),
 FOREIGN KEY(plan_version,dependent_id) REFERENCES plan_items(plan_version,item_id),
 FOREIGN KEY(plan_version,prerequisite_id) REFERENCES plan_items(plan_version,item_id),
 CHECK(dependent_id<>prerequisite_id)
);
CREATE TABLE rule_revisions(
 rule_id TEXT NOT NULL,
 rule_rev INTEGER NOT NULL CHECK(rule_rev>=1),
 keyword TEXT NOT NULL,
 aliases_json TEXT NOT NULL,
 scope_json TEXT NOT NULL,
 content TEXT NOT NULL,
 source_type TEXT NOT NULL CHECK(source_type IN('EXTRACTED','INFERRED')),
 content_sha256 TEXT NOT NULL,
 created_run TEXT NOT NULL REFERENCES runs(run_id),
 PRIMARY KEY(rule_id,rule_rev)
);
CREATE TABLE rule_state(
 rule_id TEXT NOT NULL,
 rule_rev INTEGER NOT NULL,
 status TEXT NOT NULL CHECK(status IN('candidate','active','deprecated')),
 confirmation_source TEXT,
 effective_run TEXT NOT NULL REFERENCES runs(run_id),
 PRIMARY KEY(rule_id,rule_rev),
 FOREIGN KEY(rule_id,rule_rev) REFERENCES rule_revisions(rule_id,rule_rev),
 CHECK(status<>'active' OR confirmation_source IS NOT NULL)
);
CREATE UNIQUE INDEX one_active_revision ON rule_state(rule_id) WHERE status='active';
CREATE TABLE rule_sources(
 rule_id TEXT NOT NULL,
 rule_rev INTEGER NOT NULL,
 input_id TEXT NOT NULL REFERENCES inputs(input_id),
 source_span_json TEXT NOT NULL,
 PRIMARY KEY(rule_id,rule_rev,input_id),
 FOREIGN KEY(rule_id,rule_rev) REFERENCES rule_revisions(rule_id,rule_rev)
);
CREATE TABLE rule_relations(
 relation_id TEXT PRIMARY KEY,
 source_id TEXT NOT NULL,
 source_rev INTEGER NOT NULL,
 target_id TEXT NOT NULL,
 target_rev INTEGER NOT NULL,
 relation_type TEXT NOT NULL CHECK(relation_type IN('REPLACES','EXCEPTS','CONFLICTS')),
 decision_id TEXT REFERENCES decisions(decision_id),
 created_run TEXT NOT NULL REFERENCES runs(run_id),
 FOREIGN KEY(source_id,source_rev) REFERENCES rule_revisions(rule_id,rule_rev),
 FOREIGN KEY(target_id,target_rev) REFERENCES rule_revisions(rule_id,rule_rev),
 UNIQUE(source_id,source_rev,target_id,target_rev,relation_type),
 CHECK(source_id<>target_id OR source_rev<>target_rev)
);
CREATE TABLE task_rules(
 plan_version TEXT NOT NULL,
 task_id TEXT NOT NULL,
 rule_id TEXT NOT NULL,
 rule_rev INTEGER NOT NULL,
 PRIMARY KEY(plan_version,task_id,rule_id,rule_rev),
 FOREIGN KEY(plan_version,task_id) REFERENCES plan_items(plan_version,item_id),
 FOREIGN KEY(rule_id,rule_rev) REFERENCES rule_revisions(rule_id,rule_rev)
);
CREATE TABLE criteria(
 plan_version TEXT NOT NULL,
 task_id TEXT NOT NULL,
 criterion_id TEXT NOT NULL,
 description TEXT NOT NULL,
 check_kind TEXT NOT NULL CHECK(check_kind IN('command','human')),
 command_json TEXT,
 expected_json TEXT NOT NULL,
 watch_paths_json TEXT NOT NULL,
 criterion_sha256 TEXT NOT NULL,
 PRIMARY KEY(plan_version,task_id,criterion_id),
 FOREIGN KEY(plan_version,task_id) REFERENCES plan_items(plan_version,item_id),
 CHECK((check_kind='command' AND command_json IS NOT NULL) OR (check_kind='human' AND command_json IS NULL))
);
CREATE TABLE criterion_rules(
 plan_version TEXT NOT NULL,
 task_id TEXT NOT NULL,
 criterion_id TEXT NOT NULL,
 rule_id TEXT NOT NULL,
 rule_rev INTEGER NOT NULL,
 PRIMARY KEY(plan_version,task_id,criterion_id,rule_id,rule_rev),
 FOREIGN KEY(plan_version,task_id,criterion_id) REFERENCES criteria(plan_version,task_id,criterion_id),
 FOREIGN KEY(plan_version,task_id,rule_id,rule_rev) REFERENCES task_rules(plan_version,task_id,rule_id,rule_rev)
);
CREATE TABLE decisions(
 decision_id TEXT PRIMARY KEY,
 input_id TEXT REFERENCES inputs(input_id),
 plan_version TEXT REFERENCES plan_versions(version_id),
 task_id TEXT,
 rule_id TEXT, rule_rev INTEGER,
 question TEXT NOT NULL,
 options_json TEXT NOT NULL,
 blocks_json TEXT NOT NULL,
 status TEXT NOT NULL CHECK(status IN('pending','resolved')),
 resolution TEXT,
 resolution_source TEXT,
 dissent_note TEXT,
 created_run TEXT NOT NULL REFERENCES runs(run_id),
 resolved_run TEXT REFERENCES runs(run_id),
 FOREIGN KEY(plan_version,task_id) REFERENCES plan_items(plan_version,item_id),
 FOREIGN KEY(rule_id,rule_rev) REFERENCES rule_revisions(rule_id,rule_rev),
 CHECK(task_id IS NULL OR plan_version IS NOT NULL),
 CHECK((rule_id IS NULL)=(rule_rev IS NULL)),
 CHECK(status<>'resolved' OR (resolution IS NOT NULL AND resolution_source IS NOT NULL AND resolved_run IS NOT NULL))
);
CREATE TABLE attempts(
 attempt_id TEXT PRIMARY KEY,
 plan_version TEXT NOT NULL,
 task_id TEXT NOT NULL,
 run_id TEXT NOT NULL REFERENCES runs(run_id),
 criteria_digest TEXT NOT NULL,
 rule_version_set_json TEXT NOT NULL,
 artifact_before_json TEXT NOT NULL,
 artifact_after_json TEXT,
 dependency_evidence_json TEXT NOT NULL,
 state TEXT NOT NULL CHECK(state IN('running','passed','failed','interrupted')),
 error_type TEXT CHECK(error_type IN('environment','business','runner','interrupted')),
 error_fingerprint TEXT,
 error_reason TEXT,
 started_at TEXT NOT NULL,
 finished_at TEXT,
 FOREIGN KEY(plan_version,task_id) REFERENCES plan_items(plan_version,item_id)
);
CREATE TABLE evidence(
 evidence_id TEXT PRIMARY KEY,
 attempt_id TEXT NOT NULL REFERENCES attempts(attempt_id),
 plan_version TEXT NOT NULL,
 task_id TEXT NOT NULL,
 criterion_id TEXT NOT NULL,
 run_id TEXT NOT NULL REFERENCES runs(run_id),
 criterion_sha256 TEXT NOT NULL,
 rule_version_set_json TEXT NOT NULL,
 artifact_hashes_json TEXT NOT NULL,
 dependency_evidence_json TEXT NOT NULL,
 check_command_json TEXT,
 exit_code INTEGER,
 outcome TEXT NOT NULL CHECK(outcome IN('passed','failed','unverified')),
 stdout_path TEXT,
 stdout_sha256 TEXT,
 stdout_snippet TEXT,
 stderr_path TEXT,
 stderr_sha256 TEXT,
 diff_summary TEXT,
 artifact_summary TEXT NOT NULL,
 created_at TEXT NOT NULL,
 FOREIGN KEY(plan_version,task_id,criterion_id) REFERENCES criteria(plan_version,task_id,criterion_id)
);
CREATE TABLE rule_coverage(
 evidence_id TEXT NOT NULL REFERENCES evidence(evidence_id),
 rule_id TEXT NOT NULL,
 rule_rev INTEGER NOT NULL,
 explanation TEXT NOT NULL,
 PRIMARY KEY(evidence_id,rule_id,rule_rev),
 FOREIGN KEY(rule_id,rule_rev) REFERENCES rule_revisions(rule_id,rule_rev)
);
CREATE TABLE reviews(
 review_id TEXT PRIMARY KEY,
 plan_version TEXT NOT NULL REFERENCES plan_versions(version_id),
 run_id TEXT NOT NULL REFERENCES runs(run_id),
 subject_digest TEXT NOT NULL,
 rule_version_set_json TEXT NOT NULL,
 artifact_hashes_json TEXT NOT NULL,
 reviewer_source_json TEXT NOT NULL,
 trust_class TEXT NOT NULL CHECK(trust_class IN('model_submitted_review','verified_human','verified_independent_reviewer','unattested_claim')),
 verifier_id TEXT,
 verified_receipt_json TEXT,
 gap_report TEXT NOT NULL,
 created_at TEXT NOT NULL,
 CHECK(trust_class NOT IN('verified_human','verified_independent_reviewer') OR
       (verifier_id IS NOT NULL AND verified_receipt_json IS NOT NULL))
);
CREATE TABLE review_items(
 review_id TEXT NOT NULL REFERENCES reviews(review_id),
 evidence_id TEXT NOT NULL REFERENCES evidence(evidence_id),
 PRIMARY KEY(review_id,evidence_id)
);
CREATE TABLE acceptances(
 acceptance_id TEXT PRIMARY KEY,
 review_id TEXT NOT NULL REFERENCES reviews(review_id),
 plan_version TEXT NOT NULL REFERENCES plan_versions(version_id),
 task_id TEXT,
 run_id TEXT NOT NULL REFERENCES runs(run_id),
 rule_version_set_json TEXT NOT NULL,
 artifact_hashes_json TEXT NOT NULL,
 subject_digest TEXT NOT NULL,
 reviewer_source_json TEXT NOT NULL,
 accepted_at TEXT NOT NULL,
 FOREIGN KEY(plan_version,task_id) REFERENCES plan_items(plan_version,item_id)
);
CREATE TABLE rule_acks(
 run_id TEXT NOT NULL REFERENCES runs(run_id),
 plan_version TEXT NOT NULL,
 task_id TEXT NOT NULL,
 rule_bundle_digest TEXT NOT NULL,
 ack_source TEXT NOT NULL,
 PRIMARY KEY(run_id,plan_version,task_id),
 FOREIGN KEY(plan_version,task_id) REFERENCES plan_items(plan_version,item_id)
);
CREATE TABLE events(
 event_id INTEGER PRIMARY KEY,
 run_id TEXT NOT NULL REFERENCES runs(run_id),
 turn_id TEXT NOT NULL,
 plan_version TEXT,
 task_id TEXT,
 input_ref TEXT REFERENCES inputs(input_id),
 event_type TEXT NOT NULL,
 from_state TEXT,
 to_state TEXT,
 reply_summary TEXT,
 actions_and_checks_json TEXT NOT NULL,
 detail_json TEXT NOT NULL,
 created_at TEXT NOT NULL,
 FOREIGN KEY(plan_version) REFERENCES plan_versions(version_id),
 FOREIGN KEY(plan_version,task_id) REFERENCES plan_items(plan_version,item_id),
 CHECK(task_id IS NULL OR plan_version IS NOT NULL)
);
CREATE TABLE migrations(
 migration_id TEXT PRIMARY KEY,
 source_schema TEXT NOT NULL,
 target_schema INTEGER NOT NULL,
 source_digest TEXT NOT NULL,
 backup_path TEXT NOT NULL,
 backup_digest TEXT NOT NULL,
 engine_version TEXT NOT NULL,
 result TEXT NOT NULL,
 completed_at TEXT NOT NULL
);
CREATE INDEX events_task ON events(plan_version,task_id,event_id);
CREATE INDEX events_turn ON events(turn_id,event_id);
CREATE INDEX evidence_task ON evidence(plan_version,task_id,created_at);
CREATE INDEX input_status ON inputs(status,created_at);
CREATE INDEX edge_upstream ON task_edges(plan_version,prerequisite_id,edge_type);
CREATE INDEX sources_input ON rule_sources(input_id);
CREATE INDEX rules_target ON rule_relations(target_id,target_rev,relation_type);
CREATE INDEX pending_decisions ON decisions(status,plan_version,task_id);
CREATE INDEX attempts_task ON attempts(plan_version,task_id,started_at);
CREATE TRIGGER freeze_plan_versions_update BEFORE UPDATE ON plan_versions
BEGIN SELECT RAISE(ABORT,'immutable plan_versions'); END;
CREATE TRIGGER freeze_plan_versions_delete BEFORE DELETE ON plan_versions
BEGIN SELECT RAISE(ABORT,'immutable plan_versions'); END;
CREATE TRIGGER freeze_rule_revisions_update BEFORE UPDATE ON rule_revisions
BEGIN SELECT RAISE(ABORT,'immutable rule_revisions'); END;
CREATE TRIGGER freeze_rule_revisions_delete BEFORE DELETE ON rule_revisions
BEGIN SELECT RAISE(ABORT,'immutable rule_revisions'); END;
CREATE TRIGGER freeze_rule_sources_update BEFORE UPDATE ON rule_sources
BEGIN SELECT RAISE(ABORT,'immutable rule_sources'); END;
CREATE TRIGGER freeze_rule_sources_delete BEFORE DELETE ON rule_sources
BEGIN SELECT RAISE(ABORT,'immutable rule_sources'); END;
CREATE TRIGGER freeze_rule_relations_update BEFORE UPDATE ON rule_relations
BEGIN SELECT RAISE(ABORT,'immutable rule_relations'); END;
CREATE TRIGGER freeze_rule_relations_delete BEFORE DELETE ON rule_relations
BEGIN SELECT RAISE(ABORT,'immutable rule_relations'); END;
CREATE TRIGGER freeze_input_dispositions_update BEFORE UPDATE ON input_dispositions
BEGIN SELECT RAISE(ABORT,'immutable input_dispositions'); END;
CREATE TRIGGER freeze_input_dispositions_delete BEFORE DELETE ON input_dispositions
BEGIN SELECT RAISE(ABORT,'immutable input_dispositions'); END;
CREATE TRIGGER freeze_disposition_refs_update BEFORE UPDATE ON disposition_refs
BEGIN SELECT RAISE(ABORT,'immutable disposition_refs'); END;
CREATE TRIGGER freeze_disposition_refs_delete BEFORE DELETE ON disposition_refs
BEGIN SELECT RAISE(ABORT,'immutable disposition_refs'); END;
CREATE TRIGGER freeze_task_edges_update BEFORE UPDATE ON task_edges
BEGIN SELECT RAISE(ABORT,'immutable task_edges'); END;
CREATE TRIGGER freeze_task_edges_delete BEFORE DELETE ON task_edges
BEGIN SELECT RAISE(ABORT,'immutable task_edges'); END;
CREATE TRIGGER freeze_task_rules_update BEFORE UPDATE ON task_rules
BEGIN SELECT RAISE(ABORT,'immutable task_rules'); END;
CREATE TRIGGER freeze_task_rules_delete BEFORE DELETE ON task_rules
BEGIN SELECT RAISE(ABORT,'immutable task_rules'); END;
CREATE TRIGGER freeze_criteria_update BEFORE UPDATE ON criteria
BEGIN SELECT RAISE(ABORT,'immutable criteria'); END;
CREATE TRIGGER freeze_criteria_delete BEFORE DELETE ON criteria
BEGIN SELECT RAISE(ABORT,'immutable criteria'); END;
CREATE TRIGGER freeze_criterion_rules_update BEFORE UPDATE ON criterion_rules
BEGIN SELECT RAISE(ABORT,'immutable criterion_rules'); END;
CREATE TRIGGER freeze_criterion_rules_delete BEFORE DELETE ON criterion_rules
BEGIN SELECT RAISE(ABORT,'immutable criterion_rules'); END;
CREATE TRIGGER freeze_evidence_update BEFORE UPDATE ON evidence
BEGIN SELECT RAISE(ABORT,'immutable evidence'); END;
CREATE TRIGGER freeze_evidence_delete BEFORE DELETE ON evidence
BEGIN SELECT RAISE(ABORT,'immutable evidence'); END;
CREATE TRIGGER freeze_rule_coverage_update BEFORE UPDATE ON rule_coverage
BEGIN SELECT RAISE(ABORT,'immutable rule_coverage'); END;
CREATE TRIGGER freeze_rule_coverage_delete BEFORE DELETE ON rule_coverage
BEGIN SELECT RAISE(ABORT,'immutable rule_coverage'); END;
CREATE TRIGGER freeze_reviews_update BEFORE UPDATE ON reviews
BEGIN SELECT RAISE(ABORT,'immutable reviews'); END;
CREATE TRIGGER freeze_reviews_delete BEFORE DELETE ON reviews
BEGIN SELECT RAISE(ABORT,'immutable reviews'); END;
CREATE TRIGGER freeze_review_items_update BEFORE UPDATE ON review_items
BEGIN SELECT RAISE(ABORT,'immutable review_items'); END;
CREATE TRIGGER freeze_review_items_delete BEFORE DELETE ON review_items
BEGIN SELECT RAISE(ABORT,'immutable review_items'); END;
CREATE TRIGGER freeze_acceptances_update BEFORE UPDATE ON acceptances
BEGIN SELECT RAISE(ABORT,'immutable acceptances'); END;
CREATE TRIGGER freeze_acceptances_delete BEFORE DELETE ON acceptances
BEGIN SELECT RAISE(ABORT,'immutable acceptances'); END;
CREATE TRIGGER freeze_rule_acks_update BEFORE UPDATE ON rule_acks
BEGIN SELECT RAISE(ABORT,'immutable rule_acks'); END;
CREATE TRIGGER freeze_rule_acks_delete BEFORE DELETE ON rule_acks
BEGIN SELECT RAISE(ABORT,'immutable rule_acks'); END;
CREATE TRIGGER freeze_events_update BEFORE UPDATE ON events
BEGIN SELECT RAISE(ABORT,'immutable events'); END;
CREATE TRIGGER freeze_events_delete BEFORE DELETE ON events
BEGIN SELECT RAISE(ABORT,'immutable events'); END;
CREATE TRIGGER freeze_migrations_update BEFORE UPDATE ON migrations
BEGIN SELECT RAISE(ABORT,'immutable migrations'); END;
CREATE TRIGGER freeze_migrations_delete BEFORE DELETE ON migrations
BEGIN SELECT RAISE(ABORT,'immutable migrations'); END;
CREATE TRIGGER freeze_plan_definition
BEFORE UPDATE OF plan_version,item_id,parent_id,kind,title,objective,required,sort_order
ON plan_items BEGIN SELECT RAISE(ABORT,'frozen plan definition'); END;
CREATE TRIGGER no_plan_item_delete BEFORE DELETE ON plan_items
BEGIN SELECT RAISE(ABORT,'retain plan history'); END;
CREATE TRIGGER freeze_original_input
BEFORE UPDATE OF input_id,raw_text,source_ref,raw_sha256,redacted,capture_run,created_at
ON inputs BEGIN SELECT RAISE(ABORT,'original input immutable'); END;
CREATE TRIGGER no_input_delete BEFORE DELETE ON inputs
BEGIN SELECT RAISE(ABORT,'retain original input'); END;