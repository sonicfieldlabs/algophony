-- ============================================================================
-- Algophony Track 2 (Algophony-Synth) — Blind Listening Study Schema
-- Supabase: apply this entire file in one transaction. D1: use the README command.
-- ============================================================================

CREATE TABLE IF NOT EXISTS blind_listen_sessions (
  session_id             TEXT PRIMARY KEY,
  session_kind           TEXT NOT NULL CHECK (session_kind IN ('single', 'pairwise')),
  rater_id_hash          TEXT NOT NULL,
  cohort                 TEXT NOT NULL CHECK (cohort IN (
                           'field_recordist',
                           'bioacoustician',
                           'audio_engineer',
                           'ai_researcher',
                           'general'
                         )),
  playback_device        TEXT NOT NULL CHECK (playback_device IN (
                           'studio_headphones',
                           'consumer_headphones',
                           'speakers',
                           'other'
                         )),
  headphone_check_passed INTEGER NOT NULL CHECK (headphone_check_passed IN (0, 1)),
  research_sharing_consent BOOLEAN NOT NULL DEFAULT FALSE,
  consent_version        TEXT,
  consent_timestamp      TIMESTAMPTZ,
  queue_json             TEXT NOT NULL,
  created_at             TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_blind_listen_sessions_created
  ON blind_listen_sessions (created_at);

CREATE INDEX IF NOT EXISTS idx_blind_listen_sessions_rater
  ON blind_listen_sessions (rater_id_hash);

-- Single-stimulus responses (strictly conforms to algophony-test-human-response.schema.json)
CREATE TABLE IF NOT EXISTS blind_listen_responses (
  response_id             TEXT PRIMARY KEY,
  session_id              TEXT NOT NULL REFERENCES blind_listen_sessions(session_id),
  rater_id_hash           TEXT NOT NULL,
  item_id                 TEXT NOT NULL,
  submitted_at            TEXT NOT NULL,
  cohort                  TEXT NOT NULL CHECK (cohort IN (
                            'field_recordist',
                            'bioacoustician',
                            'audio_engineer',
                            'ai_researcher',
                            'general'
                          )),
  playback_device         TEXT NOT NULL CHECK (playback_device IN (
                            'studio_headphones',
                            'consumer_headphones',
                            'speakers',
                            'other'
                          )),
  headphone_check_passed  INTEGER NOT NULL CHECK (headphone_check_passed IN (0, 1)),
  authenticity_rating     INTEGER NOT NULL CHECK (authenticity_rating BETWEEN 1 AND 6),
  spatial_coherence       INTEGER NOT NULL CHECK (spatial_coherence BETWEEN 1 AND 5),
  ecological_plausibility INTEGER NOT NULL CHECK (ecological_plausibility BETWEEN 1 AND 5),
  cue_types_json          TEXT NOT NULL,
  perceived_layers_json   TEXT NOT NULL,
  note                    TEXT NULL,
  playback_ratio          REAL NOT NULL CHECK (playback_ratio >= 0.8 AND playback_ratio <= 1.0),
  play_count              INTEGER NOT NULL CHECK (play_count >= 1),
  reaction_time_ms        INTEGER NOT NULL CHECK (reaction_time_ms >= 0),
  is_attention_check      INTEGER NOT NULL CHECK (is_attention_check IN (0, 1)),
  UNIQUE (session_id, item_id)
);

CREATE INDEX IF NOT EXISTS idx_blind_listen_responses_item
  ON blind_listen_responses (item_id);

CREATE INDEX IF NOT EXISTS idx_blind_listen_responses_session
  ON blind_listen_responses (session_id);

CREATE INDEX IF NOT EXISTS idx_blind_listen_responses_submitted
  ON blind_listen_responses (submitted_at);

-- Optional Matched-Pair 2AFC votes (for Bradley-Terry / Elo generator scoring)
CREATE TABLE IF NOT EXISTS blind_listen_pairwise_votes (
  vote_id                TEXT PRIMARY KEY,
  session_id             TEXT NOT NULL REFERENCES blind_listen_sessions(session_id),
  rater_id_hash          TEXT NOT NULL,
  pair_token_id          TEXT NOT NULL,
  matched_pair_id        TEXT NOT NULL,
  clip_a_id              TEXT NOT NULL,
  clip_b_id              TEXT NOT NULL,
  chosen_side            TEXT NOT NULL CHECK (chosen_side IN ('A', 'B')),
  chosen_item_id         TEXT NOT NULL,
  rejected_item_id       TEXT NOT NULL,
  confidence             TEXT NOT NULL CHECK (confidence IN ('guessing', 'fairly_sure', 'certain')),
  note                   TEXT NULL,
  playback_ratio_a       REAL NOT NULL CHECK (playback_ratio_a >= 0.8 AND playback_ratio_a <= 1.0),
  playback_ratio_b       REAL NOT NULL CHECK (playback_ratio_b >= 0.8 AND playback_ratio_b <= 1.0),
  play_count_a           INTEGER NOT NULL CHECK (play_count_a >= 1),
  play_count_b           INTEGER NOT NULL CHECK (play_count_b >= 1),
  reaction_time_ms       INTEGER NOT NULL CHECK (reaction_time_ms >= 0),
  cohort                 TEXT NOT NULL,
  playback_device        TEXT NOT NULL CHECK (playback_device IN (
                           'studio_headphones',
                           'consumer_headphones',
                           'speakers',
                           'other'
                         )),
  headphone_check_passed INTEGER NOT NULL CHECK (headphone_check_passed IN (0, 1)),
  submitted_at           TEXT NOT NULL,
  UNIQUE (session_id, pair_token_id)
);

CREATE INDEX IF NOT EXISTS idx_blind_listen_pairwise_pair
  ON blind_listen_pairwise_votes (matched_pair_id);

-- ============================================================================
-- PostgreSQL only (Supabase). Upgrade existing installations as well.
-- Old sessions retain the default refusal, with no invented timestamp or version.
ALTER TABLE blind_listen_sessions
  ADD COLUMN IF NOT EXISTS research_sharing_consent BOOLEAN NOT NULL DEFAULT FALSE,
  ADD COLUMN IF NOT EXISTS consent_version TEXT,
  ADD COLUMN IF NOT EXISTS consent_timestamp TIMESTAMPTZ;

ALTER TABLE blind_listen_sessions
  DROP CONSTRAINT IF EXISTS blind_listen_sessions_playback_device_check,
  ADD CONSTRAINT blind_listen_sessions_playback_device_check
    CHECK (playback_device IN ('studio_headphones', 'consumer_headphones', 'speakers', 'other'));

ALTER TABLE blind_listen_responses
  DROP CONSTRAINT IF EXISTS blind_listen_responses_playback_device_check,
  ADD CONSTRAINT blind_listen_responses_playback_device_check
    CHECK (playback_device IN ('studio_headphones', 'consumer_headphones', 'speakers', 'other')),
  ALTER COLUMN note DROP NOT NULL,
  ALTER COLUMN note DROP DEFAULT;

ALTER TABLE blind_listen_pairwise_votes
  DROP CONSTRAINT IF EXISTS blind_listen_pairwise_votes_playback_device_check,
  ADD CONSTRAINT blind_listen_pairwise_votes_playback_device_check
    CHECK (playback_device IN ('studio_headphones', 'consumer_headphones', 'speakers', 'other')),
  ALTER COLUMN note DROP NOT NULL,
  ALTER COLUMN note DROP DEFAULT;

-- Keep direct client access closed even when Supabase default grants are present.
ALTER TABLE blind_listen_sessions ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON blind_listen_sessions FROM PUBLIC, anon, authenticated;
GRANT SELECT, INSERT ON blind_listen_sessions TO service_role;
DROP POLICY IF EXISTS service_role_only ON blind_listen_sessions;
CREATE POLICY service_role_only ON blind_listen_sessions
  FOR ALL TO service_role USING (true) WITH CHECK (true);

ALTER TABLE blind_listen_responses ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON blind_listen_responses FROM PUBLIC, anon, authenticated;
GRANT SELECT, INSERT ON blind_listen_responses TO service_role;
DROP POLICY IF EXISTS service_role_only ON blind_listen_responses;
CREATE POLICY service_role_only ON blind_listen_responses
  FOR ALL TO service_role USING (true) WITH CHECK (true);

ALTER TABLE blind_listen_pairwise_votes ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON blind_listen_pairwise_votes FROM PUBLIC, anon, authenticated;
GRANT SELECT, INSERT ON blind_listen_pairwise_votes TO service_role;
DROP POLICY IF EXISTS service_role_only ON blind_listen_pairwise_votes;
CREATE POLICY service_role_only ON blind_listen_pairwise_votes
  FOR ALL TO service_role USING (true) WITH CHECK (true);
