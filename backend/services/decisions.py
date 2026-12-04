"""Markdown decision state machine.

    (none)   --apply-->   applied   --record_outcome--> completed
    (none)   --defer-->   deferred  --apply-->          applied
                                    --dismiss-->        dismissed
                                    --defer-->          deferred
    (none)   --dismiss--> dismissed

``dismissed`` and ``completed`` are terminal. Every other move is rejected,
which the API reports as HTTP 409.
"""

from typing import Optional

TRANSITIONS = {
    None: {"apply": "applied", "defer": "deferred", "dismiss": "dismissed"},
    "deferred": {"apply": "applied", "defer": "deferred", "dismiss": "dismissed"},
    "applied": {"record_outcome": "completed"},
    "dismissed": {},
    "completed": {},
}

STATES = tuple(state for state in TRANSITIONS if state is not None)


class InvalidTransition(Exception):
    def __init__(self, current: Optional[str], action: str):
        self.current = current
        self.action = action
        readable = current or "undecided"
        super().__init__(f"Cannot {action.replace('_', ' ')} a recommendation that is {readable}")


def next_state(current: Optional[str], action: str) -> str:
    try:
        return TRANSITIONS[current][action]
    except KeyError:
        raise InvalidTransition(current, action) from None
