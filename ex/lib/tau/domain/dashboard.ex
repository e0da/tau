defmodule Tau.Domain.Dashboard do
  @moduledoc """
  Pure, zero-IO domain logic for the Live Dashboard and Attention Deck (#543).

  Implements:
  - Typed entity-graph resolution with cycle guard
  - Batch `deck_validate/2` collecting all missing required fields/edges/evidence in one pass
  - Stack-as-unit PR grouping and ADR-D2 configurable bug/stack folding
  - Catch-up swipe and non-destructive two-channel sorting (`my_order` vs `recommended`)
  - Attention budget rotation, deficits, interrupt borrows, and reconciliation
  - All 4 generic card policy rules (`required_evidence`, pre-card `policy.settled`,
    `forbidden_kinds` -> `card.refused`, outbound `draft-yes` explicit `y` gate)
  """

  alias Tau.Contracts.Dashboard.{
    AttentionBudget,
    BugTicket,
    Card,
    CardKind,
    DeckState,
    LedgerEvent,
    PolicyConfig,
    PolicyRule,
    PullRequest,
    Stack,
    ViewDef
  }

  @type validation_error :: %{card_id: String.t(), missing: [String.t()]}

  # ---------------------------------------------------------------------------
  # 1. Typed Entity-Graph Resolver with Cycle Guard
  # ---------------------------------------------------------------------------

  @doc """
  Walks a typed entity graph starting from `root_id` using a pure `lookup_fn`
  `(entity_id -> {:ok, %{edges: [next_id]}} | :not_found)` with a cycle guard.
  Returns `{:ok, visited_map, cycle_detected?}`.
  """
  @spec resolve_graph(String.t(), (String.t() -> {:ok, map()} | :not_found), pos_integer()) ::
          {:ok, %{optional(String.t()) => map()}, boolean()}
  def resolve_graph(root_id, lookup_fn, max_depth \\ 16)
      when is_binary(root_id) and is_function(lookup_fn, 1) and max_depth > 0 do
    do_resolve_graph([{root_id, 0}], %{}, MapSet.new(), false, lookup_fn, max_depth)
  end

  defp do_resolve_graph([], acc, _visiting, cycle?, _lookup_fn, _max_depth) do
    {:ok, acc, cycle?}
  end

  defp do_resolve_graph([{id, depth} | rest], acc, visiting, cycle?, lookup_fn, max_depth) do
    cond do
      Map.has_key?(acc, id) ->
        do_resolve_graph(rest, acc, visiting, true, lookup_fn, max_depth)

      depth >= max_depth ->
        do_resolve_graph(rest, acc, visiting, cycle?, lookup_fn, max_depth)

      true ->
        case lookup_fn.(id) do
          {:ok, node} ->
            next_ids =
              node
              |> Map.get(:edges, [])
              |> Enum.map(&{&1, depth + 1})

            do_resolve_graph(
              next_ids ++ rest,
              Map.put(acc, id, node),
              MapSet.put(visiting, id),
              cycle?,
              lookup_fn,
              max_depth
            )

          :not_found ->
            do_resolve_graph(rest, acc, visiting, cycle?, lookup_fn, max_depth)
        end
    end
  end

  # ---------------------------------------------------------------------------
  # 2. Batch Deck Validation (all missing required fields/edges/evidence in one pass)
  # ---------------------------------------------------------------------------

  @doc """
  Validates all cards in a single batch pass without short-circuiting.
  Checks `title`, `url`, `required_edges` (from `kind_specs`), and `required_evidence`
  (from both `kind_specs` and `policy.required_evidence`).
  Missing optional edges never fail validation.
  """
  @spec deck_validate([Card.t()], %{
          optional(:kind_specs) => %{optional(String.t()) => CardKind.t()},
          optional(:policy) => PolicyConfig.t()
        }) :: :ok | {:error, [validation_error()]}
  def deck_validate(cards, opts \\ %{}) when is_list(cards) do
    kind_specs = Map.get(opts, :kind_specs, %{})
    policy = Map.get(opts, :policy, %PolicyConfig{})

    errors =
      cards
      |> Enum.map(&validate_card(&1, kind_specs, policy))
      |> Enum.reject(&is_nil/1)

    case errors do
      [] -> :ok
      list -> {:error, list}
    end
  end

  defp validate_card(%Card{} = card, kind_specs, %PolicyConfig{} = policy) do
    spec = Map.get(kind_specs, card.kind)
    req_edges = if spec, do: spec.required_edges, else: []

    req_evidence =
      (if(spec, do: spec.required_evidence, else: []) ++
         Map.get(policy.required_evidence, card.kind, []))
      |> Enum.uniq()

    missing =
      []
      |> maybe_missing(blank?(card.title), "title")
      |> maybe_missing(blank?(card.url), "url")
      |> Kernel.++(missing_edges(card.edges, req_edges))
      |> Kernel.++(missing_evidence(card.evidence, req_evidence))

    case missing do
      [] -> nil
      list -> %{card_id: card.id, missing: list}
    end
  end

  defp maybe_missing(acc, true, field), do: acc ++ [field]
  defp maybe_missing(acc, false, _field), do: acc

  defp blank?(nil), do: true
  defp blank?(s) when is_binary(s), do: String.trim(s) == ""
  defp blank?(_), do: false

  defp missing_edges(edges, req_edges) do
    Enum.flat_map(req_edges, fn edge ->
      case Map.get(edges, edge) do
        nil -> ["edge:#{edge}"]
        "" -> ["edge:#{edge}"]
        _ -> []
      end
    end)
  end

  defp missing_evidence(evidence, req_evidence) do
    Enum.flat_map(req_evidence, fn key ->
      case Map.get(evidence, key) do
        nil -> ["evidence:#{key}"]
        "" -> ["evidence:#{key}"]
        _ -> []
      end
    end)
  end

  # ---------------------------------------------------------------------------
  # 3. Stack-as-Unit & ADR-D2 Cross-Entity Folding
  # ---------------------------------------------------------------------------

  @doc """
  Collapses open, non-draft PRs into base-branch chains (stacks).
  A lone PR is a stack of length 1. Each stack has at most one merge point.
  """
  @spec group_pr_stacks([PullRequest.t()]) :: [Stack.t()]
  def group_pr_stacks(prs) when is_list(prs) do
    eligible = Enum.filter(prs, &(&1.status == :open and not &1.draft))
    by_branch = Map.new(eligible, &{&1.branch, &1})

    roots = Enum.reject(eligible, &Map.has_key?(by_branch, &1.base_branch))

    Enum.map(roots, fn root ->
      chain = build_chain(root, eligible, MapSet.new([root.branch]))
      merge_point = chain |> Enum.filter(& &1.merge_ready) |> List.last()

      %Stack{
        id: "stack:#{root.id}",
        prs: chain,
        merge_point_id: if(merge_point, do: merge_point.id, else: nil),
        weight: chain |> Enum.map(& &1.weight) |> Enum.max(fn -> 0 end),
        concern: root.concern,
        review_type: root.review_type,
        owner: root.owner,
        linked_bug_ids: chain |> Enum.flat_map(& &1.linked_bug_ids) |> Enum.uniq()
      }
    end)
  end

  defp build_chain(current, all_prs, seen) do
    children =
      Enum.filter(all_prs, fn pr ->
        pr.base_branch == current.branch and not MapSet.member?(seen, pr.branch)
      end)

    case children do
      [] ->
        [current]

      [next | _] ->
        [current | build_chain(next, all_prs, MapSet.put(seen, next.branch))]
    end
  end

  @doc """
  Projects PR stacks and open bug tickets into deck cards, applying ADR-D2
  (`fold_linked_entities: true` default folds a bug linked to a stack into one
  linked card with both links and `max(stack.weight, bug.weight)`).
  """
  @spec project_entities([PullRequest.t()], [BugTicket.t()], ViewDef.t()) :: [Card.t()]
  def project_entities(prs, bugs, %ViewDef{} = view \\ %ViewDef{id: "default", title: "Deck"}) do
    stacks = group_pr_stacks(prs)
    open_bugs = Enum.filter(bugs, &(&1.status == :open))

    if view.fold_linked_entities do
      fold_stacks_and_bugs(stacks, open_bugs)
    else
      Enum.map(stacks, &stack_to_card(&1, [])) ++ Enum.map(open_bugs, &bug_to_card/1)
    end
  end

  defp fold_stacks_and_bugs(stacks, open_bugs) do
    bugs_by_id = Map.new(open_bugs, &{&1.id, &1})

    {stack_cards, folded_bug_ids} =
      Enum.map_reduce(stacks, MapSet.new(), fn stack, acc ->
        linked = find_linked_bugs(stack, open_bugs, bugs_by_id)
        card = stack_to_card(stack, linked)
        next_acc = Enum.reduce(linked, acc, &MapSet.put(&2, &1.id))
        {card, next_acc}
      end)

    remaining_bugs =
      open_bugs
      |> Enum.reject(&MapSet.member?(folded_bug_ids, &1.id))
      |> Enum.map(&bug_to_card/1)

    stack_cards ++ remaining_bugs
  end

  defp find_linked_bugs(%Stack{} = stack, open_bugs, bugs_by_id) do
    pr_ids = MapSet.new(stack.prs, & &1.id)

    from_stack =
      stack.linked_bug_ids
      |> Enum.map(&Map.get(bugs_by_id, &1))
      |> Enum.reject(&is_nil/1)

    from_bugs =
      Enum.filter(open_bugs, fn bug ->
        Enum.any?(bug.linked_pr_ids, &MapSet.member?(pr_ids, &1))
      end)

    Enum.uniq_by(from_stack ++ from_bugs, & &1.id)
  end

  defp stack_to_card(%Stack{prs: [head | _]} = stack, linked_bugs) do
    max_weight =
      ([stack.weight] ++ Enum.map(linked_bugs, & &1.weight))
      |> Enum.max()

    links =
      Enum.map(stack.prs, & &1.url) ++ Enum.map(linked_bugs, & &1.url)

    %Card{
      id: stack.id,
      kind: "pr_stack",
      concern: stack.concern,
      title: head.title,
      url: head.url,
      weight: max_weight,
      status: :open,
      review_type: stack.review_type,
      edges: %{
        pr: head.id,
        stack: stack.id,
        owner: stack.owner,
        ticket:
          case(linked_bugs,
            do: (
              [b | _] -> b.id
              [] -> nil
            )
          )
      },
      links: Enum.uniq(links),
      metadata: %{
        stack_size: length(stack.prs),
        merge_point_id: stack.merge_point_id,
        folded_bug_ids: Enum.map(linked_bugs, & &1.id)
      }
    }
  end

  defp bug_to_card(%BugTicket{} = bug) do
    %Card{
      id: "bug:#{bug.id}",
      kind: "bug",
      concern: bug.concern,
      title: bug.title,
      url: bug.url,
      weight: bug.weight,
      status: :open,
      edges: %{ticket: bug.id, owner: bug.owner},
      links: [bug.url]
    }
  end

  # ---------------------------------------------------------------------------
  # 4. Card Policy Rules (all 4 generic rules)
  # ---------------------------------------------------------------------------

  @doc """
  Evaluates intake policy rules for a candidate card.
  - Rule 2: Pre-card `policy.settled` if a `:settle` rule matches -> `{:settled, event}`
  - Rule 3: `forbidden_kinds` or `:refuse` rule -> `{:refused, event}`
  - Rule 1: `required_evidence` missing -> `{:invalid, missing}`
  - Otherwise -> `{:admit, card, event}`
  """
  @spec evaluate_intake(Card.t(), PolicyConfig.t(), String.t()) ::
          {:admit, Card.t(), LedgerEvent.t()}
          | {:settled, LedgerEvent.t()}
          | {:refused, LedgerEvent.t()}
          | {:invalid, [String.t()]}
  def evaluate_intake(%Card{} = card, %PolicyConfig{} = policy, ts) do
    cond do
      settle_rule = find_rule(policy.policy_rules, card.kind, :settle) ->
        {:settled,
         %LedgerEvent{
           type: "policy.settled",
           ts: ts,
           concern: card.concern,
           card_id: card.id,
           payload: %{rule_id: settle_rule.id, reason: settle_rule.reason}
         }}

      card.kind in policy.forbidden_kinds or
          not is_nil(find_rule(policy.policy_rules, card.kind, :refuse)) ->
        {:refused,
         %LedgerEvent{
           type: "card.refused",
           ts: ts,
           concern: card.concern,
           card_id: card.id,
           payload: %{kind: card.kind, reason: "forbidden_kind"}
         }}

      true ->
        case deck_validate([card], %{policy: policy}) do
          :ok ->
            {:admit, card,
             %LedgerEvent{
               type: "card.sent",
               ts: ts,
               concern: card.concern,
               card_id: card.id,
               payload: %{kind: card.kind}
             }}

          {:error, [%{missing: missing}]} ->
            {:invalid, missing}
        end
    end
  end

  defp find_rule(rules, kind, action) do
    Enum.find(rules, fn %PolicyRule{kind: k, action: a} -> k == kind and a == action end)
  end

  @doc """
  Rule 4: Outbound posts require a `draft-yes` card with an explicit recorded
  `card.answered` event with `answer: "y"` in the append-only ledger.
  """
  @spec can_post_outbound?(String.t(), [LedgerEvent.t()]) :: boolean()
  def can_post_outbound?(card_id, ledger) when is_binary(card_id) and is_list(ledger) do
    Enum.any?(ledger, fn %LedgerEvent{type: type, card_id: cid, payload: payload} ->
      type == "card.answered" and cid == card_id and Map.get(payload, :answer) == "y" and
        Map.get(payload, :intent) == "draft-yes"
    end)
  end

  # ---------------------------------------------------------------------------
  # 5. Two-Channel Deck State, Swipe, Reweight, Answer, Subject Removal
  # ---------------------------------------------------------------------------

  @doc """
  Admits a card into `DeckState` after evaluating policy rules, appending the
  corresponding ledger event (`card.sent`, `policy.settled`, or `card.refused`).
  """
  @spec admit_card(DeckState.t(), Card.t(), String.t()) ::
          {:ok, DeckState.t(), LedgerEvent.t()}
          | {:settled, DeckState.t(), LedgerEvent.t()}
          | {:refused, DeckState.t(), LedgerEvent.t()}
          | {:error, [String.t()]}
  def admit_card(%DeckState{} = state, %Card{} = card, ts) do
    case evaluate_intake(card, state.policy, ts) do
      {:admit, valid_card, event} ->
        cards = Map.put(state.cards, valid_card.id, valid_card)

        my_order =
          if valid_card.id in state.my_order,
            do: state.my_order,
            else: state.my_order ++ [valid_card.id]

        next = %{state | cards: cards, my_order: my_order, ledger: state.ledger ++ [event]}
        {:ok, recompute_recommended(next), event}

      {:settled, event} ->
        {:settled, %{state | ledger: state.ledger ++ [event]}, event}

      {:refused, event} ->
        {:refused, %{state | ledger: state.ledger ++ [event]}, event}

      {:invalid, missing} ->
        {:error, missing}
    end
  end

  @doc """
  Non-destructively toggles between `:my_order` and `:recommended`.
  Never mutates `my_order`.
  """
  @spec toggle_channel(DeckState.t()) :: DeckState.t()
  def toggle_channel(%DeckState{active_channel: :my_order} = state),
    do: %{state | active_channel: :recommended}

  def toggle_channel(%DeckState{active_channel: :recommended} = state),
    do: %{state | active_channel: :my_order}

  @doc """
  Swipe-left on `my_order`: moves the top card back by one step.
  """
  @spec swipe_left(DeckState.t()) :: DeckState.t()
  def swipe_left(%DeckState{my_order: [first, second | rest]} = state) do
    %{state | my_order: [second, first | rest]}
  end

  def swipe_left(%DeckState{} = state), do: state

  @doc """
  Live re-weighting: immediately reorders `recommended`, never reorders `my_order`,
  and marks the affected card with `changed: true`.
  """
  @spec reweight_card(DeckState.t(), String.t(), integer()) :: DeckState.t()
  def reweight_card(%DeckState{} = state, card_id, new_weight) when is_integer(new_weight) do
    case Map.fetch(state.cards, card_id) do
      {:ok, card} ->
        updated = %{card | weight: new_weight, changed: true}
        %{state | cards: Map.put(state.cards, card_id, updated)} |> recompute_recommended()

      :error ->
        state
    end
  end

  @doc """
  Removes an externally closed subject cleanly from both channels.
  """
  @spec remove_closed_subject(DeckState.t(), String.t()) :: DeckState.t()
  def remove_closed_subject(%DeckState{} = state, card_id) do
    cards =
      case Map.fetch(state.cards, card_id) do
        {:ok, card} -> Map.put(state.cards, card_id, %{card | status: :closed})
        :error -> state.cards
      end

    %{
      state
      | cards: cards,
        my_order: List.delete(state.my_order, card_id),
        recommended: List.delete(state.recommended, card_id)
    }
  end

  @doc """
  Answers a card: builds the `card.answered` ledger event, appends it to the
  append-only ledger, marks the card answered, removes it from both channels,
  and increments actuals for the card's concern.
  """
  @spec answer_card(DeckState.t(), String.t(), String.t(), String.t(), keyword()) ::
          {:ok, DeckState.t(), LedgerEvent.t()} | {:error, :not_found}
  def answer_card(%DeckState{} = state, card_id, answer, ts, opts \\ []) do
    case Map.fetch(state.cards, card_id) do
      {:ok, %Card{} = card} ->
        intent = Keyword.get(opts, :intent, card.kind)
        minutes = Keyword.get(opts, :minutes, 1)

        event = %LedgerEvent{
          type: "card.answered",
          ts: ts,
          concern: card.concern,
          card_id: card.id,
          payload: %{answer: answer, intent: intent}
        }

        updated_card = %{card | status: :answered}
        next_budget = record_actual(state.budget, card.concern, minutes)

        next_state = %{
          state
          | cards: Map.put(state.cards, card_id, updated_card),
            my_order: List.delete(state.my_order, card_id),
            recommended: List.delete(state.recommended, card_id),
            budget: next_budget,
            ledger: state.ledger ++ [event]
        }

        {:ok, next_state, event}

      :error ->
        {:error, :not_found}
    end
  end

  @doc """
  Recomputes `recommended` ordered by active attention-budget slot concern first,
  then by card weight descending, then by card id ascending for determinism.
  """
  @spec recompute_recommended(DeckState.t()) :: DeckState.t()
  def recompute_recommended(%DeckState{} = state) do
    active_concern = state.budget.active_concern

    ordered =
      state.cards
      |> Map.values()
      |> Enum.filter(&(&1.status == :open and not &1.draft))
      |> Enum.sort_by(fn card ->
        concern_rank = if card.concern == active_concern, do: 0, else: 1
        {concern_rank, -card.weight, card.id}
      end)
      |> Enum.map(& &1.id)

    %{state | recommended: ordered}
  end

  # ---------------------------------------------------------------------------
  # 6. Attention Budget Rotation, Deficits, Interrupt Borrows, Reconciliation
  # ---------------------------------------------------------------------------

  @doc "Sets attention budget targets and appends `budget.set`."
  @spec set_budget(DeckState.t(), %{optional(String.t()) => non_neg_integer()}, String.t()) ::
          {DeckState.t(), LedgerEvent.t()}
  def set_budget(%DeckState{} = state, targets, ts) when is_map(targets) do
    event = %LedgerEvent{
      type: "budget.set",
      ts: ts,
      payload: %{targets: targets}
    }

    budget = %{
      state.budget
      | targets: targets,
        rotation_order: Map.keys(targets) |> Enum.sort()
    }

    next = %{state | budget: budget, ledger: state.ledger ++ [event]}
    {recompute_recommended(next), event}
  end

  @doc "Starts an active concern slot and appends `slot.start`."
  @spec start_slot(DeckState.t(), String.t(), String.t()) :: {DeckState.t(), LedgerEvent.t()}
  def start_slot(%DeckState{} = state, concern, ts) do
    event = %LedgerEvent{
      type: "slot.start",
      ts: ts,
      concern: concern,
      payload: %{duration_minutes: state.budget.slot_duration_minutes}
    }

    budget = %{
      state.budget
      | active_concern: concern,
        remaining_minutes: state.budget.slot_duration_minutes
    }

    next = %{state | budget: budget, ledger: state.ledger ++ [event]}
    {recompute_recommended(next), event}
  end

  @doc "Computes non-negative deficit (`max(0, target - actual)`) for a concern."
  @spec deficit(AttentionBudget.t(), String.t()) :: non_neg_integer()
  def deficit(%AttentionBudget{} = budget, concern) do
    target = Map.get(budget.targets, concern, 0)
    actual = Map.get(budget.actuals, concern, 0)
    carried = Map.get(budget.deficits, concern, 0)
    max(0, target - actual) + carried
  end

  @doc "Debits a named concern for an interrupt borrow."
  @spec interrupt_borrow(DeckState.t(), String.t(), pos_integer(), String.t()) ::
          {DeckState.t(), LedgerEvent.t()}
  def interrupt_borrow(%DeckState{} = state, concern, minutes, ts) when minutes > 0 do
    event = %LedgerEvent{
      type: "slot.end",
      ts: ts,
      concern: concern,
      payload: %{interrupt_borrow_minutes: minutes}
    }

    deficits = Map.update(state.budget.deficits, concern, minutes, &(&1 + minutes))
    budget = %{state.budget | deficits: deficits}
    {%{state | budget: budget, ledger: state.ledger ++ [event]}, event}
  end

  @doc "Proposes period reconciliation for a concern's deficit."
  @spec propose_reconcile(DeckState.t(), String.t(), :repay | :forgive, String.t()) ::
          {DeckState.t(), LedgerEvent.t()}
  def propose_reconcile(%DeckState{} = state, concern, decision, ts)
      when decision in [:repay, :forgive] do
    amount = deficit(state.budget, concern)

    event = %LedgerEvent{
      type: "reconcile.proposed",
      ts: ts,
      concern: concern,
      payload: %{decision: decision, deficit_minutes: amount}
    }

    {%{state | ledger: state.ledger ++ [event]}, event}
  end

  @doc "Applies an explicit period reconciliation decision (`:repay` or `:forgive`)."
  @spec apply_reconcile(DeckState.t(), String.t(), :repay | :forgive, String.t()) ::
          {DeckState.t(), LedgerEvent.t()}
  def apply_reconcile(%DeckState{} = state, concern, decision, ts)
      when decision in [:repay, :forgive] do
    amount = deficit(state.budget, concern)

    event = %LedgerEvent{
      type: "reconcile.applied",
      ts: ts,
      concern: concern,
      payload: %{decision: decision, deficit_minutes: amount}
    }

    next_budget =
      case decision do
        :forgive ->
          %{
            state.budget
            | deficits: Map.put(state.budget.deficits, concern, 0),
              actuals:
                Map.put(state.budget.actuals, concern, Map.get(state.budget.targets, concern, 0))
          }

        :repay ->
          %{state.budget | deficits: Map.put(state.budget.deficits, concern, amount)}
      end

    {%{state | budget: next_budget, ledger: state.ledger ++ [event]}, event}
  end

  defp record_actual(%AttentionBudget{} = budget, concern, minutes) do
    %{budget | actuals: Map.update(budget.actuals, concern, minutes, &(&1 + minutes))}
  end
end
