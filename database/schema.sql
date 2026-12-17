PRAGMA foreign_keys = ON;

CREATE TABLE log(version, id, state, action, evidence, stamp);

CREATE TABLE user_inputs(
        id TEXT PRIMARY KEY, source TEXT NOT NULL, body TEXT NOT NULL,
        redacted INTEGER NOT NULL, recorded TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);

CREATE TABLE journal(
        id TEXT PRIMARY KEY, input_id TEXT NOT NULL REFERENCES user_inputs(id),
        summary TEXT NOT NULL, work TEXT NOT NULL, verification TEXT NOT NULL,
        refs TEXT NOT NULL, stamp TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
