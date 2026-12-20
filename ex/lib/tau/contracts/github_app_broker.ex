defmodule Tau.Contracts.GitHubAppBroker do
  @moduledoc """
  Port contract for the control-plane GitHub App credential broker (`#665`).
  """

  @type minted_token :: %{
          required(:token) => String.t(),
          required(:expires_at) => String.t()
        }

  @callback sign_app_jwt(
              app_id :: String.t(),
              pem :: String.t(),
              now_unix :: integer()
            ) :: {:ok, String.t()} | {:error, term()}

  @callback mint_installation_token(
              app_id :: String.t(),
              pem :: String.t(),
              installation_id :: String.t(),
              repo :: String.t(),
              permissions :: map()
            ) :: {:ok, minted_token()} | {:error, term()}
end
