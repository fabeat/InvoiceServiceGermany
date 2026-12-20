"""Exercise SMTP delivery with synthetic DNS, sockets and TLS."""

import ipaddress
import smtplib
import socket
import ssl
from collections import deque
from email import policy
from email.parser import BytesParser
from unittest.mock import Mock
from uuid import UUID

import pytest

from invoices.mail_contracts import SMTPServer
from invoices.smtp import send

DELIVERY = UUID("12345678-1234-5678-1234-567812345678")


class FakeFile:
    def __init__(self, replies):
        self.replies = replies

    def readline(self, _limit):
        reply = self.replies.popleft()
        if isinstance(reply, Exception):
            raise reply
        return reply

    def close(self):
        pass


class FakeSocket:
    def __init__(self, failure: str | None = None, reply_code: dict[str, bytes] | None = None):
        self.failure = failure
        self.reply_code = reply_code if reply_code is not None else {}
        self.replies: deque[bytes | Exception] = deque([b"220 smtp.example.org ready\r\n"])
        self.commands = []
        self.destination = None
        self.timeout = None
        self.closed = False
        self.data = False
        self.tls = False

    def settimeout(self, timeout):
        self.timeout = timeout

    def connect(self, destination):
        self.destination = destination
        if self.failure == "connect":
            raise TimeoutError

    def makefile(self, _mode):
        return FakeFile(self.replies)

    def sendall(self, data):
        self.commands.append(data)
        if self.data:
            self.data = False
            if self.failure == "body":
                raise TimeoutError
            if self.failure == "acceptance":
                self.replies.append(TimeoutError())
            else:
                self.replies.append(self.reply_code.get("acceptance", b"250 accepted\r\n"))
            return
        command = data.split(b" ", 1)[0].strip().lower().decode()
        if self.failure == f"disconnect_{command}":
            self.replies.append(b"")
            return
        if self.failure == command:
            raise TimeoutError
        reply_key = "ehlo_tls" if command == "ehlo" and self.tls else command
        if reply_key in self.reply_code:
            self.replies.extend(self.reply_code[reply_key].splitlines(keepends=True))
        elif command == "ehlo":
            self.replies.extend(
                [b"250-smtp.example.org\r\n", b"250-STARTTLS\r\n", b"250 AUTH PLAIN\r\n"]
            )
        elif command == "starttls":
            self.tls = True
            self.replies.append(b"220 ready\r\n")
        elif command == "auth":
            self.replies.append(b"235 authenticated\r\n")
        elif command in ("mail", "rcpt"):
            self.replies.append(b"250 ok\r\n")
        elif command == "data":
            self.data = True
            self.replies.append(b"354 continue\r\n")
        elif command == "quit":
            self.replies.append(b"221 bye\r\n")
        else:
            raise AssertionError(f"Unexpected SMTP command: {command}")

    def close(self):
        self.closed = True


class FakeContext:
    def __init__(self, failure=None):
        self.hostnames = []
        self.failure = failure

    def wrap_socket(self, sock, *, server_hostname):
        self.hostnames.append(server_hostname)
        if self.failure == "certificate":
            raise ssl.SSLCertVerificationError
        return sock


@pytest.fixture
def server():
    return SMTPServer(
        host="smtp.example.org",
        port=587,
        security="starttls",
        username="test-user",
        sender="rechnung@example.org",
        sender_name="Büro Beispiel",
    )


@pytest.fixture
def wire(monkeypatch):
    state = {"dns": [], "sockets": [], "context": FakeContext(), "failure": None, "replies": {}}

    def resolve(host, port, **_kwargs):
        state["dns"].append((host, port))
        return [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("8.8.8.8", port))]

    def create_socket(family, kind, proto):
        assert (family, kind, proto) == (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP)
        sock = FakeSocket(state["failure"], state["replies"])
        state["sockets"].append(sock)
        return sock

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    monkeypatch.setattr(socket, "socket", create_socket)
    monkeypatch.setattr(ssl, "create_default_context", lambda: state["context"])
    return state


