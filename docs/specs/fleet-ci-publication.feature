Feature: Broker publication claim for Model 0028 (#788)
  As a maintainer
  I want the broker to reserve a generation before making a GitHub Check Run request
  So that concurrent publishers cannot duplicate a check or overtake an uncertain generation

  Scenario: A broker reserves one Check Run request before calling GitHub
    Given a terminal verdict with a pending publish intent
    When two brokers claim its exact external_id
    Then only one broker gets a grant and the intent remains uncertain until confirmed
    And direct confirmation of an unclaimed intent is refused

  Scenario: A newer generation waits for the older uncertain Check Run
    Given a broker has claimed the first publish intent for a job key
    When a later generation commits a verdict for the same job key
    Then the later publish claim is refused until the older Check Run is confirmed
