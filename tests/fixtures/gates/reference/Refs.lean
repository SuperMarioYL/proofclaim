/-
Reference side of the verdict-gate fixtures: the clean statement and
definition the gate targets are compared against.
-/
namespace Refs

/-- The reference statement: identical body to `Gates.SharedStatement`. -/
def SharedStatement : Prop := ∀ n : Nat, n = n

theorem clean : SharedStatement := fun _ => rfl

end Refs
