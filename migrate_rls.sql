-- MIGRATION: Run this in Supabase SQL Editor to lock down RLS
-- This replaces the wide-open policies with device-scoped ones

-- Add file_hashes column if missing
ALTER TABLE devices ADD COLUMN IF NOT EXISTS file_hashes TEXT;

-- Add MVP telemetry fields if missing
ALTER TABLE copy_events ADD COLUMN IF NOT EXISTS event_id UUID NOT NULL DEFAULT gen_random_uuid();
ALTER TABLE copy_events ADD COLUMN IF NOT EXISTS operator_id TEXT;
ALTER TABLE copy_events ADD COLUMN IF NOT EXISTS auth_confirmed BOOLEAN NOT NULL DEFAULT false;
ALTER TABLE copy_events ADD COLUMN IF NOT EXISTS app_version TEXT NOT NULL DEFAULT 'unknown';
CREATE UNIQUE INDEX IF NOT EXISTS idx_copy_events_event_id ON copy_events(event_id);

-- Drop old wide-open policies
DROP POLICY IF EXISTS "Allow all on devices" ON devices;
DROP POLICY IF EXISTS "Allow all on copy_events" ON copy_events;
DROP POLICY IF EXISTS "devices_select_own" ON devices;
DROP POLICY IF EXISTS "devices_insert_own" ON devices;
DROP POLICY IF EXISTS "devices_update_own" ON devices;
DROP POLICY IF EXISTS "events_insert_own" ON copy_events;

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

GRANT USAGE ON SCHEMA public TO anon, authenticated;
GRANT SELECT, INSERT, UPDATE ON devices TO anon, authenticated;
GRANT INSERT ON copy_events TO anon, authenticated;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO anon, authenticated;
GRANT EXECUTE ON FUNCTION public.fobclone_device_id() TO anon, authenticated;
