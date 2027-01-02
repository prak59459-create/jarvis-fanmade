"""The AI router: what a request takes, and who is asked to do it.

It works by rules alone, so it costs no time. What the rules can't tell is
left to the expert, which hands a request over when it needs the web.
"""

import re
import unicodedata
from dataclasses import dataclass, replace
from enum import StrEnum


class Job(StrEnum):
    TALK = "talk"
    # It takes the hands of JARVIS, not only its words.
    DO = "do"
    REASON = "reason"
    CODE = "code"
    WRITE = "write"
    SEARCH = "search"


@dataclass(frozen=True)
class Route:
    """Where a request goes."""

    text: str
    job: Job
    # Who the user wants to do it: "local", "cloud" or services by name. Empty: whoever suits best.
    ask: tuple[str, ...] = ()
    # Several AIs answer the same question, and their answers are put together.
    together: bool = False
    # It is worth more than one try: what is to be looked up is looked up from several sides, and those who answer
    # together talk it over.
    thorough: bool = False
    # What was said before, if it goes on with that.
    after: str = ""


class Switch(StrEnum):
    """A standing wish about who should do the work."""

    LOCAL = "local"
    CLOUD = "cloud"
    AUTO = "auto"
    NEVER_OUTSIDE = "never outside"
    WITHOUT_ASKING = "without asking"


class Consent(StrEnum):
    """Whether questions may go to AI services on the internet to be thought about."""

    ASK = "ask"
    GIVEN = "auto"
    REFUSED = "off"


_NUMBER = r"(?:\d[\d,.]*|[一二三四五六七八九十百千万億]+)"

# What takes hands or a calendar. If JARVIS can't do it, the expert says so; the web is of no use here.
_TAKES_HANDS = re.compile(
    r"(予定|カレンダー|スケジュール|リマインダー?|アラーム|タイマー).*(確認|教え|入れ|追加|ずらし|変え|消し|セット|かけ|ある|は$|何)"
    r"|(電気|照明|ライト|エアコン|暖房|冷房|カーテン|テレビ|鍵|音量|画面|室温)(を|の|は|も)?.*(つけ|付け|消し|消え|入れ|切っ|開け|閉め|上げ|下げ|度に|明るく|暗く|オン|オフ)"
    r"|(アプリ|ブラウザ|メモ帳|エクスプローラー?|フォルダー?|ファイル|デスクトップ|ダウンロード|ゴミ箱|写真|ウィンドウ)(を|の|は|に).*(開い|開け|起動|整理し|まとめ|消し|削除し|移し|閉じ|並べ)て"
    r"|(メール|ライン|LINE|メッセージ|電話|返信)(を|で|に|し).*(送っ|し)て(くれ|ほしい|おいて|$|ください)"
    r"|(音楽|曲|動画|ラジオ|BGM)(を|も)?.*(かけ|流し|再生し|止め)て"
    r"|(分|時間|時|時半)(後|前)?に?(起こし|知らせ|教え)て$",
    re.I,
)

