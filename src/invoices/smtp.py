"""Deliver an issued PDF over authenticated, certificate-verified SMTP."""

import ipaddress
import re
import smtplib
import socket
import ssl
from collections.abc import Callable
from email.errors import HeaderParseError
from email.headerregistry import Address
from email.message import EmailMessage
from email.policy import SMTP
from email.utils import formatdate
from typing import Literal
from uuid import UUID

from invoices.mail_contracts import SMTPServer

type DeliveryResult = Literal["sent", "temporary", "permanent", "unknown", "check_unavailable"]

_TIMEOUT = 15


class BeforeBodyUnavailable(Exception):
    """The caller could not check permission before the message was sent."""


class _UnsafeAddress(ValueError):
    """The configured host resolved to an address outside the public Internet."""


def _resolve(host: str, port: int) -> list[tuple[socket.AddressFamily, str]]:
    addresses: list[tuple[socket.AddressFamily, str]] = []
    for family, _, _, _, sockaddr in socket.getaddrinfo(
        host, port, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP
    ):
        if family not in (socket.AF_INET, socket.AF_INET6):
            raise _UnsafeAddress
        if not isinstance(sockaddr[0], str) or "%" in sockaddr[0]:
            raise _UnsafeAddress
        address = ipaddress.ip_address(sockaddr[0])
        if (family == socket.AF_INET) != isinstance(address, ipaddress.IPv4Address):
            raise _UnsafeAddress
        if (
            not address.is_global
            or address.is_multicast
            or address.is_reserved
            or address.is_loopback
            or address.is_link_local
            or (
                isinstance(address, ipaddress.IPv6Address)
                and (address.ipv4_mapped or address.sixtofour or address.teredo)
            )
        ):
            raise _UnsafeAddress
        item = (socket.AddressFamily(family), str(address))
        if item not in addresses:
            addresses.append(item)
    if not addresses:
        raise _UnsafeAddress
    return addresses


class _PinnedSMTP(smtplib.SMTP):
    """Connect only to previously validated numeric addresses, retaining the TLS name."""

    def __init__(
        self,
        addresses: list[tuple[socket.AddressFamily, str]],
        context: ssl.SSLContext,
        implicit_tls: bool,
    ) -> None:
        super().__init__(local_hostname="localhost", timeout=_TIMEOUT)
        self._addresses = addresses
        self._context = context
        self._implicit_tls = implicit_tls

    def _get_socket(self, host: str, port: int, timeout: float) -> socket.socket:
        # Older smtplib versions do not retain the host passed to connect() for STARTTLS.
        self._host = host
        for family, address in self._addresses:
            sock = socket.socket(family, socket.SOCK_STREAM, socket.IPPROTO_TCP)
            try:
                sock.settimeout(timeout)
                destination = (address, port) if family == socket.AF_INET else (address, port, 0, 0)
                sock.connect(destination)
                if self._implicit_tls:
                    return self._context.wrap_socket(sock, server_hostname=host)
                return sock
            except ssl.SSLCertVerificationError:
                sock.close()
                raise
            except OSError:
                sock.close()
        raise OSError("SMTP connection unavailable")


def _message(
    server: SMTPServer,
    recipient: str,
    number: str,
    cancellation: bool,
    pdf: bytes,
    delivery_id: UUID,
) -> bytes:
    # ASCII envelope addresses avoid accidentally requiring SMTPUTF8.
    server.sender.encode("ascii")
    recipient.encode("ascii")
    sender = Address(display_name=server.sender_name, addr_spec=server.sender)
    target = Address(addr_spec=recipient)
    if sender.addr_spec != server.sender or target.addr_spec != recipient:
        raise ValueError("Invalid address")
    domain = sender.domain.lower()
    if not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?", domain):
        raise ValueError("Invalid sender domain")
    kind = "Stornorechnung" if cancellation else "Rechnung"
    filename_number = re.sub(r"[^A-Za-z0-9._-]", "_", number).strip(".")
    message = EmailMessage(policy=SMTP)
    message["From"] = sender
    message["To"] = target
    message["Date"] = formatdate(usegmt=True)
    message["Message-ID"] = f"<{delivery_id.hex}@{domain}>"
    message["Subject"] = f"{kind} {number}"
    message.set_content(f"Im Anhang finden Sie Ihre {kind} {number}.")
    message.add_attachment(
        pdf, maintype="application", subtype="pdf", filename=f"{kind}-{filename_number}.pdf"
    )
    return message.as_bytes()


def _result(code: int) -> DeliveryResult:
    if 400 <= code < 500:
        return "temporary"
    if 500 <= code < 600:
        return "permanent"
    return "temporary"


def send(
    server: SMTPServer,
    password: str,
    recipient: str,
    number: str,
    cancellation: bool,
    pdf: bytes,
    delivery_id: UUID,
    *,
    before_body: Callable[[], bool],
) -> DeliveryResult:
    """Return unknown if acceptance may have occurred without a definitive response.

    Report an unavailable permission check only before sending the message.
    """
    client: _PinnedSMTP | None = None
    sending = False
    try:
        message = _message(server, recipient, number, cancellation, pdf, delivery_id)
        addresses = _resolve(server.host, server.port)
        context = ssl.create_default_context()
        client = _PinnedSMTP(addresses, context, server.security == "tls")
        code, _ = client.connect(server.host, server.port)
        if code != 220:
            return _result(code)
        if server.security == "starttls":
            client.starttls(context=context)
        client.ehlo_or_helo_if_needed()
        # SMTP.login raises a generic OSError when no advertised method is usable.
        methods = client.esmtp_features.get("auth", "").split()
        if not any(method in methods for method in ("CRAM-MD5", "PLAIN", "LOGIN")):
            return "permanent"
        client.login(server.username, password)
        code, _ = client.mail(server.sender)
        if code != 250:
            return _result(code)
        code, _ = client.rcpt(recipient)
        if code not in (250, 251):
            return _result(code)
        code, _ = client.docmd("DATA")
        if code != 354:
            return _result(code)
        # Once the body is sent, a lost response leaves delivery uncertain.
        payload = re.sub(rb"(?m)^\.", b"..", message)
        if not payload.endswith(b"\r\n"):
            payload += b"\r\n"
        try:
            allowed = before_body()
        except BeforeBodyUnavailable:
            return "check_unavailable"
        except Exception:
            # A failed authorization check must never release the message.
            return "unknown"
        if not allowed:
            return "unknown"
        sending = True
        client.send(payload + b".\r\n")
        code, _ = client.getreply()
        if code != 250:
            if 400 <= code < 600:
                return _result(code)
            return "unknown"
        try:
            client.quit()
        except OSError:
            pass
        return "sent"
    except smtplib.SMTPResponseException as error:
        # getreply can synthesize an error for an invalid response after DATA.
        return "unknown" if sending else _result(error.smtp_code)
    except (
        _UnsafeAddress,
        ssl.SSLCertVerificationError,
        smtplib.SMTPNotSupportedError,
        HeaderParseError,
        ValueError,
    ):
        return "unknown" if sending else "permanent"
    except OSError:
        return "unknown" if sending else "temporary"
    finally:
        if client is not None:
            try:
                client.close()
            except OSError:
                pass
