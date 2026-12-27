"""Minimal LDAPv3 client (pure Python BER) for enterprise directory login (V1.1 B4).

Only what bind-based authentication needs: simple bind, and a subtree equality
search (search-then-bind against a service account). No dependency on ``ldap3``
so the slim control-plane image stays self-contained.

Wire format implemented (RFC 4511):
  LDAPMessage   SEQUENCE { messageID INTEGER, protocolOp, controls [0] OPTIONAL }
  BindRequest   [APPLICATION 0] { version INTEGER, name OCTET STRING,
                                  authentication [0] simple OCTET STRING }
  BindResponse  [APPLICATION 1] { resultCode ENUMERATED, matchedDN, diagnosticMessage }
  SearchRequest [APPLICATION 3] { baseObject, scope ENUMERATED(2 wholeSubtree),
                                  derefAliases, sizeLimit, timeLimit, typesOnly,
                                  filter equalityMatch [3] { attr, value },
                                  attributes SEQUENCE OF OCTET STRING }
  SearchResultEntry [APPLICATION 4] { objectName, attributes SEQUENCE OF
                                      SEQUENCE { type, vals SET OF OCTET STRING } }
  SearchResultDone  [APPLICATION 5] { resultCode, matchedDN, diagnosticMessage }
  UnbindRequest [APPLICATION 2] {}

Security: ``ldaps://`` verifies the server certificate against the system CA
bundle (or ``ca_cert_path`` for an internal CA); plain ``ldap://`` is allowed for
on-prem directories on a trusted network. Passwords are never logged. An empty
password is refused before any socket work because RFC 4513 treats an
unauthenticated simple bind as success.
"""

from __future__ import annotations

import socket
import ssl
from dataclasses import dataclass
from urllib.parse import urlsplit

from .config import LDAPConfig

RESULT_SUCCESS = 0
RESULT_INVALID_CREDENTIALS = 49


class LDAPError(Exception):
    """Directory unavailable or protocol failure (not a credential verdict)."""


class LDAPBindRejected(LDAPError):
    """The directory answered the user bind with invalidCredentials (49)."""

    def __init__(self) -> None:
        super().__init__("invalid credentials")


@dataclass(frozen=True, slots=True)
class LDAPIdentity:
    """What a directory login establishes about a user."""

    dn: str
    username: str
    groups: tuple[str, ...] = ()


# --- BER ---------------------------------------------------------------------


def _encode_length(length: int) -> bytes:
    if length < 0x80:
        return bytes([length])
    encoded = length.to_bytes((length.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(encoded)]) + encoded


def _tlv(tag: int, content: bytes) -> bytes:
    return bytes([tag]) + _encode_length(len(content)) + content


