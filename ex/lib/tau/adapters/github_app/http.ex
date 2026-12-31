defmodule Tau.Adapters.GitHubApp.HTTP do
  @moduledoc false

  @spec request(:get | :post, String.t(), [{String.t(), String.t()}], String.t() | nil) ::
          {:ok, non_neg_integer(), binary()} | {:error, atom()}
  def request(method, url, headers, body) do
    address = String.to_charlist(url)

    headers =
      Enum.map(headers, fn {key, value} ->
        {String.to_charlist(key), String.to_charlist(value)}
      end)

    request =
      if method == :get,
        do: {address, headers},
        else: {address, headers, ~c"application/json", body}

    options = [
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

    case :httpc.request(method, request, options, body_format: :binary) do
      {:ok, {{_, status, _}, _headers, response}} -> {:ok, status, response}
      {:error, reason} when is_atom(reason) -> {:error, reason}
      {:error, _reason} -> {:error, :http_request_failed}
    end
  rescue
    _ -> {:error, :http_request_failed}
  catch
    _, _ -> {:error, :http_request_failed}
  end
end