def deliver(server, *, cancellation=False, before_body=lambda: True):
    return send(
        server,
        "synthetic-password",
        "kunde@example.net",
        "RE-2026-001",
        cancellation,
        b"%PDF-test",
        DELIVERY,
        before_body=before_body,
    )


@pytest.fixture
def approval():
    return Mock(return_value=True)


@pytest.mark.parametrize("implicit", [False, True])
@pytest.mark.parametrize("cancellation", [False, True])
def test_versand_nutzt_geprueftes_tls_und_original(server, wire, implicit, cancellation):
    if implicit:
        server = server.model_copy(update={"port": 465, "security": "tls"})
    assert deliver(server, cancellation=cancellation) == "sent"
    assert wire["dns"] == [(server.host, server.port)]
    assert wire["context"].hostnames == [server.host]
    sock = wire["sockets"][0]
    assert sock.destination == ("8.8.8.8", server.port)
    assert sock.timeout > 0 and sock.closed
    commands = sock.commands
    assert (b"STARTTLS\r\n" in commands) is not implicit
    auth_index = next(i for i, command in enumerate(commands) if command.startswith(b"AUTH "))
    if not implicit:
        assert commands.index(b"STARTTLS\r\n") < auth_index
    assert commands[auth_index + 1].startswith(b"mail from:")
    body = next(command for command in commands if command.endswith(b"\r\n.\r\n"))
    message = BytesParser(policy=policy.default).parsebytes(body[:-3])
    kind = "Stornorechnung" if cancellation else "Rechnung"
    assert message["Subject"] == f"{kind} RE-2026-001"
    assert message["Message-ID"] == f"<{DELIVERY.hex}@example.org>"
    assert message["From"].addresses[0].display_name == "Büro Beispiel"
    assert message["To"].addresses[0].addr_spec == "kunde@example.net"
    attachments = list(message.iter_attachments())
    assert len(attachments) == 1
    assert attachments[0].get_content_type() == "application/pdf"
    assert attachments[0].get_filename() == f"{kind}-RE-2026-001.pdf"
    assert attachments[0].get_payload(decode=True) == b"%PDF-test"


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "10.1.2.3",
        "172.16.0.1",
        "169.254.169.254",
        "100.64.0.1",
        "0.0.0.0",
        "224.0.0.1",
        "255.255.255.255",
        "::1",
        "fe80::1",
        "fc00::1",
        "ff02::1",
        "::ffff:8.8.8.8",
        "64:ff9b::7f00:1",
        "2002:7f00:1::",
    ],
)
def test_interne_und_nicht_unicast_adressen_sind_gesperrt(server, wire, monkeypatch, address):
    family = socket.AF_INET if ipaddress.ip_address(address).version == 4 else socket.AF_INET6
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *_a, **_kw: [
            (family, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (address, 587)),
        ],
    )
    assert deliver(server) == "permanent"
    assert wire["sockets"] == []


def test_gemischte_dns_antwort_wird_ganz_abgelehnt(server, wire, monkeypatch):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *_a, **_kw: [
            (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (address, 587))
            for address in ("8.8.8.8", "127.0.0.1")
        ],
    )
    assert deliver(server) == "permanent"
    assert wire["sockets"] == []


@pytest.mark.parametrize("implicit", [False, True])
def test_zertifikatsfehler_verhindert_auth(server, wire, implicit):
    if implicit:
        server = server.model_copy(update={"port": 465, "security": "tls"})
    wire["context"].failure = "certificate"
    assert deliver(server) == "permanent"
    assert not any(command.startswith(b"AUTH ") for command in wire["sockets"][0].commands)
    assert wire["sockets"][0].closed


def test_starttls_behaelt_host_bei_aelterem_smtplib(server, wire, monkeypatch):
    def legacy_connect(client, host, port):
        # Older connect() leaves the initially empty TLS hostname unchanged.
        client._host = ""
        client.sock = client._get_socket(host, port, client.timeout)
        client.file = None
        return client.getreply()

    monkeypatch.setattr(smtplib.SMTP, "connect", legacy_connect)
    assert deliver(server) == "sent"
    assert wire["context"].hostnames == [server.host]
    assert wire["sockets"][0].destination == ("8.8.8.8", server.port)


