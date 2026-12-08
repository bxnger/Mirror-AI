"""Request bodies (responses are plain dicts built in serializers.py).

Every string and list has an upper bound: short fields match their database column, free text is capped
at LONG_TEXT. The frontend's own limits (src/domain/validation.ts) are well below these.
"""
from __future__ import annotations

from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

LONG_TEXT = 2000
SHORT_TEXT = 40
LIST_TEXT = 200  # one item of a free-text list
MAX_LIST = 20
MAX_MILESTONES = 50
MAX_ALLOCATIONS = 20

ListItem = Annotated[str, Field(min_length=1, max_length=LIST_TEXT)]
Weekday = Annotated[int, Field(ge=0, le=6)]  # 0 = Monday


class _In(BaseModel):
    # json.loads accepts NaN and Infinity; they would poison calculations and cannot be returned as JSON.
    model_config = ConfigDict(allow_inf_nan=False)


class UserIn(_In):
    name: str = Field(min_length=1, max_length=120)
    country: str | None = Field(default=None, max_length=80)


class CurrentSelfIn(_In):
    weekly_hours_available: float | None = Field(default=None, ge=0, le=112)
    study_days: list[Weekday] | None = Field(default=None, max_length=7)
    max_session_minutes: int | None = Field(default=None, ge=20, le=240)
    constraints: list[ListItem] | None = Field(default=None, max_length=MAX_LIST)


class FutureSelfIn(_In):
    vision: str | None = Field(default=None, max_length=LONG_TEXT)
    horizon_date: date | None = None
    desired_achievements: list[ListItem] | None = Field(default=None, max_length=MAX_LIST)


class StateIn(_In):
    value: float | None = None
    level: str | None = Field(default=None, max_length=SHORT_TEXT)
    source: str | None = Field(default=None, max_length=SHORT_TEXT)
    evidence: str | None = Field(default=None, max_length=LONG_TEXT)


class MilestoneIn(_In):
    title: str = Field(max_length=200)
    due_date: date | None = None
    done: bool = False


class TargetIn(_In):
    value: float | None = None
    level: str | None = Field(default=None, max_length=SHORT_TEXT)
    target_date: date | None = None
    priority: int | None = Field(default=3, ge=1, le=5)
    desired_outcome: str | None = Field(default=None, max_length=LONG_TEXT)
    milestones: list[MilestoneIn] = Field(default=[], max_length=MAX_MILESTONES)


class TargetUpdateIn(_In):
    value: float | None = None
    level: str | None = Field(default=None, max_length=SHORT_TEXT)
    target_date: date | None = None
    priority: int | None = Field(default=None, ge=1, le=5)
    desired_outcome: str | None = Field(default=None, max_length=LONG_TEXT)


class GoalIn(_In):
    title: str = Field(min_length=1, max_length=160)
    domain: str = Field(default="other", max_length=SHORT_TEXT)
    metric_type: str = Field(max_length=20)
    scale: str | None = Field(default=None, max_length=SHORT_TEXT)
    unit: str | None = Field(default=None, max_length=SHORT_TEXT)
    min_value: float | None = None
    max_value: float | None = None
    current: StateIn | None = None
    target: TargetIn | None = None


class MilestoneToggleIn(_In):
    done: bool


class AllocationIn(_In):
    goal_id: int
    hours_per_week: float = Field(ge=0, le=80)


class ScenarioIn(_In):
    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=LONG_TEXT)
    allocations: list[AllocationIn] = Field(max_length=MAX_ALLOCATIONS)


class CompareIn(_In):
    scenario_ids: list[int] = Field(min_length=2, max_length=4)


class DecisionIn(_In):
    scenario_id: int
    comparison_id: int | None = None
    rationale: str | None = Field(default=None, max_length=LONG_TEXT)


class PlanIn(_In):
    week_start: date | None = None


class TaskUpdateIn(_In):
    status: Literal["pending", "done", "partial", "skipped"]
    actual_minutes: int | None = Field(default=None, ge=0, le=1440)


class RealityCheckIn(_In):
    feedback: str | None = Field(default=None, max_length=LONG_TEXT)
    perceived_difficulty: int | None = Field(default=None, ge=1, le=5)


class ProposalResolveIn(_In):
    comment: str | None = Field(default=None, max_length=LONG_TEXT)


class FeedbackIn(_In):
    text: str = Field(min_length=1, max_length=2000)
