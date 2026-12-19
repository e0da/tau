Feature: Hosts as Desired State (TEP-8)
  As a host operator
  I can plan, apply, and check a host's desired state through tau host
  So that host configuration is declarative, idempotent, drift-checked, and overlay-parameterized.

  # --- Convergence & Idempotency (REQ-1, REQ-2, REQ-3) ---

  Scenario: Planning a drifted host reports diff without privilege
    Given a host "ci-worker" with desired state in an overlay inventory
    And a privileged setting "k_sleep" has drifted from desired state
    And "k_sleep" provides a read-only probe
    When I run "tau host plan ci-worker"
    Then Ansible runs with "--check --diff" and without privilege escalation
    And the plan reports the before-and-after diff for "k_sleep"
    And no password is stored or piped

  Scenario: Applying desired state converges and is idempotent on a second run
    Given a host "ci-worker" with drifted non-privileged settings
    When I run "tau host apply ci-worker"
    Then the host converges to desired state with exit code 0
    When I run "tau host apply ci-worker" a second time with no intervening drift
    Then the second apply reports 0 changes and exits with code 0

  Scenario: Checking a clean host exits 0
    Given a host "ci-worker" whose live state matches desired state
    When I run "tau host check ci-worker"
    Then the outcome is "Clean"
    And the command exits with code 0

  Scenario: Checking a drifted host exits 4
    Given a host "ci-worker" where one or more tasks would change
    When I run "tau host check ci-worker"
    Then the outcome is "Drift"
    And the command exits with code 4

  # --- Privilege & Read-Only Probe Discipline (REQ-5) ---

  Scenario: Privileged apply requires an interactive human session
    Given a host "ci-worker" with drifted privileged setting "k_sleep"
    When I run "tau host apply ci-worker" in a non-interactive session
    Then the command refuses to run privileged tasks
    And no password is stored or piped

  Scenario: Interactive privileged apply prompts with --ask-become-pass
    Given a host "ci-worker" with drifted privileged setting "k_sleep"
    When a human runs "tau host apply ci-worker" interactively
    Then Ansible is invoked with "--ask-become-pass"
    And no password is stored on disk or piped over stdin
    And "k_sleep" converges to desired state

  Scenario: Check fails if a privileged key lacks a read-only probe
    Given a host "ci-worker" with a privileged key that has no read-only probe
    When I run "tau host check ci-worker"
    Then the check refuses to escalate privilege
    And the outcome is "ProbeFailed" with exit code 1

  # --- Role-Key Merge, Guarantees & Package Union (REQ-7 / #297) ---

  Scenario: Undeclared same-key conflict is refused even when values are equal
    Given a host "ci-worker" assigned two roles that both set key "k_hooks" to the same value
    And neither role declares an explicit override with a reason
    When role merge validation runs
    Then the merge is refused with outcome "InvalidInput" and exit code 2

  Scenario: Explicit override with a non-empty reason is accepted for non-guaranteed keys
    Given a host "ci-worker" assigned role "base" setting "k_hooks" without a guarantee
    And role "custom" declares an override for "k_hooks" with reason "use stricter hook profile"
    When role merge validation runs
    Then the merge succeeds with "custom"'s value for "k_hooks"

  Scenario: Overriding a guaranteed key is refused
    Given a host "ci-worker" assigned role "base" with guarantee "k_sleep": "CI host must never sleep"
    And role "custom" declares an override for "k_sleep" with reason "save power"
    When role merge validation runs
    Then the merge is refused with outcome "InvalidInput" and exit code 2

  Scenario: Guarantee with an empty reason is refused
    Given a role declaring guarantee "k_sleep": ""
    When role merge validation runs
    Then the merge is refused with outcome "InvalidInput" and exit code 2

  Scenario: Package lists merge via deduplicated set union
    Given role "base" declares packages ["git", "ripgrep"]
    And role "dev" declares packages ["ripgrep", "jq"]
    When role merge validation runs
    Then the merged packages equal the deduplicated set {"git", "ripgrep", "jq"}

  # --- Failure Classification, Zero Retries & Repeated-Cause Escalation (REQ-8) ---

  Scenario: Failed probe is classified as ProbeFailed and never as Drift or retried
    Given a host "ci-worker" whose probe command fails with a connection error
    When I run "tau host check ci-worker"
    Then the outcome is "ProbeFailed" and not "Drift"
    And the command exits with code 1
    And 0 retries are performed

  Scenario: Repeating the same classified failure cause twice opens an issue
    Given a host "ci-worker" has previously recorded 1 failure for cause "ssh_unreachable"
    When "tau host check ci-worker" fails again with classified cause "ssh_unreachable"
    Then 0 retries are performed
    And the failure count for "ssh_unreachable" reaches 2
    And a tracking issue is opened for cause "ssh_unreachable"

  # --- Harness-Neutral Hooks Role (role_harness_hooks / #560) ---

  Scenario Outline: Harness hooks converge event-named groups for each harness
    Given a host "dev-box" configured to run harness "<harness>"
    When "role_harness_hooks" converges on "dev-box"
    Then event-named hook groups "pre-tool-use" and "session-start" are configured via the "<harness>" adapter
    And each hook invokes "tau harness-hook run <event> --harness <harness>"
    And no hook group is created under a harness name such as "<harness>"

    Examples:
      | harness     |
      | antigravity |
      | codex       |
      | claude      |

  # --- Role 4a: Worker Launch Colour (role_worker_color) ---

  Scenario: Worker launch colour applies overlay colour cycle via Rex theme action
    Given an overlay supplies a colour cycle ["#1e293b", "#14532d", "#4c1d95"] for host "dev-box"
    When "role_worker_color" configures worker sessions on "dev-box"
    Then worker sessions set their theme via Rex action "com.superlogical.terminal.set_theme"
    And the colours are drawn from the overlay colour cycle without hard-coding overlay colours in the role

  Scenario: Worker launch colour falls back to generic tau default palette
    Given an overlay does not specify a colour cycle for host "dev-box"
    When "role_worker_color" configures worker sessions on "dev-box"
    Then worker sessions use the generic default colour palette defined in tau via "com.superlogical.terminal.set_theme"

  # --- Event-First Unpushed Work & Loud Credential-Less Push (REQ-9) ---

  Scenario: Unpushed-work detection fires event-first when harness events are available
    Given a host "dev-box" with unpushed commits in a workspace
    And the active harness provides "SessionEnd" and "pre-push" events
    When the session ends
    Then the event-first unpushed-work check fires before any scheduled backstop scan

  Scenario: Scheduled scan acts as backstop when harness events are unavailable
    Given a host "dev-box" with unpushed commits in a workspace
    And no harness lifecycle event is available
    When the scheduled backstop scan runs
    Then the backstop scan detects and reports the unpushed work

  Scenario: Credential-less git push fails loud
    Given a host "dev-box" configured by "role_git_credentials" without active credentials for a remote
    When a git push is attempted without credentials
    Then the push fails loud with a non-zero exit code and an explicit credential error

  # --- Remaining Generic Roles & #551 Completeness ---

  Scenario: Generic tau checkout and nightly drift roles are parameterized by overlay data
    Given an overlay inventory assigns "role_tau_checkout" and "role_nightly_drift" to "ci-worker"
    When "tau host apply ci-worker" runs
    Then the tau checkout is converged at the configured path
    And the nightly unprivileged "tau host check ci-worker" job is scheduled

  Scenario: Maturity manifest tracks all 9 canonical TEP-8 components
    Given the TEP-8 maturity manifest "maturity/host.cue"
    Then it declares all 9 canonical components:
      | component            |
      | host_cli             |
      | host_domain          |
      | ansible_driver       |
      | role_tau_checkout    |
      | role_git_credentials |
      | role_harness_hooks   |
      | role_worker_color    |
      | role_unpushed_work   |
      | role_nightly_drift   |
