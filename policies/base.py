"""The one contract every policy in the Phase 4 comparison implements.

Defined early (Phase 2) only because env/generate_dataset.py's shared
rollout() function needs the type - no concrete policy logic lives here
until Phase 4.
"""

from typing import Protocol, Union

from env.simulator import Action, State, Terminal


class Policy(Protocol):
    def select_action(self, state: State) -> Union[Action, Terminal]: ...
