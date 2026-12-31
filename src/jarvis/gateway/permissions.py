"""What JARVIS may do just like that, what takes a yes of the user each time, and what it never does."""

from dataclasses import dataclass

from ..core.hands import Leave

_ANY = (Leave.GIVEN, Leave.ASK, Leave.REFUSED)
# What can't be undone, or lets something out or somebody in, is never done without a yes.
_ASKED = (Leave.ASK, Leave.REFUSED)


@dataclass(frozen=True)
class Permission:
    # As it is called in [allow] of config.toml
    id: str
    name: str
    about: str
    choices: tuple[Leave, ...] = _ANY


PERMISSIONS = (
    Permission("home", "家電", "照明・エアコン・カーテン・テレビなどの操作と、シーン"),
    Permission("locks", "鍵とガレージ", "鍵・ガレージ・門を開ける（閉めるのは「家電」）", _ASKED),
)

WORDS = {Leave.GIVEN: "確認しない", Leave.ASK: "毎回確認する", Leave.REFUSED: "しない"}
