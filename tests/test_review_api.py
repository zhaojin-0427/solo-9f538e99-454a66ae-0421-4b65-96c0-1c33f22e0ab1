"""复盘 API 端到端测试：触线定位、读数冲突、证实轨迹、入参校验。"""
import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "test_review.db"))
    with TestClient(app) as c:
        yield c


def _base_session(client):
    r = client.post(
        "/api/sessions",
        json={"lower_limit": -900, "upper_limit": 900, "handover_heading": 45},
    )
    assert r.status_code == 201, r.text
    sid = r.json()["session_id"]
    for rec in (
        {"heading": 160, "delta_min": 100, "delta_max": 130},
        {"heading": 60, "delta_min": -120, "delta_max": -100},
        {"heading": 300, "delta_min": 240, "delta_max": 270},
    ):
        rr = client.post(f"/api/sessions/{sid}/records", json=rec)
        assert rr.status_code == 201, rr.text
    return sid


def test_review_lists_first_touch_seqs_and_never_flag(client):
    sid = _base_session(client)
    r = client.post(f"/api/sessions/{sid}/review", json={"warning_angle": 100})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["session_id"] == sid
    assert body["warning_angle"] == 100
    assert body["record_count"] == 3
    assert body["possible_first_touch_seqs"] == [1]
    assert body["possible_first_touch_count"] == 1
    assert body["never_touched_possible"] is True
    # 未请求结论 => 结论字段为空
    assert body["conclusion_possible"] is None
    assert body["witness_trajectory"] is None
    assert body["confirmation_seq"] is None
    # 4 个停点（交班 + 3 笔）的可行累计角都返回，便于人工核对
    assert len(body["feasible_angles_by_seq"]) == 4


def test_review_warning_never_touched_only(client):
    sid = _base_session(client)
    r = client.post(f"/api/sessions/{sid}/review", json={"warning_angle": 0})
    body = r.json()
    assert body["possible_first_touch_seqs"] == []
    assert body["never_touched_possible"] is True


def test_review_handover_touch_seq_zero(client):
    sid = _base_session(client)
    body = client.post(
        f"/api/sessions/{sid}/review", json={"warning_angle": 45}
    ).json()
    assert body["possible_first_touch_seqs"] == [0]
    assert body["never_touched_possible"] is True


