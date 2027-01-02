import subprocess
import sys

import pytest

from jarvis import doctor, firewall
from jarvis.config import Config, IpadConfig

RULE = "JARVIS (only a test)"


def test_what_the_administrator_does() -> None:
    script = firewall.script("C:\\Users\\O'Neil\\pythonw.exe", 11437)
    assert "-Program 'C:\\Users\\O''Neil\\pythonw.exe'" in script
    assert "-LocalPort 11437" in script
    assert "-RemoteAddress LocalSubnet" in script
    assert "{ $_.Direction -eq 'Inbound'" in script


def test_the_doctor_knows_whether_the_ipad_gets_through(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(firewall, "is_open", lambda port: port == 11437)
    assert not doctor._ipad(Config())
    (found,) = doctor._ipad(Config(ipad=IpadConfig(use=True)))
    assert found.ok
    (found,) = doctor._ipad(Config(ipad=IpadConfig(use=True, port=11999)))
    # Another firewall may let it through all the same, so this is no reason to say that something is missing.
    assert not found.ok and not found.needed and "「iPad をつなぐ…」" in found.advice


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows has this firewall")
def test_a_port_is_opened() -> None:
    """The user of the test machine is an administrator, so Windows does not ask."""
    assert not firewall.is_open(11999, RULE)
    try:
        firewall.open_up(11998, RULE)
        assert firewall.is_open(11998, RULE)
        # A rule for another port is of no use, and takes the place of the first.
        assert not firewall.is_open(11999, RULE)
        firewall.open_up(11999, RULE)
        assert firewall.is_open(11999, RULE)
        assert not firewall.is_open(11998, RULE)
    finally:
        subprocess.run(["netsh", "advfirewall", "firewall", "delete", "rule", f"name={RULE}"], check=True)