_LOOK_UP = re.compile(
    r"検索|調べて(?!い?[るた])|調べられる|調べといて|ググ|(ネット|ウェブ|web|インターネット)(で|の|上)"
    r"|(調査|リサーチ|下調べ)(を)?(し(て(?!い?[るた])|と(い)?て)|(お願い|頼む|頼み))",
    re.I,
)
# 「詳しく調べて」, 「調べて比べて」. 「詳しく教えて」 only asks for a longer answer.
_IN_DEPTH = (
    r"(?:もっと|さらに|もう少し|もうちょっと|なるべく|できるだけ)?"
    r"(?:詳しく|くわしく|詳細に|細かく|徹底(?:的に)?|じっくり|しっかり|念入りに|入念に|深く|幅広く|広く|多角的に|本格的に|いろ(?:いろ|んな角度から)(?:と)?|色々(?:と)?)"
)
_THOROUGH = re.compile(
    rf"{_IN_DEPTH}.{{0,15}}(?:調べ|検索|調査|リサーチ)|(?:調査|リサーチ|下調べ)(?:を)?(?:し(?:て|と)|お願い|頼)"
    r"|調べ(?:て|た(?:うえ|上)で)、?.{0,12}(?:比較|比べ|まとめ|整理し|報告|レポート)|(?:比較|比べ).{0,8}調べ",
    re.I,
)
_SEARCH = re.compile(
    r"最新(?!の注意)|一番新しい|新しい(モデル|機種|バージョン|機能|シリーズ)|最近の(ニュース|話題|事件|流行)|(話題|流行|人気)(の|に)|口コミ|クチコミ|評判|在庫"
    r"|ニュース|速報|選挙|震度|地震の(情報|規模)|天気|気温|降水|花粉|台風|(雨|雪)(は|が|って)?.{0,3}(降|ふ)(る|り|って)"
    r"|(暑|寒|冷え|涼し|暖か)く?.{0,4}(なる|なりそう|込)"
    r"|株価|為替|円安|円高|ドル円|日経|ビットコイン|仮想通貨|相場|レート(は|を|って)"
    r"|(値段|価格|料金|運賃|電気代|ガソリン代?)(は|を|って|が|の)"
    r"|(始発|終電|最終|時刻表|運行|遅延|運休)|(電車|新幹線|バス|飛行機|フライト).*(何時|いくら|時間)"
    r"|近く(の|で|に)|最寄り|近所|営業時間|(何時|いつ)(まで|から)(やって|開い|営業)|(開いて|やって|売って|営業して)い?る(店|所|ところ|カフェ|喫茶|レストラン|居酒屋|薬局|病院|？|\?|$)"
    r"|(?<!何)試合(の|は|が|で|に|って|を|結果|？|\?|$)|スコア|(優勝|順位|勝敗|結果)(は|を|って)|(今日|昨日|きのう)?(は|が)?(勝った|負けた)(の|か|？|\?|$)"
    r"|発売|(新作|新刊|新曲|新型|新製品)|上映|放送|配信|公開日|アップデート|リリース|バージョン|サポート(は|って|の)?(期限|終了|いつ)"
    r"|受賞|ノーベル|芥川賞|直木賞|オリンピック|ワールドカップ|紅白"
    r"|(今|いま|現在)の.{0,6}(総理|首相|大統領|大臣|知事|市長|社長|監督|チャンピオン|王者)"
    r"|(今|いま)(いくら|何度|何位|やって(い)?る)|(今年|来年|今月|来月|今週|来週|今期)の?.*(日程|いつ|開催|おすすめ|アニメ|ドラマ|映画)"
    r"|利用規約|公式(サイト|ページ)|記事",
    re.I,
)

_LANGUAGE = (
    r"python|パイソン|java ?script|ジャバスクリプト|type ?script|c\+\+|c#|シーシャープ|\bjava\b|ジャバ|rust|go言語|\blua|ルア"
    r"|ruby|ルビー|php|sql|html|css|react|リアクト|vue|power ?shell|パワーシェル|bash|kotlin|swift|\br言語|vba"
)
_CODE = re.compile(
    r"コード(?!レス|番号)|プログラム(?!の予定)|プログラミング|スクリプト|ソース|関数|正規表現|リファクタ|デバッグ|コンパイル|アルゴリズム"
    rf"|({_LANGUAGE}).*(で|の|を|に|が)|({_LANGUAGE}) ?(直|書|作|教)|((二重|無限|for|while) ?ループ)|\bgit\b|ギット|コミット|プルリク|\bapi\b|json|csv|バッチファイル|シェル|マクロ|クエリ"
    r"|(syntax|index|key|type|value|name|attribute|import|runtime|null\w*) ?error|exception|(エラー|例外)(の|が|を|って|メッセージ|コード)"
    r"|(unity|ユニティ|unreal|ロブロックス|roblox).*(スクリプト|させ|ように|処理|作)|\bdef |\bfunction\b|[{};]\s*$|console\.|print\(|<\w+>"
    r"|(ボット|bot).*(作|コード)",
    re.I,
)
# What is wrong with it does not stand on the web.
_OWN_CODE = re.compile(r"(この|その|次の|以下の|さっきの|今の)|コード|エラー|例外|バグ|動かな")
# 「Pythonって何」 is a question about the world, not a piece of programming.
_ABOUT = re.compile(r"(って|とは|は)(何|なに|どんな(もの|言語))(ですか|なの|？|\?)?$|^[^でをに]{1,20}とは$")

