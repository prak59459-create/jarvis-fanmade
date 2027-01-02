"""`jarvis ipad`: lets the iPad in or keeps it out, and shows how to connect it."""

import segno

from .. import config, firewall
from ..keys import KeyStoreError
from . import pairing

_RESTART = "JARVIS が動いていたら、起動し直してください。"


def choose(wish: str | None) -> bool:
    ipad = config.load().ipad
    try:
        match wish:
            case "on":
                ipad = config.change({"ipad.use": True}).ipad
                _open_firewall(ipad.port)
                print(f"iPad をつなげるようにしました。{_RESTART}")
            case "off":
                config.change({"ipad.use": False})
                print(f"iPad をつながないようにしました。{_RESTART}")
                return True
            case "new":
                pairing.new_code()
                print(f"新しいコードにしました。前のコードの iPad はつながらなくなります。{_RESTART}")
        if not ipad.use:
            print("iPad: つながないようになっています（つなげるようにするには: jarvis.bat ipad on）")
            return True
        invitation = pairing.invitation(ipad.port)
    except KeyStoreError as error:
        print(error)
        return False
    print("\niPad の「カメラ」でこの QR コードを写し、出てきたボタンを押してください。\n")
    segno.make(invitation.link, error="m", micro=False).terminal(compact=True)
    print(f"\nカメラを使えないときは、アプリに入力します。\nアドレス: {invitation.addresses[0]}")
    print(f"コード: {invitation.readable_code}")
    return True


def _open_firewall(port: int) -> None:
    if firewall.is_open(port):
        return
    print("Windows の確認が出たら、「はい」を選んでください…")
    try:
        firewall.open_up(port)
    except firewall.NotOpened as error:
        print(error)
