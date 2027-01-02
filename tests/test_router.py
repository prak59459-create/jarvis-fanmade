from pathlib import Path

import pytest

from jarvis.core.router import Job, Route, Switch, job_for, leans_on_the_rest, route, split, switch


@pytest.mark.parametrize("file", ["requests_known.tsv", "requests_unseen.tsv"])
def test_requests_go_where_they_belong(file: str) -> None:
    """100 requests each: those the rules were made from, and those they were first tried on (95 right then)."""
    lines = (Path(__file__).parent / file).read_text(encoding="utf-8").splitlines()
    wrong = [text for want, text in (line.split("\t") for line in lines) if job_for(text) != want]
    assert len(lines) == 100
    assert len(wrong) <= 1, wrong


@pytest.mark.parametrize(
    "text",
    ["お昼ごはんまであとどれくらい", "今年はあと何日残ってる", "クリスマスまで何日", "関ヶ原の戦いは何年前"],
)
def test_how_long_it_is_until_something_is_a_sum(text: str) -> None:
    assert job_for(text) is Job.REASON


@pytest.mark.parametrize(
    ("text", "who", "what", "job"),
    [
        ("ジェミニに聞いて、空はなぜ青いの", ("gemini",), "空はなぜ青いの", Job.TALK),
        ("空はなぜ青いのかグロックに聞いてみて", ("groq",), "空はなぜ青いの", Job.TALK),
        ("ジェミニで俳句を作って", ("gemini",), "俳句を作って", Job.WRITE),
        ("ジェミニで答えて 空はなぜ青いの", ("gemini",), "空はなぜ青いの", Job.TALK),
        ("オープンルーターに、富士山の高さを聞いて", ("openrouter",), "富士山の高さ", Job.TALK),
        ("クラウドのAIに今日の天気を聞いて", ("cloud",), "今日の天気", Job.SEARCH),
        ("ジェミニに俳句を作ってもらって", ("gemini",), "俳句を作って", Job.WRITE),
        ("グロックにも聞いてみて", ("groq",), "", Job.TALK),
        ("ローカルで手紙の書き出しを考えて", ("local",), "手紙の書き出しを考えて", Job.WRITE),
        ("グロックって何", (), "グロックって何", Job.TALK),
        ("田中さんに聞いて", (), "田中さんに聞いて", Job.TALK),
        ("クラウドで二次方程式を解いて", ("cloud",), "二次方程式を解いて", Job.REASON),
        ("Geminiに聞いて", ("gemini",), "", Job.TALK),
        ("ジェミニはどう思う？", ("gemini",), "どう思う", Job.TALK),
        ("グロックならどう答えるかな", ("groq",), "どう答えるかな", Job.TALK),
        ("ジェミニの意見も聞きたい", ("gemini",), "意見も聞きたい", Job.TALK),
        ("クラウドはどう使うの", (), "クラウドはどう使うの", Job.TALK),
        ("みんなはどう思うかな", (), "みんなはどう思うかな", Job.TALK),
        ("明日の天気", (), "明日の天気", Job.SEARCH),
    ],
)
def test_the_user_can_name_who_answers(text: str, who: tuple[str, ...], what: str, job: Job) -> None:
    assert route(text) == Route(what, job, who)


@pytest.mark.parametrize(
    ("text", "who", "what"),
    [
        ("ジェミニとグロックに聞いて、空はなぜ青いの", ("gemini", "groq"), "空はなぜ青いの"),
        ("空はなぜ青いのかみんなに聞いて", ("cloud",), "空はなぜ青いの"),
        ("いろんなAIに聞いてみて、時間とは何か", ("cloud",), "時間とは何か"),
    ],
)
def test_several_can_be_asked_together(text: str, who: tuple[str, ...], what: str) -> None:
    asked = route(text)
    assert asked.together
    assert (asked.ask, asked.text) == (who, what)


def test_company_is_no_committee() -> None:
    assert route("みんなで旅行に行くならどこがいい") == Route("みんなで旅行に行くならどこがいい", Job.TALK)
    assert route("みんなで考えて、旅行に行くならどこがいい").together


@pytest.mark.parametrize(
    ("text", "who", "what"),
    [
        ("みんなで話し合って、朝型と夜型はどっちがいい", ("cloud",), "朝型と夜型はどっちがいい"),
        ("朝型と夜型のどっちがいいか、AI同士で議論して", ("cloud",), "朝型と夜型のどっちがいいか"),
        (
            "みんなでよく相談して決めて、夕飯はカレーとパスタのどっち",
            ("cloud",),
            "夕飯はカレーとパスタのどっち",
        ),
        ("AIたちに議論させて、犬と猫のどっちがかわいい", ("cloud",), "犬と猫のどっちがかわいい"),
        ("ほかのAIとも相談してから答えて。転職したほうがいい？", ("cloud",), "転職したほうがいい?"),
        ("ジェミニとグロックで話し合って、宇宙人はいると思う", ("gemini", "groq"), "宇宙人はいると思う"),
        ("ジェミニと相談して、宇宙人はいると思う", ("gemini", "local"), "宇宙人はいると思う"),
        ("みんなで相談して", ("cloud",), ""),
    ],
)
def test_several_can_talk_it_over(text: str, who: tuple[str, ...], what: str) -> None:
    asked = route(text)
    assert asked.together
    assert asked.thorough
    assert (asked.ask, asked.text) == (who, what)


