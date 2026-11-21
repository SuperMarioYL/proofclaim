# Recorded with vhs: https://github.com/charmbracelet/vhs
#
# Drives the real CLI against the shipped fixtures. Run it from the repository
# root with `proofclaim` installed and Lean's `lake` on PATH:
#
#   vhs assets/demo.tape
#
# The fixture target is deliberately weaker than the reference: the statement
# types are identical and only the definition-closure hash differs, so the
# audit ends in `definitions-differ` with exit code 1.

Output assets/demo.gif

Set Shell "bash"
Set Width 1200
Set Height 480
Set FontSize 15
Set Padding 24
Set Framerate 25
Set TypingSpeed 35ms
Set CursorBlink false

Sleep 500ms

Type "cd tests/fixtures/target && lake build"
Enter
Sleep 3500ms

Type "cd ../reference && lake build"
Enter
Sleep 3000ms

Type "cd ../target && proofclaim init"
Enter
Sleep 1200ms

Type "proofclaim audit --theorem Mini.claimed --reference-repo ../reference --reference-decl Ref.reference"
Enter
Sleep 4500ms
