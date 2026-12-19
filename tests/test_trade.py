"""매매 판단 검증(지금 매수/기다렸다 매수/보류 + 손절·목표가·기간 청산) 테스트."""
import numpy as np
import pandas as pd

from pipeline import trade


def tx(price=100.0, sup=((95.0, "20일선"), (90.0, "스윙 저점")), res=((112.0, "스윙 고점"), (125.0, "52주 고점")),
       stop=93.0, rsi=50.0, disp=102.0, setup="pullback"):
    return {"setup": setup,
            "levels": {"support": [{"price": p, "label": l, "dist": round((p / price - 1) * 100, 1)} for p, l in sup],
                       "resistance": [{"price": p, "label": l, "dist": round((p / price - 1) * 100, 1)} for p, l in res],
                       "stop": {"price": stop}},
            "values": {"rsi": rsi, "disparity": disp}}


def bars(rows, start="2026-01-05"):
    """rows = [(open, high, low, close), ...]"""
    idx = pd.bdate_range(start, periods=len(rows))
    return pd.DataFrame(rows, index=idx, columns=["Open", "High", "Low", "Close"], dtype=float)


def test_plan_buy_now_when_rr_ok():
    pl = trade.plan(tx(), 100.0, "daily")
    assert pl["action"] == "buy" and pl["target"] == 112.0 and abs(pl["rr"] - 12 / 7) < 0.01
    # 이번 주는 2차 저항이 목표
    assert trade.plan(tx(), 100.0, "weekly")["target"] == 125.0


def test_plan_wait_when_extended_or_low_rr():
    # 1차 저항이 가까워 지금 값 손익비 4/7 < 1.5 → 20일선 95에서 손익비 (104-95)/(95-93)=4.5 → 지정가 대기
    pl = trade.plan(tx(res=((104.0, "20일선"),)), 100.0, "daily")
    assert pl["action"] == "wait" and pl["limit"] == 95.0 and pl["wait_days"] == 3
    # 과열(RSI 72)이면 손익비가 좋아도 기다림
    assert trade.plan(tx(rsi=72.0), 100.0, "daily")["action"] == "wait"


def test_plan_skip_cases():
    assert trade.plan(tx(), 100.0, "daily", relaxed=True)["action"] == "skip"
    assert trade.plan(tx(), 100.0, "daily", stage40=4)["action"] == "skip"
    assert trade.plan(tx(setup="downtrend"), 100.0, "daily")["action"] == "skip"
    assert trade.plan(tx(stop=None), 100.0, "daily")["action"] == "skip"
    # 저항 가깝고 지지선이 손절가 아래뿐 → 보류
    pl = trade.plan(tx(res=((103.0, "20일선"),), sup=((92.0, "스윙 저점"),)), 100.0, "daily")
    assert pl["action"] == "skip" and "자신 없음" in pl["reason"]
    assert trade.plan(None, 100.0, "daily")["action"] == "skip"


def test_simulate_target_stop_time_and_gap():
    pl = trade.plan(tx(), 100.0, "daily")  # 진입 다음 날 시가, 손절 93, 목표 112, 5거래일
    # 3일째 고가가 목표가 도달
    df = bars([(100, 101, 99, 100), (101, 105, 100, 104), (104, 113, 103, 111), (111, 111, 108, 109)])
    r = trade.simulate(pl, df, 0, "us")
    assert r["status"] == "closed" and r["why"] == "목표가" and r["exit"] == 112.0 and r["days"] == 3
    assert abs(r["ret"] - (12 - 0.05)) < 1e-6 and r["win"]
    # 같은 날 손절·목표가 모두 닿으면 손절(보수적)
    df = bars([(100, 113, 92, 100)])
    assert trade.simulate(pl, df, 0, "us")["why"] == "손절"
    # 갭 하락이면 시가에 손절
    df = bars([(100, 101, 99, 100), (90, 91, 88, 89)])
    r = trade.simulate(pl, df, 0, "kr")
    assert r["why"] == "손절(갭 하락)" and r["exit"] == 90.0 and abs(r["ret"] - (-10 - 0.25)) < 1e-6
    # 5거래일 동안 아무것도 안 닿으면 5일째 종가
    df = bars([(100, 102, 98, 101)] * 4 + [(101, 103, 99, 102)] + [(102, 120, 101, 119)])
    r = trade.simulate(pl, df, 0, "us")
    assert r["why"] == "보유 기간 만료" and r["exit"] == 102.0 and r["days"] == 5
    # 아직 기간이 안 끝났으면 진행 중
    assert trade.simulate(pl, bars([(100, 102, 98, 101)] * 2), 0, "us")["status"] == "open"


