"""추천 예측 vs 실제 확정 채점 · 승률 가드 · PDCA 리포트."""
import json

import numpy as np

from pipeline import common
from pipeline import pdca
from pipeline import run as R
from pipeline.calibrate import _holdout_win
from pipeline.valuation import HORIZON_WEIGHTS
from tests.test_forward import synthetic_live


def test_pick_is_finalized_after_holding_period(tmp_path, monkeypatch):
    monkeypatch.setattr(common, "DATA_DIR", tmp_path)
    today = common.now_kst().date()
    d_old = str(np.busday_offset(today, -6, roll="backward"))   # 6거래일 전 → 오늘(5일) 추천은 확정
    d_new = str(np.busday_offset(today, -2, roll="backward"))   # 2거래일 전 → 아직 진행 중
    items = [
        {"date": d_old, "horizon": "daily", "ticker": "AAA", "name": "A", "entry": 100, "score": 70, "setup": "상승추세 속 눌림목",
         "bench": "^GSPC", "bench_entry": 1000},
        {"date": d_old, "horizon": "weekly", "ticker": "BBB", "name": "B", "entry": 100, "score": 70, "bench": "^GSPC", "bench_entry": 1000},
        {"date": d_new, "horizon": "daily", "ticker": "CCC", "name": "C", "entry": 100, "score": 70, "bench": "^GSPC", "bench_entry": 1000},
    ]
    (tmp_path / "track.json").write_text(json.dumps({"items": items}))
    R._update_track_record({}, {"AAA": 104, "BBB": 90, "CCC": 101, "^GSPC": 1010})
    tr = json.loads((tmp_path / "track.json").read_text())
    a, b, c = tr["items"]
    assert a["final"]["win"] is True and abs(a["final"]["ex"] - 3.0) < 1e-6  # +4% − 지수 +1% = +3%p
    assert "final" not in b  # 이번 주(20일) 추천은 아직
    assert "final" not in c
    assert tr["matured"]["daily"]["count"] == 1 and tr["matured"]["daily"]["win_rate"] == 100


def test_holdout_win_rate_reflects_signal():
    live = synthetic_live(signal="quality", strength=0.8)
    good = {"quality": 1.0}
    bad = {"quality": -1.0}
    assert _holdout_win(live, good, 20) > 60
    assert _holdout_win(live, bad, 20) < 40


def test_pdca_report_structure():
    model = {"version": 3, "weights": HORIZON_WEIGHTS, "basis": {}, "changed": True, "contest": {},
             "log": [{"date": "2026-10-17", "text": "[오늘] 가치 0.25→0.28"}]}
    ev = {"days": 12, "recent": {}, "top3": {}}
    track = {"items": [{"date": "2026-10-10", "horizon": "daily", "name": "A", "score": 70, "setup": "x",
                        "final": {"ret": 2.0, "ex": 1.0, "win": True, "days": 5, "closed": "2026-10-16"}}],
             "matured": {"daily": {"count": 1, "win_rate": 100.0, "avg_ex": 1.0, "recent_win": 100.0, "recent_n": 1}}}
    r = pdca.build(model, ev, track, None, "2026-10-17")
    assert r["plan"]["version"] == 3 and r["do"]["days_recorded"] == 12
    assert r["check"]["closed_this_week"][0]["name"] == "A"
    assert r["act"]["changes"] == ["[오늘] 가치 0.25→0.28"]
    assert any("실전" in n for n in r["next"])
    r2 = pdca.build(model, ev, track, r, "2026-10-24")
    assert len(r2["history"]) == 2 and r2["check"]["win_delta"]["daily"] == 0.0


