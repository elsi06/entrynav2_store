import socket
import socketserver
import struct
import threading
import unittest

from hu_installer import hsfz
from hu_installer import i18n

i18n.use("en")  # messages are checked in English

VIN = b"WBA12345678901234"


def frame(control, body=b""):
    return struct.pack(">IH", len(body), control) + body


class Gateway(socketserver.BaseRequestHandler):
    reset_answer = b"\x51\x01"

    def handle(self):
        header = self.request.recv(6)
        length, control = struct.unpack(">IH", header)
        body = self.request.recv(length)
        tester, ecu, uds = body[0], body[1], body[2:]
        self.request.sendall(frame(hsfz.CTRL_IDENT, b"DIAGADR10BMWMAC001122334455BMWVIN" + VIN))  # announcement
        self.request.sendall(frame(hsfz.CTRL_ACK, body))
        if ecu != hsfz.HU:
            self.request.sendall(frame(0x0042, bytes((tester, ecu))))
            return
        reply = bytes((ecu, tester))
        if uds == b"\x22\xf1\x90":
            self.request.sendall(frame(1, reply + b"\x7f\x22\x78"))
            self.request.sendall(frame(1, reply + b"\x62\xf1\x90" + VIN))
        elif uds == b"\x22\x17\x2a":
            self.request.sendall(frame(1, reply + b"\x62\x17\x2a\x00" + bytes((169, 254, 42, 7)) + bytes(8)))
        elif uds[:1] == b"\x11":
            if self.reset_answer:
                self.request.sendall(frame(1, reply + self.reset_answer))
        else:
            self.request.sendall(frame(1, reply + b"\x7f" + uds[:1] + b"\x31"))


class Ident(socketserver.BaseRequestHandler):
    def handle(self):
        data, sock = self.request
        if data == frame(hsfz.CTRL_IDENT):
            sock.sendto(frame(hsfz.CTRL_IDENT, b"DIAGADR10BMWMAC001122334455BMWVIN" + VIN), self.client_address)


class HsfzTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        socketserver.TCPServer.allow_reuse_address = True
        cls.tcp = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Gateway)
        cls.udp = socketserver.ThreadingUDPServer(("127.0.0.1", 0), Ident)
        for server in (cls.tcp, cls.udp):
            threading.Thread(target=server.serve_forever, daemon=True).start()
        cls.port = cls.tcp.server_address[1]

    @classmethod
    def tearDownClass(cls):
        for server in (cls.tcp, cls.udp):
            server.shutdown()
            server.server_close()

    def test_read_did_skips_announcement_ack_and_pending(self):
        self.assertEqual(hsfz.read_did("127.0.0.1", 0xF190, port=self.port), VIN)

    def test_negative_response(self):
        with self.assertRaises(hsfz.NegativeResponse) as caught:
            hsfz.read_did("127.0.0.1", 0x1234, port=self.port)
        self.assertEqual(caught.exception.nrc, 0x31)

    def test_gateway_routing_error(self):
        with self.assertRaises(hsfz.HsfzError):
            hsfz.read_did("127.0.0.1", 0xF190, ecu=0x12, port=self.port)

    def test_ecu_reset(self):
        self.assertEqual(hsfz.ecu_reset("127.0.0.1", port=self.port), "accepted")
        Gateway.reset_answer = b"\x7f\x11\x22"
        try:
            self.assertEqual(hsfz.ecu_reset("127.0.0.1", port=self.port), "refused:0x22")
            Gateway.reset_answer = b""
            self.assertEqual(hsfz.ecu_reset("127.0.0.1", port=self.port, timeout=0.5), "no-answer")
        finally:
            Gateway.reset_answer = b"\x51\x01"

    def test_identify(self):
        found = hsfz.identify([("127.0.0.1", None)], targets=["127.0.0.1"], port=self.udp.server_address[1], wait=1)
        self.assertEqual(found[0]["vin"], VIN.decode())
        self.assertEqual(found[0]["gateway"], "127.0.0.1")

    def test_hu_address_from_did(self):
        from hu_installer import netif
        data = hsfz.read_did("127.0.0.1", 0x172A, port=self.port)
        self.assertEqual(netif.hu_address_from_did(data), "169.254.42.7")


if __name__ == "__main__":
    unittest.main()