def test_simulate_wait_fill_unfilled_and_fill_day_stop():
    pl = trade.plan(tx(res=((104.0, "20일선"),)), 100.0, "daily")  # 지정가 95, 3거래일, 손절 93, 목표 104
    # 3일 안에 95까지 안 내려오면 미체결
    assert trade.simulate(pl, bars([(100, 101, 96, 100)] * 3), 0, "us")["status"] == "unfilled"
    assert trade.simulate(pl, bars([(100, 101, 96, 100)] * 2), 0, "us")["status"] == "waiting"
    # 2일째 체결(시가 98 → 지정가 95), 3일째 목표가
    df = bars([(100, 101, 96, 100), (98, 99, 94.5, 96), (97, 105, 96, 103)])
    r = trade.simulate(pl, df, 0, "us")
    assert r["fill"] == 95.0 and r["fill_date"] == df.index[1].strftime("%Y-%m-%d") and r["why"] == "목표가"
    # 갭 하락으로 지정가보다 낮은 시가에 체결
    assert trade.simulate(pl, bars([(94, 96, 93.5, 95), (95, 105, 95, 104)]), 0, "us")["fill"] == 94.0
    # 체결 당일 손절가까지 밀렸으면 손절로 봄
    r = trade.simulate(pl, bars([(97, 98, 92, 96)]), 0, "us")
    assert r["why"] == "손절" and r["exit"] == 93.0
    # 체결 당일 목표가 도달은 인정하지 않음(다음 날부터)
    r = trade.simulate(pl, bars([(97, 106, 94, 105), (105, 105, 104.5, 104.8)] + [(104, 104, 103, 103.5)] * 3), 0, "us")
    assert r["why"] == "목표가(갭 상승)" and r["exit"] == 105.0


def test_skip_not_scored_and_summary():
    items = []
    for k, (act_tx, rel) in enumerate([(tx(), False), (tx(), True)]):
        pl = trade.plan(act_tx, 100.0, "daily", relaxed=rel)
        df = bars([(100, 113, 99, 111)])
        items.append({"horizon": "daily", "plan": pl, "trade": trade.simulate(pl, df, 0, "us"),
                      "final": {"win": False, "ex": -1.0}})
    s = trade.summarize(items)["daily"]
    assert s["plans"] == 2 and s["skip"] == 1 and s["closed"] == 1 and s["win_rate"] == 100.0
    assert s["all_picks"]["n"] == 2 and s["all_picks"]["win_rate"] == 0.0


def test_entry_pos_rules():
    df = bars([(1, 1, 1, 10), (1, 1, 1, 11), (1, 1, 1, 12)], start="2026-03-02")
    assert trade.entry_pos(df, "2026-03-02", "2026-03-03") == 1
    # asof가 없으면 추천일 이전에서 추천가와 같은 종가 다음 봉
    assert trade.entry_pos(df, None, "2026-03-04", 11.0) == 2
    assert trade.entry_pos(df, None, "2026-03-03", None) == 1
    assert trade.entry_pos(df, "2026-03-04", "2026-03-04") is None


