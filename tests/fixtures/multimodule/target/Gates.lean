/-
Multi-module fixture: the shared definition lives in `Gates/Sub.lean`, while
this root module is unchanged when that dependency is edited. Only a
per-module staleness check can notice the unbuilt edit.
-/
import Gates.Sub

namespace Gates

/-- Identical statement and proof to `Refs.clean`, once `Sub.lean` is rebuilt. -/
theorem clean : SharedStatement := fun _ => rfl

end Gates
