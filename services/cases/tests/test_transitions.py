"""The status rules alone, without a database: every pair of statuses."""

import itertools

import pytest

from app.cases import check_patch
from app.models import CasePatch
from shared.errors import ConflictError, InvalidInputError

STATUSES = ["OPEN", "INVESTIGATING", "ASSIGNED", "RESOLVED"]
ALLOWED = {
    ("OPEN", "INVESTIGATING"),
    ("INVESTIGATING", "ASSIGNED"),
    ("INVESTIGATING", "RESOLVED"),
    ("ASSIGNED", "RESOLVED"),
}


def full_patch(target: str) -> CasePatch:
    """A patch with everything the target may need (owner, note)."""
    owner = "Vehicle" if target == "ASSIGNED" else None
    return CasePatch(status=target, owner_team=owner, note="done")


@pytest.mark.parametrize(("current", "target"), list(itertools.product(STATUSES, STATUSES)))
def test_only_the_spec_transitions_are_allowed(current, target):
    if (current, target) in ALLOWED:
        check_patch(current, full_patch(target))  # no error
    else:
        with pytest.raises(ConflictError):
            check_patch(current, full_patch(target))


def test_resolved_cannot_be_reopened_by_hand():
    with pytest.raises(ConflictError):
        check_patch("RESOLVED", CasePatch(status="OPEN"))


def test_assign_needs_an_owner():
    with pytest.raises(InvalidInputError, match="owner_team"):
        check_patch("INVESTIGATING", CasePatch(status="ASSIGNED"))


def test_resolve_needs_a_note():
    with pytest.raises(InvalidInputError, match="note"):
        check_patch("ASSIGNED", CasePatch(status="RESOLVED"))


def test_reassign_only_while_assigned():
    check_patch("ASSIGNED", CasePatch(owner_team="Infrastructure"))
    with pytest.raises(ConflictError):
        check_patch("INVESTIGATING", CasePatch(owner_team="Infrastructure"))


@pytest.mark.parametrize("status", STATUSES)
def test_a_note_is_allowed_in_any_status(status):
    check_patch(status, CasePatch(note="checked the logs"))
