Feature: Durable knowledge and telemetry journal
  Derived from docs/models/journal/journal.qnt (e0da/tau#403, e0da/tau#404).
  Applies identically to the Elixir/OTP (ex/) PostgreSQL adapter and local/in-memory adapters.

  Scenario: Idempotent capture under duplicate and reordered deliveries (inv_idempotent_capture)
    Given an empty journal store
    When a delivery for subject ("public", "e0da/tau", "issue", "403") with content_hash "aaa...1" is captured
    And the same delivery is replayed twice
    Then the journal contains exactly 1 committed record for that subject and content_hash
    And the ingest checkpoint equals 1

  Scenario: Checkpoint never outruns committed records across crashes (inv_checkpoint_monotonic)
    Given a journal store with 1 committed record at journal_seq 1
    When a capture transaction fails before commit
    Then the ingest checkpoint remains 1
    And no outbox event exists for journal_seq 2

  Scenario: Transactional outbox retry after crash between bus publish and ack (inv_outbox_integrity)
    Given an empty journal store
    When a delivery for subject ("public", "e0da/tau", "issue", "403") with content_hash "aaa...1" is captured
    And the outbox relay publishes journal_seq 1 to tau Bus and crashes before marking it published
    Then the outbox still contains a pending event for journal_seq 1
    And tau Bus has received 1 wire delivery and 1 logical event
    When the outbox relay recovers and sweeps pending events
    Then tau Bus has received 2 wire deliveries and 1 logical event for journal_seq 1
    And the outbox event for journal_seq 1 is marked published

  Scenario: Pinned verdict remains reproducible after upstream edit (inv_pinned_verdict_reproducible)
    Given a committed record for subject ("public", "e0da/tau", "issue", "403") with content_hash "aaa...1"
    And a gate verdict pinned to content_hash "aaa...1" and validator_revision "v1"
    When an upstream edit arrives with content_hash "bbb...2"
    Then live reads of subject ("public", "e0da/tau", "issue", "403") report content_hash "bbb...2"
    And pinned lookup for the verdict still reproduces content_hash "aaa...1"

  Scenario: Visibility isolation prevents private enumeration after revocation (inv_visibility_isolation)
    Given committed records in both "public" and "private:acme" visibilities
    When a reader with visibility ["public"] lists records or counts
    Then zero records with visibility "private:acme" are returned or counted
    And a direct lookup by private record_id returns not found
