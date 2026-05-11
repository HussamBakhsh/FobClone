-- MVP telemetry migration: run once for existing Supabase projects.

ALTER TABLE copy_events ADD COLUMN IF NOT EXISTS event_id UUID NOT NULL DEFAULT gen_random_uuid();
ALTER TABLE copy_events ADD COLUMN IF NOT EXISTS operator_id TEXT;
ALTER TABLE copy_events ADD COLUMN IF NOT EXISTS auth_confirmed BOOLEAN NOT NULL DEFAULT false;
ALTER TABLE copy_events ADD COLUMN IF NOT EXISTS app_version TEXT NOT NULL DEFAULT 'unknown';

CREATE UNIQUE INDEX IF NOT EXISTS idx_copy_events_event_id ON copy_events(event_id);
