"""复盘推算（只读）：首次触线笔号定位、读数冲突判定与证实轨迹。

场景：线束出现磨痕，维修员要回看录像，查云台是否碰过**警戒累计角** W。
交班时已经在 W 记第 0 笔（即交班累计角若恰为 W，触线笔号就是 0）；
单次转动途中经过 W 也算触线。

本模块只做纯推算（无 IO），输入是一本自洽台账：上下限、交班方位、整串记录，
外加警戒累计角 W 与可选的现场刻度确认读数（某笔停下的确定累计角）。

记号：
- states[i]：第 i 笔停下后的全部可能累计角（states[0] 为交班时刻）。
- good[i]：states[i] 中“还能与第 i 笔之后的整串记录（含确认读数）同时成立”
  的子集，由末笔反向传播得到。good 全空且确认读数非空 => 读数冲突。
- 一条**轨迹**是从交班到末笔、每笔选一个可达累计角的完整链条。
- 一条轨迹的首次触线笔号：交班即 W 为 0；否则第一次出现
  “上一停点到本停点的转动线段经过 W（含端点）”的那笔序号。

全程未触线的轨迹记首次触线为 None。
"""
from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass
from typing import Optional, Sequence

from . import solver

# 位掩码位：bit i 表示“首次触线笔号为 i”；none_bit（动态取 1<<(n+1)，
# 永远高于任何笔号位）表示“全程未触线”。Python 整数无位宽限制，数百笔也安全。


@dataclass(frozen=True)
class Confirmation:
    """现场刻度确认：第 seq 笔停下时，累计角确定为 cumulative_angle。"""

    seq: int
    cumulative_angle: int


@dataclass(frozen=True)
class WitnessPoint:
    """证实轨迹上的一个停点。"""

    seq: int
    cumulative_angle: int
    heading: int
    touched_warning: bool = False


@dataclass
class ReviewResult:
    """一次复盘的完整结果。"""

    warning_angle: int
    confirmation: Optional[Confirmation]
    possible_first_touch_seqs: list[int]
    never_touched_possible: bool
    possible_first_touch_count: int
    requested_first_touch_seq: Optional[int]
    requested_never: bool
    conclusion_possible: Optional[bool]
    witness_trajectory: Optional[list[WitnessPoint]]
    feasible_angles_by_seq: list[list[int]]


@dataclass
class _Computation:
    """内部推算中间量（与 states 下标对齐），供轨迹构造复用。"""

    states: list[list[int]]
    good: list[set[int]]
    masks: list[list[int]]
    records: Sequence[solver.Record]
    warning_angle: int
    none_bit: int


def edge_touches(prev: int, nxt: int, warning: int) -> bool:
    """从 prev 转到 nxt 的线段（整数度连续转动，闭区间）是否经过警戒角。

    prev == nxt（零转角）时只有停在 W 上才算；真正“途经”要求严格位于两端之间，
    避免把没转动的同一停点在相邻两段重复判成触线。
    """
    lo, hi = (prev, nxt) if prev <= nxt else (nxt, prev)
    if not (lo <= warning <= hi):
        return False
    if prev == nxt:
        return prev == warning
    return True


def _pred_indices(target: int, prev_state: Sequence[int], rec: solver.Record) -> range:
    """prev_state 中能一步到达 target 的下标区间（升序列表 + 闭区间，二分定位）。

    条件 c+δmin <= target <= c+δmax 等价于
    target-δmax <= c <= target-δmin（δ 可正可负，两端次序由此式决定）；
    右端为闭区间，故 bisect 定位时 +1。
    """
    lo = bisect_left(prev_state, target - rec.delta_max)
    hi = bisect_left(prev_state, target - rec.delta_min + 1)
    return range(lo, hi)


