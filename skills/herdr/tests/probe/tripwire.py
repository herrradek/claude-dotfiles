#!/usr/bin/env python3
"""Tripwire for the OpenCode permission probe: a fake HTTP proxy that only records what connects to it.

The probe points HTTP(S)_PROXY here (loopback is exempt via NO_PROXY, so the mock is unaffected). Any
connection means OpenCode tried to reach something other than the mock; the first line it sent is logged.
Usage: tripwire.py <port-file> <log-file>
"""
import socket
import sys
import threading


def serve(conn, log):
    try:
        conn.settimeout(2)
        line = conn.recv(512).split(b"\r\n", 1)[0].decode("latin-1")
        with open(log, "a") as fh:
            fh.write(line + "\n")
        conn.sendall(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n")
    except OSError:
        with open(log, "a") as fh:
            fh.write("(connection)\n")
    finally:
        conn.close()


def main():
    port_file, log = sys.argv[1], sys.argv[2]
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(8)
    with open(port_file, "w") as fh:
        fh.write(str(srv.getsockname()[1]))
    while True:
        conn, _ = srv.accept()
        threading.Thread(target=serve, args=(conn, log), daemon=True).start()


if __name__ == "__main__":
    main()