def test_review_witness_trajectory_for_requested_seq(client):
    sid = _base_session(client)
    r = client.post(
        f"/api/sessions/{sid}/review",
        json={"warning_angle": 100, "first_touch_seq": 1},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["conclusion_possible"] is True
    traj = body["witness_trajectory"]
    assert [p["seq"] for p in traj] == [0, 1, 2, 3]
    # 交班未触线、第 1 段触线，且每停点方位与台账一致
    assert traj[0]["touched_warning"] is False
    assert traj[1]["touched_warning"] is True
    assert [p["heading"] for p in traj[1:]] == [160, 60, 300]
    # 轨迹每一步都落在该笔转角估计范围内
    for i, rec in enumerate(
        ({"dmin": 100, "dmax": 130}, {"dmin": -120, "dmax": -100}, {"dmin": 240, "dmax": 270})
    ):
        d = traj[i + 1]["cumulative_angle"] - traj[i]["cumulative_angle"]
        assert rec["dmin"] <= d <= rec["dmax"]


def test_review_witness_for_never_touched(client):
    sid = _base_session(client)
    body = client.post(
        f"/api/sessions/{sid}/review",
        json={"warning_angle": 0, "never_touched": True},
    ).json()
    assert body["conclusion_possible"] is True
    traj = body["witness_trajectory"]
    assert len(traj) == 4
    assert all(not p["touched_warning"] for p in traj)


def test_review_excluded_conclusion_reports_no_trajectory(client):
    sid = _base_session(client)
    # W=100：确认第 1 笔停 520（前驱 405，线段 [405,520] 不含 100），
    # 首次触线 1 被排除
    r = client.post(
        f"/api/sessions/{sid}/review",
        json={
            "warning_angle": 100,
            "confirmation": {"seq": 1, "cumulative_angle": 520},
            "first_touch_seq": 1,
        },
    )
    assert r.status_code == 200
    body = r.json()
    assert body["conclusion_possible"] is False
    assert body["witness_trajectory"] is None
    assert body["possible_first_touch_seqs"] == []
    assert body["never_touched_possible"] is True
    # 同一请求改要“全程未触线”则能给出轨迹
    r2 = client.post(
        f"/api/sessions/{sid}/review",
        json={
            "warning_angle": 100,
            "confirmation": {"seq": 1, "cumulative_angle": 520},
            "never_touched": True,
        },
    )
    assert r2.json()["conclusion_possible"] is True
    assert len(r2.json()["witness_trajectory"]) == 4


def test_review_confirmation_conflict_returns_409_and_keeps_ledger(client):
    sid = _base_session(client)
    # 第 1 笔可能集合 [-560,-200,160,520,880] 中没有 0
    r = client.post(
        f"/api/sessions/{sid}/review",
        json={
            "warning_angle": 0,
            "confirmation": {"seq": 1, "cumulative_angle": 0},
        },
    )
    assert r.status_code == 409
    detail = r.json()["detail"]
    assert detail["error"] == "confirmation_conflict"
    assert detail["confirmation"] == {"seq": 1, "cumulative_angle": 0}
    assert detail["possible_angles_at_seq"] == [-560, -200, 160, 520, 880]
    # 复盘只读：台账仍是 3 笔
    got = client.get(f"/api/sessions/{sid}").json()
    assert [x["seq"] for x in got["records"]] == [1, 2, 3]


def test_review_backward_only_conflict_409(client):
    sid = _base_session(client)
    # 780 在第 2 笔可能集合内，但接不上第 3 笔（顺转 240 起必越上限 900）
    r = client.post(
        f"/api/sessions/{sid}/review",
        json={
            "warning_angle": 0,
            "confirmation": {"seq": 2, "cumulative_angle": 780},
        },
    )
    assert r.status_code == 409
    assert r.json()["detail"]["error"] == "confirmation_conflict"


def test_review_warning_out_of_limits_422(client):
    sid = _base_session(client)
    r = client.post(f"/api/sessions/{sid}/review", json={"warning_angle": 901})
    assert r.status_code == 422
    assert r.json()["detail"]["error"] == "warning_out_of_limits"
    r = client.post(f"/api/sessions/{sid}/review", json={"warning_angle": -901})
    assert r.status_code == 422


def test_review_bad_confirmation_seq_422(client):
    sid = _base_session(client)
    r = client.post(
        f"/api/sessions/{sid}/review",
        json={"warning_angle": 0, "confirmation": {"seq": 9, "cumulative_angle": 0}},
    )
    assert r.status_code == 422
    assert r.json()["detail"]["error"] == "confirmation_seq_not_found"


def test_review_first_touch_seq_out_of_range_422(client):
    sid = _base_session(client)
    r = client.post(
        f"/api/sessions/{sid}/review",
        json={"warning_angle": 0, "first_touch_seq": 4},
    )
    assert r.status_code == 422
    assert r.json()["detail"]["error"] == "first_touch_seq_out_of_range"


def test_review_exclusive_conclusion_422(client):
    sid = _base_session(client)
    r = client.post(
        f"/api/sessions/{sid}/review",
        json={"warning_angle": 0, "first_touch_seq": 1, "never_touched": True},
    )
    assert r.status_code == 422  # pydantic 模型校验


def test_review_confirmation_out_of_limits_422(client):
    sid = _base_session(client)
    r = client.post(
        f"/api/sessions/{sid}/review",
        json={"warning_angle": 0, "confirmation": {"seq": 1, "cumulative_angle": 9999}},
    )
    assert r.status_code == 422
    assert r.json()["detail"]["error"] == "confirmation_out_of_limits"


def test_review_session_not_found_404(client):
    r = client.post("/api/sessions/999/review", json={"warning_angle": 0})
    assert r.status_code == 404


def test_review_on_empty_ledger(client):
    r = client.post(
        "/api/sessions",
        json={"lower_limit": -900, "upper_limit": 900, "handover_heading": 45},
    )
    sid = r.json()["session_id"]
    body = client.post(
        f"/api/sessions/{sid}/review", json={"warning_angle": 45}
    ).json()
    assert body["record_count"] == 0
    assert body["possible_first_touch_seqs"] == [0]
    assert body["never_touched_possible"] is True
    # 空台账不允许确认读数
    bad = client.post(
        f"/api/sessions/{sid}/review",
        json={"warning_angle": 45, "confirmation": {"seq": 1, "cumulative_angle": 45}},
    )
    assert bad.status_code == 422


def test_review_rerun_after_correction_uses_new_records(client):
    # 更正台账后重查，结论按新记录算（复盘始终读当前整串，不缓存）
    sid = _base_session(client)
    before = client.post(
        f"/api/sessions/{sid}/review", json={"warning_angle": 100}
    ).json()
    assert before["possible_first_touch_seqs"] == [1]
    # 自洽更正：第 1 笔 (160,[100,130]) -> (170,[90,130])，与后两笔仍相容
    r = client.put(
        f"/api/sessions/{sid}/records/1",
        json={"heading": 170, "delta_min": 90, "delta_max": 130},
    )
    assert r.status_code == 200, r.text
    after = client.post(
        f"/api/sessions/{sid}/review", json={"warning_angle": 100}
    ).json()
    # 新台账第 1 段几何改变，复盘按新串重新计算且仍只读、笔数不变
    assert after["record_count"] == 3
    assert isinstance(after["possible_first_touch_seqs"], list)
    assert len(after["feasible_angles_by_seq"]) == 4


def test_review_endpoint_documented_in_openapi(client):
    spec = client.get("/openapi.json").json()
    assert "/api/sessions/{session_id}/review" in spec["paths"]
    post = spec["paths"]["/api/sessions/{session_id}/review"]["post"]
    assert "复盘" in post["tags"]
