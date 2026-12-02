"""
find_board.py -- find the GPS tracker board on the local network.

The bare-metal firmware gets its IP address from DHCP (or uses 192.168.1.10 if there is no DHCP server),
so the address is not known in advance. The firmware answers a UDP broadcast "GPSM?" on port 8081 with
"GPSM-BOARD <ip> 8080". This script sends that broadcast from every network adapter of this PC and
prints the board's address.

    python find_board.py            -> prints e.g.  192.168.1.37
"""
import socket, time

DISC_PORT = 8081

def local_ipv4():
    ips = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    ips.discard("127.0.0.1")
    return sorted(ips) or ["0.0.0.0"]

def find(timeout=3.0):
    """Return the board's IP as a string, or None."""
    socks = []
    for ip in local_ipv4():
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            s.bind((ip, 0))
            s.setblocking(False)
            socks.append(s)
        except OSError:
            pass
    end = time.time() + timeout
    next_send = 0.0
    while time.time() < end:
        if time.time() >= next_send:                 # re-send every 0.5 s (UDP may drop the first one)
            for s in socks:
                for dst in ("255.255.255.255", "192.168.1.255"):
                    try:
                        s.sendto(b"GPSM?", (dst, DISC_PORT))
                    except OSError:
                        pass
            next_send = time.time() + 0.5
        for s in socks:
            try:
                data, addr = s.recvfrom(256)
            except (BlockingIOError, OSError):
                continue
            parts = data.decode(errors="replace").split()
            if len(parts) >= 2 and parts[0] == "GPSM-BOARD":
                return parts[1]
        time.sleep(0.05)
    return None

if __name__ == "__main__":
    ip = find()
    if ip:
        print(ip)
    else:
        print("Board not found. Check: board powered and booted from the SD card, Ethernet cable in, "
              "PC on the same network. Windows may ask to allow Python through the firewall - allow it.\n"
              "Fallbacks: read 'Board IP:' on the board's serial port (115200 8N1), or connect PC and board "
              "with one cable, set the PC adapter to 192.168.1.2 / 255.255.255.0, and use --host 192.168.1.10.")
        raise SystemExit(1)
