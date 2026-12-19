# Starts the Tau Live Dashboard demo on http://localhost:4000 (or TAU_DASHBOARD_PORT).
# Seeds from py/tests/fixtures/deck/{deck,ledger}.jsonl copied into a temporary working directory.

alias Tau.Composition.Dashboard
alias Tau.Contracts.Dashboard.{AttentionBudget, Card, DeckState, LedgerEvent, ViewDef}
alias Tau.Domain.Dashboard, as: Domain
alias Tau.Entrypoints.DashboardWeb.Endpoint

port =
  case System.get_env("TAU_DASHBOARD_PORT") do
    nil -> 4000
    "" -> 4000
    raw -> String.to_integer(raw)
  end

repo_root = Path.expand("../../..", __DIR__)
fixture_dir = Path.join(repo_root, "py/tests/fixtures/deck")
tmp_dir = Path.join(System.tmp_dir!(), "tau_dashboard_demo_#{System.unique_integer([:positive])}")
File.mkdir_p!(tmp_dir)

tmp_deck_path = Path.join(tmp_dir, "deck.jsonl")
tmp_ledger_path = Path.join(tmp_dir, "ledger.jsonl")

File.cp!(Path.join(fixture_dir, "deck.jsonl"), tmp_deck_path)
File.cp!(Path.join(fixture_dir, "ledger.jsonl"), tmp_ledger_path)

weights_by_id = %{
  "c1" => 25,
  "c2" => 15,
  "c3" => 55,
  "c4" => 40,
  "c5" => 20,
  "c6" => 35
}

kind_map = %{
  "merge" => "pr_stack",
  "stack" => "pr_stack",
  "draft-yes" => "bug"
}

review_type_by_id = %{
  "c1" => :direct,
  "c2" => :team,
  "c4" => :direct
}

cards =
  tmp_deck_path
  |> File.read!()
  |> String.split("\n", trim: true)
  |> Enum.map(fn line ->
    row = Jason.decode!(line)
    id = row["id"]
    links = Map.get(row, "links", [])
    default_url = "https://example.invalid/cards/#{id}"

    %Card{
      id: id,
      kind: Map.get(kind_map, row["kind"], row["kind"]),
      concern: row["concern"],
      title: row["ask"],
      url: List.first(links) || default_url,
      weight: Map.get(weights_by_id, id, 10),
      status: :open,
      draft: row["state"] == "preparing",
      links: links,
      review_type: Map.get(review_type_by_id, id),
      metadata: %{
        "raw_kind" => row["kind"],
        "state" => row["state"],
        "blocked_on" => row["blocked_on"],
        "outbound" => Map.get(row, "outbound", false)
      }
    }
  end)

seed_ledger =
  tmp_ledger_path
  |> File.read!()
  |> String.split("\n", trim: true)
  |> Enum.map(fn line ->
    row = Jason.decode!(line)

    %LedgerEvent{
      type: row["type"],
      ts: row["at"],
      concern: row["concern"],
      card_id: row["card_id"],
      payload: Map.drop(row, ["type", "at", "concern", "card_id"])
    }
  end)

active_concern =
  seed_ledger
  |> Enum.reverse()
  |> Enum.find_value("core", fn ev -> if ev.type == "slot.start", do: ev.concern end)

initial_state = %DeckState{
  budget: %AttentionBudget{
    slot_duration_minutes: 25,
    targets: %{
      "core" => 40,
      "prod-bugs" => 30,
      "ui-testing" => 25,
      "overlay-a" => 15,
      "accounting" => 15
    },
    actuals: %{"core" => 5},
    deficits: %{
      "core" => 35,
      "prod-bugs" => 30,
      "ui-testing" => 25,
      "overlay-a" => 15,
      "accounting" => 15
    },
    rotation_order: ["core", "prod-bugs", "ui-testing", "overlay-a", "accounting"],
    active_concern: active_concern,
    remaining_minutes: 20
  },
  ledger: seed_ledger,
  view: %ViewDef{id: "demo", title: "Tau Live Dashboard — Attention Deck", max_above_fold: 3}
}

ts = "2026-12-19T02:05:00Z"

seeded_state =
  Enum.reduce(cards, initial_state, fn card, acc ->
    {:ok, next_acc, _ev} = Domain.admit_card(acc, card, ts)
    next_acc
  end)

# Keep only the clean seed ledger events so the initial Activity / Ledger panel reflects ledger.jsonl.
seeded_state = %{seeded_state | ledger: seed_ledger}

Application.put_env(:tau, Endpoint,
  adapter: Bandit.PhoenixAdapter,
  http: [ip: {127, 0, 0, 1}, port: port],
  url: [host: "localhost", port: port],
  secret_key_base: String.duplicate("tau_demo_secret_key_base_", 4),
  live_view: [signing_salt: "tau_demo_lv_salt"],
  check_origin: false,
  server: true,
  render_errors: [formats: [json: Phoenix.Controller]]
)

{:ok, _} =
  Supervisor.start_link(
    [
      {Phoenix.PubSub, name: Tau.DemoPubSub},
      {Dashboard,
       name: Tau.DemoDashboard,
       initial_state: seeded_state,
       ledger_path: tmp_ledger_path,
       pubsub: Tau.DemoPubSub},
      Endpoint
    ],
    strategy: :one_for_one,
    name: Tau.DemoSupervisor
  )

Application.put_env(:tau, :dashboard_server, Tau.DemoDashboard)
Application.put_env(:tau, :dashboard_pubsub, Tau.DemoPubSub)

IO.puts("Tau Live Dashboard demo running at http://localhost:#{port}")
IO.puts("Seeded #{length(cards)} cards into temp dir: #{tmp_dir}")
Process.sleep(:infinity)
