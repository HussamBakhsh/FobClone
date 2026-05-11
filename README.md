# FobClone

FobClone is a kiosk-style MVP for copying supported access fobs with a Proxmark3 from an Android tablet.

The deployment model is:

- Android tablet runs a locked FobClone kiosk wrapper.
- Local Flask server talks to Proxmark3.
- Supabase stores device license state and copy telemetry.
- Stores get a single simple screen, with a Wi-Fi button for network changes.

## Backend

Install the Python dependencies:

```sh
pip install -r requirements.txt
```

Copy `config.example.py` to `config.py` and fill in deployment values:

```python
API_TOKEN = "long-random-token"
SUPABASE_URL = "https://your-project.supabase.co"
SUPABASE_KEY = "your-supabase-publishable-or-anon-key"
STORE_ID = "store_001"
UPDATE_CHANNEL = "stable"
```

Run locally:

```sh
python server.py
```

The server binds to `127.0.0.1:5001` by default.

## Supabase

Run `supabase_setup.sql` in the Supabase SQL Editor for a new project.

For an existing project, run `migrate_rls.sql` and `migrate_mvp_telemetry.sql`.

The tablet sends `x-device-id` on Supabase requests. Devices are licensed through the `devices.active` flag, and copy attempts are inserted into `copy_events`.

### Fleet OTA Updates

Devices check the active row in `ota_releases` for their `UPDATE_CHANNEL`. To roll out an update to all stable devices after merging code to GitHub, deactivate the old stable release and insert a new one:

```sql
update public.ota_releases
set active = false
where channel = 'stable';

insert into public.ota_releases (
    channel,
    version,
    git_ref,
    active,
    required,
    notes
) values (
    'stable',
    '1.2.0',
    'main',
    true,
    false,
    'UI fixes and kiosk improvements'
);
```

Tablets fetch the target ref, reset to that commit, restart the local server, and write an `update_events` row with success or failure.

## Android Kiosk

The native kiosk wrapper lives in `android/FobCloneKiosk`.

Build it with:

```sh
cd android/FobCloneKiosk
./build.sh
```

The generated APK is `android/FobCloneKiosk/build/FobCloneKiosk.apk`.

Tablet setup expects:

- Termux with Python dependencies installed.
- FobClone checked out at `/data/user/0/com.termux/files/home/FobClone`.
- `fobclone_start_server.sh` installed at `/data/user/0/com.termux/files/home/fobclone_start_server.sh`.
- The kiosk APK installed and set as the default Home app.
- Root available through Magisk for starting the local server and lock task mode.

The kiosk app loads `http://127.0.0.1:5001/`, starts the server if it is not running, hides system UI, and pins itself. The top-right Wi-Fi button opens Android's Wi-Fi panel with a grace window before returning to kiosk.
