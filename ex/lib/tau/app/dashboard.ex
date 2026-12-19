defmodule Tau.App.Dashboard do
  @moduledoc """
  Transport-agnostic application use cases for the Live Dashboard and Attention Deck (#543).

  - Lazy cached entity resolution built over `Tau.App.DataAccess.Pipeline`
  - Atomic card answer + append-only ledger persistence (ADR-D4)
  - Batch deck validation
  - Intake policy check with ledger audit trail
  """

  alias Tau.App.DataAccess.Pipeline
  alias Tau.Contracts.Dashboard.{Card, Config, DeckState, ViewDef}
  alias Tau.Contracts.DataAccess.{CallContext, Request}
  alias Tau.Domain.Dashboard, as: Domain

  @doc """
  Loads schema-validated dashboard configuration via the supplied `ConfigStore` adapter.
  """
  @spec load_config(module(), String.t(), keyword()) :: {:ok, Config.t()} | {:error, term()}
  def load_config(config_mod, path \\ "config/dashboard/default.cue", opts \\ []) do
    config_mod.load(path, opts)
  end

  @doc """
  Builds an initial `DeckState` driven by a loaded `Config` declaration.
  """
  @spec deck_state_from_config(Config.t()) :: DeckState.t()
  def deck_state_from_config(%Config{} = config) do
    view = List.first(config.views) || %ViewDef{id: "default", title: "Attention Deck"}

    %DeckState{
      active_channel: view.default_channel,
      budget: config.attention_budget,
      policy: config.card_policy,
      view: view
    }
  end

  @doc """
  Resolves entity edges lazily through `Tau.App.DataAccess.Pipeline` with
  per-edge memoization and read-cache support.
  """
  @spec resolve_entities([Request.t()], CallContext.t(), keyword()) ::
          {:ok, %{{atom(), term()} => term()}, %{{atom(), term()} => term()}} | {:error, term()}
  def resolve_entities(requests, %CallContext{} = ctx, opts) when is_list(requests) do
    Pipeline.dispatch(requests, ctx, opts)
  end

  @doc """
  Runs batch `deck_validate/2` across all cards in a single pass.
  """
  @spec validate_deck([Card.t()], map()) :: :ok | {:error, [Domain.validation_error()]}
  def validate_deck(cards, opts \\ %{}) do
    Domain.deck_validate(cards, opts)
  end

  @doc """
  Evaluates intake policy rules and atomically persists the resulting ledger event
  (`card.sent`, `policy.settled`, or `card.refused`) via `ledger_store` before
  returning the updated `DeckState`.
  """
  @spec admit_card(DeckState.t(), Card.t(), String.t(), {module(), term()}) ::
          {:ok, DeckState.t()}
          | {:settled, DeckState.t()}
          | {:refused, DeckState.t()}
          | {:error, term()}
  def admit_card(%DeckState{} = state, %Card{} = card, ts, {ledger_mod, ledger_ref}) do
    case Domain.admit_card(state, card, ts) do
      {:ok, next_state, event} ->
        persist_then_return(ledger_mod, ledger_ref, event, {:ok, next_state})

      {:settled, next_state, event} ->
        persist_then_return(ledger_mod, ledger_ref, event, {:settled, next_state})

      {:refused, next_state, event} ->
        persist_then_return(ledger_mod, ledger_ref, event, {:refused, next_state})

      {:error, missing} ->
        {:error, {:validation_failed, missing}}
    end
  end

  @doc """
  Atomically appends `card.answered` to the append-only ledger BEFORE returning
  the updated `DeckState` with the card marked answered and removed from both channels (ADR-D4).
  """
  @spec answer_card(
          DeckState.t(),
          String.t(),
          String.t(),
          String.t(),
          {module(), term()},
          keyword()
        ) ::
          {:ok, DeckState.t()} | {:error, term()}
  def answer_card(%DeckState{} = state, card_id, answer, ts, {ledger_mod, ledger_ref}, opts \\ []) do
    case Domain.answer_card(state, card_id, answer, ts, opts) do
      {:ok, next_state, event} ->
        persist_then_return(ledger_mod, ledger_ref, event, {:ok, next_state})

      {:error, reason} ->
        {:error, reason}
    end
  end

  defp persist_then_return(ledger_mod, ledger_ref, event, success_tuple) do
    case ledger_mod.append(ledger_ref, event) do
      :ok -> success_tuple
      {:error, reason} -> {:error, {:ledger_append_failed, reason}}
    end
  end
end
