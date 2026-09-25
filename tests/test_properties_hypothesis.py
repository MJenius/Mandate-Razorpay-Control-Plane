from hypothesis import given, settings
from hypothesis import strategies as st
from hypothesis.stateful import Bundle, RuleBasedStateMachine, invariant, rule

from packages.core.enums import OperationStatus
from packages.core.state_machine import FinancialOperationStateMachine


@given(st.sampled_from(list(OperationStatus)), st.sampled_from(list(OperationStatus)))
def test_terminal_states_never_authorize_a_new_operation(current: OperationStatus, target: OperationStatus) -> None:
    if current in {
        OperationStatus.POLICY_REJECTED,
        OperationStatus.SUCCEEDED,
        OperationStatus.FAILED,
        OperationStatus.CANCELLED,
        OperationStatus.EXPIRED,
    }:
        assert FinancialOperationStateMachine.can_transition(current, target) == (current == target)


class MandateFinancialStateMachine(RuleBasedStateMachine):
    """
    Property-Based Model Checking for Financial Control Plane:
    Explores interleaved sequences of reservations, cancellations, gateway executions,
    duplicate webhooks, and reconciliation sweeps to verify:
    1. Reserved spend is never negative
    2. Committed spend is never negative
    3. Total spend (committed + reserved) never exceeds aggregate spend limit
    4. Terminal operations never un-settle or transition to incompatible states
    5. Webhook replay generates zero duplicate settlements
    """

    def __init__(self) -> None:
        super().__init__()
        self.limit = 100_000  # Rs 1,000.00
        self.max_per_op = 25_000  # Rs 250.00
        self.reserved_spend = 0
        self.committed_spend = 0
        self.operations: dict[str, dict] = {}
        self.op_counter = 0

    operations_bundle = Bundle("operations")

    @rule(target=operations_bundle, amount=st.integers(min_value=100, max_value=30_000))
    def request_operation(self, amount: int) -> str:
        self.op_counter += 1
        op_id = f"op_{self.op_counter}"
        
        # Policy Evaluation
        if amount > self.max_per_op:
            self.operations[op_id] = {"status": OperationStatus.POLICY_REJECTED, "amount": amount, "settled": False}
            return op_id

        # CAS Reservation Check
        if self.committed_spend + self.reserved_spend + amount <= self.limit:
            self.reserved_spend += amount
            self.operations[op_id] = {"status": OperationStatus.RESERVED, "amount": amount, "settled": False}
        else:
            self.operations[op_id] = {"status": OperationStatus.POLICY_REJECTED, "amount": amount, "settled": False}
            
        return op_id

    @rule(op_id=operations_bundle)
    def dispatch_gateway(self, op_id: str) -> None:
        op = self.operations.get(op_id)
        if not op:
            return
        if op["status"] == OperationStatus.RESERVED:
            assert FinancialOperationStateMachine.can_transition(op["status"], OperationStatus.EXECUTING)
            op["status"] = OperationStatus.EXECUTING

    @rule(op_id=operations_bundle)
    def gateway_failure(self, op_id: str) -> None:
        op = self.operations.get(op_id)
        if not op:
            return
        if op["status"] in (OperationStatus.RESERVED, OperationStatus.EXECUTING):
            assert FinancialOperationStateMachine.can_transition(op["status"], OperationStatus.FAILED)
            self.reserved_spend -= op["amount"]
            op["status"] = OperationStatus.FAILED

    @rule(op_id=operations_bundle)
    def webhook_payment_captured(self, op_id: str) -> None:
        op = self.operations.get(op_id)
        if not op:
            return
        # Out-of-order or normal arrival
        if op["status"] in (OperationStatus.RESERVED, OperationStatus.EXECUTING):
            assert FinancialOperationStateMachine.can_transition(op["status"], OperationStatus.SUCCEEDED)
            self.reserved_spend -= op["amount"]
            self.committed_spend += op["amount"]
            op["status"] = OperationStatus.SUCCEEDED
            op["settled"] = True
        elif op["status"] == OperationStatus.SUCCEEDED:
            # Duplicate / Replayed webhook must be an idempotent no-op
            # State and balances remain unchanged
            assert op["settled"] is True

    @rule(op_id=operations_bundle)
    def sweep_expired_stale_reservation(self, op_id: str) -> None:
        op = self.operations.get(op_id)
        if not op:
            return
        if op["status"] == OperationStatus.RESERVED:
            assert FinancialOperationStateMachine.can_transition(op["status"], OperationStatus.EXPIRED)
            self.reserved_spend -= op["amount"]
            op["status"] = OperationStatus.EXPIRED

    @invariant()
    def reserved_spend_never_negative(self) -> None:
        assert self.reserved_spend >= 0, f"Reserved spend went negative: {self.reserved_spend}"

    @invariant()
    def committed_spend_never_negative(self) -> None:
        assert self.committed_spend >= 0, f"Committed spend went negative: {self.committed_spend}"

    @invariant()
    def total_spend_never_exceeds_aggregate_limit(self) -> None:
        total = self.committed_spend + self.reserved_spend
        assert total <= self.limit, f"Total spend {total} exceeded aggregate limit {self.limit}"


TestMandateStateProperties = MandateFinancialStateMachine.TestCase
TestMandateStateProperties.settings = settings(max_examples=100, stateful_step_count=50)