_REASON = re.compile(
    r"計算|確率|何通り|組み合わせは|(平均|合計|差額)(は|を|が|って)|割引|(\d|割|％|%|パーセント).*(いくら|何円)|年利|利率|利息|利益率?"
    r"|時速|秒速|分速|平方|立方|面積|体積|方程式|因数分解|微分|積分|素数|数列|対数|\blog|平方根|ルート\d|[二2]乗|\d+乗"
    r"|量る|(より|の方が).*(一番|最も|番目|誰|どれ|順)|論理|矛盾|パズル|証明|推理|犯人|嘘つき|どっちが(得|安|早|速)|どちらが(得|安|早|速)|順序立て|よく考えて|じっくり考え|順を追って"
    r"|\d\s*[-+*/×÷]\s*\d|\d(たす|足す|ひく|引く|かける|掛ける|わる|割る)\d|[xXyY]\s*(=|イコール|二乗)"
    rf"|{_NUMBER}(日|か月|ヶ月|週間|年|時間|分)(後|前)は"
    # 「お昼まであとどれくらい」, 「クリスマスまで何日」, 「関ヶ原の戦いは何年前」
    r"|あと(何(日|週|か月|ヶ月|年|時間|分)|ど(れ|の)[くぐ]らい)|まで(は|に)?何(日|週間|か月|ヶ月|年)|何(日|週間|か月|ヶ月|年)前(?!から|まで)",
    re.I,
)
_HOW_MUCH = re.compile(
    r"何(人|日|円|時|分|個|回|本|枚|試合|キロ|メートル|歳|年|倍|％|%|リットル|番目|グラム|割)|いくら|いくつ|どれくらい|どのくらい|誰"
)

# What to do with a text that is given along with the request.
_REWORD = re.compile(
    r"(要約|翻訳|和訳|英訳|添削|清書)(し|を)|(訳し|言い換え|書き換え|書き直し|言い直し)て"
    r"|(敬語|丁寧|簡潔|短く|分かりやすく|わかりやすく|英語|日本語|韓国語|中国語)(に|な文に|な言い方に)?(訳|直|し(て|直)|書き)"
)
_WRITE = re.compile(
    r"(書い|訳し|翻訳し|添削し|要約し|言い換え|書き換え|書き直し|清書し|詠ん|綴っ)て|要約|翻訳|和訳|英訳|作文"
    r"|(英語|日本語|韓国語|中国語|フランス語|ドイツ語|スペイン語|敬語|丁寧語|標準語|関西弁|大阪弁)(に|で|だと)(は|って)?(して|直|訳|なお|言|何|なん|どう|翻)"
    r"|(文章|文面|文|例文|文例|メール|手紙|メッセージ|ライン|連絡|レポート|作文|スピーチ|挨拶|物語|小説|話|怪談|歌詞|詩|自己紹介|自己PR|志望動機|紹介文|感想|タイトル|キャッチコピー|台本|ブログ)"
    r"(の|を|は|に|も|っぽ)?.{0,12}(案|考え|書|作|直し|見せ|お願い|短く|まとめ|ちょうだい|欲し|ほし)"
    r"|(もっと|少し)?(丁寧|簡潔|短く|柔らかく|やさしく|分かりやすく|わかりやすく).{0,6}(して|直して|書き)|箇条書き"
    r"|(俳句|短歌|川柳|五七五|詩|物語|続き).*(作|詠|書|考)|三行で|[一二三四五六七八九十\d]+(字|文字|行)(で|くらい|程度|以内)",
    re.I,
)


def job_for(text: str) -> Job:
    """What kind of thinking a request takes."""
    text = unicodedata.normalize("NFKC", text).strip().rstrip("。、.!！")
    if _TAKES_HANDS.search(text):
        return Job.DO
    if _LOOK_UP.search(text) and (
        not _CODE.search(text) or (_THOROUGH.search(text) and not _OWN_CODE.search(text))
    ):
        return Job.SEARCH
    if _REWORD.search(text) and not _CODE.search(text):
        return Job.WRITE
    # 「10時15分に出て1時間50分かかると何時」 is about time, but not about a timetable.
    sums = len(re.findall(_NUMBER, text)) >= 2 and _HOW_MUCH.search(text)
    if _SEARCH.search(text) and not sums:
        return Job.SEARCH
    if _CODE.search(text) and not _ABOUT.search(text):
        return Job.CODE
    if _WRITE.search(text):
        return Job.WRITE
    if sums or _REASON.search(text):
        return Job.REASON
    return Job.TALK


