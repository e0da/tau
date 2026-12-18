defmodule Tau.Domain.DashboardViewTest do
  use ExUnit.Case, async: true

  alias Tau.Domain.DashboardView

  @fixtures_dir Path.expand("../../../../schemas/conformance/dashboard-state", __DIR__)

  defp load_fixture(name) do
    @fixtures_dir |> Path.join(name) |> File.read!() |> JSON.decode!()
  end

  test "query_records/3 filters by kind, exact where, _contains, and sorts" do
    decision = load_fixture("decision-valid.json")
    pr = load_fixture("pr-valid.json")

    pr_review =
      put_in(pr, ["data", "review_owed_by"], ["maintainer"])
      |> Map.put("key", "pr/e0da__tau__542")

    bug = load_fixture("bug-valid.json")

    records = [decision, pr, pr_review, bug]

    owed =
      DashboardView.query_records(records, %{
        "kind" => "pr",
        "where" => %{"state" => "open", "review_owed_by_contains" => "maintainer"}
      })

    assert Enum.map(owed, & &1["key"]) == ["pr/e0da__tau__542"]

    bugs =
      DashboardView.query_records(
        records,
        %{"kind" => "bug", "where" => %{"status" => "open"}},
        [%{"field" => "priority", "dir" => "asc"}]
      )

    assert length(bugs) == 1
  end

  test "group_pr_stacks/1 groups by stack_id, sorts bottom-first, and rolls up max weight" do
    pr2 = load_fixture("pr-valid.json")

    pr1 =
      pr2
      |> Map.put("key", "pr/e0da__tau__540")
      |> put_in(["data", "number"], 540)
      |> put_in(["data", "stack_position"], 1)
      |> put_in(["data", "is_merge_point"], false)
      |> put_in(["data", "weight"], 40)

    [stack] = DashboardView.group_pr_stacks([pr2, pr1])
    assert stack.stack_id == "e0da/tau#542"
    assert Enum.map(stack.prs, &get_in(&1, ["data", "number"])) == [540, 541]
    assert stack.max_weight == 80
    assert stack.needs_look == true
    assert get_in(stack.merge_point, ["data", "number"]) == 541
  end

  test "build_catch_up_cards/2 builds banded cards and order_cards/3 preserves non-destructive channels" do
    decision = load_fixture("decision-valid.json")
    pr = load_fixture("pr-valid.json")
    bug = load_fixture("bug-valid.json")

    bands = [
      %{"id" => "decisions", "title" => "Decisions", "query" => %{"kind" => "decision"}},
      %{
        "id" => "prs",
        "title" => "PR Stacks",
        "query" => %{"kind" => "pr"},
        "group_by" => "stack_id"
      },
      %{"id" => "bugs", "title" => "Bugs", "query" => %{"kind" => "bug"}}
    ]

    cards = DashboardView.build_catch_up_cards([decision, pr, bug], bands)

    assert Enum.map(cards, & &1.id) == [
             "decision/dec-001",
             "stack:e0da/tau#542",
             "bug/linear__ENG-101"
           ]

    my_order = ["bug/linear__ENG-101", "decision/dec-001"]
    reordered = DashboardView.order_cards(cards, :my_order, my_order)

    assert Enum.map(reordered, & &1.id) == [
             "bug/linear__ENG-101",
             "decision/dec-001",
             "stack:e0da/tau#542"
           ]

    # Switching back to :recommended leaves original band/weight order intact.
    assert Enum.map(DashboardView.order_cards(cards, :recommended, my_order), & &1.id) == [
             "decision/dec-001",
             "stack:e0da/tau#542",
             "bug/linear__ENG-101"
           ]
  end
end
