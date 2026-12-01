"""复盘推算（app/review.py）的单元测试，含手工核算的触线定位与读数冲突用例。"""
from app import review, solver

LOWER, UPPER, HANDOVER = -900, 900, 45
# 与 API 冒烟剧情一致的自洽台账
BASE_RECORDS = [
    solver.Record(160, 100, 130),
    solver.Record(60, -120, -100),
    solver.Record(300, 240, 270),
]
# states:
#  S0 = [-675,-315,45,405,765]
#  S1 = [-560,-200,160,520,880]
#  S2 = [-660,-300,60,420,780]
#  S3 = [-420,-60,300,660]


def run(records=BASE_RECORDS, warning=0, confirmation=None):
    comp = review.compute(LOWER, UPPER, HANDOVER, records, warning, confirmation)
    return comp, review.summarize(comp, confirmation, None, False)


def test_base_chain_warning_zero_never_touched():
    # W=0：没有任何停点为 0，也没有任何一段转动跨过 0
    comp, result = run(warning=0)
    assert result.possible_first_touch_seqs == []
    assert result.never_touched_possible is True
    assert result.possible_first_touch_count == 0
    # 无确认读数时：末笔可行集就是其全部可能角；前面各层是“能走到末笔”的子集
    assert result.feasible_angles_by_seq[-1] == comp.states[-1]
    for i in range(4):
        assert set(result.feasible_angles_by_seq[i]) <= set(comp.states[i])
    # 例：780 在第 2 笔后虽可能，但第 3 笔顺转 240~270 必越上限 900，故是死路
    assert 780 not in result.feasible_angles_by_seq[2]


def test_warning_at_handover_value_gives_seq_zero_or_never():
    # W=45：交班点 45 在 S0 中 => 可能首次触线 0；其余点都不等于 45，
    # 逆转/顺转段也不跨过 45 => 同时存在全程未触线轨迹
    _, result = run(warning=45)
    assert result.possible_first_touch_seqs == [0]
    assert result.never_touched_possible is True


def test_midway_pass_through_counts_as_touch():
    # W=100 不是任何停点，但第 1 笔的 45->160 等线段内部经过 100 => 首次触线 1；
    # 同时也存在绕开 100 的线段（如 -675->-560），故全程未触线仍可能
    _, result = run(warning=100)
    assert result.possible_first_touch_seqs == [1]
    assert result.never_touched_possible is True
    assert 100 not in result.feasible_angles_by_seq[1]  # 100 从不是停点


def test_warning_crossed_only_on_later_edge():
    # W=700 只在第 3 笔 420->660 线段内部出现（前两段够不到 700 这一带）；
    # 但该线段只在部分轨迹上出现，故：没有必触线的笔号、全程未触线可能
    _, result = run(warning=700)
    assert result.possible_first_touch_seqs == []
    assert result.never_touched_possible is True


def test_two_distinct_first_touch_seqs_both_possible():
    # 独立小台账（限幅 [-720,720]，交班方位 180）：
    #  R1 顺转 170~190 停方位 350；R2 再顺转 170~190 停方位 170
    records = [solver.Record(350, 170, 190), solver.Record(170, 170, 190)]
    # S0=[-540,-180,180,540] S1=[-370,-10,350,710] S2=[-190,170,530]
    # W=270：只可能在第 1 段（180->350）内部经过 => 首次触线 1
    comp1 = review.compute(-720, 720, 180, records, 270)
    r1 = review.summarize(comp1, None, None, False)
    assert r1.possible_first_touch_seqs == [1]
    assert r1.never_touched_possible is True
    # W=360：第 1 段够不到（最高 180+190=370 仅一条边掠过），主要在第 2 段
    # 350->530 内部经过 => 首次触线 2
    comp2 = review.compute(-720, 720, 180, records, 360)
    r2 = review.summarize(comp2, None, None, False)
    assert r2.possible_first_touch_seqs == [2]
    assert r2.never_touched_possible is True


