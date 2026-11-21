/-
Target side of the statement-fidelity fixture.

`Mini.RiemannHypothesis` is deliberately weaker than the reference fixture's
same-name definition. The theorem's elaborated type is only
`Mini.RiemannHypothesis`, so type equality alone cannot see the difference;
only the definition body (the closure entry) can.
-/
namespace Mini

/-- The announced statement, target version: trivially true. -/
def RiemannHypothesis : Prop := ∀ n : Nat, n + 0 = n

/-- The declaration under audit. -/
theorem claimed : RiemannHypothesis := fun _ => rfl

/--
Control pair with the reference fixture: the same definition body and the same
theorem statement on both sides, so this declaration verifies fully.
-/
def ControlStatement : Prop := ∀ n : Nat, n = n

theorem control : ControlStatement := fun _ => rfl

/-- A declaration whose proof is missing; `inspect` must report `sorryAx`. -/
theorem unproven : RiemannHypothesis := by
  sorry

end Mini
