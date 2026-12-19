defmodule Tau.Contracts.Dashboard do
  @moduledoc """
  Pure, Sans-IO contracts and port behaviours for the Live Dashboard and Attention Deck (#543).
  """

  defmodule CardKind do
    @moduledoc "Specification for a card kind's intent, edges, evidence, and fold limit."
    @enforce_keys [:kind, :intent]
    defstruct [
      :kind,
      :intent,
      required_edges: [],
      optional_edges: [],
      required_evidence: [],
      max_above_fold: 3
    ]

    @type t :: %__MODULE__{
            kind: String.t(),
            intent: atom() | String.t(),
            required_edges: [atom()],
            optional_edges: [atom()],
            required_evidence: [String.t()],
            max_above_fold: pos_integer()
          }
  end

  defmodule Card do
    @moduledoc "Immutable attention-deck card."
    @enforce_keys [:id, :kind, :concern]
    defstruct [
      :id,
      :kind,
      :concern,
      :title,
      :url,
      weight: 0,
      status: :open,
      draft: false,
      changed: false,
      edges: %{},
      evidence: %{},
      links: [],
      review_type: nil,
      metadata: %{}
    ]

    @type t :: %__MODULE__{
            id: String.t(),
            kind: String.t(),
            concern: String.t(),
            title: String.t() | nil,
            url: String.t() | nil,
            weight: integer(),
            status: :open | :answered | :closed,
            draft: boolean(),
            changed: boolean(),
            edges: %{optional(atom()) => term()},
            evidence: %{optional(String.t()) => term()},
            links: [String.t()],
            review_type: :direct | :team | nil,
            metadata: map()
          }
  end

  defmodule PullRequest do
    @moduledoc "Generic pull request entity for stack-as-unit grouping."
    @enforce_keys [:id, :branch, :base_branch, :title, :url]
    defstruct [
      :id,
      :branch,
      :base_branch,
      :title,
      :url,
      concern: "review",
      weight: 10,
      draft: false,
      status: :open,
      review_type: :direct,
      owner: nil,
      linked_bug_ids: [],
      merge_ready: false
    ]

    @type t :: %__MODULE__{
            id: String.t(),
            branch: String.t(),
            base_branch: String.t(),
            title: String.t(),
            url: String.t(),
            concern: String.t(),
            weight: integer(),
            draft: boolean(),
            status: :open | :closed,
            review_type: :direct | :team | nil,
            owner: String.t() | nil,
            linked_bug_ids: [String.t()],
            merge_ready: boolean()
          }
  end

  defmodule BugTicket do
    @moduledoc "Generic issue/bug ticket entity for cross-entity folding."
    @enforce_keys [:id, :title, :url]
    defstruct [
      :id,
      :title,
      :url,
      concern: "ops",
      weight: 10,
      status: :open,
      owner: nil,
      linked_pr_ids: []
    ]

    @type t :: %__MODULE__{
            id: String.t(),
            title: String.t(),
            url: String.t(),
            concern: String.t(),
            weight: integer(),
            status: :open | :closed,
            owner: String.t() | nil,
            linked_pr_ids: [String.t()]
          }
  end

  defmodule Stack do
    @moduledoc "A PR base-branch chain collapsed into a single reviewable unit."
    @enforce_keys [:id, :prs]
    defstruct [
      :id,
      :prs,
      :merge_point_id,
      :weight,
      :concern,
      review_type: nil,
      owner: nil,
      linked_bug_ids: []
    ]

    @type t :: %__MODULE__{
            id: String.t(),
            prs: [PullRequest.t()],
            merge_point_id: String.t() | nil,
            weight: integer(),
            concern: String.t(),
            review_type: :direct | :team | nil,
            owner: String.t() | nil,
            linked_bug_ids: [String.t()]
          }
  end

  defmodule ViewDef do
    @moduledoc "Configurable dashboard view definition."
    @enforce_keys [:id, :title]
    defstruct [
      :id,
      :title,
      default_channel: :my_order,
      fold_linked_entities: true,
      concerns: [],
      max_above_fold: 3
    ]

    @type t :: %__MODULE__{
            id: String.t(),
            title: String.t(),
            default_channel: :my_order | :recommended,
            fold_linked_entities: boolean(),
            concerns: [String.t()],
            max_above_fold: pos_integer()
          }
  end

  defmodule PolicyRule do
    @moduledoc "Overlay-supplied card policy rule."
    @enforce_keys [:id, :kind, :action]
    defstruct [:id, :kind, :action, reason: ""]

    @type t :: %__MODULE__{
            id: String.t(),
            kind: String.t(),
            action: :settle | :refuse | :require_draft_yes,
            reason: String.t()
          }
  end

  defmodule PolicyConfig do
    @moduledoc "Card policy configuration supplied by overlays or defaults."
    defstruct forbidden_kinds: [], policy_rules: [], required_evidence: %{}

    @type t :: %__MODULE__{
            forbidden_kinds: [String.t()],
            policy_rules: [PolicyRule.t()],
            required_evidence: %{optional(String.t()) => [String.t()]}
          }
  end

  defmodule LedgerEvent do
    @moduledoc "Append-only JSONL attention ledger event."
    @enforce_keys [:type, :ts]
    defstruct [:type, :ts, :concern, :card_id, payload: %{}]

    @type t :: %__MODULE__{
            type: String.t(),
            ts: String.t(),
            concern: String.t() | nil,
            card_id: String.t() | nil,
            payload: map()
          }
  end

  defmodule AttentionBudget do
    @moduledoc "Attention budget configuration and live slot/deficit state."
    defstruct slot_duration_minutes: 25,
              targets: %{},
              actuals: %{},
              deficits: %{},
              rotation_order: [],
              active_concern: nil,
              remaining_minutes: 25

    @type t :: %__MODULE__{
            slot_duration_minutes: pos_integer(),
            targets: %{optional(String.t()) => non_neg_integer()},
            actuals: %{optional(String.t()) => non_neg_integer()},
            deficits: %{optional(String.t()) => non_neg_integer()},
            rotation_order: [String.t()],
            active_concern: String.t() | nil,
            remaining_minutes: non_neg_integer()
          }
  end

  defmodule DeckState do
    @moduledoc "Complete pure state of the Live Dashboard and Attention Deck."
    defstruct cards: %{},
              my_order: [],
              recommended: [],
              active_channel: :my_order,
              budget: %AttentionBudget{},
              ledger: [],
              policy: %PolicyConfig{},
              view: %ViewDef{id: "default", title: "Attention Deck"}

    @type t :: %__MODULE__{
            cards: %{optional(String.t()) => Card.t()},
            my_order: [String.t()],
            recommended: [String.t()],
            active_channel: :my_order | :recommended,
            budget: AttentionBudget.t(),
            ledger: [LedgerEvent.t()],
            policy: PolicyConfig.t(),
            view: ViewDef.t()
          }
  end

  defmodule ForgeResolver do
    @moduledoc "Port for resolving pull requests and code-forge entities."
    @callback fetch_pull_requests(term()) :: {:ok, [PullRequest.t()]} | {:error, term()}
    @callback fetch_entity(term(), atom(), String.t()) :: {:ok, map()} | {:error, term()}
  end

  defmodule TrackerResolver do
    @moduledoc "Port for resolving issue/bug tracker entities."
    @callback fetch_tickets(term()) :: {:ok, [BugTicket.t()]} | {:error, term()}
    @callback fetch_ticket(term(), String.t()) :: {:ok, BugTicket.t()} | {:error, term()}
  end

  defmodule LedgerStore do
    @moduledoc "Port for append-only JSONL attention ledger persistence."
    @callback append(term(), LedgerEvent.t()) :: :ok | {:error, term()}
    @callback read_all(term()) :: {:ok, [LedgerEvent.t()]} | {:error, term()}
  end

  defmodule Config do
    @moduledoc "Schema-validated dashboard configuration loaded from CUE (#DashboardConfig)."
    @enforce_keys [:card_kinds, :views, :attention_budget, :card_policy]
    defstruct [:card_kinds, :views, :attention_budget, :card_policy]

    @type t :: %__MODULE__{
            card_kinds: [CardKind.t()],
            views: [ViewDef.t()],
            attention_budget: AttentionBudget.t(),
            card_policy: PolicyConfig.t()
          }
  end

  defmodule ConfigStore do
    @moduledoc "Port for loading schema-validated dashboard configuration."
    @callback load(String.t(), keyword()) :: {:ok, Config.t()} | {:error, term()}
  end

  defmodule ViewStore do
    @moduledoc "Port for loading and saving dashboard view definitions."
    @callback load_views(term()) :: {:ok, [ViewDef.t()]} | {:error, term()}
    @callback save_view(term(), ViewDef.t()) :: :ok | {:error, term()}
  end
end
