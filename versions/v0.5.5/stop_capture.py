"""Manually close only this dashboard's SSH reader, leaving its HTTP archive accessible."""
from pathlib import Path
import psutil

ROOT=Path(__file__).resolve().parent


def main():
    for socket in psutil.net_connections("tcp"):
        if socket.status!="LISTEN" or socket.laddr!=("127.0.0.1",5810) or not socket.pid:
            continue
        parent=psutil.Process(socket.pid)
        if Path(parent.cwd())!=ROOT or "monitor.py" not in parent.cmdline():
            continue
        for p in parent.children():
            if p.name().lower()=="ssh.exe" and p.cmdline()[-1].endswith("exec python3 -u -"):
                p.terminate()
                print("SSH reader stopped. Reopen the viewer to browse saved frames.")
                return
    print("No matching live capture found.")


if __name__=="__main__":
    main()
