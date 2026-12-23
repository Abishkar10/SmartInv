#!/bin/bash
echo ""
echo "  SmartInv v3.0 — SME Edition"
echo "  =============================="
echo ""
echo "  Installing dependencies..."
pip install -r requirements.txt -q --break-system-packages 2>/dev/null || pip install -r requirements.txt -q
echo "  Starting server..."
echo "  Open http://localhost:5000 in your browser"
echo "  Press Ctrl+C to stop"
echo ""
python3 app.py