# Speech recognition writes the names of the services in katakana. 「グロック」 is also how Grok is said.
_NAMES = {
    "gemini": r"ジェミニ|ジェミナイ|ジェミニー|gemini",
    "groq": r"グロック|グロッグ|グロク|groq|grok",
    "openrouter": r"オープン ?ルーター?|open ?router",
    "cloud": r"クラウド|外部",
    "local": r"ローカル|手元|オフライン|この(?:パソコン|pc)の中",
}
_NAME = "|".join(f"(?P<{id}>{pattern})" for id, pattern in _NAMES.items())
_ANY = "|".join(_NAMES.values())
_AI = r"(?:さん|の)?(?:ai|エーアイ|モデル|人工知能|ほう|方)?(?:だけ)?"
_TOGETHER = (
    r"(?:みんな|全員|両方|それぞれ|いろんな|いろいろな|複数の|いくつかの|全部の|すべての|二つの|三つの|2つの|3つの)"
    r"(?:ai|エーアイ|モデル|人工知能)?"
)
_BY_NAME = rf"(?:{_ANY}){_AI}(?:(?:と|や|、|,)(?:{_ANY}){_AI})*"
_WHO = rf"(?:{_BY_NAME}|{_TOGETHER})"
_ASK = r"(?:聞い|きい|訊い|尋ね|質問し|相談し|頼ん|お願いし|答えさせ|考えさせ|調べさせ|書かせ)"
_PLEASE = r"(?:てみて|てきて|といて|ておいて|て)(?:ください|下さい|くれる|くれない|ほしい|欲しい|もらえる|もらって|ね|よ)?"
# 「ジェミニに聞いて、空はなぜ青いの」, 「空はなぜ青いのかジェミニに聞いて」, 「ジェミニで俳句を作って」
_ASKED_FIRST = re.compile(
    rf"^(?P<who>{_WHO})に(?:も)?{_ASK}(?:{_PLEASE}|たいんだけど|たいのですが)[、。,\s]*(?P<what>.*)$", re.I
)
_ASKED_LAST = re.compile(
    rf"^(?P<what>.*?)(?:について|に関して|のこと|って|とは|を|は|か)?(?:も)?[、。,\s]*(?P<who>{_WHO})に(?:も)?{_ASK}{_PLEASE}[。!?]*$",
    re.I,
)
# 「ジェミニに空がなぜ青いか聞いて」, 「ジェミニに俳句を作ってもらって」
_ASKED_BETWEEN = re.compile(
    rf"^(?P<who>{_WHO})に(?:も)?[、,\s]*(?P<what>.+?)(?:について|に関して|のこと|って|とは|を|は|か)?{_ASK}{_PLEASE}[。!?]*$",
    re.I,
)
_HAD_DONE_BY = re.compile(
    rf"^(?P<who>{_WHO})に(?:も)?[、,\s]*(?P<what>.+[てで])もら(?:って|える|えますか|いたい|おう)(?:ください|ね|です)?[。!?]*$",
    re.I,
)
# 「みんなで旅行に行くなら」 is no wish for several answers, but 「みんなで考えて」 is.
_IN_COMPANY = r"(?!(?:みんな|全員|両方|それぞれ)で(?!も?[、,\s]*(?:考え|答え|こたえ|調べ|意見|予想)))"
_DONE_BY = re.compile(rf"^{_IN_COMPANY}(?P<who>{_WHO})(?:で|を使って)(?:も)?[、,\s]*(?P<what>.+)$", re.I)
# 「ジェミニはどう思う」, 「グロックの意見も聞きたい」
_WHAT_ABOUT = re.compile(
    rf"^(?P<who>{_BY_NAME})(?:(?:は|なら|だったら|だと)[、,\s]*(?=(?:どう|何て|なんて|何と|なんと)(?:思|考え|答え|言|見|感じ))"
    r"|の(?=(?:意見|考え|見解|答え)(?:は|も|を|が)))(?P<what>.{1,20}?)[。!?]*$",
    re.I,
)