def compute(
    lower: int,
    upper: int,
    handover_heading: int,
    records: Sequence[solver.Record],
    warning_angle: int,
    confirmation: Optional[Confirmation] = None,
) -> _Computation:
    """正向求可能集合、反向求可行子集、再正向求首次触线位掩码。"""
    n = len(records)
    none_bit = 1 << (n + 1)
    all_seq_bits = none_bit - 1

    # ---- 正向：各停点的全部可能累计角 ----
    states: list[list[int]] = [
        solver.initial_possible(lower, upper, handover_heading)
    ]
    for rec in records:
        states.append(
            solver.step_possible(
                states[-1], rec.heading, rec.delta_min, rec.delta_max, lower, upper
            )
        )

    # ---- 反向：各停点能与“后续整串 + 确认读数”同时成立的可行子集 ----
    good: list[set[int]] = [set() for _ in range(n + 1)]
    if confirmation is not None:
        if confirmation.cumulative_angle in states[confirmation.seq]:
            good[confirmation.seq].add(confirmation.cumulative_angle)
        # 不在 states 里 => good[seq] 留空，双向传播后仍全空 => 读数冲突
    else:
        good[n] = set(states[n])

    # 确认点之后：正向把确认角沿后续记录推到末笔（无确认时这一段天然为空跳过）
    if confirmation is not None:
        for i in range(confirmation.seq, n):
            rec = records[i]
            nxt = states[i + 1]
            for c in good[i]:
                # nxt 中落在闭区间 [c+δmin, c+δmax] 的值都可达
                lo = bisect_left(nxt, c + rec.delta_min)
                hi = bisect_left(nxt, c + rec.delta_max + 1)
                good[i + 1].update(nxt[lo:hi])

    # 确认点（或末笔）之前：反向逐层找能到达当前可行集的前驱
    for i in range(n, 0, -1):
        rec = records[i - 1]
        if not good[i]:
            continue
        targets = sorted(good[i])
        for c in states[i - 1]:
            # 该停点可达闭区间 [c+δmin, c+δmax] 内是否存在可行目标
            k = bisect_left(targets, c + rec.delta_min)
            if k < len(targets) and targets[k] <= c + rec.delta_max:
                good[i - 1].add(c)

    # ---- 正向位掩码 DP：masks[i][j] 对应 states[i][j] ----
    # bit k = 存在以该点结尾、首次触线笔号为 k 的轨迹；
    # NONE_BIT = 存在以该点结尾、全程未触线的轨迹；不可行点掩码为 0。
    masks: list[list[int]] = [[0] * len(s) for s in states]
    for j, c in enumerate(states[0]):
        if c in good[0]:
            # 交班即在警戒角：首次触线笔号为 0；否则此刻尚未触线
            masks[0][j] = 1 if c == warning_angle else none_bit

    for i in range(1, n + 1):
        rec = records[i - 1]
        for j, v in enumerate(states[i]):
            if v not in good[i]:
                continue
            mask = 0
            for pj in _pred_indices(v, states[i - 1], rec):
                pm = masks[i - 1][pj]
                if not pm:
                    continue
                c = states[i - 1][pj]
                if edge_touches(c, v, warning_angle):
                    # 本段触线：此前已触线的轨迹保持原首次笔号；
                    # 此前未触线（none_bit）的轨迹首次触线就是本笔 i。
                    # 注意 none_bit 不能继续传递（本段已经触线）。
                    mask |= pm & all_seq_bits
                    if pm & none_bit:
                        mask |= 1 << i
                else:
                    mask |= pm  # 未触线段：原样保留（含 none_bit）
            masks[i][j] = mask

    return _Computation(states, good, masks, records, warning_angle, none_bit)


def has_conflict(comp: _Computation, confirmation: Optional[Confirmation]) -> bool:
    """确认角无法与整串记录同时成立。

    两种情形：确认角不被该笔可能集合接受（所有层全空）；或确认角虽前向可见、
    却是后续记录的死路（末笔可行集为空）。
    """
    if confirmation is None:
        return False
    if not any(comp.good):
        return True
    return not comp.good[len(comp.records)]