def test_confirmation_narrows_to_single_path_and_rules_out_touch():
    # W=45 原本首次触线可能为 0；确认第 1 笔停在 520（其唯一可行交班前驱是
    # 405，不等于 45），交班触线 0 被排除，后续线段也不触 45
    conf = review.Confirmation(seq=1, cumulative_angle=520)
    comp, result = run(warning=45, confirmation=conf)
    assert review.has_conflict(comp, conf) is False
    assert result.possible_first_touch_seqs == []
    assert result.never_touched_possible is True
    # 确认读数把第 1 笔可行集收窄成单点，并反向固定交班点
    assert result.feasible_angles_by_seq[1] == [520]
    assert result.feasible_angles_by_seq[0] == [405]


def test_confirmation_that_pins_touching_path_retains_seq_one():
    # W=100 原本首次触线可能为 1；确认第 1 笔停在 160：其前驱含交班点 45，
    # 45->160 线段经过 100 => 首次触线 1 仍成立；且无其它路径可绕（已确认）
    conf = review.Confirmation(seq=1, cumulative_angle=160)
    comp, result = run(warning=100, confirmation=conf)
    assert review.has_conflict(comp, conf) is False
    assert result.possible_first_touch_seqs == [1]
    assert result.never_touched_possible is False


def test_confirmation_conflict_angle_not_in_states():
    # 第 1 笔可能集合里根本没有 0：确认角与整串记录无法同时成立
    conf = review.Confirmation(seq=1, cumulative_angle=0)
    comp = review.compute(LOWER, UPPER, HANDOVER, BASE_RECORDS, 0, conf)
    assert review.has_conflict(comp, conf) is True
    assert all(not g for g in comp.good)
    # 409 响应需要的现场提示：该笔原本允许的全部停下累计角
    assert comp.states[1] == [-560, -200, 160, 520, 880]


def test_confirmation_conflict_only_visible_backward():
    # 确认角落在该笔 states 内（前向看得到），但它是后续记录的“死路”：
    # 基础三笔台账在上限 900 下整串自洽；第 2 笔后的 780 虽在 S2 内，
    # 但第 3 笔顺转至少 240 => 最低 1020，必越上限，故无法与整串同时成立
    ev = solver.evaluate(-900, 900, 45, BASE_RECORDS)
    assert ev.first_conflict_seq is None
    assert 780 in ev.states[2]
    conf = review.Confirmation(seq=2, cumulative_angle=780)
    comp = review.compute(-900, 900, 45, BASE_RECORDS, 0, conf)
    assert 780 in comp.states[2]
    assert review.has_conflict(comp, conf) is True
    # 对照组：确认一个能走通的角则无冲突
    ok = review.Confirmation(seq=2, cumulative_angle=420)
    comp_ok = review.compute(-900, 900, 45, BASE_RECORDS, 0, ok)
    assert review.has_conflict(comp_ok, ok) is False


def test_witness_for_specific_first_touch_seq():
    records = [solver.Record(350, 170, 190), solver.Record(170, 170, 190)]
    comp = review.compute(-720, 720, 180, records, 270)
    witness = review.build_witness(comp, first_touch_seq=1)
    assert witness is not None
    assert [p.seq for p in witness] == [0, 1, 2]
    # 交班点未触线，第 1 段触线，之后不再触线
    assert witness[0].touched_warning is False
    assert witness[1].touched_warning is True
    assert witness[2].touched_warning is False
    assert review.edge_touches(
        witness[0].cumulative_angle, witness[1].cumulative_angle, 270
    )


def test_witness_for_never_touched():
    comp = review.compute(LOWER, UPPER, HANDOVER, BASE_RECORDS, 0)
    witness = review.build_witness(comp, first_touch_seq=None)
    assert witness is not None
    assert len(witness) == 4  # 交班 + 3 笔
    assert all(not p.touched_warning for p in witness)
    # 每个停点方位与台账登记一致
    assert [p.heading for p in witness[1:]] == [160, 60, 300]
    assert witness[0].heading == 45