@pytest.mark.parametrize(
    ("command", "reply", "expected"),
    [
        ("ehlo", b"550 refused\r\n", "permanent"),
        ("starttls", b"454 unavailable\r\n", "temporary"),
        ("auth", b"535 denied\r\n", "permanent"),
        ("mail", b"451 later\r\n", "temporary"),
        ("rcpt", b"550 denied\r\n", "permanent"),
        ("data", b"451 later\r\n", "temporary"),
        ("acceptance", b"451 later\r\n", "temporary"),
        ("acceptance", b"550 denied\r\n", "permanent"),
        ("acceptance", b"354 unexpected\r\n", "unknown"),
    ],
)
def test_smtp_antworten_werden_klassifiziert(server, wire, command, reply, expected):
    wire["replies"][command] = reply
    if command == "ehlo":
        # HELO fallback does not support STARTTLS.
        wire["replies"]["helo"] = b"550 refused\r\n"
    assert deliver(server) == expected
    assert wire["sockets"][0].closed


@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        ("connect", "temporary"),
        ("auth", "temporary"),
        ("data", "temporary"),
        ("body", "unknown"),
        ("acceptance", "unknown"),
        ("quit", "sent"),
    ],
)
def test_verbindungsabbruch_und_bestaetigte_uebergabe(server, wire, failure, expected):
    wire["failure"] = failure
    assert deliver(server) == expected
    assert wire["sockets"][0].closed


def test_fehlendes_starttls_erlaubt_keine_anmeldung(server, wire):
    wire["replies"]["ehlo"] = b"250 AUTH PLAIN\r\n"
    assert deliver(server) == "permanent"
    assert not any(command.startswith(b"AUTH ") for command in wire["sockets"][0].commands)


@pytest.mark.parametrize("methods", [b"XOAUTH2", b"XOAUTH2 OAUTHBEARER", b""])
def test_unterstuetzte_anmeldemethoden_fehlen_ist_dauerhaft(server, wire, methods):
    wire["replies"]["ehlo_tls"] = b"250-smtp.example.org\r\n250 AUTH " + methods + b"\r\n"
    assert deliver(server) == "permanent"
    sock = wire["sockets"][0]
    assert sock.closed
    assert b"STARTTLS\r\n" in sock.commands
    assert not any(command.startswith(b"AUTH ") for command in sock.commands)


@pytest.mark.parametrize("reply", [b"454 try later\r\n", b"421 unavailable\r\n"])
def test_voruebergehender_anmeldefehler_bleibt_wiederholbar(server, wire, reply):
    wire["replies"]["auth"] = reply
    assert deliver(server) == "temporary"
    assert wire["sockets"][0].closed


def test_freigabe_erfolgt_nach_data_und_vor_dem_body(server, wire):
    def approve():
        sock = wire["sockets"][0]
        assert sock.commands[-1] == b"DATA\r\n"
        assert sock.data
        return True

    assert deliver(server, before_body=approve) == "sent"
    assert any(command.endswith(b"\r\n.\r\n") for command in wire["sockets"][0].commands)


@pytest.mark.parametrize("failure", [False, True])
def test_fehlende_oder_fehlgeschlagene_freigabe_sendet_keinen_body(server, wire, failure):
    def deny():
        if failure:
            raise RuntimeError("Synthetic authorization failure")
        return False

    assert deliver(server, before_body=deny) == "unknown"
    sock = wire["sockets"][0]
    assert sock.closed and sock.commands[-1] == b"DATA\r\n"


@pytest.mark.parametrize("failure", ["connect", "auth", "data"])
def test_abbruch_vor_data_fragt_keine_freigabe_ab(server, wire, approval, failure):
    wire["failure"] = failure
    assert deliver(server, before_body=approval) == "temporary"
    approval.assert_not_called()
    assert wire["sockets"][0].closed


