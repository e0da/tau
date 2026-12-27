defmodule Tau.Entrypoints.Journal.Router do
  @moduledoc """
  HTTP ingress and visibility-scoped query router for the `tau` durable journal (`#403`).

  Journal requests are authenticated via the configured `auth_fn`
  returning `{:ok, allowed_visibilities}` or `:error`, and every read/write is strictly
  bounded to those visibilities.
  """

  use Plug.Router

  alias Tau.Composition.Journal
  alias Tau.Domain.PrincipalAuthority
  alias Tau.Entrypoints.Journal.EventStream

  plug(:match)
  plug(:dispatch)

  @impl Plug
  def init(opts) do
    %{
      conn: Keyword.fetch!(opts, :conn),
      auth_fn: Keyword.fetch!(opts, :auth_fn),
      broker_auth_fn: Keyword.get(opts, :broker_auth_fn),
      broker_fn: Keyword.get(opts, :broker_fn),
      github_webhook_verifier: Keyword.get(opts, :github_webhook_verifier),
      authority_policy: Keyword.get(opts, :authority_policy),
      pubsub: Keyword.get(opts, :pubsub)
    }
  end

  @impl Plug
  def call(conn, %{
        conn: db,
        auth_fn: auth_fn,
        broker_auth_fn: broker_auth_fn,
        broker_fn: broker_fn,
        github_webhook_verifier: github_webhook_verifier,
        authority_policy: authority_policy,
        pubsub: pubsub
      }) do
    conn
    |> Plug.Conn.put_private(:tau_db, db)
    |> Plug.Conn.put_private(:tau_auth_fn, auth_fn)
    |> Plug.Conn.put_private(:tau_broker_auth_fn, broker_auth_fn)
    |> Plug.Conn.put_private(:tau_broker_fn, broker_fn)
    |> Plug.Conn.put_private(:tau_authority_policy, authority_policy)
    |> Plug.Conn.put_private(:tau_github_webhook_verifier, github_webhook_verifier)
    |> Plug.Conn.put_private(:tau_pubsub, pubsub)
    |> super([])
  end

  get "/healthz" do
    send_json(conn, 200, %{"status" => "ok"})
  end

  @max_body_bytes 1_048_576
  @github_chunk_bytes 65_536

  @github_parsers Plug.Parsers.init(
                    parsers: [:json],
                    json_decoder: JSON,
                    body_reader: {__MODULE__, :read_github_body, []},
                    length: @max_body_bytes
                  )

  post "/v1/webhooks/github" do
    github_webhook(conn)
  end

  get "/v1/events/stream" do
    EventStream.call(conn)
  end

  post "/v1/journal/records" do
    with {:ok, allowed} <- authenticate(conn),
         {:ok, record, conn} <- read_json_body(conn),
         :ok <- authorize_record_visibility(record, allowed) do
      handle_capture(conn, record)
    else
      :unauthorized -> send_json(conn, 401, %{"error" => "unauthorized"})
      :too_large -> send_json(conn, 413, %{"error" => "payload_too_large"})
      :bad_json -> send_json(conn, 400, %{"error" => "invalid_json"})
      :forbidden -> send_json(conn, 403, %{"error" => "forbidden_visibility"})
    end
  end

  get "/v1/journal/records" do
    conn = Plug.Conn.fetch_query_params(conn)

    with {:ok, allowed} <- authenticate(conn),
         {:ok, filters} <- parse_query_filters(conn.query_params) do
      records = Journal.query(conn.private.tau_db, allowed, filters)
      send_json(conn, 200, %{"records" => records})
    else
      :unauthorized -> send_json(conn, 401, %{"error" => "unauthorized"})
      :invalid_query -> send_json(conn, 400, %{"error" => "invalid_query_params"})
    end
  end

  get "/v1/journal/checkpoint/:visibility" do
    case authenticate(conn) do
      {:ok, allowed} ->
        seq = Journal.checkpoint(conn.private.tau_db, visibility, allowed)
        send_json(conn, 200, %{"visibility" => visibility, "journal_seq" => seq})

      :unauthorized ->
        send_json(conn, 401, %{"error" => "unauthorized"})
    end
  end

  post "/v1/broker/git-credential" do
    with {:ok, allowed, caller_principal} <- authenticate_broker(conn),
         {:ok, body, conn} <- read_json_body(conn),
         {:ok, principal, repo, capability} <-
           parse_git_credential_request(body, caller_principal),
         {:ok, policy} <- fetch_authority_policy(conn),
         :ok <- require_github_app_principal(policy, principal),
         {:ok, repo_visibility} <- authorize_repo_visibility(policy, repo, allowed),
         :ok <- authorize_credential_capability(principal, capability),
         :ok <-
           PrincipalAuthority.authorize_write(policy, %{
             principal: principal,
             repo: repo,
             capability: capability
           }),
         {:ok, minted} <- invoke_broker(conn, principal, repo),
         :ok <-
           record_broker_audit(
             conn.private.tau_db,
             repo_visibility,
             principal,
             repo,
             capability,
             minted.expires_at
           ) do
      send_json(conn, 200, %{
        "username" => "x-access-token",
        "password" => minted.token,
        "expires_at" => minted.expires_at
      })
    else
      :unauthorized ->
        send_json(conn, 401, %{"error" => "unauthorized"})

      :too_large ->
        send_json(conn, 413, %{"error" => "payload_too_large"})

      :bad_json ->
        send_json(conn, 400, %{"error" => "invalid_json"})

      {:error, :invalid_request} ->
        send_json(conn, 422, %{"error" => "invalid_request"})

      {:error, :broker_unconfigured} ->
        send_json(conn, 503, %{"error" => "broker_unconfigured"})

      {:error, {:broker_failed, _}} ->
        send_json(conn, 503, %{"error" => "broker_unavailable"})

      {:error, :audit_capture_failed} ->
        send_json(conn, 503, %{"error" => "audit_capture_failed"})

      {:error, reason} ->
        send_json(conn, 403, %{"error" => Atom.to_string(reason)})
    end
  end

  post "/v1/broker/auto-merge/check" do
    with {:ok, allowed, caller_principal} <- authenticate_broker(conn),
         {:ok, body, conn} <- read_json_body(conn),
         {:ok, req} <- parse_auto_merge_check_request(body, caller_principal),
         {:ok, policy} <- fetch_authority_policy(conn),
         {:ok, _repo_visibility} <- authorize_repo_visibility(policy, req.repo, allowed),
         :ok <-
           PrincipalAuthority.authorize_write(policy, %{
             principal: req.principal,
             repo: req.repo,
             capability: :arm_auto_merge
           }),
         :ok <-
           PrincipalAuthority.check_auto_merge_pointer(%{
             base_ref: req.base_ref,
             armed_prs: req.armed_prs,
             pr_number: req.pr_number
           }) do
      send_json(conn, 200, %{"allowed" => true})
    else
      :unauthorized ->
        send_json(conn, 401, %{"error" => "unauthorized"})

      :too_large ->
        send_json(conn, 413, %{"error" => "payload_too_large"})

      :bad_json ->
        send_json(conn, 400, %{"error" => "invalid_json"})

      {:error, :invalid_request} ->
        send_json(conn, 422, %{"error" => "invalid_request"})

      {:error, :broker_unconfigured} ->
        send_json(conn, 503, %{"error" => "broker_unconfigured"})

      {:error, reason} ->
        send_json(conn, 403, %{"allowed" => false, "error" => Atom.to_string(reason)})
    end
  end

  match _ do
    send_json(conn, 404, %{"error" => "not_found"})
  end

  defp github_webhook(conn) do
    with verifier when is_function(verifier, 2) <- conn.private.tau_github_webhook_verifier,
         [signature] <- Plug.Conn.get_req_header(conn, "x-hub-signature-256"),
         {:headers, [id], [type]} when type != "" <-
           {:headers, Plug.Conn.get_req_header(conn, "x-github-delivery"),
            Plug.Conn.get_req_header(conn, "x-github-event")},
         true <- Journal.valid_github_delivery?(id) do
      conn = Plug.Conn.put_private(conn, :tau_github_signature, signature)
      parse_github_webhook(conn, id, type)
    else
      nil ->
        send_json(conn, 503, %{"error" => "webhook_unconfigured"})

      [] ->
        send_json(conn, 401, %{"error" => "invalid_signature"})

      [_ | _] ->
        send_json(conn, 401, %{"error" => "invalid_signature"})

      _ ->
        send_json(conn, 422, %{"error" => "invalid_delivery"})
    end
  end

  defp parse_github_webhook(conn, id, type) do
    parsed = Plug.Parsers.call(conn, @github_parsers)

    if parsed.private[:tau_github_verified] do
      github_capture(parsed, id, type)
    else
      send_json(parsed, 401, %{"error" => "invalid_signature"})
    end
  rescue
    _ in Plug.Parsers.RequestTooLargeError ->
      send_json(conn, 413, %{"error" => "payload_too_large"})

    _ in [
      Plug.Parsers.ParseError,
      Plug.Parsers.UnsupportedMediaTypeError,
      Plug.BadRequestError
    ] ->
      send_json(conn, 422, %{"error" => "invalid_payload"})
  end

  @doc false
  def read_github_body(conn, opts) do
    with {:ok, raw, conn} <- collect_github_body(conn, opts, [], @max_body_bytes) do
      verified =
        conn.private.tau_github_webhook_verifier.(raw, conn.private.tau_github_signature)

      {:ok, if(verified, do: raw, else: ""),
       Plug.Conn.put_private(conn, :tau_github_verified, verified)}
    end
  end

  defp collect_github_body(conn, opts, chunks, remaining) do
    case Plug.Conn.read_body(
           conn,
           Keyword.put(opts, :length, min(@github_chunk_bytes, remaining + 1))
         ) do
      {status, chunk, _conn} when status in [:ok, :more] and byte_size(chunk) > remaining ->
        raise Plug.Parsers.RequestTooLargeError

      {:more, chunk, conn} ->
        collect_github_body(conn, opts, [chunk | chunks], remaining - byte_size(chunk))

      {:ok, chunk, conn} ->
        {:ok, IO.iodata_to_binary(Enum.reverse(chunks, [chunk])), conn}

      {:error, _reason} = error ->
        error
    end
  end

  defp github_capture(conn, id, type) do
    now = DateTime.utc_now() |> DateTime.to_iso8601()

    case Journal.github_record(id, type, conn.body_params, conn.private.tau_authority_policy, now) do
      {:ok, record} -> handle_capture(conn, record)
      :ignored -> send_json(conn, 202, %{"status" => "ignored"})
      {:error, :invalid_payload} -> send_json(conn, 422, %{"error" => "invalid_payload"})
    end
  end

  defp handle_capture(conn, record) do
    case Journal.capture(conn.private.tau_db, record) do
      {:ok, :captured, seq} ->
        send_json(conn, 201, %{"status" => "captured", "journal_seq" => seq})

      {:ok, :duplicate} ->
        send_json(conn, 200, %{"status" => "duplicate"})

      {:error, :duplicate_record_id} ->
        send_json(conn, 409, %{"error" => "duplicate_record_id"})

      {:error, :invalid_record} ->
        send_json(conn, 422, %{"error" => "invalid_record"})
    end
  end

  defp authenticate(conn) do
    case conn.private.tau_auth_fn.(conn) do
      {:ok, allowed} when is_list(allowed) -> {:ok, allowed}
      {:ok, %{visibilities: allowed}} when is_list(allowed) -> {:ok, allowed}
      _ -> :unauthorized
    end
  end

  defp authenticate_broker(conn) do
    auth_fn = conn.private.tau_broker_auth_fn || conn.private.tau_auth_fn

    case auth_fn.(conn) do
      {:ok, %{visibilities: allowed, principal: principal}}
      when is_list(allowed) and is_binary(principal) and principal != "" ->
        {:ok, allowed, principal}

      {:ok, allowed} when is_list(allowed) ->
        {:error, :forbidden_principal}

      {:ok, %{visibilities: allowed}} when is_list(allowed) ->
        {:error, :forbidden_principal}

      _ ->
        :unauthorized
    end
  end

  defp read_json_body(conn) do
    case Plug.Conn.read_body(conn, length: @max_body_bytes) do
      {:ok, raw, conn} ->
        case JSON.decode(raw) do
          {:ok, map} when is_map(map) -> {:ok, map, conn}
          _ -> :bad_json
        end

      {:more, _partial, _conn} ->
        :too_large

      {:error, _reason} ->
        :bad_json
    end
  end

  defp authorize_record_visibility(%{"subject" => %{"kind" => "github_event"}}, _allowed),
    do: :forbidden

  defp authorize_record_visibility(%{"subject" => %{"visibility" => vis}}, allowed)
       when is_binary(vis) do
    if vis in allowed, do: :ok, else: :forbidden
  end

  defp authorize_record_visibility(_, _), do: :ok

  @max_bigint 9_223_372_036_854_775_807

  defp parse_query_filters(params) do
    with {:ok, kind} <- parse_optional_string(Map.get(params, "kind")),
         {:ok, subject_id} <- parse_optional_string(Map.get(params, "subject_id")),
         {:ok, since_seq} <- parse_optional_non_neg_int(Map.get(params, "since_seq")),
         {:ok, limit} <- parse_optional_pos_int(Map.get(params, "limit")) do
      filters =
        %{}
        |> maybe_put_filter(:kind, kind)
        |> maybe_put_filter(:subject_id, subject_id)
        |> maybe_put_filter(:since_seq, since_seq)
        |> maybe_put_filter(:limit, limit)

      {:ok, filters}
    else
      :error -> :invalid_query
    end
  end

  defp parse_optional_string(nil), do: {:ok, nil}
  defp parse_optional_string(""), do: {:ok, nil}
  defp parse_optional_string(raw) when is_binary(raw), do: {:ok, raw}
  defp parse_optional_string(_), do: :error

  defp parse_optional_non_neg_int(nil), do: {:ok, nil}
  defp parse_optional_non_neg_int(""), do: {:ok, nil}

  defp parse_optional_non_neg_int(raw) when is_binary(raw) do
    case Integer.parse(raw) do
      {n, ""} when n >= 0 and n <= @max_bigint -> {:ok, n}
      _ -> :error
    end
  end

  defp parse_optional_non_neg_int(_), do: :error

  defp parse_optional_pos_int(nil), do: {:ok, nil}
  defp parse_optional_pos_int(""), do: {:ok, nil}

  defp parse_optional_pos_int(raw) when is_binary(raw) do
    case Integer.parse(raw) do
      {n, ""} when n > 0 and n <= @max_bigint -> {:ok, n}
      _ -> :error
    end
  end

  defp parse_optional_pos_int(_), do: :error

  defp maybe_put_filter(map, _key, nil), do: map
  defp maybe_put_filter(map, _key, ""), do: map
  defp maybe_put_filter(map, key, val), do: Map.put(map, key, val)

  defp send_json(conn, status, payload) do
    conn
    |> Plug.Conn.put_resp_content_type("application/json")
    |> Plug.Conn.send_resp(status, JSON.encode!(payload))
  end

  @broker_credential_capabilities %{
    "push_branch" => :push_branch,
    "post_review_check" => :post_review_check,
    "post_pr_review" => :post_pr_review,
    "approve_pr" => :approve_pr,
    "bypass_protect_main" => :bypass_protect_main
  }
  @review_principals ["principal.review_app", "principal.reviewer_app"]

  defp parse_git_credential_request(%{"repo" => repo} = body, caller_principal)
       when is_binary(repo) and repo != "" do
    with {:ok, principal} <- resolve_requested_principal(body, caller_principal),
         {:ok, capability} <- resolve_requested_capability(body, principal) do
      {:ok, principal, repo, capability}
    end
  end

  defp parse_git_credential_request(_, _), do: {:error, :invalid_request}

  defp resolve_requested_capability(%{"capability" => nil}, principal),
    do: {:ok, default_git_credential_capability(principal)}

  defp resolve_requested_capability(%{"capability" => raw}, _principal) when is_binary(raw) do
    case Map.fetch(@broker_credential_capabilities, raw) do
      {:ok, cap} -> {:ok, cap}
      :error -> {:error, :invalid_request}
    end
  end

  defp resolve_requested_capability(%{"capability" => _}, _principal),
    do: {:error, :invalid_request}

  defp resolve_requested_capability(_body, principal),
    do: {:ok, default_git_credential_capability(principal)}

  defp default_git_credential_capability(principal) when principal in @review_principals,
    do: :post_review_check

  defp default_git_credential_capability(_principal), do: :push_branch

  defp authorize_credential_capability(_principal, cap)
       when cap in [:approve_pr, :bypass_protect_main],
       do: {:error, :human_sovereignty_violation}

  defp authorize_credential_capability(principal, cap)
       when principal in @review_principals and cap in [:post_review_check, :post_pr_review],
       do: :ok

  defp authorize_credential_capability(principal, :push_branch)
       when principal not in @review_principals,
       do: :ok

  defp authorize_credential_capability(_principal, _cap), do: {:error, :capability_denied}

  defp parse_auto_merge_check_request(
         %{
           "repo" => repo,
           "base_ref" => base_ref,
           "armed_prs" => armed_prs,
           "pr_number" => pr_number
         } = body,
         caller_principal
       ) do
    valid_strings? = Enum.all?([repo, base_ref], &(is_binary(&1) and &1 != ""))
    valid_pr? = is_integer(pr_number) and pr_number > 0
    valid_armed? = is_list(armed_prs) and Enum.all?(armed_prs, &(is_integer(&1) and &1 > 0))

    if valid_strings? and valid_pr? and valid_armed? do
      with {:ok, principal} <- resolve_requested_principal(body, caller_principal) do
        {:ok,
         %{
           repo: repo,
           principal: principal,
           base_ref: base_ref,
           armed_prs: armed_prs,
           pr_number: pr_number
         }}
      end
    else
      {:error, :invalid_request}
    end
  end

  defp parse_auto_merge_check_request(_, _), do: {:error, :invalid_request}

  defp resolve_requested_principal(%{"principal" => requested}, caller_principal) do
    cond do
      not is_binary(requested) or requested == "" ->
        {:error, :invalid_request}

      requested != caller_principal ->
        {:error, :forbidden_principal}

      true ->
        {:ok, caller_principal}
    end
  end

  defp resolve_requested_principal(_body, caller_principal), do: {:ok, caller_principal}

  defp require_github_app_principal(%{principals: principals}, principal_id)
       when is_map(principals) do
    case Map.fetch(principals, principal_id) do
      {:ok, %{kind: :github_app}} -> :ok
      {:ok, _} -> {:error, :non_app_principal}
      :error -> {:error, :unknown_principal}
    end
  end

  defp require_github_app_principal(_, _), do: {:error, :invalid_request}

  defp authorize_repo_visibility(%{repos: repos}, repo_id, allowed) when is_map(repos) do
    case Map.fetch(repos, repo_id) do
      {:ok, %{visibility: vis}} when is_binary(vis) and vis != "" ->
        if vis in allowed, do: {:ok, vis}, else: {:error, :forbidden_visibility}

      {:ok, _} ->
        {:error, :forbidden_visibility}

      :error ->
        {:error, :unknown_repo}
    end
  end

  defp authorize_repo_visibility(_, _, _), do: {:error, :invalid_request}

  defp fetch_authority_policy(conn) do
    case conn.private.tau_authority_policy do
      policy when is_map(policy) -> {:ok, policy}
      _ -> {:error, :broker_unconfigured}
    end
  end

  defp invoke_broker(conn, principal, repo) do
    case conn.private.tau_broker_fn do
      fun when is_function(fun, 2) ->
        case fun.(principal, repo) do
          {:ok, %{token: token, expires_at: expires_at}}
          when is_binary(token) and token != "" and is_binary(expires_at) ->
            {:ok, %{token: token, expires_at: expires_at}}

          {:error, reason} ->
            {:error, {:broker_failed, reason}}

          _ ->
            {:error, {:broker_failed, :invalid_response}}
        end

      _ ->
        {:error, :broker_unconfigured}
    end
  end

  defp record_broker_audit(db, visibility, principal, repo, capability, expires_at) do
    now_iso = DateTime.utc_now() |> DateTime.truncate(:second) |> DateTime.to_iso8601()
    audit_id = "broker_cred_" <> Base.encode16(:crypto.strong_rand_bytes(16), case: :lower)

    payload = %{
      "event" => "broker.git_credential.minted",
      "principal" => principal,
      "repo" => repo,
      "capability" => Atom.to_string(capability),
      "expires_at" => expires_at
    }

    content_hash = :crypto.hash(:sha256, JSON.encode!(payload)) |> Base.encode16(case: :lower)

    record = %{
      "schema_version" => "1.0.0",
      "journal_seq" => 1,
      "record_id" => audit_id,
      "subject" => %{
        "visibility" => visibility,
        "repo" => repo,
        "kind" => "verdict",
        "external_id" => audit_id
      },
      "content_hash" => content_hash,
      "source_updated_at" => now_iso,
      "observed_at" => now_iso,
      "delivery_id" => audit_id,
      "payload" => payload
    }

    case Journal.capture(db, record) do
      {:ok, :captured, _seq} -> :ok
      _ -> {:error, :audit_capture_failed}
    end
  rescue
    _ -> {:error, :audit_capture_failed}
  catch
    :exit, _ -> {:error, :audit_capture_failed}
  end
end
