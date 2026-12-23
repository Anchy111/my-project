@echo off
cd /d "%~dp0"
echo 1. RealSense USB - camera idle
echo 2. ROS 2 - realsense_publisher already running
choice /c 12 /n /m "Camera source [1/2]: "
if errorlevel 2 (
  python preview.py
) else (
  python preview.py --direct
)
pause