@pytest.mark.parametrize("command", ["starttls", "auth", "data"])
def test_echter_verbindungsabbruch_vor_body_ist_voruebergehend(server, wire, approval, command):
    wire["failure"] = f"disconnect_{command}"
    assert deliver(server, before_body=approval) == "temporary"
    approval.assert_not_called()
    assert wire["sockets"][0].closed


def test_abgelehntes_data_fragt_keine_freigabe_ab(server, wire, approval):
    wire["replies"]["data"] = b"451 later\r\n"
    assert deliver(server, before_body=approval) == "temporary"
    approval.assert_not_called()
    assert wire["sockets"][0].closed


def test_kopfzeilen_injektion_oeffnet_keine_verbindung(server, wire):
    assert (
        send(
            server,
            "secret",
            "a@example.org\r\nBcc: b@example.org",
            "RE-1",
            False,
            b"pdf",
            DELIVERY,
            before_body=lambda: True,
        )
        == "permanent"
    )
    assert (
        send(
            server,
            "secret",
            "a@example.org",
            "RE-1\r\nBcc: x",
            False,
            b"pdf",
            DELIVERY,
            before_body=lambda: True,
        )
        == "permanent"
    )
    assert wire["dns"] == []


@pytest.mark.parametrize("recipient", ["", "@example.org", "a@", "a@@example.org"])
def test_ungueltige_adresse_oeffnet_keine_verbindung(server, wire, recipient):
    assert (
        send(server, "secret", recipient, "RE-1", False, b"pdf", DELIVERY, before_body=lambda: True)
        == "permanent"
    )
    assert wire["dns"] == []


def test_ungueltige_antwort_nach_daten_bleibt_unbekannt(server, wire):
    wire["replies"]["acceptance"] = b"5" * 10000 + b"\r\n"
    assert deliver(server) == "unknown"


def test_oeffentliche_ipv6_adresse_bleibt_gepinnt(server, wire, monkeypatch):
    sock = FakeSocket()
    resolutions = []

    def resolve(host, port, **_kwargs):
        resolutions.append(host)
        return [
            (
                socket.AF_INET6,
                socket.SOCK_STREAM,
                socket.IPPROTO_TCP,
                "",
                ("2001:4860:4860::8888", port, 0, 0),
            )
        ]

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    monkeypatch.setattr(socket, "socket", lambda *_args: sock)
    assert deliver(server) == "sent"
    assert resolutions == [server.host]
    assert sock.destination == ("2001:4860:4860::8888", server.port, 0, 0)
    assert wire["context"].hostnames == [server.host]


@pytest.mark.parametrize(
    "answer",
    [
        [],
        [(socket.AF_UNIX, socket.SOCK_STREAM, 0, "", ("8.8.8.8", 587))],
        [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("2001:4860::1", 587))],
        [(socket.AF_INET6, socket.SOCK_STREAM, 0, "", ("2001:4860::1%eth0", 587))],
    ],
)
def test_unbrauchbare_dns_antworten_oeffnen_keine_verbindung(server, wire, monkeypatch, answer):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *_args, **_kwargs: answer)
    assert deliver(server) == "permanent"
    assert wire["sockets"] == []


def test_ausweichadresse_bleibt_gepinnt(server, wire, monkeypatch):
    first, second = FakeSocket(failure="connect"), FakeSocket()
    sockets = iter([first, second])
    resolutions = []

    def resolve(host, port, **_kwargs):
        resolutions.append(host)
        return [
            (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (address, port))
            for address in ("8.8.8.8", "1.1.1.1")
        ]

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    monkeypatch.setattr(socket, "socket", lambda *_args: next(sockets))
    assert deliver(server) == "sent"
    assert resolutions == [server.host]
    assert first.destination == ("8.8.8.8", server.port) and first.closed
    assert second.destination == ("1.1.1.1", server.port) and second.closed
    assert wire["context"].hostnames == [server.host]


def test_dns_ausfall_ist_voruebergehend(server, wire, monkeypatch):
    def unavailable(*_args, **_kwargs):
        raise socket.gaierror

    monkeypatch.setattr(socket, "getaddrinfo", unavailable)
    assert deliver(server) == "temporary"
    assert wire["sockets"] == []
