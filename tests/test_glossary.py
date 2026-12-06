"""용어 사전 (C-61). 정의는 glossary.py 한 곳에서, 지표 용어의 비유·산식은 지표 카드 설명에서 온다."""

from __future__ import annotations

from ratios.analysis_view import EXPLANATIONS
from ratios.assistant import BANNED
from ratios.glossary import CATEGORIES, DOCS05_TERMS, META, TERMS
from ratios.metrics import METRICS

from test_web_analysis import _make


def test_every_term_has_meta_and_known_metric():
    assert set(META) == set(TERMS) and len(TERMS) == 70
    assert all(m.category in CATEGORIES for m in META.values())
    assert all(m.metric in METRICS for m in META.values() if m.metric)


def test_screen_names_are_unique():
    """화면 문장에서 알아볼 이름(용어와 별칭)은 한 용어에만 속해야 한다."""
    names = [n for t, m in META.items() for n in (t, *m.aliases)]
    assert len(names) == len(set(names))


def test_metric_names_used_on_cards_are_in_dictionary():
    """카드에 나오는 주요 지표 이름은 사전에서 찾을 수 있어야 한다."""
    names = {n for t, m in META.items() for n in (t, *m.aliases)}
    for key in ("roe", "roa", "debt_ratio", "current_ratio", "equity_ratio", "operating_margin", "net_margin", "fcf", "capex"):
        name = METRICS[key][0].name.split(" (")[0]
        assert name in names, name


def test_reviewed_definitions_are_unchanged_and_new_ones_are_drafts():
    assert all(TERMS[t].reviewed for t in DOCS05_TERMS)
    assert not TERMS["ROE"].reviewed and not TERMS["접수번호"].reviewed


def test_glossary_api(tmp_path):
    client, _ = _make(tmp_path)
    body = client.get("/api/glossary").json()
    assert body["categories"] == list(CATEGORIES) and len(body["terms"]) == 70
    roe = next(t for t in body["terms"] if t["term"] == "ROE")
    assert roe["metric"] == "roe" and roe["aliases"] == ["자기자본이익률"] and roe["category"] == "비율·지표"
    assert roe["analogy"] == EXPLANATIONS["roe"].analogy and roe["formula"] == METRICS["roe"][0].formula
    assert roe["reviewed"] is False and roe["choseong"] == "ROE"
    debt = next(t for t in body["terms"] if t["term"] == "부채비율")
    assert debt["choseong"] == "ㅂㅊㅂㅇ" and "금융회사" in debt["caution"]
    plain = next(t for t in body["terms"] if t["term"] == "접수번호")
    assert plain["metric"] is None and plain["analogy"] is None and plain["formula"] is None
    text = str(body)
    assert not [w for w in BANNED if w in text]


# --- 출처 대조 용어 (C-66) --------------------------------------------------------------------

from ratios.glossary import SOURCED_TERMS, SOURCES  # noqa: E402

ALLOWED_SOURCE_PREFIXES = ("https://eiec.kdi.re.kr/material/wordDicDetail.do?dic_idx=",
                           "https://www.bok.or.kr/portal/ecEdu/ecWordDicary/search.do?menuNo=200688&query=")


def test_every_new_term_has_a_public_source():
    assert set(SOURCED_TERMS) <= set(SOURCES)
    for term, (org, entry, url) in SOURCES.items():
        assert org in ("KDI", "BOK") and entry and url.startswith(ALLOWED_SOURCE_PREFIXES), term
    assert all(not SOURCED_TERMS[t].reviewed for t in SOURCED_TERMS)  # 검토 전 초안


def test_sourced_definitions_do_not_judge():
    """출처에 있던 평가 문장(양호, 부실 등)은 옮기지 않는다."""
    text = str([(t.basic, t.intermediate) for t in SOURCED_TERMS.values()]) + str([META[k].caution for k in SOURCED_TERMS])
    assert not [w for w in BANNED if w in text]
    assert "부실기업" not in text and "건전하다" not in text


def test_glossary_api_returns_source(tmp_path):
    client, _ = _make(tmp_path)
    terms = {t["term"]: t for t in client.get("/api/glossary").json()["terms"]}
    nim = terms["순이자마진(NIM)"]
    assert nim["category"] == "금융업" and nim["aliases"] == ["순이자마진", "NIM"]
    assert nim["source"]["name"] == "한국은행 경제용어사전" and nim["source"]["entry"] == "순이자마진(NIM)"
    assert terms["이자보상배율"]["source"]["name"] == "KDI 경제교육·정보센터 시사용어사전"
    assert terms["영업이익"]["source"]["url"].endswith("dic_idx=1831")  # 기존 용어에도 출처를 붙였다
    assert terms["유동자산"]["source"] is None
