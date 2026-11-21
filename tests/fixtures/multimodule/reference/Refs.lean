namespace Refs

/-- The reference statement and proof, written independently. -/
def SharedStatement : Prop := ∀ n : Nat, n = n

theorem clean : SharedStatement := fun _ => rfl

end Refs
