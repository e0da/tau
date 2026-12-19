Feature: Live Dashboard and Attention Deck
  As a maintainer triaging work across concerns,
  I can use a live, policy-enforced attention deck backed by an append-only ledger,
  so that I never lose my place, never miss required evidence, and keep attention balanced.

  # ---------------------------------------------------------------------------
  # 1. Lazy Graph Resolution & Batch Validation
  # ---------------------------------------------------------------------------

  Scenario: Batch deck validate reports all missing required fields in one pass
    Given a deck containing card "c1" missing "title" and card "c2" missing "url"
    When I run batch "deck validate"
    Then validation fails with errors for both "c1.title" and "c2.url" in a single pass

  Scenario: Missing optional edges render cleanly and never fail validation
    Given a card "c1" with required "title" and "url" and no "ticket", "pr", or "owner" edges
    When I run batch "deck validate"
    Then validation succeeds with zero errors
    And the absent optional edges render cleanly without placeholders or crashes

  Scenario: Lazy resolver graph resolves edges on demand and caches results
    Given a card "c1" referencing an unresolved linked entity edge
    When the dashboard renders the card detail panel
    Then the edge is resolved lazily once and served from cache on subsequent reads

  # ---------------------------------------------------------------------------
  # 2. Catch-Up Swipe & Non-Destructive Two-Channel Sorting
  # ---------------------------------------------------------------------------

  Scenario: Toggling between my_order and recommended is non-destructive
    Given "my_order" is ["c1", "c2"] and "recommended" is ["c2", "c1"]
    When I toggle the active channel to "recommended" and back to "my_order"
    Then "my_order" remains ["c1", "c2"]

  Scenario: Live re-weighting reorders recommended without reordering my_order
    Given "my_order" is ["c1", "c2"] and active slot concern is "review"
    When card "c2" is live re-weighted above "c1"
    Then "recommended" reorders immediately to reflect the new weight
    And "my_order" remains ["c1", "c2"]
    And card "c2" is marked as "changed"

  Scenario: Swipe-left moves the top card back by one step in my_order
    Given "my_order" is ["c1", "c2", "c3"]
    When I swipe left on the top card
    Then "my_order" becomes ["c2", "c1", "c3"]

  Scenario: External subject closure removes the card cleanly from both channels
    Given card "c1" is present in both "my_order" and "recommended"
    When the underlying subject for "c1" closes externally
    Then card "c1" is absent from both "my_order" and "recommended"

  Scenario: Card layout respects fold discipline and ARIA-first controls
    Given an eligible card with 6 metadata rows
    When the card is rendered in the LiveView deck
    Then at most 3 rows are shown above the fold with an accessible expand control
    And labelled ARIA regions, announced stack position, and keyboard/button swipe equivalents are present

  # ---------------------------------------------------------------------------
  # 3. Attention Budget & Append-Only JSONL Ledger
  # ---------------------------------------------------------------------------

  Scenario: Answering a card atomically logs card.answered before removing it
    Given card "c1" tagged with concern "review" is in both channels
    When I answer card "c1"
    Then the append-only JSONL ledger appends a "card.answered" event for "c1" tagged "review"
    And card "c1" is removed from both "my_order" and "recommended"
    And prior ledger entries remain byte-for-byte intact

  Scenario: Slot rotation boosts the active concern in recommended order
    Given attention budgets are configured for "review", "build", and "ops"
    When a "slot.start" event activates concern "build"
    Then "recommended" orders eligible "build" cards ahead of other concerns

  Scenario: Interrupt borrow debits a named concern and logs the borrow
    Given concern "build" has remaining budget 4
    When an interrupt borrow of 1 unit is taken from "build"
    Then concern "build" budget decreases to 3
    And the borrow event is appended to the JSONL ledger

  Scenario: Period reconcile carries forward deficits and logs explicit repay or forgive
    Given concern "review" has budget 4 and actual 2 at period end
    When period reconcile runs with decision "repay"
    Then a non-negative deficit of 2 is carried forward for "review"
    And "reconcile.proposed" and "reconcile.applied" events are appended to the ledger

  # ---------------------------------------------------------------------------
  # 4. Stack-as-Unit, Review Kinds & Cross-Entity Folding (ADR-D2 [Inference])
  # ---------------------------------------------------------------------------

  Scenario: PR base-branch chain collapses into one stack unit with at most one merge point
    Given a 3-PR base-branch chain with 1 merge point and no assigned owner
    When the stack is projected into the deck
    Then it renders as a single stack card with at most 1 merge point and absent owner

  Scenario: A lone PR is represented as a stack of length 1
    Given a single open PR with no stacked children or parents
    When the PR is projected into the deck
    Then it renders as a stack unit of length 1

  Scenario: Direct-user and team review requests remain distinct
    Given card "c1" has a direct-user review request and card "c2" has a team review request
    When the deck projects both cards
    Then "c1" carries review kind "direct" and "c2" carries review kind "team"

  Scenario: Linked open bug and open PR stack fold into one card by default
    Given an open PR stack with weight 6 linked to an open bug ticket with weight 9
    And view setting "fold_linked_entities" is true
    When the deck projects the linked entities
    Then exactly 1 combined card is rendered carrying both links and weight 9

  Scenario: Disabling fold_linked_entities renders stack and linked bug separately
    Given an open PR stack with weight 6 linked to an open bug ticket with weight 9
    And view setting "fold_linked_entities" is false
    When the deck projects the linked entities
    Then 2 separate cards are rendered with weights 6 and 9 respectively

  # ---------------------------------------------------------------------------
  # 5. Generic Card Policy Rules
  # ---------------------------------------------------------------------------

  Scenario: Card missing required evidence fails validation and cannot enter the deck
    Given a card kind declaring "required_evidence" keys
    And card "c1" of that kind is missing a required evidence key
    When I run batch "deck validate" and project the deck
    Then validation reports the missing evidence error for "c1"
    And card "c1" does not enter "my_order" or "recommended"

  Scenario: Pre-card overlay policy settlement logs policy.settled and creates no card
    Given an overlay policy rule that settles incoming item "item-settled"
    When "item-settled" is evaluated before card creation
    Then a "policy.settled" event for "item-settled" is appended to the ledger
    And no card for "item-settled" is created in "my_order" or "recommended"

  Scenario: Forbidden card kind is refused, logged as card.refused, and never enters the deck
    Given overlay configuration declares "forbidden_kind" in "forbidden_kinds"
    When a card "c4" of kind "forbidden_kind" is submitted to the deck
    Then card "c4" is refused and logged as "card.refused" in the ledger
    And card "c4" never enters "my_order" or "recommended"

  Scenario: Outbound post requires a draft-yes card with explicit recorded y answer
    Given an outbound item backed by a "draft-yes" card "c1"
    When an outbound post is attempted before "c1" has a recorded "y" answer in the ledger
    Then the outbound post is blocked
    When card "c1" is answered with explicit "y" and logged in the ledger
    Then the outbound post is permitted