def test_same_price_pick_is_not_recorded_twice(tmp_path, monkeypatch):
    """2026-10-31 점검: 토요일 실행(10/24)과 월요일 장 전 실행(10/26)이 같은 진입가로 같은 추천을 두 번 기록 → 확정 결과 중복."""
    monkeypatch.setattr(common, "DATA_DIR", tmp_path)
    today = common.now_kst().strftime("%Y-%m-%d")
    prev = {"date": "2026-10-24", "horizon": "daily", "ticker": "000660.KS", "name": "SK하이닉스", "entry": 100.0,
            "score": 90, "setup": "x", "bench": "^KS11", "bench_entry": 5000.0}
    (tmp_path / "track.json").write_text(json.dumps({"items": [prev]}))
    pk = lambda px: {"daily": {"generated": today, "all": [{"ticker": "000660.KS", "name": "SK하이닉스", "price": px,  # noqa: E731
                                                            "score": 91, "setup_label": "x"}]}}
    R._update_track_record(pk(100.0), {"000660.KS": 100.0, "^KS11": 5000.0})   # 가격 변화 없음 → 건너뜀
    assert len(json.loads((tmp_path / "track.json").read_text())["items"]) == 1
    R._update_track_record(pk(103.0), {"000660.KS": 103.0, "^KS11": 5000.0})   # 새 가격 → 기록
    items = json.loads((tmp_path / "track.json").read_text())["items"]
    assert len(items) == 2 and items[-1]["date"] == today and items[-1]["entry"] == 103.0


def test_same_bar_pick_with_adjusted_price_is_not_recorded_twice(tmp_path, monkeypatch):
    """2026-12-12 점검: 토요일 실행(12/5)과 월요일 장 전 실행(12/7)이 같은 금요일 봉(asof 12/4)으로 같은 추천을 남겼는데
    진입가가 야후 종가 보정으로 소수점만 달라(727.1065 vs 727.08) 중복 기록 → 같은 손절이 두 번 채점됨."""
    import pandas as pd
    monkeypatch.setattr(common, "DATA_DIR", tmp_path)
    today = common.now_kst().strftime("%Y-%m-%d")
    prev = {"date": "2026-12-05", "horizon": "daily", "ticker": "MU", "name": "마이크론", "entry": 727.1065,
            "score": 80, "setup": "x", "bench": "^GSPC", "bench_entry": 7000.0,
            "plan": {"horizon": "daily", "hold": 5, "asof": "2026-12-04", "action": "skip", "reason": "x"}}
    (tmp_path / "track.json").write_text(json.dumps({"items": [prev]}))
    pk = lambda px: {"daily": {"generated": today, "all": [{"ticker": "MU", "name": "마이크론", "price": px,  # noqa: E731
                                                            "score": 81, "setup_label": "x",
                                                            "plan": {"action": "skip", "reason": "x"}}]}}
    idx = pd.to_datetime(["2026-12-03", "2026-12-04"])
    bars = pd.DataFrame({"Open": [1.0, 1.0], "High": [1.0, 1.0], "Low": [1.0, 1.0], "Close": [1.0, 1.0]}, index=idx)
    R._update_track_record(pk(727.08), {"MU": 727.08, "^GSPC": 7001.0}, {"MU": bars})   # 같은 봉(12/4) → 건너뜀
    assert len(json.loads((tmp_path / "track.json").read_text())["items"]) == 1
    nxt = pd.concat([bars, pd.DataFrame({"Open": [1.0], "High": [1.0], "Low": [1.0], "Close": [1.0]},
                                        index=pd.to_datetime(["2026-12-07"]))])
    R._update_track_record(pk(700.0), {"MU": 700.0, "^GSPC": 6990.0}, {"MU": nxt})      # 새 봉(12/7) → 기록
    items = json.loads((tmp_path / "track.json").read_text())["items"]
    assert len(items) == 2 and items[-1]["entry"] == 700.0


def test_run_divtest_records_meta_time(tmp_path, monkeypatch):
    """2026-12-05 점검: 토요일 백테스트 안에서 돈 배당 백테스트 시각이 meta.divtest에 남지 않아 11/23에 멈춰 보임."""
    monkeypatch.setattr(common, "DATA_DIR", tmp_path)
    monkeypatch.setattr(R.divtest_mod, "run", lambda *a, **k: {"model": {"weights": {}, "changed": False, "log": []}})

    class Src:
        def history(self, tick, period=None):
            return {}

        def dividends(self, t):
            return None

        def flush(self):
            pass

    cfg = {"dividend_candidates": [{"ticker": "SCHD"}], "dividend_plan": {}}
    meta = {}
    now = common.now_kst()
    R.run_divtest(cfg, Src(), now, meta)
    assert meta["divtest"] == now.isoformat(timespec="minutes")