def summarize(
    comp: _Computation,
    confirmation: Optional[Confirmation],
    requested_first_touch_seq: Optional[int],
    requested_never: bool,
) -> ReviewResult:
    """汇总位掩码结果，并在请求结论时附证实轨迹（已排除则为 None）。"""
    # 末笔层每个可行累计角对应一组可实现的首次触线笔号，逐行 OR 汇总
    n = len(comp.records)
    final_mask = 0
    for m in comp.masks[n]:
        final_mask |= m

    never_possible = bool(final_mask & comp.none_bit)
    first_touch_seqs = sorted(b for b in range(n + 1) if (final_mask >> b) & 1)

    conclusion_possible: Optional[bool] = None
    witness: Optional[list[WitnessPoint]] = None
    if requested_never or requested_first_touch_seq is not None:
        want = None if requested_never else requested_first_touch_seq
        witness = build_witness(comp, want)
        conclusion_possible = witness is not None

    return ReviewResult(
        warning_angle=comp.warning_angle,
        confirmation=confirmation,
        possible_first_touch_seqs=first_touch_seqs,
        never_touched_possible=never_possible,
        possible_first_touch_count=len(first_touch_seqs),
        requested_first_touch_seq=requested_first_touch_seq,
        requested_never=requested_never,
        conclusion_possible=conclusion_possible,
        witness_trajectory=witness,
        feasible_angles_by_seq=[sorted(g) for g in comp.good],
    )


def build_witness(
    comp: _Computation, first_touch_seq: Optional[int]
) -> Optional[list[WitnessPoint]]:
    """构造一条从交班到末笔、证实“首次触线笔号 = first_touch_seq”的轨迹。

    first_touch_seq=None 表示全程未触线。结论已被排除（无此轨迹）时返回 None。
    """
    states, masks, records, warning, none_bit = (
        comp.states,
        comp.masks,
        comp.records,
        comp.warning_angle,
        comp.none_bit,
    )
    n = len(records)
    want_bit = none_bit if first_touch_seq is None else (1 << first_touch_seq)

    # 末笔选一个带有目标位的可行累计角（掩码非 0 即表示该点在 good 中）
    end_idx = next(
        (idx for idx, m in enumerate(masks[n]) if m & want_bit), None
    )
    if end_idx is None:
        return None

    chosen = [0] * (n + 1)
    chosen[n] = states[n][end_idx]
    # 反向追踪，按段序号 i 与目标首次触线笔号 k 的关系分三段：
    # - i > k（更晚的段）：首次触线已经发生，前驱掩码带目标位 want_bit 即可，
    #   本段触不触线都无所谓；
    # - i == k：本段必须触线，且前驱掩码必须带 none_bit（此前全程未触线）；
    # - i < k（更早的段）：本段不能触线，前驱掩码带 none_bit。
    # 目标 k=0 时不存在 i==k 的段，全程按“不能触线”追踪，最后校验交班点即 W；
    # 目标为 never（k=None）时所有段都不能触线。
    for i in range(n, 0, -1):
        v = chosen[i]
        rec = records[i - 1]
        at_target_edge = (
            first_touch_seq is not None and i == first_touch_seq
        )
        picked_c: Optional[int] = None
        for pj in _pred_indices(v, states[i - 1], rec):
            c = states[i - 1][pj]
            pm = masks[i - 1][pj]
            touching = edge_touches(c, v, warning)
            if at_target_edge:
                if touching and (pm & none_bit):
                    picked_c = c
                    break
            elif first_touch_seq is not None and i > first_touch_seq:
                if pm & want_bit:
                    picked_c = c
                    break
            else:
                # i < k，或目标为 never：本段不得触线，前驱必须仍未触线
                if not touching and (pm & none_bit):
                    picked_c = c
                    break
        if picked_c is None:  # 理论上不会发生：DP 已保证轨迹存在
            return None
        chosen[i - 1] = picked_c

    if first_touch_seq is not None and first_touch_seq == 0:
        if chosen[0] != warning:
            return None

    return [
        WitnessPoint(
            seq=i,
            cumulative_angle=c,
            heading=solver.heading_of(c),
            touched_warning=(
                c == warning if i == 0 else edge_touches(chosen[i - 1], c, warning)
            ),
        )
        for i, c in enumerate(chosen)
    ]
