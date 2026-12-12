Feature: Reconcile GitHub issue labels
  Derived from docs/models/issue-labels/issue_labels.qnt for TEP #417.

  Scenario Outline: <behavior>
    When the model explores reconciliation for "<outcome>"
    Then it reaches that outcome

    Examples:
      | behavior                                   | outcome          |
      | Deny unauthorized reconciliation           | denied_adr       |
      | Triage a conflicting kind label             | conflicting_kind |
      | Triage an unknown kind                      | unknown_kind     |
      | Restore the missing catalog and issue label | repaired_tep     |
      | Preserve the nit label on a bug              | preserved_nit    |
      | Keep repeat repairs stable                  | repeat_repair    |
