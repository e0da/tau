Feature: Guarded PR ready mergeability and thin lefthook bridge
  As the maintainer, I can rely on tau pr ready to block conflicting PRs
  and on tau hook <event> to bridge agent harness hooks through lefthook,
  so that every harness hook is layered, pinned, and blocks reliably.

  Scenario: tau pr ready refuses a conflicting draft PR
    Given an approved green draft PR with a valid body and mergeable "CONFLICTING"
    When tau pr ready runs on that PR
    Then tau pr ready refuses the transition with a mergeability error

  Scenario: tau pr ready refuses a draft PR with unknown mergeability
    Given an approved green draft PR with a valid body and mergeable "UNKNOWN"
    When tau pr ready runs on that PR
    Then tau pr ready refuses the transition with a mergeability error

  Scenario: tau pr ready marks a mergeable draft PR ready
    Given an approved green draft PR with a valid body and mergeable "MERGEABLE"
    When tau pr ready runs on that PR
    Then tau pr ready marks the PR ready

  Scenario: tau hook maps lefthook exit 1 to Claude Code blocking exit 2
    Given lefthook exits 1 with stderr "blocked by ready-gate" for "claude-pre-tool-use"
    When tau hook runs for event "pre-tool-use" with harness "claude" and stdin "{}"
    Then the bridge exits 2 with stderr containing "blocked by ready-gate"

  Scenario: tau hook passes stdout through when lefthook exits 0
    Given lefthook exits 0 with stdout "{\"ok\": true}" for "claude-pre-tool-use"
    When tau hook runs for event "pre-tool-use" with harness "claude" and stdin "{\"tool_name\":\"Bash\"}"
    Then the bridge exits 0 with stdout "{\"ok\": true}" and forwards stdin to lefthook

  Scenario: tau hook fails open when target hook does not exist in lefthook config
    Given lefthook exits 1 with stderr "Error: hook claude-pre-tool-use doesn't exist in the config" for "claude-pre-tool-use"
    When tau hook runs for event "pre-tool-use" with harness "claude" and stdin "{}"
    Then the bridge fails open with exit 0 and stderr containing "doesn't exist in the config"

  Scenario: tau hook fails open when lefthook config is missing with non-zero exit
    Given lefthook exits 1 with stderr "No config files with names [\"lefthook\"] have been found" for "claude-pre-tool-use"
    When tau hook runs for event "pre-tool-use" with harness "claude" and stdin "{}"
    Then the bridge fails open with exit 0 and stderr containing "No config files"

  Scenario: tau hook fails open when lefthook reports missing config on stdout
    Given lefthook exits 0 with stdout "No config files with names [\"lefthook\"] have been found" for "claude-pre-tool-use"
    When tau hook runs for event "pre-tool-use" with harness "claude" and stdin "{}"
    Then the bridge fails open with exit 0 and stderr containing "No config files"

  Scenario: tau hook fails open outside a git repository
    Given lefthook exits 128 with stdout "fatal: not a git repository (or any of the parent directories): .git" for "claude-pre-tool-use"
    When tau hook runs for event "pre-tool-use" with harness "claude" and stdin "{}"
    Then the bridge fails open with exit 0 and stderr containing "not a git repository"
