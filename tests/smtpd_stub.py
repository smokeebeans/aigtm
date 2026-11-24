"""Tiny in-process SMTP server for tests (accepts everything, stores messages)."""
import socket, socketserver, threading

received = []


class H(socketserver.StreamRequestHandler):
    def handle(self):
        w = lambda s: self.wfile.write((s + "\r\n").encode())
        w("220 stub")
        msg = {"to": [], "data": ""}
        while True:
            line = self.rfile.readline().decode(errors="ignore")
            if not line:
                return
            cmd = line.strip().upper()
            if cmd.startswith(("EHLO", "HELO")):
                w("250 stub")
            elif cmd.startswith("MAIL FROM"):
                w("250 ok")
            elif cmd.startswith("RCPT TO"):
                msg["to"].append(line.split(":", 1)[1].strip().strip("<>"))
                w("250 ok")
            elif cmd == "DATA":
                w("354 go")
                buf = []
                while True:
                    l = self.rfile.readline().decode(errors="ignore")
                    if l.strip() == ".":
                        break
                    buf.append(l)
                msg["data"] = "".join(buf)
                received.append(msg)
                msg = {"to": [], "data": ""}
                w("250 queued")
            elif cmd == "QUIT":
                w("221 bye")
                return
            else:
                w("250 ok")


srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), H)
PORT = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()
