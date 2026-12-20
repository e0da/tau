// Shared pure types and verdict constants for Decision Graph models (e0da/tau#601, #617).

module types {
  pure val PASS: str = "pass"
  pure val FAIL: str = "fail"
  pure val ABSTAIN: str = "abstain"
  pure val SKIPPED: str = "skipped"

  pure val VERDICTS: Set[str] = Set(PASS, FAIL, ABSTAIN)
  pure val BINARY_VERDICTS: Set[str] = Set(PASS, FAIL)
  pure val TRACE_STATES: Set[str] = Set(PASS, FAIL, ABSTAIN, SKIPPED)
}
