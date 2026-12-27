"""Additive CM schema. The locked event snapshot and relational projections commit together."""

CM_SCHEMA = """
CREATE TABLE IF NOT EXISTS cm_tournaments (
 id uuid PRIMARY KEY, guild_id bigint NOT NULL, state text NOT NULL,
 revision bigint NOT NULL, snapshot jsonb NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
 CHECK (snapshot->>'guild' = guild_id::text AND snapshot->>'id'=id::text)
);
CREATE UNIQUE INDEX IF NOT EXISTS cm_active ON cm_tournaments(guild_id)
 WHERE state NOT IN ('Completed','Cancelled');
CREATE INDEX IF NOT EXISTS cm_history ON cm_tournaments(guild_id,updated_at DESC);
CREATE TABLE IF NOT EXISTS cm_participants (
 event uuid REFERENCES cm_tournaments, uid bigint, profile jsonb NOT NULL, PRIMARY KEY(event,uid)
);
CREATE TABLE IF NOT EXISTS cm_rounds (
 event uuid REFERENCES cm_tournaments, stage text, status text NOT NULL, draft jsonb,
 PRIMARY KEY(event,stage)
);
CREATE TABLE IF NOT EXISTS cm_groups (
 event uuid, num int, stage text, metadata jsonb NOT NULL, approved uuid,
 PRIMARY KEY(event,num), UNIQUE(event,num,stage),
 FOREIGN KEY(event,stage) REFERENCES cm_rounds
);
CREATE TABLE IF NOT EXISTS cm_group_members (
 event uuid, num int, stage text, uid bigint, slot int CHECK(slot BETWEEN 1 AND 3),
 PRIMARY KEY(event,stage,uid), UNIQUE(event,num,slot),
 FOREIGN KEY(event,num,stage) REFERENCES cm_groups(event,num,stage),
 FOREIGN KEY(event,uid) REFERENCES cm_participants
);
-- Upgrade existing assignments in place. All pre-filler rows are scoring slots.
DO $cm$
BEGIN
 IF NOT EXISTS (SELECT 1 FROM pg_attribute WHERE attrelid='cm_group_members'::regclass
                AND attname='is_filler' AND NOT attisdropped) THEN
    ALTER TABLE cm_group_members
      ADD COLUMN is_filler boolean NOT NULL DEFAULT false,
      DROP CONSTRAINT cm_group_members_pkey,
      ADD PRIMARY KEY(event,stage,uid,is_filler),
      ADD UNIQUE(event,num,uid);
 END IF;
END $cm$;
-- Older versions restricted filler assignments to the qualification rounds.
DO $cm$
DECLARE old_rule name;
BEGIN
 IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid='cm_group_members'::regclass
                AND conname='cm_filler_stage') THEN
    FOR old_rule IN SELECT conname FROM pg_constraint
        WHERE conrelid='cm_group_members'::regclass AND contype='c'
        AND pg_get_constraintdef(oid) LIKE '%is_filler%' AND pg_get_constraintdef(oid) LIKE '%Q1%'
    LOOP
        EXECUTE format('ALTER TABLE cm_group_members DROP CONSTRAINT %I',old_rule);
    END LOOP;
    ALTER TABLE cm_group_members ADD CONSTRAINT cm_filler_stage
      CHECK (NOT is_filler OR stage IN ('Q1','Q2','Q3') OR stage ~ '^TB[0-9]+$');
 END IF;
END $cm$;
CREATE TABLE IF NOT EXISTS cm_rooms (
 event uuid, num int, revision bigint, actor bigint, rooms text[] NOT NULL,
 updated_at timestamptz DEFAULT now(), PRIMARY KEY(event,num,revision),
 FOREIGN KEY(event,num) REFERENCES cm_groups
);
CREATE TABLE IF NOT EXISTS cm_result_submissions (
 id uuid PRIMARY KEY, event uuid, num int, submitted_by bigint NOT NULL,
 payload jsonb NOT NULL, status text NOT NULL, reviewer bigint,
 created_at timestamptz DEFAULT now(), FOREIGN KEY(event,num) REFERENCES cm_groups
);
CREATE UNIQUE INDEX IF NOT EXISTS cm_pending ON cm_result_submissions(event,num)
 WHERE status='pending';
CREATE TABLE IF NOT EXISTS cm_result_scores (
 submission uuid REFERENCES cm_result_submissions, uid bigint, points int NOT NULL CHECK(points>=0),
 placements int[], PRIMARY KEY(submission,uid)
);
CREATE TABLE IF NOT EXISTS cm_race_results (
 submission uuid REFERENCES cm_result_submissions, race int, finish bigint[] NOT NULL,
 PRIMARY KEY(submission,race)
);
CREATE TABLE IF NOT EXISTS cm_tiebreakers (
 event uuid REFERENCES cm_tournaments, revision bigint, details jsonb NOT NULL,
 PRIMARY KEY(event,revision)
);
CREATE TABLE IF NOT EXISTS cm_standings (
 event uuid, uid bigint, qualification int NOT NULL, final_points int, placement int NOT NULL,
 PRIMARY KEY(event,uid), FOREIGN KEY(event,uid) REFERENCES cm_participants
);
CREATE TABLE IF NOT EXISTS cm_messages (
 event uuid REFERENCES cm_tournaments, kind text, channel bigint, message bigint,
 thread bigint, content text, PRIMARY KEY(event,kind)
);
CREATE TABLE IF NOT EXISTS cm_audit_log (
 event uuid REFERENCES cm_tournaments, revision bigint, actor bigint, action text NOT NULL,
 details jsonb NOT NULL, created_at timestamptz DEFAULT now(), PRIMARY KEY(event,revision)
);
CREATE TABLE IF NOT EXISTS cm_delivery_queue (
 event uuid REFERENCES cm_tournaments, revision bigint, notice jsonb NOT NULL,
 retry_at timestamptz DEFAULT now(), PRIMARY KEY(event,revision)
);
"""
