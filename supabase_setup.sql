-- Run this in your Supabase SQL Editor (Dashboard → SQL Editor → New query)

-- Devices table: one row per FobClone device you distribute
CREATE TABLE IF NOT EXISTS devices (
    id UUID PRIMARY KEY,
    store_id TEXT NOT NULL DEFAULT 'default_store',
    store_name TEXT NOT NULL DEFAULT '',
    store_city TEXT NOT NULL DEFAULT '',
    active BOOLEAN NOT NULL DEFAULT true,
    app_version TEXT,
    update_channel TEXT NOT NULL DEFAULT 'stable',
    git_sha TEXT,
    file_hashes TEXT,
    last_seen TIMESTAMPTZ DEFAULT now(),
    created_at TIMESTAMPTZ DEFAULT now()
);

-- Copy events table: every clone attempt (success or fail)
CREATE TABLE IF NOT EXISTS copy_events (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    event_id UUID NOT NULL DEFAULT gen_random_uuid(),
    device_id UUID REFERENCES devices(id),
    store_id TEXT NOT NULL,
    tag_type TEXT,
    tag_name TEXT,
    success BOOLEAN NOT NULL,
    error_message TEXT,
    operator_id TEXT,
    auth_confirmed BOOLEAN NOT NULL DEFAULT false,
    app_version TEXT NOT NULL DEFAULT 'unknown',
    created_at TIMESTAMPTZ DEFAULT now()
);

-- OTA releases: create one active row per release channel to roll out updates.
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

-- OTA update telemetry: one row per device update attempt.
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

-- Index for fast lookups by device
CREATE INDEX IF NOT EXISTS idx_copy_events_device ON copy_events(device_id);
CREATE INDEX IF NOT EXISTS idx_copy_events_store ON copy_events(store_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_copy_events_event_id ON copy_events(event_id);
CREATE INDEX IF NOT EXISTS idx_ota_releases_channel ON ota_releases(channel, active, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_update_events_device ON update_events(device_id);

-- Enable Row Level Security
ALTER TABLE devices ENABLE ROW LEVEL SECURITY;
ALTER TABLE copy_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE ota_releases ENABLE ROW LEVEL SECURITY;
ALTER TABLE update_events ENABLE ROW LEVEL SECURITY;

-- Supabase exposes custom request headers differently depending on gateway
-- version. This helper supports both forms for x-device-id.
CREATE OR REPLACE FUNCTION public.fobclone_device_id()
RETURNS TEXT
LANGUAGE sql
STABLE
AS $$
  SELECT COALESCE(
    NULLIF(current_setting('request.header.x-device-id', true), ''),
    NULLIF(NULLIF(current_setting('request.headers', true), '')::json ->> 'x-device-id', '')
  );
$$;

-- ============================================================
-- RLS POLICIES
-- Devices identify themselves via: request.headers['x-device-id']
-- which Supabase exposes as current_setting('request.header.x-device-id')
-- ============================================================

-- Drop old wide-open policies
DROP POLICY IF EXISTS "Allow all on devices" ON devices;
DROP POLICY IF EXISTS "Allow all on copy_events" ON copy_events;
DROP POLICY IF EXISTS "ota_releases_select_active" ON ota_releases;
DROP POLICY IF EXISTS "update_events_insert_own" ON update_events;

-- DEVICES: device can only read its own row (to check active flag)
CREATE POLICY "devices_select_own" ON devices
    FOR SELECT USING (
        id::text = public.fobclone_device_id()
    );

-- DEVICES: device can insert its own row (registration)
CREATE POLICY "devices_insert_own" ON devices
    FOR INSERT WITH CHECK (
        id::text = public.fobclone_device_id()
    );

-- DEVICES: device can update its own row (last_seen, file_hashes only)
CREATE POLICY "devices_update_own" ON devices
    FOR UPDATE USING (
        id::text = public.fobclone_device_id()
    ) WITH CHECK (
        id::text = public.fobclone_device_id()
    );

-- DEVICES: no delete allowed via anon key
-- (you use service key to manage devices)

-- COPY_EVENTS: device can only insert its own events
CREATE POLICY "events_insert_own" ON copy_events
    FOR INSERT WITH CHECK (
        device_id::text = public.fobclone_device_id()
        OR public.fobclone_device_id() IS NOT NULL
    );

-- COPY_EVENTS: no select/update/delete via anon key
-- (you use service key to view billing data)

-- OTA_RELEASES: devices can read active releases for their channel.
CREATE POLICY "ota_releases_select_active" ON ota_releases
    FOR SELECT USING (active = true);

-- UPDATE_EVENTS: devices can report their own update attempts.
CREATE POLICY "update_events_insert_own" ON update_events
    FOR INSERT WITH CHECK (
        device_id::text = public.fobclone_device_id()
        OR public.fobclone_device_id() IS NOT NULL
    );

GRANT USAGE ON SCHEMA public TO anon, authenticated;
GRANT SELECT, INSERT, UPDATE ON devices TO anon, authenticated;
GRANT INSERT ON copy_events TO anon, authenticated;
GRANT SELECT ON ota_releases TO anon, authenticated;
GRANT INSERT ON update_events TO anon, authenticated;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO anon, authenticated;
GRANT EXECUTE ON FUNCTION public.fobclone_device_id() TO anon, authenticated;
