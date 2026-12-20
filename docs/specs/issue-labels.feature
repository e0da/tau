Feature: Provision GitHub issue label definitions
  Derived from models/issue_labels/ for TEP #417.

  Scenario Outline: <behavior>
    When the "<model>" model explores "<outcome>"
    Then it reaches that outcome

    Examples:
      | behavior                                      | model         | outcome              |
      | Apply metadata changes and reach an empty plan | issue_labels  | catalog_converges    |
      | Refuse to apply a stale plan                  | issue_labels  | stale_plan_refused   |
