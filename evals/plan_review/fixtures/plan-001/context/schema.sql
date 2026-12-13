-- SQLite. A non-null sent_at is the authoritative record of dispatch.
CREATE TABLE parcels (id INTEGER PRIMARY KEY, sent_at TEXT);
INSERT INTO parcels VALUES (1, '2025-04-08'), (2, NULL);
CREATE VIEW pending AS SELECT id FROM parcels WHERE sent_at IS NULL;
