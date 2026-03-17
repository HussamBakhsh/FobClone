#!/system/bin/sh
# FobClone Kiosk Mode Setup — run via: adb shell su -c "sh /sdcard/kiosk_setup.sh"

# Hide navigation bar (back, home, recents)
settings put global policy_control "immersive.full=com.android.chrome"

# Hide status bar for Chrome
settings put global policy_control "immersive.full=com.android.chrome"

# Disable heads-up notifications
settings put global heads_up_notifications_enabled 0

# Prevent screen from sleeping
settings put system screen_off_timeout 2147483647

# Keep screen on while charging
settings put global stay_on_while_plugged_in 3

echo "Kiosk mode enabled."
echo "To exit: tap FobClone logo 7 times, enter PIN 2468"
