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


@pytest.mark.parametrize("text", ["調べて", "ネットで調べてください", "ググって", "検索してみて。"])
def test_look_it_up_alone_means_the_last_question(text: str) -> None:
    assert route(text) == Route("", Job.SEARCH)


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
