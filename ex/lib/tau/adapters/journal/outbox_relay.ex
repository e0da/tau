defmodule Tau.Adapters.Journal.OutboxRelay do
  @moduledoc """
  Supervised GenServer that relays `:pending` journal outbox entries via
  `Postgrex.Notifications` (`LISTEN tau_journal_outbox`) plus a periodic sweep.

  Implements two-phase at-least-once delivery: `publish_fn.(seq)` must return `:ok`
  before `Postgres.mark_outbox_published/2` is called; failures leave the row `:pending`
  for retry on the next sweep or notification.
  """

  use GenServer

  alias Tau.Adapters.Journal.Postgres
  alias Tau.Domain.GithubEvent

  @doc "Builds the Journal outbox publisher for the supervised PubSub instance."
  def publisher(conn, pubsub) do
    fn seq ->
      case Postgres.outbox_record(conn, seq) do
        %{"subject" => %{"kind" => "github_event"}} = record ->
          publish_github(pubsub, record)

        _ ->
          Phoenix.PubSub.broadcast(pubsub, "journal:outbox", {:journal_outbox_published, seq})
      end
    end
  end

  defp publish_github(
         pubsub,
         %{
           "subject" => %{"repo" => repo, "visibility" => visibility},
           "payload" => %{"event_type" => type, "trust_boundary" => boundary, "body" => body}
         } = record
       )
       when is_binary(repo) and is_binary(type) and is_binary(boundary) and boundary != "" and
              is_binary(visibility) and is_map(body) do
    topic = GithubEvent.scoped_topic(visibility, boundary, repo, type)
    Phoenix.PubSub.broadcast(pubsub, topic, {:github_event, GithubEvent.wake(type, body), record})
  end

  defp publish_github(_, _), do: {:error, :invalid_github_event}

  @default_sweep_ms 5_000

  @type publish_fn :: (pos_integer() -> :ok | {:error, term()})

  @spec start_link(keyword()) :: GenServer.on_start()
  def start_link(opts) do
    {name, opts} = Keyword.pop(opts, :name)
    GenServer.start_link(__MODULE__, opts, name: name)
  end

  @doc """
  Triggers an immediate synchronous outbox sweep and returns the list of published sequences.
  """
  @spec sweep(GenServer.server()) :: [pos_integer()]
  def sweep(server) do
    GenServer.call(server, :sweep)
  end

  @impl true
  def init(opts) do
    conn = Keyword.fetch!(opts, :conn)
    publish_fn = Keyword.fetch!(opts, :publish_fn)
    notifications_conn = Keyword.get(opts, :notifications_conn)
    sweep_interval_ms = Keyword.get(opts, :sweep_interval_ms, @default_sweep_ms)

    if notifications_conn do
      Postgrex.Notifications.listen!(notifications_conn, "tau_journal_outbox")
    end

    schedule_sweep(sweep_interval_ms)

    {:ok,
     %{
       conn: conn,
       publish_fn: publish_fn,
       sweep_interval_ms: sweep_interval_ms
     }}
  end

  @impl true
  def handle_call(:sweep, _from, state) do
    published = drain_pending(state.conn, state.publish_fn)
    {:reply, published, state}
  end

  @impl true
  def handle_info(:sweep, state) do
    drain_pending(state.conn, state.publish_fn)
    schedule_sweep(state.sweep_interval_ms)
    {:noreply, state}
  end

  def handle_info({:notification, _pid, _ref, "tau_journal_outbox", _payload}, state) do
    drain_pending(state.conn, state.publish_fn)
    {:noreply, state}
  end

  defp drain_pending(conn, publish_fn) do
    conn
    |> Postgres.pending_outbox()
    |> Enum.reduce([], fn seq, acc ->
      case publish_fn.(seq) do
        :ok ->
          :ok = Postgres.mark_outbox_published(conn, seq)
          acc ++ [seq]

        {:error, _reason} ->
          acc
      end
    end)
  end

  defp schedule_sweep(interval_ms) when is_integer(interval_ms) and interval_ms > 0 do
    Process.send_after(self(), :sweep, interval_ms)
  end
end
