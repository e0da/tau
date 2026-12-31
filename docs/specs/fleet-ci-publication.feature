Feature: Broker publication claim for Model 0028 (#788)
  As a maintainer
  I want the broker to reserve a generation before making a GitHub Check Run request
  So that concurrent publishers cannot duplicate a check or overtake an uncertain generation

  The broker takes the repository, commit, check name, and verdict from the
  journal row for the external ID when it creates or reconciles a Check Run.

  The broker identifies a completed Check Run by repository, commit, check name,
  external ID, CI App and expected conclusion. The admitted App must match the
  vault entry before it can mint a token. When the broker reconciles, it checks
  all pages of suites and runs and refuses ambiguous matches. An exhausted
  infrastructure verdict fails the check.

  A publication page accepts at most 1,000 intents. A continuation must
  identify an existing intent within the requested repository scope.

  The admin migration provisions the durable Fleet CI tables. Fleet CI activation
  requires provisioning the runtime role's table privileges separately.

  Set `TAU_FLEET_CI_PUBLICATION_ENABLED=true` on the journal release to start
  publishers. Opt in a private repository with a `fleet_ci` entry in the
  trusted journal authority policy. That entry specifies `ci_app_id`,
  `policy_revision`, `default_branch`, and `check_names`. The CI App's
  dedicated Vault entry must be available before the publisher starts.
  Enablement fails if the journal database is unset or the Vault does not
  authorize every opted-in repository and CI App. Fleet-specific policy is
  validated only when publication is enabled. A database read failure leaves
  intents durable and the publisher retries on its next tick.

  Scenario: A broker reserves one Check Run request before calling GitHub
    Given a terminal verdict with a pending publish intent
    When two brokers claim its exact external_id
    Then only one broker gets a grant and the intent remains uncertain until confirmed
    And direct confirmation of an unclaimed intent is refused

  Scenario: A newer generation waits for the older uncertain Check Run
    Given a broker has claimed the first publish intent for a job key
    When a later generation commits a verdict for the same job key
    Then the later publish claim is refused until the older Check Run is confirmed

  Scenario: A missing Check Run does not grant another create
    Given a broker reserved a create without a confirmed response
    When GitHub does not list a matching Check Run
    Then the intent remains uncertain and a second create is refused

  Scenario: An unresolved Check Run does not stall independent verdicts
    Given the first page contains an uncertain create GitHub cannot yet confirm
    When the broker attempts the page and resumes after its last intent
    Then the next page reaches an independent verdict
    And a fresh sweep can retry confirmation of the uncertain create

  Scenario: The broker resumes publication after a failed page read or restart
    Given the journal still has open publish intents
    When the broker loses its place in the current publication sweep
    Then it starts again from the first open intent

  Scenario: A journal release activates publishers only for opted-in private repositories
    Given the journal release has a trusted repository policy
    When publication is enabled for the release
    Then only opted-in private repositories have a publisher
