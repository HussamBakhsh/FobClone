-- Run this in your Supabase SQL Editor (Dashboard → SQL Editor → New query)

-- Devices table: one row per FobClone device you distribute
CREATE TABLE devices (
    id UUID PRIMARY KEY,
    store_id TEXT NOT NULL DEFAULT 'default_store',
    store_name TEXT NOT NULL DEFAULT '',
    store_city TEXT NOT NULL DEFAULT '',
    active BOOLEAN NOT NULL DEFAULT true,
    last_seen TIMESTAMPTZ DEFAULT now(),
    created_at TIMESTAMPTZ DEFAULT now()
);

-- Copy events table: every clone attempt (success or fail)
CREATE TABLE copy_events (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    device_id UUID REFERENCES devices(id),
    store_id TEXT NOT NULL,
    tag_type TEXT,
    tag_name TEXT,
    success BOOLEAN NOT NULL,
    error_message TEXT,
    created_at TIMESTAMPTZ DEFAULT now()
);

-- Index for fast lookups by device
CREATE INDEX idx_copy_events_device ON copy_events(device_id);
CREATE INDEX idx_copy_events_store ON copy_events(store_id);

-- Enable Row Level Security (required by Supabase)
ALTER TABLE devices ENABLE ROW LEVEL SECURITY;
ALTER TABLE copy_events ENABLE ROW LEVEL SECURITY;

-- Policies: allow the anon key to read/write (since these are backend devices, not user-facing)
CREATE POLICY "Allow all on devices" ON devices FOR ALL USING (true) WITH CHECK (true);
CREATE POLICY "Allow all on copy_events" ON copy_events FOR ALL USING (true) WITH CHECK (true);
