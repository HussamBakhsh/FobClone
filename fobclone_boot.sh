#!/system/bin/sh
# Wait for system to be fully ready
sleep 20

# Disable "Pinned" toast popup
appops set com.android.systemui TOAST_WINDOW deny
appops set com.freekiosk TOAST_WINDOW deny

# Server environment
export HOME=/data/data/com.termux/files/home
export PATH=/data/data/com.termux/files/usr/bin:$PATH
export LD_LIBRARY_PATH=/data/data/com.termux/files/usr/lib
export TMPDIR=/data/data/com.termux/files/usr/tmp
export LD_PRELOAD=/data/data/com.termux/files/usr/lib/libtermux-exec.so

# Watchdog loop — restarts server if it dies
while true; do
    # Only start if not already running
    if ! pgrep -f "python server.py" > /dev/null 2>&1; then
        cd /data/data/com.termux/files/home/FobClone
        /data/data/com.termux/files/usr/bin/python server.py >> /data/data/com.termux/files/home/fobclone.log 2>&1 &
    fi
    sleep 30
done &
