defmodule Tau.Entrypoints.DashboardWebTest do
  use ExUnit.Case, async: false

  import Phoenix.ConnTest
  import Phoenix.LiveViewTest
  import Plug.Conn

  alias Tau.Adapters.Dashboard.LedgerJsonl
  alias Tau.Composition.Dashboard
  alias Tau.Contracts.Dashboard.{Card, DeckState, PolicyConfig, PolicyRule, ViewDef}
  alias Tau.Domain.Dashboard, as: Domain
  alias Tau.Entrypoints.DashboardWeb.Endpoint

  @endpoint Endpoint
  @ts "2026-12-18T20:00:00Z"

  setup do
    Application.put_env(:tau, Endpoint,
      secret_key_base: String.duplicate("a", 64),
      live_view: [signing_salt: "tau_test_salt"],
      render_errors: [formats: [json: Phoenix.Controller]],
      server: false
    )

    pubsub = :"tau_dashboard_pubsub_#{System.unique_integer([:positive])}"
    server = :"tau_dashboard_server_#{System.unique_integer([:positive])}"

    ledger_path =
      Path.join(System.tmp_dir!(), "tau_lv_#{System.unique_integer([:positive])}.jsonl")

    start_supervised!({Phoenix.PubSub, name: pubsub})
    start_supervised!(Endpoint)

    state = %DeckState{
      policy: %PolicyConfig{
        forbidden_kinds: ["noisy_bot"],
        policy_rules: [%PolicyRule{id: "auto", kind: "auto_ack", action: :settle, reason: "auto"}]
      }
    }

    {state, _} = Domain.set_budget(state, %{"review" => 30, "ops" => 20}, @ts)
    {state, _} = Domain.start_slot(state, "review", @ts)

    c1 = %Card{
      id: "c1",
      kind: "pr_stack",
      concern: "review",
      title: "Stack PR 1",
      url: "https://example.test/pr/1",
      weight: 10,
      review_type: :direct
    }

    c2 = %Card{
      id: "c2",
      kind: "bug",
      concern: "ops",
      title: "Bug 2",
      url: "https://example.test/bug/2",
      weight: 50
    }

    c3 = %Card{
      id: "c3",
      kind: "pr_stack",
      concern: "review",
      title: "Stack PR 3",
      url: "https://example.test/pr/3",
      weight: 30,
      review_type: :team
    }

    {:ok, state, _} = Domain.admit_card(state, c1, @ts)
    {:ok, state, _} = Domain.admit_card(state, c2, @ts)
    {:ok, state, _} = Domain.admit_card(state, c3, @ts)

    start_supervised!(
      {Dashboard, name: server, initial_state: state, ledger_path: ledger_path, pubsub: pubsub}
    )

    Application.put_env(:tau, :dashboard_server, server)
    Application.put_env(:tau, :dashboard_pubsub, pubsub)

    on_exit(fn ->
      File.rm(ledger_path)
      Application.delete_env(:tau, :dashboard_server)
      Application.delete_env(:tau, :dashboard_pubsub)
    end)

    {:ok, server: server, ledger_path: ledger_path}
  end

  test "LiveView renders ARIA landmarks, toggles channels, swipes, answers with ledger append, and handles live updates",
       %{server: server, ledger_path: ledger_path} do
    {:ok, view, html} = live(build_conn(), "/")

    assert html =~ ~s(aria-label="Attention Budget Banner")
    assert html =~ ~s(aria-label="Active Deck Channel")
    assert html =~ ~s(aria-label="Card Detail Panel")
    assert html =~ ~s(aria-label="PR Stacks")
    assert html =~ ~s(aria-label="Reviews Owed")
    assert html =~ ~s(aria-label="Open Bugs")
    assert html =~ "Card 1 of 3 (my_order)"
    assert html =~ "Active Slot: review"

    # Non-destructive channel toggle
    html = view |> element(~s(button[aria-label="Toggle deck channel"])) |> render_click()
    assert html =~ "Card 1 of 3 (recommended)"
    assert html =~ "Stack PR 3"

    # Toggle back to my_order
    html = view |> element(~s(button[aria-label="Toggle deck channel"])) |> render_click()
    assert html =~ "Card 1 of 3 (my_order)"
    assert html =~ "Stack PR 1"

    # Expand card details
    html = view |> element(~s(button[aria-label="Expand card details"])) |> render_click()
    assert html =~ "https://example.test/pr/1"

    # Swipe left defers top card by 1
    html = view |> element(~s(button[aria-label="Swipe left to defer"])) |> render_click()
    assert html =~ "Bug 2"

    # Answer top card ("c2") and verify atomic JSONL ledger append
    html = view |> element(~s(button[aria-label="Swipe right to answer yes"])) |> render_click()
    assert html =~ "Card 1 of 2 (my_order)"
    assert html =~ ~s(aria-label="Activity Ledger")
    assert html =~ "card.answered"

    # Batch validate deck in LiveView
    html = view |> element(~s(button[aria-label="Validate deck"])) |> render_click()
    assert html =~ ~s(aria-label="Validation Results")
    assert html =~ "v1"
    assert html =~ "v2"
    assert html =~ "v3"

    html = view |> element(~s(button[aria-label="Dismiss validation"])) |> render_click()
    refute html =~ ~s(aria-label="Validation Results")

    assert {:ok, [event]} = LedgerJsonl.read_all(ledger_path)
    assert event.type == "card.answered"
    assert event.card_id == "c2"

    # Live subject removal via PubSub
    Dashboard.remove_closed_subject(server, "c1")
    assert render(view) =~ "Card 1 of 1 (my_order)"

    # View hot-reload via PubSub
    Dashboard.reload_view(server, %ViewDef{id: "hot", title: "Hot Reloaded Deck"})
    assert render(view) =~ ~s(aria-label="Hot Reloaded Deck")
  end

  test "HTTP JSON API supports /api/intents, /api/deck/validate, and /api/cards/:id/answer", %{
    ledger_path: ledger_path
  } do
    # 1. Batch validate
    conn =
      build_conn()
      |> put_req_header("content-type", "application/json")
      |> post("/api/deck/validate", %{
        "cards" => [
          %{"id" => "v1", "kind" => "review", "title" => "", "url" => nil},
          %{"id" => "v2", "kind" => "review", "title" => "OK", "url" => "https://example.test/v2"}
        ]
      })

    assert conn.status == 422
    body = Jason.decode!(conn.resp_body)
    assert body["valid"] == false
    assert length(body["errors"]) == 1

    # 2. Admit intent (valid, settled, refused)
    conn =
      build_conn()
      |> put_req_header("content-type", "application/json")
      |> post("/api/intents", %{
        "id" => "api-1",
        "kind" => "review",
        "concern" => "review",
        "title" => "API Card",
        "url" => "https://example.test/api/1"
      })

    assert conn.status == 201

    conn_refused =
      build_conn()
      |> put_req_header("content-type", "application/json")
      |> post("/api/intents", %{
        "id" => "api-bot",
        "kind" => "noisy_bot",
        "title" => "Bot",
        "url" => "https://example.test/bot"
      })

    assert conn_refused.status == 403

    # 3. Answer card
    conn_ans =
      build_conn()
      |> put_req_header("content-type", "application/json")
      |> post("/api/cards/api-1/answer", %{"answer" => "y", "intent" => "draft-yes"})

    assert conn_ans.status == 200
    assert {:ok, events} = LedgerJsonl.read_all(ledger_path)
    assert Enum.any?(events, &(&1.type == "card.answered" and &1.card_id == "api-1"))
  end
end