def _int_content(value: int) -> bytes:
    if value == 0:
        return b"\x00"
    length = max(1, (value.bit_length() + 8) // 8)
    return value.to_bytes(length, "big", signed=True)


def _encode_int(value: int) -> bytes:
    return _tlv(0x02, _int_content(value))


def _encode_enum(value: int) -> bytes:
    return _tlv(0x0A, _int_content(value))


def _encode_bool(value: bool) -> bytes:
    return _tlv(0x01, b"\xff" if value else b"\x00")


def _encode_octet(value: str | bytes) -> bytes:
    return _tlv(0x04, value.encode("utf-8") if isinstance(value, str) else value)


def _encode_sequence(*parts: bytes) -> bytes:
    return _tlv(0x30, b"".join(parts))


def _read_tlv(data: bytes, offset: int) -> tuple[int, bytes, int]:
    if offset + 2 > len(data):
        raise LDAPError("truncated BER element")
    tag = data[offset]
    first = data[offset + 1]
    offset += 2
    if first & 0x80:
        count = first & 0x7F
        if count == 0 or offset + count > len(data):
            raise LDAPError("invalid BER length")
        length = int.from_bytes(data[offset : offset + count], "big")
        offset += count
    else:
        length = first
    if offset + length > len(data):
        raise LDAPError("BER value overruns buffer")
    return tag, data[offset : offset + length], offset + length


def _decode_int(content: bytes) -> int:
    if not content:
        return 0
    return int.from_bytes(content, "big", signed=True)


# --- connection --------------------------------------------------------------


class LDAPConnection:
    """One LDAP session over a TCP (or TLS) socket."""

    def __init__(
        self,
        url: str,
        *,
        ca_cert_path: str = "",
        timeout_seconds: float = 5.0,
    ) -> None:
        parts = urlsplit(url)
        host = parts.hostname or ""
        if parts.scheme not in ("ldap", "ldaps") or not host:
            raise LDAPError("ldap url must be ldap:// or ldaps:// with a host")
        port = parts.port or (636 if parts.scheme == "ldaps" else 389)
        try:
            raw = socket.create_connection((host, port), timeout=timeout_seconds)
        except OSError as exc:
            raise LDAPError(f"cannot reach directory at {host}:{port}: {exc}") from exc
        if parts.scheme == "ldaps":
            try:
                context = ssl.create_default_context(
                    cafile=ca_cert_path or None
                )
                raw = context.wrap_socket(raw, server_hostname=host)
            except (ssl.SSLError, OSError) as exc:
                raw.close()
                raise LDAPError(f"TLS handshake with directory failed: {exc}") from exc
        self._socket = raw
        self._message_id = 0
        self._pending = bytearray()

    def close(self) -> None:
        try:
            self._socket.close()
        except OSError:
            pass

    def __enter__(self) -> LDAPConnection:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    # --- framing -------------------------------------------------------------

    def _read_exactly(self, count: int) -> bytes:
        while len(self._pending) < count:
            chunk = self._socket.recv(65536)
            if not chunk:
                raise LDAPError("directory closed the connection")
            self._pending.extend(chunk)
        data = bytes(self._pending[:count])
        del self._pending[:count]
        return data

    def _read_message(self) -> tuple[int, int, bytes]:
        """Return (messageID, protocolOp tag, protocolOp content)."""

        tag = self._read_exactly(1)[0]
        first = self._read_exactly(1)[0]
        if first & 0x80:
            count = first & 0x7F
            if count == 0:
                raise LDAPError("indefinite BER lengths are not supported")
            length = int.from_bytes(self._read_exactly(count), "big")
        else:
            length = first
        content = self._read_exactly(length)
        if tag != 0x30:
            raise LDAPError("unexpected LDAPMessage tag")
        msg_tag, msg_id_content, offset = _read_tlv(content, 0)
        if msg_tag != 0x02:
            raise LDAPError("messageID missing")
        op_tag, op_content, _ = _read_tlv(content, offset)
        return _decode_int(msg_id_content), op_tag, op_content

    def _send(self, operation: bytes) -> int:
        self._message_id += 1
        message = _encode_sequence(_encode_int(self._message_id), operation)
        try:
            self._socket.sendall(message)
        except OSError as exc:
            raise LDAPError(f"cannot send LDAP request: {exc}") from exc
        return self._message_id

    # --- operations ----------------------------------------------------------

    def simple_bind(self, dn: str, password: str) -> int:
        """Send a simple BindRequest and return the directory's result code."""

        operation = _tlv(
            0x60,
            _encode_int(3)
            + _encode_octet(dn)
            + _tlv(0x80, password.encode("utf-8")),
        )
        message_id = self._send(operation)
        while True:
            reply_id, reply_tag, reply_content = self._read_message()
            if reply_id != message_id:
                continue
            if reply_tag != 0x61:
                raise LDAPError("unexpected reply to bind request")
            code_tag, code_content, _ = _read_tlv(reply_content, 0)
            if code_tag != 0x0A:
                raise LDAPError("malformed bind response")
            return _decode_int(code_content)

    def search_equality(
        self,
        base_dn: str,
        attribute: str,
        value: str,
        attributes: tuple[str, ...],
        *,
        size_limit: int = 2,
    ) -> list[tuple[str, dict[str, tuple[str, ...]]]]:
        """Subtree search for ``(attribute=value)``; returns [(dn, attrs), ...]."""

        assertion = _tlv(0xA3, _encode_sequence(_encode_octet(attribute), _encode_octet(value)))
        operation = _tlv(
            0x63,
            _encode_octet(base_dn)
            + _encode_enum(2)  # wholeSubtree
            + _encode_enum(0)  # neverDerefAliases
            + _encode_int(size_limit)
            + _encode_int(5)
            + _encode_bool(False)
            + assertion
            + _encode_sequence(*(_encode_octet(name) for name in attributes)),
        )
        message_id = self._send(operation)
        entries: list[tuple[str, dict[str, tuple[str, ...]]]] = []
        while True:
            reply_id, reply_tag, reply_content = self._read_message()
            if reply_id != message_id:
                continue
            if reply_tag == 0x64:  # searchResEntry
                _, dn_content, offset = _read_tlv(reply_content, 0)
                attrs_tag, attrs_content, _ = _read_tlv(reply_content, offset)
                if attrs_tag != 0x30:
                    raise LDAPError("malformed search entry attributes")
                parsed: dict[str, tuple[str, ...]] = {}
                cursor = 0
                while cursor < len(attrs_content):
                    _, attr_content, cursor = _read_tlv(attrs_content, cursor)
                    _, type_content, inner = _read_tlv(attr_content, 0)
                    type_tag, values_content, _ = _read_tlv(attr_content, inner)
                    if type_tag != 0x31:
                        raise LDAPError("malformed attribute value set")
                    values: list[str] = []
                    value_cursor = 0
                    while value_cursor < len(values_content):
                        _, value_content, value_cursor = _read_tlv(values_content, value_cursor)
                        values.append(value_content.decode("utf-8", "replace"))
                    parsed[type_content.decode("utf-8", "replace")] = tuple(values)
                entries.append((dn_content.decode("utf-8", "replace"), parsed))
            elif reply_tag == 0x65:  # searchResDone
                code_tag, code_content, _ = _read_tlv(reply_content, 0)
                if code_tag != 0x0A:
                    raise LDAPError("malformed search result")
                code = _decode_int(code_content)
                if code != RESULT_SUCCESS:
                    raise LDAPError(f"directory search failed with result code {code}")
                return entries

    def unbind(self) -> None:
        try:
            self._send(_tlv(0x42, b""))
        except LDAPError:
            pass


# --- login flow ----------------------------------------------------------------


def _escape_dn_value(value: str) -> str:
    """Escape a value placed into a DN (RFC 4514)."""

    escaped = value.replace("\\", "\\\\").replace(",", "\\,").replace("+", "\\+")
    escaped = escaped.replace('"', '\\"').replace("<", "\\<").replace(">", "\\>")
    escaped = escaped.replace(";", "\\;").replace("=", "\\=")
    if escaped[:1] in (" ", "#"):
        escaped = "\\" + escaped
    if escaped[-1:] == " ":
        escaped = escaped[:-1] + "\\ "
    return escaped


def _escape_filter_value(value: str) -> str:
    """Escape an assertion value for an LDAP equality filter (RFC 4515)."""

    out = []
    for char in value:
        if char in "\\*()\u0000":
            out.append("\\" + f"{ord(char):02x}")
        else:
            out.append(char)
    return "".join(out)


def authenticate(config: LDAPConfig, username: str, password: str) -> LDAPIdentity | None:
    """Verify a directory credential. Returns the identity, or None when rejected.

    Raises ``LDAPError`` when the directory itself is unreachable or a
    configuration/service-account failure prevents the check (the caller maps
    that to 503, never to a credential verdict).
    """

    if not username or not password:
        raise LDAPBindRejected()
    if config.user_dn_template:
        dn = config.user_dn_template.replace("{username}", _escape_dn_value(username))
        with LDAPConnection(
            config.url,
            ca_cert_path=config.ca_cert_path,
            timeout_seconds=config.timeout_seconds,
        ) as connection:
            code = connection.simple_bind(dn, password)
            connection.unbind()
        if code == RESULT_INVALID_CREDENTIALS:
            raise LDAPBindRejected()
        if code != RESULT_SUCCESS:
            raise LDAPError(f"directory bind failed with result code {code}")
        return LDAPIdentity(dn=dn, username=username, groups=())

    with LDAPConnection(
        config.url,
        ca_cert_path=config.ca_cert_path,
        timeout_seconds=config.timeout_seconds,
    ) as service:
        code = service.simple_bind(config.bind_dn, config.bind_password)
        if code != RESULT_SUCCESS:
            service.unbind()
            raise LDAPError(
                f"service account bind failed with result code {code}; check bind_dn/bind_password"
            )
        try:
            entries = service.search_equality(
                config.base_dn,
                config.user_attribute,
                _escape_filter_value(username),
                tuple(
                    dict.fromkeys(
                        (config.user_attribute, config.group_attribute, "displayName")
                    )
                ),
            )
        finally:
            service.unbind()
    if len(entries) != 1:
        raise LDAPBindRejected()
    dn, attributes = entries[0]
    with LDAPConnection(
        config.url,
        ca_cert_path=config.ca_cert_path,
        timeout_seconds=config.timeout_seconds,
    ) as user:
        code = user.simple_bind(dn, password)
        user.unbind()
    if code == RESULT_INVALID_CREDENTIALS:
        raise LDAPBindRejected()
    if code != RESULT_SUCCESS:
        raise LDAPError(f"directory bind failed with result code {code}")
    names = attributes.get(config.user_attribute) or ()
    groups = attributes.get(config.group_attribute) or ()
    return LDAPIdentity(
        dn=dn,
        username=(names[0] if names else username).strip(),
        groups=tuple(groups),
    )


__all__ = [
    "LDAPBindRejected",
    "LDAPConnection",
    "LDAPError",
    "LDAPIdentity",
    "authenticate",
]
