#!/system/bin/sh
# Magisk service.d entrypoint for the FobClone kiosk.
# Start a detached watchdog so Android does not kill the loop when this
# service script exits.

LOG=/data/data/com.termux/files/home/fobclone_boot.log
WATCHDOG=/data/data/com.termux/files/home/fobclone_watchdog.sh

cat > "$WATCHDOG" <<'EOF'
#!/system/bin/sh
LOG=/data/data/com.termux/files/home/fobclone_boot.log
WIFI_UNTIL=/data/data/com.termux/files/home/.fobclone_wifi_until

echo "$(date) FobClone watchdog started" >> "$LOG"

# Wait for Android and credential-encrypted app data to become available.
while [ "$(getprop sys.boot_completed)" != "1" ] || [ ! -x /data/data/com.termux/files/usr/bin/python ]; do
    sleep 5
done

# Disable noisy kiosk/pinning toasts when possible.
appops set com.android.systemui TOAST_WINDOW deny >/dev/null 2>&1
appops set com.freekiosk TOAST_WINDOW deny >/dev/null 2>&1

export HOME=/data/data/com.termux/files/home
export PATH=/data/data/com.termux/files/usr/bin:/system/bin:/system/xbin:/vendor/bin
export LD_LIBRARY_PATH=/data/data/com.termux/files/usr/lib
export TMPDIR=/data/data/com.termux/files/usr/tmp
export LD_PRELOAD=/data/data/com.termux/files/usr/lib/libtermux-exec.so

wifi_grace_active() {
    [ -f "$WIFI_UNTIL" ] || return 1

    now="$(date +%s)"
    until="$(cat "$WIFI_UNTIL" 2>/dev/null)"
    case "$until" in
        ""|*[!0-9]*) return 1 ;;
    esac

    [ "$now" -lt "$until" ]
}

current_focus() {
    dumpsys activity activities 2>/dev/null | grep -m 1 'mCurrentFocus'
}

webapp_task_id() {
    dumpsys activity recents 2>/dev/null | grep -m 1 'WebappActivity t' | sed -n 's/.* t\([0-9][0-9]*\).*/\1/p'
}

lock_webapp() {
    task_id="$(webapp_task_id)"
    if [ -n "$task_id" ]; then
        settings put secure lock_to_app_enabled 1 >/dev/null 2>&1
        am task lock "$task_id" >/dev/null 2>&1
        return 0
    fi
    return 1
}

launch_kiosk() {
    input keyevent HOME >/dev/null 2>&1
    sleep 1
    input tap 84 224 >/dev/null 2>&1
    sleep 3
    lock_webapp
}

opened=0
while true; do
    if ! pgrep -f "/data/data/com.termux/files/usr/bin/python server.py" >/dev/null 2>&1; then
        echo "$(date) starting FobClone server" >> "$LOG"
        cd /data/data/com.termux/files/home/FobClone
        /data/data/com.termux/files/usr/bin/python server.py >> /data/data/com.termux/files/home/fobclone.log 2>&1 &
    fi

    focus="$(current_focus)"
    if echo "$focus" | grep -q 'com.android.chrome/org.chromium.chrome.browser.webapps.WebappActivity'; then
        opened=1
        lock_webapp
    elif echo "$focus" | grep -q 'com.android.settings'; then
        if ! wifi_grace_active; then
            echo "$(date) Wi-Fi grace expired; returning to kiosk" >> "$LOG"
            launch_kiosk
            opened=1
        fi
    elif [ "$opened" = "0" ]; then
        sleep 5
        launch_kiosk
        opened=1
    elif ! wifi_grace_active; then
        launch_kiosk
    fi

    sleep 5
done
EOF

chmod 755 "$WATCHDOG"
/system/bin/nohup /system/bin/setsid "$WATCHDOG" >/dev/null 2>&1 &