@pytest.mark.parametrize(
    "text",
    [
        "みんなに聞いて、朝型と夜型はどっちがいい",
        "みんなに相談して、朝型と夜型はどっちがいい",
        "妻と相談してから決めるよ",
        "家族みんなで相談して決めた",
        "来週の会議で、みんなで話し合ってほしい議題を考えて",
        "ジェミニに相談して、転職したほうがいい？",
    ],
)
def test_nobody_else_talks_it_over(text: str) -> None:
    assert not route(text).thorough


@pytest.mark.parametrize("text", ["調べて", "ネットで調べてください", "ググって", "検索してみて。"])
def test_look_it_up_alone_means_the_last_question(text: str) -> None:
    assert route(text) == Route("", Job.SEARCH)


@pytest.mark.parametrize(
    "text", ["詳しく調べて", "ネットで詳しく調べて", "もっと詳しく調べてください", "徹底的に調査して"]
)
def test_so_does_look_it_up_in_depth(text: str) -> None:
    assert route(text) == Route("", Job.SEARCH, thorough=True)


@pytest.mark.parametrize(
    "text",
    [
        "量子コンピューターの今の状況を詳しく調べて",
        "来月の沖縄旅行で、雨の日に楽しめる場所を詳しく調べてほしい",
        "最近の円安の原因を徹底的に調べて",
        "ワイヤレスイヤホンをいろいろ調べて、どれがいいか教えて",
        "おすすめのノートパソコンを調べて比較して",
        "引っ越しの費用を調べて表にまとめて",
        "電気自動車の補助金について調査して",
        "電気自動車の補助金についてリサーチしておいて",
        "市場調査をお願い",
        "Rustの非同期ランタイムの違いを詳しく調べて",
        "ジェミニで半導体の市場を詳しく調べて",
    ],
)
def test_some_questions_are_worth_more_than_one_search(text: str) -> None:
    asked = route(text)
    assert (asked.job, asked.thorough, asked.together) == (Job.SEARCH, True, False)


@pytest.mark.parametrize(
    ("text", "job"),
    [
        ("今日の天気を調べて", Job.SEARCH),
        ("ニュースをざっと調べて", Job.SEARCH),
        ("最新のiPhoneについて詳しく教えて", Job.SEARCH),
        ("富士山の高さを詳しく教えて", Job.TALK),
        ("調査していた件はどうなった", Job.TALK),
        ("このコードのエラーの原因を詳しく調べて", Job.CODE),
    ],
)
def test_most_questions_take_one_answer(text: str, job: Job) -> None:
    assert (route(text).job, route(text).thorough) == (job, False)


@pytest.mark.parametrize(
    ("text", "wish"),
    [
        ("これからはジェミニで答えて", ("gemini",)),
        ("グロックに切り替えて", ("groq",)),
        ("モデルをジェミニに変えて", ("gemini",)),
        ("ローカルに戻して", (Switch.LOCAL,)),
        ("しばらくクラウドで答えて", (Switch.CLOUD,)),
        ("おまかせに戻して", (Switch.AUTO,)),
        ("クラウドは使わないで", (Switch.NEVER_OUTSIDE,)),
        ("これからは確認しないで", (Switch.WITHOUT_ASKING,)),
        ("いちいち聞かなくていいよ", (Switch.WITHOUT_ASKING,)),
        ("クラウドは確認せずに使っていいよ", (Switch.WITHOUT_ASKING,)),
        # These may well mean 「listen no longer」 or 「there is no need to check it」.
        ("もう聞かないで", ()),
        ("今から聞かないで", ()),
        ("確認しないで", ()),
        ("ジェミニに聞いて、空はなぜ青いの", ()),
        ("電気を消して", ()),
        ("英語に切り替えて", ()),
        ("確認して", ()),
    ],
)
def test_standing_wishes(text: str, wish: tuple[str, ...]) -> None:
    assert switch(text) == wish


def test_independent_requests_are_taken_apart() -> None:
    both = split("今日の東京の天気を調べて、あと冬の俳句を一句作って")
    assert [(r.text, r.job) for r in both] == [
        ("今日の東京の天気を調べて", Job.SEARCH),
        ("冬の俳句を一句作って", Job.WRITE),
    ]
    named = split("富士山の高さを教えて。それと、ジェミニに聞いて、空はなぜ青いの")
    assert [r.ask for r in named] == [(), ("gemini",)]


@pytest.mark.parametrize(
    "text",
    [
        # Nothing is gained: the GPU does one thing at a time.
        "俳句を一句作って、あと短歌も一首作って",
        # The second part makes no sense without the first.
        "今日の天気を調べて、それからそれを英語にして",
        "あと5分で着く",
        "ジェミニとグロックに聞いて、今日の天気、あと俳句を一句",
    ],
)
def test_what_belongs_together_stays_together(text: str) -> None:
    assert len(split(text)) == 1


def test_what_can_only_be_understood_with_the_rest() -> None:
    assert leans_on_the_rest("それはいつまで")
    assert leans_on_the_rest("もっと詳しく")
    assert not leans_on_the_rest("東京タワーの高さは")
