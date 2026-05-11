#!/system/bin/sh

TERMUX_HOME=/data/user/0/com.termux/files/home
LOG="$TERMUX_HOME/fobclone_kiosk_start.log"

export HOME="$TERMUX_HOME"
export PATH=/data/user/0/com.termux/files/usr/bin:/system/bin:/system/xbin:/vendor/bin
export LD_LIBRARY_PATH=/data/user/0/com.termux/files/usr/lib
export TMPDIR=/data/user/0/com.termux/files/usr/tmp
export LD_PRELOAD=/data/user/0/com.termux/files/usr/lib/libtermux-exec.so

if ! pgrep -f "python server.py" >/dev/null 2>&1; then
    echo "$(date) starting FobClone server" >> "$LOG"
    cd "$TERMUX_HOME/FobClone" || exit 1
    nohup /data/user/0/com.termux/files/usr/bin/python server.py >> "$TERMUX_HOME/fobclone.log" 2>&1 &
fi
