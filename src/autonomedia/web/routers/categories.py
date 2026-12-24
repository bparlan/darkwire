"""``/api/categories``: rhythms ideas share, and what the platforms can take (M35).

Plain ``def`` routes: SQLite work runs in FastAPI's threadpool.
"""

from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field, field_validator

from autonomedia import frequency, library
from autonomedia.core.config import CONNECTABLE_PLATFORMS
from autonomedia.core.database import (
    CATEGORY_LABEL_MAX_CHARS,
    CategoryExists,
    CategoryInUse,
    create_category,
    delete_category,
    list_categories,
)
from autonomedia.core.idea_kind import LIFETIME_DAYS_LIMIT, clean_hashtags
from autonomedia.web.validation import require_platform

router = APIRouter(prefix="/categories", tags=["categories"])

EVERY_DAYS_LIMIT = 365


class CategoryFields(BaseModel):
    """What a category holds. Omitted fields stay as they are."""

    label: str | None = Field(
        default=None, min_length=1, max_length=CATEGORY_LABEL_MAX_CHARS
    )
    kind: Literal["one_shot", "recurring"] | None = None
    every_days: float | None = Field(default=None, gt=0, le=EVERY_DAYS_LIMIT)
    lifetime_days: float | None = Field(default=None, gt=0, le=LIFETIME_DAYS_LIMIT)
    platforms: list[str] | None = None
    hashtags: list[str] | None = None
    disclose: bool | None = None

    @field_validator("label")
    @classmethod
    def _named(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("a category needs a name")
        return value.strip() if value else value

    @field_validator("platforms")
    @classmethod
    def _known(cls, value: list[str] | None) -> list[str] | None:
        unknown = sorted(set(value or ()) - set(CONNECTABLE_PLATFORMS))
        if unknown:
            raise ValueError(f"unknown platform(s): {', '.join(unknown)}")
        return value

    @field_validator("hashtags")
    @classmethod
    def _tags(cls, value: list[str] | None) -> list[str] | None:
        return None if value is None else clean_hashtags(value)

    def columns(self) -> dict[str, Any]:
        """The fields the request set, as the table's columns."""
        values = self.model_dump(exclude_unset=True)
        every = values.pop("every_days", None)
        values = {
            name: value
            for name, value in values.items()
            if value is not None or name == "lifetime_days"
        }
        if every is not None:
            values["cooldown_hours"] = every * frequency.HOURS_PER_DAY
            values["max_gap_days"] = frequency.longest_gap(every)
        return values


def overview() -> dict[str, Any]:
    """Categories, presets, the weekly fit and what would make it fit."""
    return {
        "categories": list_categories(),
        "preset_days": list(frequency.PRESET_DAYS),
        "fit": frequency.fit(),
        "proposal": frequency.propose(),
    }


@router.get("")
def read_categories() -> dict[str, Any]:
    """Every category with its rhythm, and posts asked against posts allowed."""
    return overview()


@router.get("/fit")
def read_fit(
    platforms: Annotated[list[str] | None, Query()] = None,
    days: Annotated[float | None, Query(gt=0, le=EVERY_DAYS_LIMIT)] = None,
    exclude: str | None = None,
) -> dict[str, Any]:
    """The weekly fit with one more idea of ``days`` on ``platforms``."""
    for platform in platforms or []:
        require_platform(platform, allowed=CONNECTABLE_PLATFORMS, status_code=422)
    return {"fit": frequency.fit(platforms, days, exclude)}


@router.post("", status_code=201)
def add_category(payload: CategoryFields) -> dict[str, Any]:
    """Add a category. Returns it; its ``key`` is made from the label."""
    if payload.label is None:
        raise HTTPException(status_code=422, detail="a category needs a name")
    values = payload.columns()
    try:
        return create_category(values.pop("label"), **values)
    except CategoryExists as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.put("/{key}")
def save_category(key: str, payload: CategoryFields) -> dict[str, Any]:
    """Change a category; the ideas that follow it take the new rhythm.

    ``disclose`` off also takes ``#ad`` out of its drafts (``cleaned``: how many).
    """
    try:
        saved = library.save_category(key, **payload.columns())
    except CategoryExists as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if saved is None:
        raise HTTPException(status_code=404, detail="Category not found")
    return saved


@router.delete("/{key}")
def remove_category(key: str) -> dict[str, bool]:
    """Delete a category no idea uses; a built-in or used one answers 409."""
    try:
        found = delete_category(key)
    except CategoryInUse as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if not found:
        raise HTTPException(status_code=404, detail="Category not found")
    return {"deleted": True}
