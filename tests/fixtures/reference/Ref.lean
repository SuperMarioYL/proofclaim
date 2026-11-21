/-
Reference side of the statement-fidelity fixture: the independently written
statement. Same name as the target's definition, same outer type after
`LOCAL:` renaming, stronger body.
-/
namespace Ref

/-- The reference statement: a real (if small) commutativity claim. -/
def RiemannHypothesis : Prop := ∀ n m : Nat, n + m = m + n

/-- The reference declaration audited against `Mini.claimed`. -/
theorem reference : RiemannHypothesis := fun n m => Nat.add_comm n m

/-- Control pair with the target fixture: identical body, identical statement. -/
def ControlStatement : Prop := ∀ n : Nat, n = n

theorem control : ControlStatement := fun _ => rfl

end Ref
