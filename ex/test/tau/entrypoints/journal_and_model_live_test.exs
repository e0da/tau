defmodule Tau.Entrypoints.JournalAndModelLiveTest do
  use ExUnit.Case, async: false

  import Phoenix.ConnTest
  import Phoenix.LiveViewTest

  alias Tau.Entrypoints.DashboardWeb.Endpoint

  @endpoint Endpoint

  setup do
    Application.put_env(:tau, Endpoint,
      secret_key_base: String.duplicate("a", 64),
      live_view: [signing_salt: "tau_test_salt"],
      render_errors: [formats: [json: Phoenix.Controller]],
      server: false
    )

    pubsub = :"tau_journal_pubsub_#{System.unique_integer([:positive])}"
    start_supervised!({Phoenix.PubSub, name: pubsub})
    start_supervised!(Endpoint)

    Application.put_env(:tau, :journal_pubsub, pubsub)

    on_exit(fn ->
      Application.delete_env(:tau, :journal_pubsub)
      Application.delete_env(:tau, :journal_query_fn)
      Application.delete_env(:tau, :system_model_loader)
    end)

    {:ok, pubsub: pubsub}
  end

  test "/journal renders records, filters by kind/subject_id/since_seq/search, inspects detail, and updates live via journal:outbox",
       %{pubsub: pubsub} do
    agent =
      start_supervised!(
        {Agent,
         fn ->
           [
             %{
               "journal_seq" => 1,
               "record_id" => "rec-1",
               "observed_at" => "2026-12-20T10:00:00Z",
               "subject" => %{
                 "kind" => "pr.snapshot",
                 "external_id" => "pr:101",
                 "visibility" => "public"
               },
               "payload" => %{"sha" => "abc111"}
             },
             %{
               "journal_seq" => 2,
               "record_id" => "rec-2",
               "observed_at" => "2026-12-20T10:05:00Z",
               "subject" => %{
                 "kind" => "ci.verdict",
                 "external_id" => "pr:202",
                 "visibility" => "public"
               },
               "payload" => %{"verdict" => "pass"}
             }
           ]
         end}
      )

    Application.put_env(:tau, :journal_query_fn, fn _allowed, filters ->
      agent
      |> Agent.get(& &1)
      |> Enum.filter(fn rec ->
        kind_ok = is_nil(filters[:kind]) or rec["subject"]["kind"] == filters[:kind]

        subj_ok =
          is_nil(filters[:subject_id]) or rec["subject"]["external_id"] == filters[:subject_id]

        seq_ok = is_nil(filters[:since_seq]) or rec["journal_seq"] > filters[:since_seq]
        kind_ok and subj_ok and seq_ok
      end)
    end)

    {:ok, view, html} = live(build_conn(), "/journal")

    assert html =~ ~s(aria-label="Durable Journal")
    assert html =~ ~s(aria-label="Primary Navigation")
    assert html =~ "pr.snapshot"
    assert html =~ "ci.verdict"
    assert html =~ "pr:101"
    assert html =~ "2026-12-20T10:00:00Z"
    assert html =~ "abc111"

    # Filter by kind
    html =
      view
      |> form(~s(form[aria-label="Journal Filter Form"]), %{
        "kind" => "ci.verdict",
        "subject_id" => "",
        "since_seq" => "",
        "search" => ""
      })
      |> render_change()

    assert html =~ "ci.verdict"
    refute html =~ "pr:101"

    # Clear filters
    html = view |> element(~s(button[aria-label="Clear journal filters"])) |> render_click()
    assert html =~ "pr:101"
    assert html =~ "pr:202"

    # Inspect second record
    html = view |> element(~s(button[aria-label="Inspect record rec-2"])) |> render_click()
    assert html =~ "rec-2"
    assert html =~ "pass"

    # Simulate live outbox relay broadcast on "journal:outbox"
    Agent.update(agent, fn recs ->
      recs ++
        [
          %{
            "journal_seq" => 3,
            "record_id" => "rec-3",
            "observed_at" => "2026-12-20T10:10:00Z",
            "subject" => %{
              "kind" => "mail.sent",
              "external_id" => "mail:303",
              "visibility" => "public"
            },
            "payload" => %{"to" => "tau-coordinator"}
          }
        ]
    end)

    Phoenix.PubSub.broadcast(pubsub, "journal:outbox", {:journal_outbox_published, 3})
    html = render(view)
    assert html =~ "mail.sent"
    assert html =~ "mail:303"
    assert html =~ "Live Seq: #3"
  end

  test "/model renders whole-system overview with OntoClean badges and GSN claims, and zooms into spine IDs" do
    {:ok, view, html} = live(build_conn(), "/model")

    assert html =~ ~s(aria-label="Whole-System Model Room")
    assert html =~ "Zoom: Whole-System Overview"
    assert html =~ "process.tau_server"
    assert html =~ "store.agent_mail"
    assert html =~ "role: owner"
    assert html =~ "scope: fleet"
    assert html =~ "GSN Claims"
    assert html =~ "req:"
    assert html =~ "obs:"

    # Zoom into store.agent_mail
    html = view |> element(~s(button[aria-label="Zoom into store.agent_mail"])) |> render_click()
    assert html =~ "Zoom: Detail (store.agent_mail)"
    assert html =~ "Linked GSN Claims"
    assert html =~ "Back to Overview"

    # Zoom back out to overview
    html = view |> element(~s(button[aria-label="Zoom out to overview"])) |> render_click()
    assert html =~ "Zoom: Whole-System Overview"
    assert html =~ "process.tau_server"

    # Unknown and non-binary select_node params are ignored cleanly
    html = render_hook(view, "select_node", %{"id" => "bogus.unknown.id"})
    assert html =~ "Zoom: Whole-System Overview"
    refute html =~ "Zoom: Detail (bogus.unknown.id)"

    html = render_hook(view, "select_node", %{"id" => %{"nested" => "bad"}})
    assert html =~ "Zoom: Whole-System Overview"
  end

  test "/model renders graceful degraded state when system model loader fails or returns empty" do
    Application.put_env(:tau, :system_model_loader, fn ->
      {:error, "cue executable not found"}
    end)

    {:ok, _view, html} = live(build_conn(), "/model")
    assert html =~ "System Model Unavailable"
    assert html =~ "cue executable not found"
  end

  test "/journal handles overflowing since_seq, non-scalar filters, malformed select_record, nil subject, and large payloads" do
    huge_text = String.duplicate("x", 10_000)

    Application.put_env(:tau, :journal_query_fn, fn _allowed, filters ->
      # Overflowing since_seq must be dropped before reaching the query adapter
      refute Map.has_key?(filters, :since_seq)

      [
        %{
          "journal_seq" => 10,
          "record_id" => "rec-nil-subj",
          "observed_at" => "2026-12-20T12:00:00Z",
          "subject" => nil,
          "payload" => %{"blob" => huge_text}
        }
      ]
    end)

    {:ok, view, html} = live(build_conn(), "/journal")
    assert html =~ "rec-nil-subj"
    assert html =~ "unassigned"
    assert html =~ "... (truncated)"

    # Overflowing since_seq + map/list filter params must not crash
    html =
      render_hook(view, "filter", %{
        "kind" => %{"bad" => "map"},
        "subject_id" => ["bad", "list"],
        "since_seq" => "99999999999999999999",
        "search" => ""
      })

    assert html =~ "rec-nil-subj"

    # Malformed select_record params must not crash
    html = render_hook(view, "select_record", %{"id" => ["not", "a", "binary"]})
    assert html =~ "rec-nil-subj"
  end

  test "/journal renders degraded alert banner when query raises a database error" do
    Application.put_env(:tau, :journal_query_fn, fn _allowed, _filters ->
      raise RuntimeError, "database connection refused"
    end)

    {:ok, _view, html} = live(build_conn(), "/journal")
    assert html =~ "Journal Query Error"
    assert html =~ "database connection refused"
  end
end
