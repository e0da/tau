defmodule Tau.Domain.DashboardView do
  @moduledoc """
  Pure query, PR-stack grouping, and catch-up stack ordering logic for Live Dashboard views (`e0da/tau#543`).
  """

  @tier_rank %{"Sign" => 0, "Judge" => 1, "Push" => 2}
  @priority_rank %{"Urgent" => 0, "High" => 1, "Medium" => 2, "Low" => 3, "No priority" => 4}
  @severity_rank %{"critical" => 0, "high" => 1, "medium" => 2, "low" => 3}

  @doc """
  Filters `records` by a declarative view `query` (`kind`, optional `where`) and applies `sort`.
  """
  @spec query_records([map()], map(), [map()]) :: [map()]
  def query_records(records, query, sort \\ []) when is_list(records) and is_map(query) do
    kind = Map.get(query, "kind")
    where = Map.get(query, "where", %{})

    records
    |> Enum.filter(fn rec ->
      rec["kind"] == kind and matches_where?(rec, where)
    end)
    |> sort_records(sort)
  end

  @doc """
  Groups PR records by `stack_id` (falling back to the PR key), sorted bottom-first (`stack_position` asc).
  Each stack summarizes `max_weight`, `weight_reason`, `needs_look`, and `merge_point`.
  """
  @spec group_pr_stacks([map()]) :: [map()]
  def group_pr_stacks(pr_records) when is_list(pr_records) do
    pr_records
    |> Enum.group_by(fn rec ->
      get_in(rec, ["data", "stack_id"]) || rec["key"]
    end)
    |> Enum.map(fn {stack_id, prs} ->
      ordered = Enum.sort_by(prs, fn pr -> get_in(pr, ["data", "stack_position"]) || 0 end)
      top_weighted = Enum.max_by(ordered, fn pr -> get_in(pr, ["data", "weight"]) || 0 end)

      merge_point =
        Enum.find(ordered, fn pr -> get_in(pr, ["data", "is_merge_point"]) == true end)

      %{
        stack_id: stack_id,
        prs: ordered,
        max_weight: get_in(top_weighted, ["data", "weight"]) || 0,
        weight_reason:
          get_in(top_weighted, ["data", "weight_reason"]) ||
            get_in(top_weighted, ["data", "needs_look_reason"]),
        needs_look: Enum.any?(ordered, fn pr -> get_in(pr, ["data", "needs_look"]) == true end),
        merge_point: merge_point
      }
    end)
    |> Enum.sort_by(fn stack -> {-stack.max_weight, stack.stack_id} end)
  end

  @doc """
  Builds ordered catch-up stack cards across declarative `bands`.
  When a band specifies `group_by: "stack_id"` over `pr` records, each stack becomes one card.
  """
  @spec build_catch_up_cards([map()], [map()]) :: [map()]
  def build_catch_up_cards(records, bands) when is_list(records) and is_list(bands) do
    Enum.flat_map(bands, fn band ->
      band_id = Map.get(band, "id", "band")
      band_title = Map.get(band, "title", band_id)
      query = Map.get(band, "query", %{})
      sort = Map.get(band, "sort", [])
      matched = query_records(records, query, sort)

      if Map.get(band, "group_by") == "stack_id" and Map.get(query, "kind") == "pr" do
        matched
        |> group_pr_stacks()
        |> Enum.map(&stack_to_card(&1, band_id, band_title))
      else
        Enum.map(matched, &record_to_card(&1, band_id, band_title))
      end
    end)
  end

  @doc """
  Orders catch-up cards according to the active channel (`:recommended` or `:my_order`).
  Non-destructive: switching channels never mutates the other channel's order.
  """
  @spec order_cards([map()], :recommended | :my_order, [String.t()]) :: [map()]
  def order_cards(cards, :recommended, _custom_order), do: cards

  def order_cards(cards, :my_order, custom_order) do
    by_id = Map.new(cards, fn card -> {card.id, card} end)

    kept =
      Enum.flat_map(custom_order, fn id ->
        if Map.has_key?(by_id, id), do: [by_id[id]], else: []
      end)

    kept_ids = MapSet.new(kept, & &1.id)
    arrivals = Enum.reject(cards, fn card -> MapSet.member?(kept_ids, card.id) end)
    kept ++ arrivals
  end

  defp stack_to_card(stack, band_id, band_title) do
    mp = stack.merge_point

    mp_label =
      if mp, do: "#{get_in(mp, ["data", "repo"])}##{get_in(mp, ["data", "number"])}", else: "None"

    %{
      id: "stack:#{stack.stack_id}",
      kind: "pr_stack",
      band_id: band_id,
      band_title: band_title,
      tier: "Push",
      headline: "PR Stack #{stack.stack_id} (#{length(stack.prs)} PRs)",
      why: stack.weight_reason || "Needs maintainer attention",
      cost: "Stack review",
      weight: stack.max_weight,
      weight_reason: stack.weight_reason,
      rows: [
        %{
          "label" => "Merge point",
          "value" => mp_label,
          "url" => mp && get_in(mp, ["data", "url"])
        }
      ],
      more: [],
      answer_keys: [
        %{"key" => "Enter", "label" => "Open"},
        %{"key" => "ArrowLeft", "label" => "Skip"}
      ]
    }
  end

  defp record_to_card(%{"kind" => "decision", "key" => key, "data" => data}, band_id, band_title) do
    %{
      id: key,
      kind: "decision",
      band_id: band_id,
      band_title: band_title,
      tier: Map.get(data, "tier", "Judge"),
      headline: Map.get(data, "headline", key),
      why: Map.get(data, "why", ""),
      cost: Map.get(data, "cost", ""),
      weight: Map.get(data, "weight", 0),
      weight_reason: Map.get(data, "weight_reason"),
      rows: Map.get(data, "rows", []),
      more: Map.get(data, "more", []),
      answer_keys: Map.get(data, "answer_keys", [])
    }
  end

  defp record_to_card(%{"kind" => "bug", "key" => key, "data" => data}, band_id, band_title) do
    %{
      id: key,
      kind: "bug",
      band_id: band_id,
      band_title: band_title,
      tier: "Judge",
      headline: "#{Map.get(data, "id", key)}: #{Map.get(data, "title", "")}",
      why:
        Map.get(data, "weight_reason") ||
          "Priority: #{Map.get(data, "priority") || Map.get(data, "severity") || "open"}",
      cost: Map.get(data, "tracker", "bug"),
      weight: Map.get(data, "weight", 0),
      weight_reason: Map.get(data, "weight_reason"),
      rows: [
        %{
          "label" => "Tracker",
          "value" => Map.get(data, "tracker", "issue"),
          "url" => Map.get(data, "url")
        },
        %{
          "label" => "Priority",
          "value" => Map.get(data, "priority") || Map.get(data, "severity") || "unknown",
          "url" => nil
        }
      ],
      more: [],
      answer_keys: [
        %{"key" => "ArrowRight", "label" => "Acknowledge"},
        %{"key" => "ArrowLeft", "label" => "Skip"}
      ]
    }
  end

  defp record_to_card(%{"key" => key, "kind" => kind, "data" => data}, band_id, band_title) do
    %{
      id: key,
      kind: kind,
      band_id: band_id,
      band_title: band_title,
      tier: "Push",
      headline: Map.get(data, "title", key),
      why: Map.get(data, "weight_reason") || Map.get(data, "needs_look_reason") || "",
      cost: kind,
      weight: Map.get(data, "weight", 0),
      weight_reason: Map.get(data, "weight_reason"),
      rows: [],
      more: [],
      answer_keys: []
    }
  end

  defp matches_where?(_rec, where) when map_size(where) == 0, do: true

  defp matches_where?(rec, where) do
    Enum.all?(where, fn {field, expected} ->
      if String.ends_with?(field, "_contains") do
        base_field = String.replace_suffix(field, "_contains", "")
        list = field_value(rec, base_field)
        is_list(list) and expected in list
      else
        field_value(rec, field) == expected
      end
    end)
  end

  defp sort_records(records, []), do: records

  defp sort_records(records, sort_specs) do
    Enum.sort(records, fn a, b ->
      compare_by_specs(a, b, sort_specs)
    end)
  end

  defp compare_by_specs(_a, _b, []), do: true

  defp compare_by_specs(a, b, [%{"field" => field, "dir" => dir} | rest]) do
    va = sort_key(field, field_value(a, field))
    vb = sort_key(field, field_value(b, field))

    cond do
      va == vb -> compare_by_specs(a, b, rest)
      dir == "desc" -> va > vb
      true -> va < vb
    end
  end

  defp sort_key("tier", val), do: Map.get(@tier_rank, val, 99)
  defp sort_key("priority", val), do: Map.get(@priority_rank, val, 99)
  defp sort_key("severity", val), do: Map.get(@severity_rank, val, 99)
  defp sort_key(_field, nil), do: 0
  defp sort_key(_field, val), do: val

  defp field_value(rec, field) do
    case Map.fetch(rec["data"] || %{}, field) do
      {:ok, val} -> val
      :error -> Map.get(rec, field)
    end
  end
end
