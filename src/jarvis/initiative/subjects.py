"""What JARVIS may speak about without having been asked. The user chooses in the settings."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Subject:
    # As it is called in [suggest] of config.toml
    id: str
    name: str
    about: str


SUBJECTS = (
    Subject("danger", "危険", "水漏れ・煙・ガスのセンサーが反応したとき。夜でも鳴らします"),
    Subject("greeting", "朝と夜のあいさつ", "朝の最初に天気と予定を、「おやすみ」のときに戸締まりを伝えます"),
    Subject("plans", "予定", "予定が始まる 10 分前に伝えます（iPad のカレンダー）"),
    Subject("home", "家", "雨なのに窓が開いている、窓を開けたままエアコンが動いている、暑すぎるなど"),
    Subject("pc", "パソコン", "ディスクの空きが少ない、熱い、ダウンロードがたまっているなど"),
    Subject("habits", "習慣", "いつも同じころに頼むことを、自動にするか聞きます"),
)
