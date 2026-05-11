-- MVP telemetry migration: run once for existing Supabase projects.

ALTER TABLE copy_events ADD COLUMN IF NOT EXISTS event_id UUID NOT NULL DEFAULT gen_random_uuid();
ALTER TABLE copy_events ADD COLUMN IF NOT EXISTS operator_id TEXT;
ALTER TABLE copy_events ADD COLUMN IF NOT EXISTS auth_confirmed BOOLEAN NOT NULL DEFAULT false;
ALTER TABLE copy_events ADD COLUMN IF NOT EXISTS app_version TEXT NOT NULL DEFAULT 'unknown';

CREATE UNIQUE INDEX IF NOT EXISTS idx_copy_events_event_id ON copy_events(event_id);

ALTER TABLE devices ADD COLUMN IF NOT EXISTS app_version TEXT;
ALTER TABLE devices ADD COLUMN IF NOT EXISTS update_channel TEXT NOT NULL DEFAULT 'stable';
ALTER TABLE devices ADD COLUMN IF NOT EXISTS git_sha TEXT;

CREATE TABLE IF NOT EXISTS ota_releases (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    channel TEXT NOT NULL DEFAULT 'stable',
    version TEXT NOT NULL,
    git_ref TEXT NOT NULL DEFAULT 'main',
    commit_sha TEXT,
    required BOOLEAN NOT NULL DEFAULT false,
    active BOOLEAN NOT NULL DEFAULT true,
    notes TEXT,
    created_at TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE IF NOT EXISTS update_events (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    device_id UUID REFERENCES devices(id),
    store_id TEXT NOT NULL,
    from_sha TEXT,
    to_sha TEXT,
    version TEXT,
    success BOOLEAN NOT NULL,
    error_message TEXT,
    created_at TIMESTAMPTZ DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_ota_releases_channel ON ota_releases(channel, active, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_update_events_device ON update_events(device_id);