def test_backtest_has_trade_rules():
    from pipeline import backtest
    rng = np.random.default_rng(3)
    hist = {}
    for k in range(6):
        n = 520
        c = 100 * np.exp(np.cumsum(rng.normal(0.0004, 0.015, n)))
        o = c * (1 + rng.normal(0, 0.004, n))
        h = np.maximum(o, c) * (1 + np.abs(rng.normal(0, 0.006, n)))
        lo = np.minimum(o, c) * (1 - np.abs(rng.normal(0, 0.006, n)))
        hist[f"T{k}"] = pd.DataFrame({"Open": o, "High": h, "Low": lo, "Close": c, "Volume": 1e6},
                                     index=pd.bdate_range("2023-01-02", periods=n))
    res = backtest.run(hist, workers=1)
    tr = res["trade_rules"]
    assert set(tr) == {"daily", "weekly", "monthly"}
    d = tr["daily"]
    assert abs(sum(d["share"].values()) - 100) < 0.5 and d["samples"] > 0
    ch = d["challenger"]  # 2026-12-05 도전자(손절폭 최소 2×ATR) 측정
    assert abs(sum(ch["share"].values()) - 100) < 0.5 and "2×ATR" in ch["text"]
    assert ch["diff"] is None or set(ch["diff"]) == {"avg", "t", "win"}
    ch2 = d["challenger2"]  # 2026-12-19 도전자2(손절폭 최소 1×ATR) 측정
    assert abs(sum(ch2["share"].values()) - 100) < 0.5 and "1×ATR" in ch2["text"]
    # 손절을 덜 넓히므로 2×ATR보다 보류가 많지 않음
    assert ch2["share"]["skip"] <= ch["share"]["skip"] + 0.5


def test_challenger_min_stop_atr_only_widens_stop():
    """도전자 규칙: 손절가를 진입가 − 2×ATR보다 가깝게 두지 않음. 기본(실전) 계획은 그대로."""
    t = tx(stop=99.0, res=((110.0, "스윙 고점"),))
    t["values"]["atr_pct"] = 2.0  # ATR = 2
    base = trade.plan(t, 100.0, "daily")
    assert base["action"] == "buy" and base["stop"] == 99.0  # 실전: 손절 1%
    ch = trade.plan(t, 100.0, "daily", min_stop_atr=2.0)
    assert ch["stop"] == 96.0 and abs(ch["rr"] - 10 / 4) < 0.01  # 100 − 2×2, 손익비 (110−100)/4
    # 이미 손절폭이 2×ATR보다 넓으면 그대로
    assert trade.plan(tx(), 100.0, "daily", min_stop_atr=2.0)["stop"] == 93.0
    # ATR 정보가 없으면 도전자도 기존과 같음
    assert trade.plan(tx(), 100.0, "daily", min_stop_atr=2.0) == trade.plan(tx(), 100.0, "daily")


def test_score_items_trims_unfinished_session_and_mismatch():
    from datetime import datetime
    from zoneinfo import ZoneInfo
    df = bars([(100, 101, 99, 100), (100, 101, 99, 100.5), (100, 113, 99, 111)], start="2026-03-02")  # 3/2~3/4
    item = {"date": "2026-03-03", "horizon": "daily", "ticker": "005930.KS", "entry": 100.0,
            "plan": trade.plan(tx(), 100.0, "daily", asof="2026-03-02")}
    mk = lambda t: "kr" if t.endswith(".KS") else "us"  # noqa: E731
    # 3/4 11:00 KST 장중 실행 → 3/4 봉(목표가 도달)은 아직 쓰지 않음
    trade.score_items([item], {"005930.KS": df}, datetime(2026, 3, 4, 11, 0, tzinfo=ZoneInfo("Asia/Seoul")), mk)
    assert item["trade"]["status"] == "open"
    trade.score_items([item], {"005930.KS": df}, datetime(2026, 3, 4, 16, 0, tzinfo=ZoneInfo("Asia/Seoul")), mk)
    assert item["trade"]["status"] == "closed" and item["trade"]["why"] == "목표가"
    # 추천가와 가격 이력이 20% 넘게 어긋나면 채점하지 않음
    bad = {**item, "entry": 50.0, "trade": None}
    trade.score_items([bad], {"005930.KS": df}, datetime(2026, 3, 5, 16, 0, tzinfo=ZoneInfo("Asia/Seoul")), mk)
    assert bad["trade"]["status"] == "data_mismatch"


