#!/bin/bash
# ========================================================
# TRESIGALLO CHRISTMAS EVENT LAUNCHER
# ========================================================

cd "$(dirname "$0")"
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"

echo "========================================================"
echo "       STARTING TRESIGALLO CHRISTMAS EVENT"
echo "========================================================"

# 1. Restore macOS projector display layout using the exact startup.command topology
LAYOUT_COMMAND='displayplacer "id:74C43430-FD30-4943-94B9-AE29F2398C74 res:1920x1080 hz:60 color_depth:8 enabled:true scaling:on origin:(0,0) degree:0" "id:210B3308-8B9C-4DEC-9A4C-A059EA5C9081 res:1920x1080 hz:60 color_depth:8 enabled:true scaling:on origin:(1920,0) degree:0" "id:6C253A64-6F43-4DAB-96E0-EE49B9192DE6 res:1920x1080 hz:60 color_depth:8 enabled:true scaling:off origin:(3840,0) degree:0" "id:2AB162DC-DE4B-40DF-BDC0-15CE1AD917E0 res:1920x1080 hz:60 color_depth:8 enabled:true scaling:on origin:(5760,0) degree:0" "id:132BAF8F-BB24-4944-861A-227FF84D3187 res:1920x1080 hz:60 color_depth:8 enabled:true scaling:on origin:(7680,0) degree:0"'

if command -v displayplacer &> /dev/null; then
    echo "Restoring projector screen order with displayplacer..."
    if eval "$LAYOUT_COMMAND"; then
        echo "-> [OK] Screens aligned."
    else
        echo "-> [!] WARNING: displayplacer returned non-zero (check connected projectors)."
    fi
else
    echo "-> [i] displayplacer not installed; skipping layout restore."
fi

# 2. Initialize A2B clock if running on the studio network
if [ -f "../a2b_clock_setter.py" ]; then
    echo "Checking A2B Card Clock..."
    if ! python3 ../a2b_clock_setter.py; then
        echo "-> [!] WARNING: Could not confirm A2B clock source (continuing anyway)."
    fi
fi

# 3. Open Plogue Bidule layout if available
BIDULE_FILE="/Users/agora/Music/Plogue/Bidule/layouts/ambix_wSub_receiver.bidule"
if [ -f "$BIDULE_FILE" ]; then
    echo "Opening Plogue Bidule layout..."
    open "$BIDULE_FILE"
    sleep 4
fi

# 4. Launch real-time WebGL2 projector windows + OSC/WebSocket server
echo "Launching Christmas Event server in 4-projector kiosk mode..."
python3 server.py --mode projectors
