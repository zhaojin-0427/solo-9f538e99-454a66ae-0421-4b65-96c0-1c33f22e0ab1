"""请求/响应模型与入参校验。"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, model_validator


class SessionCreate(BaseModel):
    """录入交班时的累计角上下限与交班方位。"""

    lower_limit: int = Field(..., description="累计角下限（整数度，含）")
    upper_limit: int = Field(..., description="累计角上限（整数度，含）")
    handover_heading: int = Field(
        ..., ge=0, le=359, description="交班时数显方位，0..359（累计角 mod 360 的非负余数）"
    )

    @model_validator(mode="after")
    def _check_limits(self) -> "SessionCreate":
        if self.lower_limit > self.upper_limit:
            raise ValueError("累计角下限 lower_limit 不能大于上限 upper_limit")
        return self


class RecordIn(BaseModel):
    """登记一笔停下读数与本次转角的估计范围。

    每次只朝一个方向转：范围必须整体非负（顺转）或整体非正（逆转），
    不允许横跨 0。角度一律整数。
    """

    heading: int = Field(..., ge=0, le=359, description="停下时的数显方位，0..359")
    delta_min: int = Field(..., description="本次转角估计范围下端（顺转为正、逆转为负）")
    delta_max: int = Field(..., description="本次转角估计范围上端")

    @model_validator(mode="after")
    def _check_range(self) -> "RecordIn":
        if self.delta_min > self.delta_max:
            raise ValueError("delta_min 不能大于 delta_max")
        if self.delta_min < 0 < self.delta_max:
            raise ValueError("每次只朝一个方向转：转角估计范围不能横跨 0（顺转为正、逆转为负）")
        return self


class RecordOut(BaseModel):
    seq: int = Field(..., description="笔序号，从 1 开始")
    heading: int
    delta_min: int
    delta_max: int
    updated_at: str | None = None


class SessionSummary(BaseModel):
    session_id: int
    lower_limit: int
    upper_limit: int
    handover_heading: int
    record_count: int


class SessionState(BaseModel):
    """整串记录复核后的台账状态。"""

    session_id: int
    lower_limit: int
    upper_limit: int
    handover_heading: int
    records: list[RecordOut]
    possible_cumulative_angles: list[int] = Field(
        ..., description="根据整串记录列出的当前所有可能累计角（升序）"
    )
    possible_count: int
    max_clockwise: int = Field(
        ..., description="对所有可能累计角都不越限的顺转最大转角（非负整数度）"
    )
    max_counterclockwise: int = Field(
        ..., description="对所有可能累计角都不越限的逆转最大转角（非负整数度）"
    )


class ConflictDetail(BaseModel):
    error: Literal["no_solution"]
    message: str
    earliest_failing_seq: int = Field(
        ..., description="最早对不上的那笔序号（1 起）；本次修改未入账"
    )
    failing_record: RecordOut
    possible_cumulative_angles_before: list[int] = Field(
        ..., description="该笔之前整串记录推出的可能累计角"
    )


# ---------------------------------------------------------------------------
# 复盘（只读）：警戒角触线定位、现场刻度确认、证实轨迹
# ---------------------------------------------------------------------------


class ConfirmationIn(BaseModel):
    """可选的现场刻度确认：第 seq 笔停下时，累计角确定为 cumulative_angle。"""

    seq: int = Field(..., ge=1, description="确认读数对应的笔序号（1 起）")
    cumulative_angle: int = Field(
        ..., description="现场刻度确认的停下累计角（整数度）"
    )


class ReviewRequest(BaseModel):
    """复盘请求。

    warning_angle 为警戒累计角；可选 confirmation 给出某笔停下的确定累计角；
    可选结论请求（first_touch_seq 与 never_touched 二选一），返回证实该结论的
    一条从交班到末笔的累计角轨迹。
    """

    warning_angle: int = Field(..., description="警戒累计角 W（整数度）")
    confirmation: ConfirmationIn | None = Field(
        default=None, description="可选：某笔停下累计角的现场刻度确认"
    )
    first_touch_seq: int | None = Field(
        default=None,
        ge=0,
        description="请求证实的首次触线笔号（0 表示交班即在警戒角）；与 never_touched 互斥",
    )
    never_touched: bool = Field(
        default=False, description="请求证实“全程未触线”；与 first_touch_seq 互斥"
    )

    @model_validator(mode="after")
    def _check_conclusion_exclusive(self) -> "ReviewRequest":
        if self.first_touch_seq is not None and self.never_touched:
            raise ValueError("first_touch_seq 与 never_touched 互斥，一次只能请求一个结论")
        return self


class WitnessPointOut(BaseModel):
    seq: int = Field(..., description="0 为交班点；i>=1 为第 i 笔停下")
    cumulative_angle: int = Field(..., description="该停点的累计角（整数度）")
    heading: int = Field(..., description="该累计角对应的方位（cumulative_angle mod 360）")
    touched_warning: bool = Field(
        ..., description="进入该停点的一段转动（交班点则为交班本身）是否触线"
    )


class ReviewReport(BaseModel):
    session_id: int
    warning_angle: int
    record_count: int = Field(..., description="台账当前笔数（复盘只读，不修改台账）")
    confirmation_seq: int | None = None
    confirmation_cumulative_angle: int | None = None
    possible_first_touch_seqs: list[int] = Field(
        ...,
        description=(
            "结合整串记录与确认读数，所有可能的首次触线笔号（升序，含 0=交班触线）；"
            "空列表表示不存在任何会触线的可行轨迹"
        ),
    )
    possible_first_touch_count: int
    never_touched_possible: bool = Field(
        ..., description="是否存在一条全程未触线的可行轨迹"
    )
    feasible_angles_by_seq: list[list[int]] = Field(
        ...,
        description="每个停点（下标 0=交班，i=第 i 笔）与确认读数及后续记录同时成立的可行累计角",
    )
    requested_first_touch_seq: int | None = None
    requested_never_touched: bool = False
    conclusion_possible: bool | None = Field(
        default=None,
        description="请求的结论是否仍可能；未请求结论时为 null。false 表示该结论已被排除，无对应轨迹",
    )
    witness_trajectory: list[WitnessPointOut] | None = Field(
        default=None,
        description="从交班到末笔、能证实所选结论的一条累计角轨迹；结论被排除时为 null",
    )


class ReviewConflictDetail(BaseModel):
    error: Literal["confirmation_conflict"]
    message: str
    confirmation: ConfirmationIn
    possible_angles_at_seq: list[int] = Field(
        ..., description="该笔在不考虑确认读数时，整串记录本允许的全部停下累计角"
    )
