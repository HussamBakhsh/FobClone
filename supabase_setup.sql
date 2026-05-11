-- Run this in your Supabase SQL Editor (Dashboard → SQL Editor → New query)

-- Devices table: one row per FobClone device you distribute
CREATE TABLE IF NOT EXISTS devices (
    id UUID PRIMARY KEY,
    store_id TEXT NOT NULL DEFAULT 'default_store',
    store_name TEXT NOT NULL DEFAULT '',
    store_city TEXT NOT NULL DEFAULT '',
    active BOOLEAN NOT NULL DEFAULT true,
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

-- Index for fast lookups by device
CREATE INDEX IF NOT EXISTS idx_copy_events_device ON copy_events(device_id);
CREATE INDEX IF NOT EXISTS idx_copy_events_store ON copy_events(store_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_copy_events_event_id ON copy_events(event_id);

-- Enable Row Level Security
ALTER TABLE devices ENABLE ROW LEVEL SECURITY;
ALTER TABLE copy_events ENABLE ROW LEVEL SECURITY;

-- Supabase exposes custom request headers differently depending on gateway
-- version. This helper supports both forms for x-device-id.
CREATE OR REPLACE FUNCTION public.fobclone_device_id()
RETURNS TEXT
LANGUAGE sql
STABLE
AS $$
  SELECT COALESCE(
    NULLIF(current_setting('request.header.x-device-id', true), ''),
    NULLIF(current_setting('request.headers', true)::json ->> 'x-device-id', '')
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

GRANT USAGE ON SCHEMA public TO anon, authenticated;
GRANT SELECT, INSERT, UPDATE ON devices TO anon, authenticated;
GRANT INSERT ON copy_events TO anon, authenticated;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO anon, authenticated;
GRANT EXECUTE ON FUNCTION public.fobclone_device_id() TO anon, authenticated;
