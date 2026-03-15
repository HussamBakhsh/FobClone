-- MIGRATION: Run this in Supabase SQL Editor to lock down RLS
-- This replaces the wide-open policies with device-scoped ones

-- Add file_hashes column if missing
ALTER TABLE devices ADD COLUMN IF NOT EXISTS file_hashes TEXT;

-- Drop old wide-open policies
DROP POLICY IF EXISTS "Allow all on devices" ON devices;
DROP POLICY IF EXISTS "Allow all on copy_events" ON copy_events;

-- DEVICES: device can only read its own row
CREATE POLICY "devices_select_own" ON devices
    FOR SELECT USING (
        id::text = current_setting('request.header.x-device-id', true)
    );

-- DEVICES: device can insert its own row (registration)
CREATE POLICY "devices_insert_own" ON devices
    FOR INSERT WITH CHECK (
        id::text = current_setting('request.header.x-device-id', true)
    );

-- DEVICES: device can update its own row (last_seen, file_hashes)
CREATE POLICY "devices_update_own" ON devices
    FOR UPDATE USING (
        id::text = current_setting('request.header.x-device-id', true)
    ) WITH CHECK (
        id::text = current_setting('request.header.x-device-id', true)
    );

-- COPY_EVENTS: device can only insert its own events
CREATE POLICY "events_insert_own" ON copy_events
    FOR INSERT WITH CHECK (
        device_id::text = current_setting('request.header.x-device-id', true)
    );
