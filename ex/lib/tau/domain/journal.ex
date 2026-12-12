defmodule Tau.Domain.Journal do
  @moduledoc """
  Pure Sans-IO state machine for the `tau` durable journal (`docs/models/journal/journal.qnt`).

  Enforces all five safety invariants:
  1. `inv_idempotent_capture`: unique `{subject, content_hash}` per append-only record.
  2. `inv_checkpoint_monotonic`: checkpoint equals highest committed `journal_seq`.
  3. `inv_outbox_integrity`: atomic `:pending` outbox entry on capture; two-phase
     `send_to_bus/2` + `mark_outbox_published/2` with at-least-once wire delivery and
     idempotent logical effect.
  4. `inv_visibility_isolation`: queries filter strictly by caller-allowed visibilities.
  5. `inv_pinned_verdict_reproducible`: verdicts may only pin existing `{subject, content_hash}`
     records, and historical records are never overwritten.
  """

  alias Tau.Contracts.Journal, as: Contract

  @type outbox_status :: :pending | :published
  @type key :: {map(), String.t()}

  @type t :: %__MODULE__{
          records: [map()],
          keys: MapSet.t(key()),
          record_ids: MapSet.t({String.t(), String.t()}),
          next_seq: pos_integer(),
          checkpoint: non_neg_integer(),
          outbox: %{optional(pos_integer()) => outbox_status()},
          bus_wire_log: [pos_integer()],
          bus_logical: MapSet.t(pos_integer()),
          verdicts: [
            %{
              verdict_id: String.t(),
              validator_revision: String.t(),
              pinned_subjects: [key()]
            }
          ]
        }

  defstruct records: [],
            keys: MapSet.new(),
            record_ids: MapSet.new(),
            next_seq: 1,
            checkpoint: 0,
            outbox: %{},
            bus_wire_log: [],
            bus_logical: MapSet.new(),
            verdicts: []

  @doc """
  Creates an empty journal state.
  """
  @spec new() :: t()
  def new, do: %__MODULE__{}

  @doc """
  Captures a canonical journal record idempotently and enqueues a `:pending` outbox entry.
  """
  @spec capture(t(), map()) ::
          {:ok, :captured, pos_integer(), t()}
          | {:ok, :duplicate, t()}
          | {:error, :invalid_record | :duplicate_record_id}
  def capture(%__MODULE__{} = state, record) do
    if Contract.valid_record?(record) do
      capture_valid(state, record)
    else
      {:error, :invalid_record}
    end
  end

  defp capture_valid(%__MODULE__{} = state, record) do
    key = Contract.idempotency_key(record)
    scoped_id = {record["subject"]["visibility"], record["record_id"]}

    cond do
      MapSet.member?(state.keys, key) ->
        {:ok, :duplicate, state}

      MapSet.member?(state.record_ids, scoped_id) ->
        {:error, :duplicate_record_id}

      true ->
        seq = state.next_seq
        stored = Map.put(record, "journal_seq", seq)

        next_state = %{
          state
          | records: state.records ++ [stored],
            keys: MapSet.put(state.keys, key),
            record_ids: MapSet.put(state.record_ids, scoped_id),
            next_seq: seq + 1,
            checkpoint: seq,
            outbox: Map.put(state.outbox, seq, :pending)
        }

        {:ok, :captured, seq, next_state}
    end
  end

  @doc """
  Phase 1 of outbox relay: sends a `:pending` sequence to the bus (at-least-once wire,
  idempotent logical set). May be retried after a crash before `mark_outbox_published/2`.
  """
  @spec send_to_bus(t(), pos_integer()) :: {:ok, t()} | {:error, :not_pending}
  def send_to_bus(%__MODULE__{outbox: outbox} = state, seq) do
    case Map.get(outbox, seq) do
      :pending ->
        {:ok,
         %{
           state
           | bus_wire_log: state.bus_wire_log ++ [seq],
             bus_logical: MapSet.put(state.bus_logical, seq)
         }}

      _ ->
        {:error, :not_pending}
    end
  end

  @doc """
  Phase 2 of outbox relay: marks a `:pending` sequence `:published` once it has been sent.
  """
  @spec mark_outbox_published(t(), pos_integer()) ::
          {:ok, t()} | {:error, :not_pending | :not_sent}
  def mark_outbox_published(%__MODULE__{outbox: outbox, bus_logical: logical} = state, seq) do
    case Map.get(outbox, seq) do
      :pending ->
        if MapSet.member?(logical, seq) do
          {:ok, %{state | outbox: Map.put(outbox, seq, :published)}}
        else
          {:error, :not_sent}
        end

      _ ->
        {:error, :not_pending}
    end
  end

  @doc """
  Returns all records visible to a reader holding `allowed_visibilities`.
  """
  @spec query(t(), [String.t()]) :: [map()]
  def query(%__MODULE__{records: records}, allowed_visibilities)
      when is_list(allowed_visibilities) do
    Enum.filter(records, &Contract.visible_to?(&1, allowed_visibilities))
  end

  @doc """
  Returns true when `{subject, content_hash}` exists in the journal.
  """
  @spec has_record?(t(), map(), String.t()) :: boolean()
  def has_record?(%__MODULE__{keys: keys}, subject, content_hash) do
    MapSet.member?(keys, {subject, content_hash})
  end

  @doc """
  Records a verdict pinning one or more `{subject, content_hash}` entries already in the journal,
  along with the `validator_revision` that produced it (`schemas/journal.cue` `#VerdictRecord`).
  """
  @spec pin_verdict(t(), String.t(), String.t(), [key()]) ::
          {:ok, t()} | {:error, :missing_pinned_subject}
  def pin_verdict(
        %__MODULE__{keys: keys} = state,
        verdict_id,
        validator_revision,
        pinned_subjects
      )
      when is_binary(verdict_id) and verdict_id != "" and is_binary(validator_revision) and
             validator_revision != "" and is_list(pinned_subjects) and pinned_subjects != [] do
    if Enum.all?(pinned_subjects, &MapSet.member?(keys, &1)) do
      verdict = %{
        verdict_id: verdict_id,
        validator_revision: validator_revision,
        pinned_subjects: pinned_subjects
      }

      {:ok, %{state | verdicts: state.verdicts ++ [verdict]}}
    else
      {:error, :missing_pinned_subject}
    end
  end
end
