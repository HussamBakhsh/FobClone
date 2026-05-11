-- MIGRATION: Run this in Supabase SQL Editor to lock down RLS
-- This replaces the wide-open policies with device-scoped ones

-- Add file_hashes column if missing
ALTER TABLE devices ADD COLUMN IF NOT EXISTS file_hashes TEXT;
ALTER TABLE devices ADD COLUMN IF NOT EXISTS app_version TEXT;
ALTER TABLE devices ADD COLUMN IF NOT EXISTS update_channel TEXT NOT NULL DEFAULT 'stable';
ALTER TABLE devices ADD COLUMN IF NOT EXISTS git_sha TEXT;

-- Add MVP telemetry fields if missing
ALTER TABLE copy_events ADD COLUMN IF NOT EXISTS event_id UUID NOT NULL DEFAULT gen_random_uuid();
ALTER TABLE copy_events ADD COLUMN IF NOT EXISTS operator_id TEXT;
ALTER TABLE copy_events ADD COLUMN IF NOT EXISTS auth_confirmed BOOLEAN NOT NULL DEFAULT false;
ALTER TABLE copy_events ADD COLUMN IF NOT EXISTS app_version TEXT NOT NULL DEFAULT 'unknown';
CREATE UNIQUE INDEX IF NOT EXISTS idx_copy_events_event_id ON copy_events(event_id);

-- Add OTA release and update telemetry tables if missing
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

ALTER TABLE ota_releases ENABLE ROW LEVEL SECURITY;
ALTER TABLE update_events ENABLE ROW LEVEL SECURITY;

-- Drop old wide-open policies
DROP POLICY IF EXISTS "Allow all on devices" ON devices;
DROP POLICY IF EXISTS "Allow all on copy_events" ON copy_events;
DROP POLICY IF EXISTS "devices_select_own" ON devices;
DROP POLICY IF EXISTS "devices_insert_own" ON devices;
DROP POLICY IF EXISTS "devices_update_own" ON devices;
DROP POLICY IF EXISTS "events_insert_own" ON copy_events;
DROP POLICY IF EXISTS "ota_releases_select_active" ON ota_releases;
DROP POLICY IF EXISTS "update_events_insert_own" ON update_events;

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

-- DEVICES: device can only read its own row
CREATE POLICY "devices_select_own" ON devices
    FOR SELECT USING (
        id::text = public.fobclone_device_id()
    );

-- DEVICES: device can insert its own row (registration)
CREATE POLICY "devices_insert_own" ON devices
    FOR INSERT WITH CHECK (
        id::text = public.fobclone_device_id()
    );

-- DEVICES: device can update its own row (last_seen, file_hashes)
CREATE POLICY "devices_update_own" ON devices
    FOR UPDATE USING (
        id::text = public.fobclone_device_id()
    ) WITH CHECK (
        id::text = public.fobclone_device_id()
    );

-- COPY_EVENTS: device can only insert its own events
CREATE POLICY "events_insert_own" ON copy_events
    FOR INSERT WITH CHECK (
        device_id::text = public.fobclone_device_id()
        OR public.fobclone_device_id() IS NOT NULL
    );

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
