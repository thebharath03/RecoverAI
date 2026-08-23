"""Phase 5 exit criterion: the worked example from
revenue-recovery-agent-prompts.md, Phase 5.

  original = Rs 10,000 (1,000,000 paise), 10% discount, customer pays via
  the discounted link
    -> ActualAmountRequested = 900,000 paise
    -> Gross Recovered       = 900,000 paise
    -> Net Recovered         = Gross - SunkCost
    -> Left on the table     = 100,000 paise

Also checks the CRITICAL CONSISTENCY REQUIREMENT that decision/ev.py's
docstring names: ContingentCost(a) = R(a) - ActualAmountRequested(a) must
hold by construction, not by two independently-computed numbers happening
to agree - and that money fields are always integer paise, never float.
"""

from decision.ev import (
    R,
    RecoveryLabel,
    actual_amount_requested,
    contingent_cost,
    gross_recovered_paise,
    left_on_table_paise,
    net_recovered_paise,
    sunk_cost,
)
from env.simulator import Action, DeclineCode, State, StaticContext

ORIGINAL_AMOUNT_PAISE = 1_000_000  # Rs 10,000


def _state(amount_paise: int) -> State:
    return State(
        static_context=StaticContext(
            amount_paise=amount_paise,
            decline_code=DeclineCode.INSUFFICIENT_FUNDS,
            tenure_days=365,
        ),
        history=(),
        elapsed_hours=0.0,
    )


def test_discounted_link_worked_example():
    state = _state(ORIGINAL_AMOUNT_PAISE)
    action = Action.DISCOUNTED_PAYMENT_LINK

    actual_requested = actual_amount_requested(state, action)
    assert actual_requested == 900_000

    gross = gross_recovered_paise(state, action, RecoveryLabel.FULLY_RECOVERED)
    assert gross == 900_000

    net = net_recovered_paise(gross, action)
    assert net == gross - sunk_cost(action)

    left_on_table = left_on_table_paise(state, gross)
    assert left_on_table == 100_000


def test_contingent_cost_matches_r_minus_actual_by_construction():
    state = _state(ORIGINAL_AMOUNT_PAISE)
    for action in Action:
        assert contingent_cost(state, action) == R(state, action) - actual_amount_requested(state, action)


def test_not_recovered_is_always_zero_regardless_of_action():
    state = _state(ORIGINAL_AMOUNT_PAISE)
    for action in Action:
        assert gross_recovered_paise(state, action, RecoveryLabel.NOT_RECOVERED) == 0


def test_money_fields_are_integer_paise_never_float():
    state = _state(ORIGINAL_AMOUNT_PAISE)
    action = Action.DISCOUNTED_PAYMENT_LINK

    gross = gross_recovered_paise(state, action, RecoveryLabel.FULLY_RECOVERED)
    net = net_recovered_paise(gross, action)
    left_on_table = left_on_table_paise(state, gross)

    for value in (actual_amount_requested(state, action), contingent_cost(state, action), gross, net, left_on_table):
        assert isinstance(value, int)
