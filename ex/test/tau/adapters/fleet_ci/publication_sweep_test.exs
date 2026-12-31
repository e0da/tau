defmodule Tau.Adapters.FleetCi.PublicationSweepTest do
  use ExUnit.Case, async: true
  @moduletag capture_log: true

  alias Tau.Adapters.FleetCi.PublicationSweep
  alias Tau.Composition.FleetCi

  test "the production child spec requires a canonical repository scope" do
    broker = fn _, _ -> flunk("a child spec cannot mint a token") end

    for invalid <- [nil, "", "private-app", "Acme/private-app"] do
      assert_raise ArgumentError, ~r/canonical repository/, fn ->
        FleetCi.publication_child_spec(self(), invalid, %{}, broker)
      end
    end

    assert %{id: {PublicationSweep, "acme/private-app"}} =
             FleetCi.publication_child_spec(self(), "acme/private-app", %{}, broker)
  end

  test "continues past an uncertain intent and starts a fresh sweep at the end" do
    owner = self()

    read_page = fn cursor ->
      send(owner, {:read, cursor})

      case cursor do
        nil ->
          {:ok, %{next_after: "first", results: [{"first", {:error, :check_run_unconfirmed}}]}}

        "first" ->
          {:ok, %{next_after: "second", results: [{"second", {:ok, %{status: "published"}}}]}}

        "second" ->
          {:ok, %{next_after: nil, results: []}}
      end
    end

    start_supervised!({PublicationSweep, read_page: read_page, interval_ms: 5})

    assert_receive {:read, nil}
    assert_receive {:read, "first"}
    assert_receive {:read, "second"}
    assert_receive {:read, nil}
  end

  test "starts from the first open intent after a continuation fails" do
    owner = self()

    read_page = fn cursor ->
      send(owner, {:read, cursor})

      case cursor do
        nil -> {:ok, %{next_after: "first", results: [{"first", {:ok, %{status: "published"}}}]}}
        "first" -> {:error, :invalid_publish_cursor}
      end
    end

    start_supervised!({PublicationSweep, read_page: read_page, interval_ms: 5})

    assert_receive {:read, nil}
    assert_receive {:read, "first"}
    assert_receive {:read, nil}
  end

  test "a restarted process discards its continuation" do
    owner = self()
    attempts = :atomics.new(1, [])

    read_page = fn cursor ->
      send(owner, {:read, cursor, self()})

      case cursor do
        nil ->
          {:ok, %{next_after: "first", results: [{"first", {:error, :check_run_unconfirmed}}]}}

        "first" ->
          if :atomics.add_get(attempts, 1, 1) == 1, do: exit(:interrupted)
          {:ok, %{next_after: nil, results: []}}
      end
    end

    worker = start_supervised!({PublicationSweep, read_page: read_page, interval_ms: 5})

    assert_receive {:read, nil, ^worker}, 1_000
    assert_receive {:read, "first", ^worker}, 1_000
    assert_receive {:read, nil, successor}, 1_000
    refute successor == worker
  end
end