# 「みんなで話し合って、朝型と夜型はどっちがいい」, 「朝型がいいかどうか、AI同士で議論して」
_SEVERAL = (
    r"(?:みんな|全員|(?:いろんな|いろいろな|複数の|いくつかの|全部の|すべての|ほかの|他の|別の)?"
    r"(?:ai|エーアイ|人工知能|モデル)(?:同士|どうし|たち|達|全員|みんな)?)"
)
_TALK_IT_OVER = (
    rf"(?P<who>{_BY_NAME}|{_SEVERAL})"
    rf"(?:(?:で|とも?)[、,\s]*(?:{_IN_DEPTH}|よく)?(?:相談し|話し合っ|話しあっ|議論し|討論し|検討し|意見を出し合っ)"
    rf"|(?:にも?)?[、,\s]*(?:{_IN_DEPTH}|よく)?(?:話し合わ|議論さ|討論さ|相談さ)せ)"
    rf"(?:て(?:から)?(?:答え|こたえ|決め|考え|教え|まとめ))?{_PLEASE}"
)
_TALKED_OVER_FIRST = re.compile(rf"^{_TALK_IT_OVER}(?:[、。,\s]+(?P<what>.*))?$", re.I)
_TALKED_OVER_LAST = re.compile(
    rf"^(?P<what>.+?)(?:について|に関して|のこと|って|とは|を|は)?(?:も)?[、。,\s]*{_TALK_IT_OVER}[。!?]*$",
    re.I,
)

# 「調べて」 alone: what was asked before is meant.
_ON_THE_WEB = r"(?:(?:ネット|ウェブ|web|インターネット)で)?"
_JUST_LOOK_UP = re.compile(
    rf"^{_ON_THE_WEB}(?P<more>{_IN_DEPTH})?{_ON_THE_WEB}(?:調べ|調査し|検索し|ググっ){_PLEASE}[。!?]*$", re.I
)
_JUST_ANSWER = re.compile(rf"^(?:答え|こたえ|考え|やっ|お願いし){_PLEASE}(?:[、。,\s]+|$)")

_FROM_NOW_ON = r"(?:これから|今後|以後|今から|しばらく|普段|ふだん|いつも)(?:は|も)?[、,]?"
_SWITCH = re.compile(
    rf"^(?:{_FROM_NOW_ON}(?:ずっと)?(?P<by>{_WHO})(?:で|に|を使って)(?:も)?(?:答え|考え|し|やっ|お願い|頼む|いい|聞い|切り替え|変え)?\S{{0,6}}"
    rf"|(?:モデル|ai|エーアイ|頭脳)?(?:を|は)?(?P<to>{_WHO})に(?:切り替え|変え|変更し|戻し|戻っ|し)て(?:ください|くれる|ね)?)[。!?]*$",
    re.I,
)
_AUTO = re.compile(
    r"^(?:モデル|ai|エーアイ)?(?:を|は)?(?:自動|おまかせ|お任せ|いつも通り|元)(?:に|で)(?:切り替え|変え|戻し|選ん|し|お願い)?(?:て|で)?(?:ください|くれる|ね)?[。!?]*$",
    re.I,
)
_JUST_BACK = re.compile(r"^元に戻して(?:ください|くれる|ね)?[。!?]*$")
_NEVER_OUTSIDE = re.compile(
    rf"^(?:{_FROM_NOW_ON})?(?:クラウド|外部|外)(?:の)?(?:ai|モデル|サービス)?(?:は|を|に|へ)?(?:もう)?(?:使わ|送ら|出さ|聞か)ない(?:で|でください|でね)[。!?]*$",
    re.I,
)
# Not 「もう聞かないで」 or 「確認しないで」 alone: they can mean something else, and this lets everything go out.
_WITHOUT_ASKING = re.compile(
    rf"^(?=.*(?:毎回|いちいち|クラウド|外部|(?:これから|今後|以後).*確認))(?:{_FROM_NOW_ON})?(?:(?:クラウド|外部|外)(?:の)?(?:ai|モデル|サービス)?(?:に|へ|を|は)?)?"
    r"[、,]?(?:毎回|いちいち|もう)?(?:確認(?:しないで|しなくて(?:も)?|せずに)|(?:聞|き)か(?:ないで|なくて(?:も)?|ずに))(?:いい|大丈夫|送って|使って|構わない|かまわない)?(?:よ|です|ください|ね|いい|いいよ)*[。!?]*$",
    re.I,
)


