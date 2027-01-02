"""Web sites by the names that people call them, and how to look for something there."""

from dataclasses import dataclass
from urllib.parse import quote

from ..core.text import fold


@dataclass(frozen=True)
class Site:
    name: str
    address: str
    # What comes before the words that it is asked to look for
    search: str = ""


_SITES = """
Google|https://www.google.com/|https://www.google.com/search?q=|グーグル
Google 画像検索|https://www.google.com/imghp|https://www.google.com/search?udm=2&q=|画像検索, グーグル画像検索, 画像
Google マップ|https://www.google.com/maps|https://www.google.com/maps/search/|グーグルマップ, 地図, マップ, グーグル地図
Google カレンダー|https://calendar.google.com/||グーグルカレンダー
Google ドライブ|https://drive.google.com/|https://drive.google.com/drive/search?q=|グーグルドライブ
Google 翻訳|https://translate.google.com/|https://translate.google.com/?text=|グーグル翻訳
Gmail|https://mail.google.com/|https://mail.google.com/mail/#search/|ジーメール, gメール
YouTube|https://www.youtube.com/|https://www.youtube.com/results?search_query=|ユーチューブ, ようつべ
YouTube Music|https://music.youtube.com/|https://music.youtube.com/search?q=|ユーチューブミュージック
ニコニコ動画|https://www.nicovideo.jp/|https://www.nicovideo.jp/search/|ニコニコ, ニコ動
Twitch|https://www.twitch.tv/|https://www.twitch.tv/search?term=|ツイッチ
Netflix|https://www.netflix.com/|https://www.netflix.com/search?q=|ネットフリックス, ネトフリ
プライムビデオ|https://www.amazon.co.jp/gp/video/storefront|https://www.amazon.co.jp/s?i=instant-video&k=|アマゾンプライムビデオ, アマゾンプライム, アマプラ
ABEMA|https://abema.tv/|https://abema.tv/search?q=|アベマ, アベマtv
TVer|https://tver.jp/|https://tver.jp/search/|ティーバー
Disney+|https://www.disneyplus.com/||ディズニープラス
Hulu|https://www.hulu.jp/||フールー
Spotify|https://open.spotify.com/|https://open.spotify.com/search/|スポティファイ
X|https://x.com/|https://x.com/search?q=|エックス, ツイッター, twitter
Instagram|https://www.instagram.com/||インスタグラム, インスタ
Facebook|https://www.facebook.com/|https://www.facebook.com/search/top?q=|フェイスブック
TikTok|https://www.tiktok.com/|https://www.tiktok.com/search?q=|ティックトック
Reddit|https://www.reddit.com/|https://www.reddit.com/search/?q=|レディット
pixiv|https://www.pixiv.net/|https://www.pixiv.net/tags/|ピクシブ
note|https://note.com/|https://note.com/search?q=|ノート
Discord|https://discord.com/app||ディスコード
Amazon|https://www.amazon.co.jp/|https://www.amazon.co.jp/s?k=|アマゾン
楽天市場|https://www.rakuten.co.jp/|https://search.rakuten.co.jp/search/mall/|楽天
Yahoo! JAPAN|https://www.yahoo.co.jp/|https://search.yahoo.co.jp/search?p=|ヤフー, yahoo, yahoo!
メルカリ|https://jp.mercari.com/|https://jp.mercari.com/search?keyword=|mercari
価格.com|https://kakaku.com/|https://search.kakaku.com/|価格コム, 価格ドットコム, カカクコム
食べログ|https://tabelog.com/|https://tabelog.com/rstLst/?sk=|たべろぐ
クックパッド|https://cookpad.com/jp|https://cookpad.com/jp/search/|cookpad
Wikipedia|https://ja.wikipedia.org/|https://ja.wikipedia.org/w/index.php?search=|ウィキペディア, ウィキ
GitHub|https://github.com/|https://github.com/search?q=|ギットハブ
Stack Overflow|https://stackoverflow.com/|https://stackoverflow.com/search?q=|スタックオーバーフロー
Qiita|https://qiita.com/|https://qiita.com/search?q=|キータ
Zenn|https://zenn.dev/|https://zenn.dev/search?q=|ゼン
ChatGPT|https://chatgpt.com/||チャットgpt, チャットジーピーティー
Gemini|https://gemini.google.com/||ジェミニ
Claude|https://claude.ai/||クロード
Notion|https://www.notion.so/||ノーション
Roblox|https://www.roblox.com/|https://www.roblox.com/discover/?Keyword=|ロブロックス
Steam|https://store.steampowered.com/|https://store.steampowered.com/search/?term=|スチーム, スティーム
Bing|https://www.bing.com/|https://www.bing.com/search?q=|ビング
"""
ALL: list[Site] = []
_BY_NAME: dict[str, Site] = {}
for _line in _SITES.strip().splitlines():
    _name, _address, _search, _said = _line.split("|")
    ALL.append(_site := Site(_name, _address, _search))
    for _word in (_name, *_said.split(", ")):
        _BY_NAME.setdefault(fold(_word), _site)

# 「ブラウザで検索して」 is about no site in particular.
_ANY = {
    fold(word)
    for word in ("ブラウザ", "ブラウザー", "クローム", "chrome", "エッジ", "edge", "ウェブブラウザ")
}
_ENDINGS = ("のさいと", "のほーむぺーじ", "のぺーじ", "のとっぷぺーじ", "さいと")


def find(said: str) -> Site | None:
    """The site that is called so: 「ユーチューブ」, 「アマゾンのサイト」"""
    word = fold(said)
    for ending in _ENDINGS:
        word = word.removesuffix(ending)
    return _BY_NAME.get(word)


def to_look_in(said: str) -> Site | None:
    """The one in which something is to be looked for."""
    site = _BY_NAME["ぐーぐる"] if fold(said) in _ANY else find(said)
    return site if site and site.search else None


def looking_for(site: Site, words: str) -> str:
    """The address of what is found there."""
    return site.search + quote(words, safe="")
