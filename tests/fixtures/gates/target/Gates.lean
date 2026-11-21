/-
Gate fixtures for the verdict tests.

`Gates.sorryproved` and `Gates.axiomproved` have the same statement and the
same definition closure as `Refs.clean`; only the target-side `sorry` scan and
axiom allowlist can tell them apart from a real proof.
-/
namespace Gates

/-- Shared statement: identical on both sides. -/
def SharedStatement : Prop := ∀ n : Nat, n = n

/-- A clean control: identical statement, definition and proof. -/
theorem clean : SharedStatement := fun _ => rfl

/-- Proved by `sorry`, so no verified verdict may be issued. -/
theorem sorryproved : SharedStatement := by
  sorry

/-- Rests on an axiom outside `axiom_allowlist`. -/
axiom unlisted : SharedStatement

theorem axiomproved : SharedStatement := unlisted

/-- A target that *is* an axiom: a matching statement must still not verify. -/
axiom axthm : SharedStatement

end Gates