def test_witness_none_when_conclusion_excluded():
    # W=100 且确认第 1 笔停 520（前驱 405，线段 [405,520] 不含 100）：
    # 首次触线 1 与全程未触线两个结论中，触线 1 已被排除
    conf = review.Confirmation(seq=1, cumulative_angle=520)
    comp = review.compute(LOWER, UPPER, HANDOVER, BASE_RECORDS, 100, conf)
    assert review.build_witness(comp, first_touch_seq=1) is None
    # 全程未触线仍可证实
    assert review.build_witness(comp, first_touch_seq=None) is not None


def test_witness_handover_touch_seq_zero():
    # W=45：请求“首次触线 0”，轨迹交班点必须恰为 45
    comp = review.compute(LOWER, UPPER, HANDOVER, BASE_RECORDS, 45)
    witness = review.build_witness(comp, first_touch_seq=0)
    assert witness is not None
    assert witness[0].cumulative_angle == 45
    assert witness[0].touched_warning is True


def test_zero_rotation_sitting_on_warning_touches_from_handover():
    # 零转角且停在 W=0 上：交班即在 0 => 首次触线 0；零转角段停在 0 上，
    # 该停点同样标记触线（云台此时位于警戒角），但首次笔号仍是 0
    records = [solver.Record(0, 0, 0)]
    comp = review.compute(-360, 360, 0, records, 0)
    result = review.summarize(comp, None, None, False)
    assert result.possible_first_touch_seqs == [0]
    witness = review.build_witness(comp, first_touch_seq=0)
    assert witness[0].touched_warning is True
    assert witness[1].touched_warning is True
    assert review.edge_touches(0, 0, 0) is True
    assert review.edge_touches(36, 36, 0) is False


def test_empty_ledger_review():
    # 没有任何记录：触线只可能发生在交班（第 0 笔），或全程未触线
    comp = review.compute(-900, 900, 45, [], 45)
    result = review.summarize(comp, None, None, False)
    assert result.possible_first_touch_seqs == [0]
    assert result.never_touched_possible is True
    comp2 = review.compute(-900, 900, 45, [], 0)
    result2 = review.summarize(comp2, None, None, False)
    assert result2.possible_first_touch_seqs == []
    assert result2.never_touched_possible is True


def test_large_chain_runs_in_one_pass():
    # 数百笔也要一次查全：500 笔顺转（方位每笔 +10 同余），限幅足够宽，整串自洽
    records = [solver.Record((45 + 10 * (i + 1)) % 360, 10, 20) for i in range(500)]
    # 可达累计角量级在数千度；取一个无人能及的高位警戒角 => 只能全程未触线
    comp = review.compute(-100000, 100000, 45, records, 99995)
    result = review.summarize(comp, None, None, False)
    assert isinstance(result.possible_first_touch_seqs, list)
    assert isinstance(result.never_touched_possible, bool)
    # 末笔可行集非空（台账自洽）
    assert comp.good[-1]
    assert result.never_touched_possible is True
    assert result.possible_first_touch_seqs == []
    # 仍能为“全程未触线”构造覆盖全部 501 个停点的轨迹
    witness = review.build_witness(comp, first_touch_seq=None)
    assert witness is not None and len(witness) == 501

    # 再取一个落在转动线段内部的警戒角：必然存在首次触线笔号且可构造证实轨迹
    comp2 = review.compute(-100000, 100000, 45, records, 1000)
    result2 = review.summarize(comp2, None, None, False)
    assert result2.possible_first_touch_seqs, "应至少有一个可能的首次触线笔号"
    seq = result2.possible_first_touch_seqs[0]
    witness2 = review.build_witness(comp2, first_touch_seq=seq)
    assert witness2 is not None and len(witness2) == 501
    assert witness2[seq].touched_warning is True