def test_entry_pos_never_before_recommendation_date():
    # 추천일(3/6) 이전 3/3 종가가 우연히 추천가와 같아도, 추천 전 봉(3/4)에 산 것으로 채점하지 않음
    df = bars([(1, 1, 1, 10), (1, 1, 1, 11), (1, 1, 1, 12), (1, 1, 1, 13), (1, 1, 1, 14)], start="2026-03-02")
    assert trade.entry_pos(df, None, "2026-03-05", 11.0) == 3
    # 추천일 당일 봉의 종가(추천 시점엔 모름)와 같다고 그다음 봉으로 미루지 않음 → 추천일 봉
    assert trade.entry_pos(df, None, "2026-03-04", 12.0) == 2
    # asof가 오래된 자료여도 추천일 전 봉으로 당겨지지 않음
    assert trade.entry_pos(df, "2026-03-02", "2026-03-05") == 3


def test_gap_exit_bench_compared_to_previous_close():
    pl = trade.plan(tx(), 100.0, "daily")  # 손절 93
    df = bars([(90, 91, 88, 89)], start="2026-03-03")  # 진입 당일 시가부터 손절가 아래 → 시가에 사고 시가에 손절
    bench = pd.Series([100.0, 94.0], index=pd.bdate_range("2026-03-02", periods=2))  # 당일 지수 −6%(장중)
    r = trade.simulate(pl, df, 0, "kr", bench)
    assert r["why"] == "손절(갭 하락)" and r["days"] == 1
    # 시가에 사고 판 거래에 그날 지수 하락분이 초과수익으로 붙지 않아야 함
    assert abs(r["ex"] - r["ret"]) < 1e-9


def test_shadow_challenger_scored_separately():
    """2026-12-12: 도전자(손절폭 최소 2×ATR) 그림자 계획을 실전에서도 채점 — 실전 판단(trade)은 그대로.
    예) 12/3 마이크론: 손절 7.6% 지점이 장중에 깨진 뒤 반등 — 손절이 넓었으면 결과가 달랐는지 실전 표본으로 확인."""
    from datetime import datetime
    from zoneinfo import ZoneInfo
    t = tx(stop=99.0, res=((110.0, "스윙 고점"),))
    t["values"]["atr_pct"] = 2.0
    df = bars([(100, 100.5, 99.5, 100), (100, 101, 97.5, 100), (100, 111, 99.5, 110)], start="2026-03-02")
    item = {"date": "2026-03-02", "horizon": "daily", "ticker": "AAA", "entry": 100.0,
            "plan": trade.plan(t, 100.0, "daily", asof="2026-03-01"),
            "plan_ch": trade.plan(t, 100.0, "daily", asof="2026-03-01", min_stop_atr=2.0)}
    mk = lambda x: "us"  # noqa: E731
    trade.score_items([item], {"AAA": df}, datetime(2026, 3, 6, 12, 0, tzinfo=ZoneInfo("Asia/Seoul")), mk)
    assert item["trade"]["why"].startswith("손절")          # 실전: 99에서 손절
    assert item["trade_ch"]["why"] == "목표가"              # 도전자: 96 손절은 안 닿고 110 목표가
    s = trade.summarize([item])["daily"]["challenger"]
    assert s["shadow"]["closed"] == 1 and s["shadow"]["win_rate"] == 100.0
    assert s["current"]["win_rate"] == 0.0 and "2×ATR" in s["text"]


def test_challenger2_one_atr_between_current_and_two_atr():
    """도전자2(1×ATR)는 손절을 넓히기만 하고, 2×ATR보다 덜 넓힌다(실전 계획은 그대로)."""
    t = tx(stop=98.5)  # 손절폭 1.5%
    t["values"]["atr_pct"] = 3.0  # ATR 3 → 1×ATR 손절 97, 2×ATR 94
    cur = trade.plan(t, 100.0, "daily")
    c1 = trade.plan(t, 100.0, "daily", min_stop_atr=trade.CHALLENGER2_STOP_ATR)
    c2 = trade.plan(t, 100.0, "daily", min_stop_atr=trade.CHALLENGER_STOP_ATR)
    assert cur["stop"] == 98.5 and c1["stop"] == 97.0 and c2["stop"] == 94.0
    assert trade.CHALLENGER2_STOP_ATR == 1.0 and "1×ATR" in trade.CHALLENGER2_TEXT
