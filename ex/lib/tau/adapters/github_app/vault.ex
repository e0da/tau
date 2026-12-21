defmodule Tau.Adapters.GitHubApp.Vault do
  @moduledoc """
  Host-vault adapter for signing RS256 GitHub App JWTs and minting short-lived,
  single-repository installation tokens (`#665`).

  Uses Erlang stdlib `:public_key` with zero extra Hex dependencies. Never logs
  private keys or minted installation tokens.
  """

  @behaviour Tau.Contracts.GitHubAppBroker

  @jwt_backdate_seconds 60
  @jwt_ttl_seconds 540
  @github_api_base "https://api.github.com"

  @impl Tau.Contracts.GitHubAppBroker
  def sign_app_jwt(app_id, pem, now_unix)
      when is_binary(app_id) and app_id != "" and is_binary(pem) and is_integer(now_unix) do
    with {:ok, private_key} <- decode_private_key(pem) do
      header = JSON.encode!(%{"alg" => "RS256", "typ" => "JWT"})

      payload =
        JSON.encode!(%{
          "iat" => now_unix - @jwt_backdate_seconds,
          "exp" => now_unix + @jwt_ttl_seconds,
          "iss" => app_id
        })

      signing_input =
        Base.url_encode64(header, padding: false) <>
          "." <> Base.url_encode64(payload, padding: false)

      signature = :public_key.sign(signing_input, :sha256, private_key)
      {:ok, signing_input <> "." <> Base.url_encode64(signature, padding: false)}
    end
  end

  def sign_app_jwt(_, _, _), do: {:error, :invalid_jwt_args}

  @impl Tau.Contracts.GitHubAppBroker
  def mint_installation_token(app_id, pem, installation_id, repo, permissions) do
    mint_installation_token(app_id, pem, installation_id, repo, permissions, [])
  end

  @spec mint_installation_token(
          String.t(),
          String.t(),
          String.t(),
          String.t(),
          map(),
          keyword()
        ) :: {:ok, Tau.Contracts.GitHubAppBroker.minted_token()} | {:error, term()}
  def mint_installation_token(app_id, pem, installation_id, repo, permissions, opts)
      when is_binary(installation_id) and is_binary(repo) and
             is_map(permissions) and map_size(permissions) > 0 do
    now_unix = Keyword.get(opts, :now_unix, System.system_time(:second))
    http_fn = Keyword.get(opts, :http_fn, &default_http_post/3)
    api_base = Keyword.get(opts, :api_base, @github_api_base)

    with :ok <- validate_installation_id(installation_id),
         {:ok, repo_name} <- extract_repo_name(repo),
         {:ok, jwt} <- sign_app_jwt(app_id, pem, now_unix) do
      url = "#{api_base}/app/installations/#{installation_id}/access_tokens"

      headers = [
        {"authorization", "Bearer #{jwt}"},
        {"accept", "application/vnd.github+json"},
        {"x-github-api-version", "2022-11-28"},
        {"user-agent", "tau-control-plane-broker"}
      ]

      body =
        JSON.encode!(%{
          "repositories" => [repo_name],
          "permissions" => permissions
        })

      parse_token_response(http_fn.(url, headers, body))
    end
  end

  def mint_installation_token(_, _, _, _, _, _), do: {:error, :invalid_mint_args}

  defp decode_private_key(pem) do
    case :public_key.pem_decode(pem) do
      [entry | _] ->
        case :public_key.pem_entry_decode(entry) do
          {:RSAPrivateKey, _, _, _, _, _, _, _, _, _, _} = key -> {:ok, key}
          _ -> {:error, :invalid_pem}
        end

      [] ->
        {:error, :invalid_pem}
    end
  rescue
    _ -> {:error, :invalid_pem}
  end

  defp validate_installation_id(installation_id) do
    if Regex.match?(~r/^\d+$/, installation_id) do
      :ok
    else
      {:error, :invalid_installation_id}
    end
  end

  defp extract_repo_name(repo) do
    case String.split(repo, "/") do
      [owner, name] ->
        if valid_repo_segment?(owner) and valid_repo_segment?(name) do
          {:ok, name}
        else
          {:error, :invalid_repo}
        end

      _ ->
        {:error, :invalid_repo}
    end
  end

  defp valid_repo_segment?(segment) do
    segment not in ["", ".", ".."] and Regex.match?(~r/^[A-Za-z0-9_.-]+$/, segment)
  end

  defp parse_token_response({:ok, status, resp_body})
       when status in [200, 201] and is_binary(resp_body) do
    case JSON.decode(resp_body) do
      {:ok, %{"token" => token, "expires_at" => expires_at}}
      when is_binary(token) and token != "" and is_binary(expires_at) ->
        {:ok, %{token: token, expires_at: expires_at}}

      _ ->
        {:error, :invalid_broker_response}
    end
  end

  defp parse_token_response({:ok, status, _resp_body}) when status in [200, 201] do
    {:error, :invalid_broker_response}
  end

  defp parse_token_response({:ok, status, _resp_body}), do: {:error, {:github_http_error, status}}
  defp parse_token_response({:error, reason}), do: {:error, reason}

  defp default_http_post(url, headers, body) do
    char_headers =
      Enum.map(headers, fn {k, v} -> {String.to_charlist(k), String.to_charlist(v)} end)

    req = {String.to_charlist(url), char_headers, ~c"application/json", body}

    http_opts = [
      autoredirect: false,
      connect_timeout: 5_000,
      timeout: 10_000,
      ssl: [
        verify: :verify_peer,
        cacerts: :public_key.cacerts_get(),
        customize_hostname_check: [
          match_fun: :public_key.pkix_verify_hostname_match_fun(:https)
        ]
      ]
    ]

    try do
      case :httpc.request(:post, req, http_opts, [{:body_format, :binary}]) do
        {:ok, {{_, status, _}, _resp_headers, resp_body}} ->
          {:ok, status, resp_body}

        {:error, reason} when is_atom(reason) ->
          {:error, reason}

        {:error, _reason} ->
          {:error, :http_request_failed}
      end
    rescue
      _ -> {:error, :http_request_failed}
    catch
      _, _ -> {:error, :http_request_failed}
    end
  end
end
