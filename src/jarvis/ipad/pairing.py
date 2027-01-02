"""How an iPad gets to know this PC: a QR code with its address and a secret that only the two of them have."""

import hashlib
import secrets
import socket
from dataclasses import dataclass
from urllib.parse import urlencode

import psutil

from .. import keys

# Letters that can't be taken for one another. They stand for 125 bits, which nobody can guess.
_LETTERS = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_GROUPS, _IN_A_GROUP = 5, 5
_LOCK = keys.Lock("ipad", "JARVIS_IPAD_CODE")
# The app on the iPad has said that such links are for it.
_SCHEME = "jarvis-fanmade"
# The networks between this PC and what runs inside it lead nowhere else.
_WITHIN = ("vethernet", "virtualbox", "vmware", "docker", "wsl", "br-", "veth")
_MOST_ADDRESSES = 4


@dataclass(frozen=True)
class Invitation:
    """What an iPad has to know to be let in."""

    name: str
    addresses: tuple[str, ...]
    port: int
    code: str

    @property
    def link(self) -> str:
        """For the QR code. The camera of the iPad opens the app with it."""
        where = [("name", self.name), ("port", str(self.port)), ("code", self.code)]
        return f"{_SCHEME}://pair?{urlencode([*where, *(('host', host) for host in self.addresses)])}"

    @property
    def readable_code(self) -> str:
        """For whoever has to type it."""
        begins = range(0, len(self.code), _IN_A_GROUP)
        return "-".join(self.code[at : at + _IN_A_GROUP] for at in begins)


def code() -> str | None:
    """The secret, if there is one yet."""
    found = keys.find(_LOCK)
    return found and tidy(found)


def new_code() -> str:
    """Makes another secret. The iPads that know the old one stay outside from now on."""
    made = "".join(secrets.choice(_LETTERS) for _ in range(_GROUPS * _IN_A_GROUP))
    keys.save(_LOCK, made)
    return made


def tidy(typed: str) -> str:
    """The code however it was typed."""
    return typed.upper().replace("-", "").replace(" ", "").translate(str.maketrans("OIL", "011"))


def key(code: str) -> bytes:
    """What the connection is encrypted with."""
    return hashlib.sha256(f"jarvis-fanmade ipad 1 {code}".encode()).digest()


def invitation(port: int) -> Invitation:
    return Invitation(socket.gethostname(), tuple(addresses()), port, code() or new_code())


def addresses() -> list[str]:
    """Where this PC is in the home network, the likeliest first."""
    states = psutil.net_if_stats()
    found = [
        address.address
        for name, own in psutil.net_if_addrs().items()
        if name in states and states[name].isup and not name.lower().startswith(_WITHIN)
        for address in own
        if address.family == socket.AF_INET and not address.address.startswith(("127.", "169.254."))
    ]
    outwards = _outwards()
    found.sort(key=lambda address: address != outwards)
    # The router may give this PC another address some day. Its name stays.
    return [*found[:_MOST_ADDRESSES], f"{socket.gethostname()}.local"]


def _outwards() -> str:
    """The address from which this PC goes to the internet. Nothing is sent to find that out."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect(("192.0.2.1", 9))
            return str(probe.getsockname()[0])
        except OSError:
            return ""
