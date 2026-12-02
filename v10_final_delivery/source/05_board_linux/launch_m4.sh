cd /home/xilinx/gps_m4
pkill -f ps_server_m4
pkill -f run_m4.py
sleep 1
setsid nohup bash -lc "/usr/local/share/pynq-venv/bin/python3 -u run_m4.py" > run_m4.log 2>&1 < /dev/null &
sleep 12
cat run_m4.log
pgrep -a ps_server_m4
