defmodule Tau.CompositionTest do
  use ExUnit.Case, async: true

  alias Tau.App.Journal, as: AppJournal
  alias Tau.Composition.Journal, as: ComposedJournal

  defmodule FakeStore do
    def migrate!(:fake_conn), do: :ok
    def capture(:fake_conn, record), do: {:ok, :captured, record["journal_seq"]}

    def query(:fake_conn, visibilities, _filters \\ %{}),
      do: [%{"visibilities" => visibilities}]

    def checkpoint(:fake_conn, "public", _allowed), do: 42
    def pending_outbox(:fake_conn), do: [1, 2]
    def mark_outbox_published(:fake_conn, 1), do: :ok
    def pin_verdict(:fake_conn, _id, _vis, _rev, _pins), do: :ok
    def verdicts(:fake_conn, visibilities), do: [%{visibilities: visibilities}]
  end

  defmodule FakeRelay do
    def sweep(:fake_relay), do: [1, 2]
  end

  test "Tau.App.Journal delegates through an injected store and relay without adapter coupling" do
    assert :ok = AppJournal.migrate!(FakeStore, :fake_conn)
    assert {:ok, :captured, 7} = AppJournal.capture(FakeStore, :fake_conn, %{"journal_seq" => 7})
    assert [%{"visibilities" => ["public"]}] = AppJournal.query(FakeStore, :fake_conn, ["public"])
    assert 42 = AppJournal.checkpoint(FakeStore, :fake_conn, "public", ["public"])
    assert [1, 2] = AppJournal.pending_outbox(FakeStore, :fake_conn)
    assert :ok = AppJournal.mark_outbox_published(FakeStore, :fake_conn, 1)
    assert :ok = AppJournal.pin_verdict(FakeStore, :fake_conn, "v1", "public", "rev1", [])
    assert [%{visibilities: ["public"]}] = AppJournal.verdicts(FakeStore, :fake_conn, ["public"])

    assert {FakeRelay, [conn: :fake_conn]} =
             AppJournal.relay_child_spec(FakeRelay, conn: :fake_conn)

    assert [1, 2] = AppJournal.sweep_outbox(FakeRelay, :fake_relay)
  end

  test "Tau.Composition.Journal builds the OutboxRelay child spec" do
    assert {Tau.Adapters.Journal.OutboxRelay, [conn: :fake_conn]} =
             ComposedJournal.relay_child_spec(conn: :fake_conn)
  end
end
