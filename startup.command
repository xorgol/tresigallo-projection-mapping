#!/bin/bash
# ========================================================
# AGORA MASTER STARTUP SCRIPT
# ========================================================

cd "$(dirname "$0")"

echo "========================================================"
echo "              STARTING AGORA INSTALLATION               "
echo "========================================================"
echo ""

# Ensure Homebrew binaries (like displayplacer) are found when double-clicking from Finder
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"

# --------------------------------------------------------
# 1. RESTORE SCREEN ORDER
# --------------------------------------------------------
# macOS tends to shuffle identical projectors on reboot.
# To freeze your layout, you need the 'displayplacer' tool.
#
# INSTRUCTIONS FOR THE MAC STUDIO:
# 1. Install displayplacer via terminal: brew install displayplacer
# 2. Arrange your screens perfectly in System Settings
# 3. Run: displayplacer list
# 4. Copy the long command it prints at the very bottom, and paste it below!
#
LAYOUT_COMMAND='displayplacer "id:74C43430-FD30-4943-94B9-AE29F2398C74 res:1920x1080 hz:60 color_depth:8 enabled:true scaling:on origin:(0,0) degree:0" "id:210B3308-8B9C-4DEC-9A4C-A059EA5C9081 res:1920x1080 hz:60 color_depth:8 enabled:true scaling:on origin:(1920,0) degree:0" "id:6C253A64-6F43-4DAB-96E0-EE49B9192DE6 res:1920x1080 hz:60 color_depth:8 enabled:true scaling:off origin:(3840,0) degree:0" "id:2AB162DC-DE4B-40DF-BDC0-15CE1AD917E0 res:1920x1080 hz:60 color_depth:8 enabled:true scaling:on origin:(5760,0) degree:0" "id:132BAF8F-BB24-4944-861A-227FF84D3187 res:1920x1080 hz:60 color_depth:8 enabled:true scaling:on origin:(7680,0) degree:0"'

if [ -n "$LAYOUT_COMMAND" ]; then
    echo "Restoring screen arrangement with displayplacer..."
    if command -v displayplacer &> /dev/null; then
        if eval "$LAYOUT_COMMAND"; then
            echo "-> [SUCCESS] Screens arranged correctly."
        else
            echo "-> [ERROR] displayplacer failed to apply the layout!"
        fi
    else
        echo "-> [!] WARNING: displayplacer is not installed."
        echo "   Install it via Terminal: brew install displayplacer"
    fi
else
    echo "[i] Screen layout restoration is not configured yet."
fi

# --------------------------------------------------------
# 2. SET A2B CARD CLOCK
# --------------------------------------------------------
echo ""
echo "Initializing A2B Card Clock via Network..."
while ! python3 a2b_clock_setter.py; do
    echo "-> [!] Failed to confirm Coaxial clock source. Retrying in 2 seconds..."
    sleep 2
done
echo "-> [SUCCESS] A2B Card Clock is confirmed Coaxial."
sleep 1

# --------------------------------------------------------
# 3. OPEN BIDULE PROJECT
# --------------------------------------------------------
echo ""
echo "Opening Bidule Project..."
# ---> CHANGE THIS to the exact name of your Bidule project file! <---
BIDULE_FILE="/Users/agora/Music/Plogue/Bidule/layouts/ambix_wSub_receiver.bidule"

if [ -f "$BIDULE_FILE" ]; then
    open "$BIDULE_FILE"
else
    echo "[!] WARNING: Bidule file '$BIDULE_FILE' not found in this folder."
    echo "    Please open startup.command in a text editor and update the BIDULE_FILE name!"
    # Fallback to just opening the Bidule Application
    open -a "Plogue Bidule" 2>/dev/null
fi

echo "Waiting 5 seconds for Bidule to fully load..."
sleep 5

# --------------------------------------------------------
# 4. LAUNCH MASTER CONTROLLER (UI + OSC)
# --------------------------------------------------------
echo ""
echo "Launching Master Controller..."
python3 master_player.py
#python3 master_player_2026-09-26_1.py
