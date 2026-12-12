Feature: Provision and reconcile GitHub issue labels
  Derived from docs/models/issue-labels/ for TEP #417.

  Scenario Outline: <behavior>
    When the "<model>" model explores "<outcome>"
    Then it reaches that outcome

    Examples:
      | behavior                                      | model         | outcome              |
      | Deny unauthorized issue repair                | issue_labels  | denied_adr           |
      | Triage a conflicting kind label               | issue_labels  | conflicting_kind     |
      | Triage an unknown kind                        | issue_labels  | unknown_kind         |
      | Report a missing catalog entry without writes | issue_labels  | missing_catalog_label |
      | Restore a provisioned issue label             | issue_labels  | repaired_tep         |
      | Preserve a nit label during issue repair      | issue_labels  | preserved_nit        |
      | Keep repeat repairs stable                    | issue_labels  | repeat_repair        |
      | Apply metadata changes and reach an empty plan | label_catalog | catalog_converges    |
      | Refuse to apply a stale plan                  | label_catalog | stale_plan_refused   |
