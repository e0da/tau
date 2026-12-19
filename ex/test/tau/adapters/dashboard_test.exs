defmodule Tau.Adapters.DashboardTest do
  use ExUnit.Case, async: true

  alias Tau.Adapters.Dashboard.{GenericForge, LedgerJsonl, ViewFs}
  alias Tau.Contracts.Dashboard.{BugTicket, LedgerEvent, PullRequest, ViewDef}

  test "LedgerJsonl appends and reads dotted ledger events" do
    path = Path.join(System.tmp_dir!(), "tau_ledger_#{System.unique_integer([:positive])}.jsonl")
    on_exit(fn -> File.rm(path) end)

    assert {:ok, []} = LedgerJsonl.read_all(path)

    ev = %LedgerEvent{
      type: "card.answered",
      ts: "2026-12-18T20:00:00Z",
      concern: "review",
      card_id: "c1",
      payload: %{answer: "y", nested: [%{k: :v}]}
    }

    assert :ok = LedgerJsonl.append(path, ev)
    assert {:ok, [read_ev]} = LedgerJsonl.read_all(path)
    assert read_ev.type == "card.answered"
    assert read_ev.card_id == "c1"
    assert read_ev.payload["answer"] == "y"
  end

  test "ViewFs saves and loads ViewDef JSON files" do
    dir = Path.join(System.tmp_dir!(), "tau_views_#{System.unique_integer([:positive])}")
    on_exit(fn -> File.rm_rf(dir) end)

    assert {:ok, []} = ViewFs.load_views(dir)

    view = %ViewDef{
      id: "triage",
      title: "Triage",
      default_channel: :recommended,
      fold_linked_entities: false,
      concerns: ["review", "ops"],
      max_above_fold: 3
    }

    assert :ok = ViewFs.save_view(dir, view)
    assert {:ok, [loaded]} = ViewFs.load_views(dir)
    assert loaded == view
  end

  test "GenericForge resolves pull requests, tickets, and entities" do
    pr = %PullRequest{
      id: "pr-1",
      branch: "a",
      base_branch: "main",
      title: "PR 1",
      url: "https://example.test/pr/1"
    }

    bug = %BugTicket{id: "bug-1", title: "Bug 1", url: "https://example.test/bug/1"}
    source = %{prs: [pr], tickets: [bug], entities: %{{:pr, "pr-1"} => %{id: "pr-1"}}}

    assert {:ok, [^pr]} = GenericForge.fetch_pull_requests(source)
    assert {:ok, [^bug]} = GenericForge.fetch_tickets(source)
    assert {:ok, ^bug} = GenericForge.fetch_ticket(source, "bug-1")
    assert {:error, :not_found} = GenericForge.fetch_ticket(source, "missing")
    assert {:ok, %{id: "pr-1"}} = GenericForge.fetch_entity(source, :pr, "pr-1")
    assert {:error, :not_found} = GenericForge.fetch_entity(source, :pr, "missing")
    assert {:ok, []} = GenericForge.fetch_pull_requests(%{})
    assert {:ok, []} = GenericForge.fetch_tickets(%{})
    assert {:error, :not_found} = GenericForge.fetch_ticket(%{}, "bug-1")
    assert {:error, :not_found} = GenericForge.fetch_entity(%{}, :pr, "pr-1")
  end
end
