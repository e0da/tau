Feature: Provision GitHub issue label definitions
  Derived from docs/models/issue-labels/ for TEP #417.

  Scenario Outline: <behavior>
    When the "<model>" model explores "<outcome>"
    Then it reaches that outcome

    Examples:
      | behavior                                      | model         | outcome              |
      | Apply metadata changes and reach an empty plan | label_catalog | catalog_converges    |
      | Refuse to apply a stale plan                  | label_catalog | stale_plan_refused   |
