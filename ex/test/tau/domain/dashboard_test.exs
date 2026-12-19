defmodule Tau.Domain.DashboardTest do
  use ExUnit.Case, async: true

  alias Tau.Contracts.Dashboard.{
    BugTicket,
    Card,
    CardKind,
    DeckState,
    LedgerEvent,
    PolicyConfig,
    PolicyRule,
    PullRequest,
    ViewDef
  }

  alias Tau.Domain.Dashboard

  @ts "2026-12-18T20:00:00Z"

  describe "resolve_graph/3" do
    test "walks typed entity graph and detects cycles safely" do
      graph = %{
        "a" => %{edges: ["b"]},
        "b" => %{edges: ["c", "a"]},
        "c" => %{edges: ["missing"]}
      }

      lookup = fn id ->
        case Map.fetch(graph, id) do
          {:ok, node} -> {:ok, node}
          :error -> :not_found
        end
      end

      assert {:ok, visited, true} = Dashboard.resolve_graph("a", lookup, 10)
      assert Map.keys(visited) |> Enum.sort() == ["a", "b", "c"]
    end

    test "respects max_depth without cycle" do
      lookup = fn
        "a" -> {:ok, %{edges: ["b"]}}
        "b" -> {:ok, %{edges: ["c"]}}
        "c" -> {:ok, %{edges: []}}
      end

      assert {:ok, visited, false} = Dashboard.resolve_graph("a", lookup, 2)
      assert Map.keys(visited) |> Enum.sort() == ["a", "b"]
    end
  end

  describe "deck_validate/2" do
    test "collects all missing required fields, edges, and evidence in one batch pass" do
      specs = %{
        "review" => %CardKind{
          kind: "review",
          intent: :review,
          required_edges: [:pr],
          optional_edges: [:owner, :ticket],
          required_evidence: ["diff_summary"]
        }
      }

      policy = %PolicyConfig{required_evidence: %{"review" => ["ci_status"]}}

      cards = [
        %Card{
          id: "c1",
          kind: "review",
          concern: "review",
          title: "",
          url: nil,
          edges: %{},
          evidence: %{}
        },
        %Card{
          id: "c2",
          kind: "review",
          concern: "review",
          title: "Valid PR",
          url: "https://example.test/pr/2",
          edges: %{pr: "pr-2"},
          evidence: %{"diff_summary" => "ok", "ci_status" => "green"}
        },
        %Card{
          id: "c3",
          kind: "review",
          concern: "review",
          title: "Missing evidence",
          url: "https://example.test/pr/3",
          edges: %{pr: "pr-3"},
          evidence: %{"diff_summary" => "ok"}
        }
      ]

      assert {:error, errors} =
               Dashboard.deck_validate(cards, %{kind_specs: specs, policy: policy})

      assert length(errors) == 2

      [err1, err3] = errors
      assert err1.card_id == "c1"
      assert "title" in err1.missing
      assert "url" in err1.missing
      assert "edge:pr" in err1.missing
      assert "evidence:diff_summary" in err1.missing
      assert "evidence:ci_status" in err1.missing

      assert err3 == %{card_id: "c3", missing: ["evidence:ci_status"]}
    end

    test "missing optional edges render cleanly and pass validation" do
      specs = %{
        "review" => %CardKind{
          kind: "review",
          intent: :review,
          required_edges: [:pr],
          optional_edges: [:owner, :ticket]
        }
      }

      card = %Card{
        id: "c1",
        kind: "review",
        concern: "review",
        title: "No owner",
        url: "https://example.test/pr/1",
        edges: %{pr: "pr-1"}
      }

      assert :ok == Dashboard.deck_validate([card], %{kind_specs: specs})
    end
  end

  describe "group_pr_stacks/1 and project_entities/3 (ADR-D2)" do
    test "collapses PR base-branch chains into one stack with at most one merge point" do
      prs = [
        %PullRequest{
          id: "pr-1",
          branch: "feat/a",
          base_branch: "main",
          title: "Base PR",
          url: "https://example.test/pr/1",
          weight: 20,
          review_type: :direct,
          merge_ready: true,
          linked_bug_ids: ["bug-1"]
        },
        %PullRequest{
          id: "pr-2",
          branch: "feat/b",
          base_branch: "feat/a",
          title: "Upstack PR",
          url: "https://example.test/pr/2",
          weight: 30,
          review_type: :team,
          merge_ready: true
        },
        %PullRequest{
          id: "pr-draft",
          branch: "feat/draft",
          base_branch: "main",
          title: "Draft PR",
          url: "https://example.test/pr/3",
          draft: true
        }
      ]

      [stack] = Dashboard.group_pr_stacks(prs)
      assert length(stack.prs) == 2
      assert stack.merge_point_id == "pr-2"
      assert stack.weight == 30
      assert stack.review_type == :direct
      assert stack.linked_bug_ids == ["bug-1"]
    end

    test "folds linked bug into stack card by default and renders separately when fold_linked_entities: false" do
      prs = [
        %PullRequest{
          id: "pr-1",
          branch: "feat/a",
          base_branch: "main",
          title: "Fix crash",
          url: "https://example.test/pr/1",
          weight: 20,
          linked_bug_ids: ["bug-1"]
        }
      ]

      bugs = [
        %BugTicket{
          id: "bug-1",
          title: "Crash on startup",
          url: "https://example.test/bug/1",
          weight: 50,
          linked_pr_ids: ["pr-1"]
        },
        %BugTicket{
          id: "bug-2",
          title: "Unlinked bug",
          url: "https://example.test/bug/2",
          weight: 15
        }
      ]

      folded =
        Dashboard.project_entities(prs, bugs, %ViewDef{
          id: "v1",
          title: "Folded",
          fold_linked_entities: true
        })

      assert length(folded) == 2
      stack_card = Enum.find(folded, &(&1.id == "stack:pr-1"))
      assert stack_card.weight == 50
      assert "https://example.test/pr/1" in stack_card.links
      assert "https://example.test/bug/1" in stack_card.links
      assert stack_card.metadata.folded_bug_ids == ["bug-1"]

      unfolded =
        Dashboard.project_entities(prs, bugs, %ViewDef{
          id: "v2",
          title: "Unfolded",
          fold_linked_entities: false
        })

      assert length(unfolded) == 3
    end
  end

  describe "two-channel deck, swipe, reweight, answer, and subject removal" do
    test "non-destructive toggle, swipe-left, live reweight, subject removal, and atomic answer" do
      state = %DeckState{}
      {state, _} = Dashboard.set_budget(state, %{"review" => 30, "ops" => 20}, @ts)
      {state, _} = Dashboard.start_slot(state, "review", @ts)

      c1 = %Card{
        id: "c1",
        kind: "review",
        concern: "review",
        title: "PR 1",
        url: "https://example.test/1",
        weight: 10
      }

      c2 = %Card{
        id: "c2",
        kind: "ops",
        concern: "ops",
        title: "Ops 1",
        url: "https://example.test/2",
        weight: 50
      }

      c3 = %Card{
        id: "c3",
        kind: "review",
        concern: "review",
        title: "PR 2",
        url: "https://example.test/3",
        weight: 20
      }

      {:ok, state, _} = Dashboard.admit_card(state, c1, @ts)
      {:ok, state, _} = Dashboard.admit_card(state, c2, @ts)
      {:ok, state, _} = Dashboard.admit_card(state, c3, @ts)

      assert state.my_order == ["c1", "c2", "c3"]
      assert state.recommended == ["c3", "c1", "c2"]

      # Toggle is non-destructive
      toggled = state |> Dashboard.toggle_channel() |> Dashboard.toggle_channel()
      assert toggled.my_order == state.my_order
      assert toggled.active_channel == :my_order

      # Swipe-left moves top card back by 1
      swiped = Dashboard.swipe_left(state)
      assert swiped.my_order == ["c2", "c1", "c3"]

      # Reweight immediately reorders recommended, never mutates my_order, marks changed: true
      reweighted = Dashboard.reweight_card(swiped, "c1", 99)
      assert reweighted.my_order == ["c2", "c1", "c3"]
      assert reweighted.recommended == ["c1", "c3", "c2"]
      assert reweighted.cards["c1"].changed == true

      # Closed subject leaves both channels cleanly
      removed = Dashboard.remove_closed_subject(reweighted, "c2")
      assert removed.my_order == ["c1", "c3"]
      assert removed.recommended == ["c1", "c3"]
      assert removed.cards["c2"].status == :closed

      # Answer appends card.answered, removes from both channels, increments actuals
      prev_len = length(removed.ledger)

      {:ok, answered, event} =
        Dashboard.answer_card(removed, "c1", "y", @ts, intent: "draft-yes", minutes: 5)

      assert event.type == "card.answered"
      assert length(answered.ledger) == prev_len + 1
      assert answered.my_order == ["c3"]
      assert answered.recommended == ["c3"]
      assert answered.budget.actuals["review"] == 5
      assert Dashboard.can_post_outbound?("c1", answered.ledger)
      refute Dashboard.can_post_outbound?("c3", answered.ledger)
    end
  end

  describe "attention budget deficits, interrupt borrow, and reconcile" do
    test "tracks non-negative deficits, interrupt borrows, and reconcile propose/apply" do
      state = %DeckState{}
      {state, _} = Dashboard.set_budget(state, %{"review" => 30}, @ts)
      assert Dashboard.deficit(state.budget, "review") == 30

      {state, borrow_ev} = Dashboard.interrupt_borrow(state, "review", 10, @ts)
      assert borrow_ev.type == "slot.end"
      assert Dashboard.deficit(state.budget, "review") == 40

      {state, prop_ev} = Dashboard.propose_reconcile(state, "review", :forgive, @ts)
      assert prop_ev.type == "reconcile.proposed"

      {state, app_ev} = Dashboard.apply_reconcile(state, "review", :forgive, @ts)
      assert app_ev.type == "reconcile.applied"
      assert Dashboard.deficit(state.budget, "review") == 0

      {state, _} = Dashboard.interrupt_borrow(state, "review", 5, @ts)
      {state, _} = Dashboard.apply_reconcile(state, "review", :repay, @ts)
      assert Dashboard.deficit(state.budget, "review") == 5
    end
  end

  describe "all 4 generic card policy rules" do
    test "enforces required_evidence, policy.settled, forbidden_kinds, and draft-yes gate" do
      policy = %PolicyConfig{
        forbidden_kinds: ["noisy_bot"],
        policy_rules: [
          %PolicyRule{id: "auto-ack", kind: "low_sev", action: :settle, reason: "auto-settled"}
        ],
        required_evidence: %{"review" => ["ci_status"]}
      }

      state = %DeckState{policy: policy}

      # Rule 1: missing required_evidence rejected
      bad_review = %Card{
        id: "r1",
        kind: "review",
        concern: "review",
        title: "PR",
        url: "https://example.test/r1"
      }

      assert {:error, ["evidence:ci_status"]} = Dashboard.admit_card(state, bad_review, @ts)

      # Rule 2: pre-card policy.settled logs event and never creates card
      low_sev = %Card{
        id: "s1",
        kind: "low_sev",
        concern: "ops",
        title: "Low",
        url: "https://example.test/s1"
      }

      assert {:settled, state, %LedgerEvent{type: "policy.settled"}} =
               Dashboard.admit_card(state, low_sev, @ts)

      refute Map.has_key?(state.cards, "s1")

      # Rule 3: forbidden_kinds logs card.refused and never enters deck
      bot_card = %Card{
        id: "b1",
        kind: "noisy_bot",
        concern: "ops",
        title: "Bot",
        url: "https://example.test/b1"
      }

      assert {:refused, state, %LedgerEvent{type: "card.refused"}} =
               Dashboard.admit_card(state, bot_card, @ts)

      refute Map.has_key?(state.cards, "b1")

      # Rule 4: outbound post blocked until draft-yes answered with "y"
      outbound = %Card{
        id: "o1",
        kind: "draft-yes",
        concern: "ops",
        title: "Post",
        url: "https://example.test/o1"
      }

      {:ok, state, _} = Dashboard.admit_card(state, outbound, @ts)
      refute Dashboard.can_post_outbound?("o1", state.ledger)

      {:ok, state_n, _} = Dashboard.answer_card(state, "o1", "n", @ts, intent: "draft-yes")
      refute Dashboard.can_post_outbound?("o1", state_n.ledger)

      {:ok, state_y, _} = Dashboard.answer_card(state, "o1", "y", @ts, intent: "draft-yes")
      assert Dashboard.can_post_outbound?("o1", state_y.ledger)
    end
  end
end