def route(text: str) -> Route:
    """Who should do a request, as far as the words tell."""
    text = unicodedata.normalize("NFKC", text).strip()
    if found := _JUST_LOOK_UP.match(text):
        return Route("", Job.SEARCH, thorough=bool(found["more"]))
    for pattern in (_TALKED_OVER_FIRST, _TALKED_OVER_LAST):
        if found := pattern.match(text):
            what, who = (found["what"] or "").strip("、。, "), _who(found["who"])
            if len(who) == 1 and who[0] not in ("cloud", "local"):
                # 「ジェミニと相談して」 takes two.
                who = (*who, "local")
            return Route(what, job_for(what), who or ("cloud",), together=True, thorough=True)
    for pattern in (_ASKED_FIRST, _ASKED_BETWEEN, _HAD_DONE_BY, _DONE_BY, _WHAT_ABOUT, _ASKED_LAST):
        if found := pattern.match(text):
            what = _JUST_ANSWER.sub("", found["what"].strip("、。, "))
            who = _who(found["who"])
            route = Route(what, job_for(what), who or ("cloud",), together=not who or len(who) > 1)
            return replace(route, thorough=_is_thorough(text, route.job))
    job = job_for(text)
    return Route(text, job, thorough=_is_thorough(text, job))


def _is_thorough(text: str, job: Job) -> bool:
    return job is Job.SEARCH and bool(_THOROUGH.search(text))


def switch(text: str) -> tuple[Switch | str, ...]:
    """The standing wish in an utterance; empty if it is not one."""
    text = unicodedata.normalize("NFKC", text).strip()
    if _NEVER_OUTSIDE.match(text):
        return (Switch.NEVER_OUTSIDE,)
    if _WITHOUT_ASKING.match(text):
        return (Switch.WITHOUT_ASKING,)
    if _AUTO.match(text):
        return (Switch.AUTO,)
    if found := _SWITCH.match(text):
        return _who(found["by"] or found["to"])
    return ()


def goes_on(text: str) -> bool:
    """Whether it goes on with what was just being done: 「もう一つ足して」, 「やっぱり3時にして」, 「それを消して」"""
    text = unicodedata.normalize("NFKC", text).strip().rstrip("。、.!！?？")
    return leans_on_the_rest(text) or bool(_GOES_ON.search(text))


def leaves_open_what(text: str) -> bool:
    """「元に戻して」 may mean who answers, and it may mean the lamp."""
    return bool(_JUST_BACK.match(unicodedata.normalize("NFKC", text).strip()))


def _who(text: str) -> tuple[str, ...]:
    return tuple(dict.fromkeys(str(found.lastgroup) for found in re.finditer(_NAME, text, re.I)))


# 「今日の天気を調べて、あと俳句を一句」
_AND_ALSO = re.compile(
    r"[、。,\s]*(?:あと(?:は)?(?!で|に|の|から|\d)|それと|それから|ついでに|あわせて|合わせて|もう一つ|もうひとつ)[、,\s]*"
)
_GOES_ON = re.compile(
    r"^(?:もう(?:一|1|ひと|少し|ちょっと)|あと|やっぱり?|ついでに|追加|続けて|ほかに|他に|次|今度は|今のを?|さっきの)"
    r"|(?:し|入れ|消し|変え|書い|足し|直し|戻し|移し|開い|閉じ|見せ|読ん|送っ)[てで](?:おいて|みて)?(?:ください|くれる|ほしい|ね|よ)*$"
)
_LEANS_ON_THE_REST = re.compile(
    r"^(?:それ|その|これ|この|あれ|あの|そこ|ここ|同じ|結果|さっき|もっと|じゃあ|では|ほかに|他に|続き|いつ|いくら|どこ|誰|なんで|どうして)"
)


def leans_on_the_rest(text: str) -> bool:
    """Whether a request can only be understood together with what was said before."""
    return bool(_LEANS_ON_THE_REST.match(text))


def split(text: str) -> list[Route]:
    """The independent requests in an utterance.

    They are taken apart only if that lets them go on side by side: one looks
    something up on the web while the expert here does the other.
    """
    whole = route(text)
    parts = [part.strip("、。, ") for part in _AND_ALSO.split(whole.text)]
    if len(parts) < 2 or whole.together or any(len(p) < 3 or leans_on_the_rest(p) for p in parts):
        return [whole]
    routes = [route(part) for part in parts]
    if len({r.job is Job.SEARCH for r in routes}) < 2 and not any(r.ask for r in routes):
        return [whole]
    return [replace(r, ask=r.ask or whole.ask) for r in routes]
